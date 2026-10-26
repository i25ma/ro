//! Dependency scanning: find known SDK coordinates in a project tree.
//!
//! This is the data source for `ro-cli init` - it looks at the build files of
//! an existing game project and reports which of the known SDKs are present.
//!
//! Supported ecosystems:
//!
//! | ecosystem | files | matched against |
//! |---|---|---|
//! | Gradle | `build.gradle`, `build.gradle.kts`, `settings.gradle*` | `coordinates.maven` |
//! | Version catalog | `gradle/libs.versions.toml` | `coordinates.maven` |
//! | CocoaPods | `Podfile`, `Podfile.lock` | `coordinates.cocoapods` |
//! | SwiftPM | `Package.swift`, `Package.resolved` | `coordinates.swiftpm`, falling back to `coordinates.cocoapods` |
//!
//! Only **relative** paths are ever recorded - the scan output must not leak
//! the absolute path of the machine that produced it (master plan T0.9:
//! "只写相对路径 + 依赖坐标，不写绝对路径").

use crate::mask::{line_col, mask_with, MaskMode, QuoteStyle};
use ro_build::spec::SdkEnumEntry;
use serde::Serialize;
use std::collections::HashSet;
use std::path::{Path, PathBuf};

/// Which build system a coordinate was found in.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum Ecosystem {
    Gradle,
    VersionCatalog,
    CocoaPods,
    SwiftPm,
}

impl Ecosystem {
    pub fn as_str(self) -> &'static str {
        match self {
            Ecosystem::Gradle => "gradle",
            Ecosystem::VersionCatalog => "version_catalog",
            Ecosystem::CocoaPods => "cocoapods",
            Ecosystem::SwiftPm => "swiftpm",
        }
    }
}

/// One SDK coordinate found in the project.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct DependencyHit {
    pub sdk_id: u32,
    /// Stable SDK enum id, e.g. `appsflyer`.
    pub sdk_name: String,
    /// Human readable name, e.g. `AppsFlyer`.
    pub display_name: String,
    /// The coordinate that matched, e.g. `com.appsflyer:appsflyer-sdk`.
    pub coordinate: String,
    pub ecosystem: Ecosystem,
    /// **Relative** path of the file, using `/` separators.
    pub file: String,
    /// 1-based line of the match.
    pub line: u32,
}

/// The result of a project scan.
#[derive(Debug, Clone, Default, Serialize)]
pub struct DependencyScan {
    pub hits: Vec<DependencyHit>,
    /// How many files were actually opened.
    pub files_scanned: usize,
}

/// Directories that are never scanned.
const SKIP_DIRS: &[&str] = &[
    ".git",
    ".gradle",
    ".idea",
    ".kotlin",
    "build",
    "node_modules",
    "Pods",
    "DerivedData",
    "Carthage",
    "vendor",
    "target",
    ".cxx",
    "captures",
    ".externalNativeBuild",
];

/// Classify a file by name into an ecosystem, if it is a build file we care about.
fn classify(file_name: &str) -> Option<Ecosystem> {
    match file_name {
        "build.gradle" | "build.gradle.kts" | "settings.gradle" | "settings.gradle.kts" => {
            Some(Ecosystem::Gradle)
        }
        "libs.versions.toml" => Some(Ecosystem::VersionCatalog),
        "Podfile" | "Podfile.lock" => Some(Ecosystem::CocoaPods),
        "Package.swift" | "Package.resolved" => Some(Ecosystem::SwiftPm),
        _ => None,
    }
}

/// Scan `root` for known SDK dependencies.
///
/// The walk is deterministic: directories are visited in sorted order and
/// findings are sorted by (file, line, sdk_id) before returning.
pub fn scan_project(root: &Path, sdks: &[SdkEnumEntry]) -> DependencyScan {
    let mut result = DependencyScan::default();
    let mut files: Vec<PathBuf> = Vec::new();
    collect_files(root, &mut files);
    files.sort();

    for path in files {
        let Some(name) = path.file_name().and_then(|n| n.to_str()) else {
            continue;
        };
        let Some(ecosystem) = classify(name) else {
            continue;
        };
        let Ok(text) = std::fs::read_to_string(&path) else {
            continue;
        };
        result.files_scanned += 1;

        let rel = relative_path(root, &path);
        let quote_style = match ecosystem {
            // Gradle scripts use single quotes for strings.
            Ecosystem::Gradle | Ecosystem::CocoaPods => QuoteStyle::Str,
            _ => QuoteStyle::Char,
        };
        // Only comments are blanked: the coordinate we are looking for lives
        // *inside* a string literal.
        let masked = mask_with(&text, quote_style, MaskMode::CommentsOnly);

        for sdk in sdks {
            let candidates: Vec<&str> = match ecosystem {
                Ecosystem::Gradle | Ecosystem::VersionCatalog => sdk
                    .coordinates
                    .maven
                    .as_deref()
                    .into_iter()
                    .collect(),
                Ecosystem::CocoaPods => sdk.coordinates.cocoapods.as_deref().into_iter().collect(),
                Ecosystem::SwiftPm => {
                    let mut v: Vec<&str> = sdk
                        .coordinates
                        .swiftpm
                        .as_deref()
                        .into_iter()
                        .collect();
                    if v.is_empty() {
                        v.extend(sdk.coordinates.cocoapods.as_deref());
                    }
                    v
                }
            };

            for coord in candidates {
                if let Some(offset) = find_coordinate(&masked, coord) {
                    let (line, _) = line_col(&text, offset);
                    result.hits.push(DependencyHit {
                        sdk_id: sdk.sdk_id,
                        sdk_name: sdk.id.clone(),
                        display_name: sdk.display_name.clone(),
                        coordinate: coord.to_string(),
                        ecosystem,
                        file: rel.clone(),
                        line,
                    });
                    break; // one hit per sdk per file
                }
            }
        }
    }

    result
        .hits
        .sort_by(|a, b| {
            a.file
                .cmp(&b.file)
                .then(a.line.cmp(&b.line))
                .then(a.sdk_id.cmp(&b.sdk_id))
        });
    result.hits.dedup_by(|a, b| a.file == b.file && a.sdk_id == b.sdk_id);
    result
}

/// Find `coord` in `text` as a **whole token**.
///
/// `com.appsflyer:appsflyer-sdk` must not match `com.appsflyer:appsflyer-sdk-ua`.
fn find_coordinate(text: &str, coord: &str) -> Option<usize> {
    let cb = coord.as_bytes();
    if cb.is_empty() {
        return None;
    }
    let b = text.as_bytes();
    let mut i = 0usize;
    while i + cb.len() <= b.len() {
        if &b[i..i + cb.len()] == cb {
            let before_ok = i == 0 || !is_coord_continuation(b[i - 1]);
            let after = i + cb.len();
            // A version separator (`:6.12.0`) or a path separator may follow;
            // only an identifier continuation means we matched too much.
            let after_ok = after >= b.len() || !is_identifier_continuation(b[after]);
            if before_ok && after_ok {
                return Some(i);
            }
            i = after;
        } else {
            i += 1;
        }
    }
    None
}

/// Characters that may not precede a coordinate (it would be part of a longer one).
fn is_coord_continuation(c: u8) -> bool {
    c == b'_' || c == b'-' || c == b'.' || c == b'/' || c == b':' || c.is_ascii_alphanumeric()
}

/// Characters that may not follow a coordinate (it would be part of a longer one).
///
/// `:` and `.` are allowed: `com.appsflyer:appsflyer-sdk:6.12.0` and
/// `AppsFlyerFramework (6.12.0)` are both legitimate trailing context.
fn is_identifier_continuation(c: u8) -> bool {
    c == b'_' || c == b'-' || c.is_ascii_alphanumeric()
}

/// Collect candidate build files under `dir`.
fn collect_files(dir: &Path, out: &mut Vec<PathBuf>) {
    let Ok(entries) = std::fs::read_dir(dir) else {
        return;
    };
    let mut names: Vec<_> = entries.flatten().collect();
    names.sort_by_key(|e| e.path());
    for entry in names {
        let path = entry.path();
        let Ok(ft) = entry.file_type() else {
            continue;
        };
        if ft.is_dir() {
            let skip = path
                .file_name()
                .and_then(|n| n.to_str())
                .map(|n| SKIP_DIRS.contains(&n))
                .unwrap_or(false);
            if skip {
                continue;
            }
            collect_files(&path, out);
        } else if ft.is_file() {
            if let Some(name) = path.file_name().and_then(|n| n.to_str()) {
                if classify(name).is_some() {
                    out.push(path);
                }
            }
        }
    }
}

/// Render `path` relative to `root`, with `/` separators.
fn relative_path(root: &Path, path: &Path) -> String {
    let rel = path.strip_prefix(root).unwrap_or(path);
    rel.components()
        .map(|c| c.as_os_str().to_string_lossy().to_string())
        .collect::<Vec<_>>()
        .join("/")
}

/// The distinct SDK ids found in a scan, in enum order.
pub fn sdk_ids_in(scan: &DependencyScan, sdks: &[SdkEnumEntry]) -> Vec<u32> {
    let found: HashSet<u32> = scan.hits.iter().map(|h| h.sdk_id).collect();
    sdks.iter()
        .filter(|s| found.contains(&s.sdk_id))
        .map(|s| s.sdk_id)
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    use ro_build::spec::SdkCoordinates;

    fn sdks() -> Vec<SdkEnumEntry> {
        vec![SdkEnumEntry {
            sdk_id: 0,
            id: "appsflyer".into(),
            display_name: "AppsFlyer".into(),
            category: "attribution".into(),
            managed: true,
            requires_consent_by_default: true,
            coordinates: SdkCoordinates {
                maven: Some("com.appsflyer:appsflyer-sdk".into()),
                cocoapods: Some("AppsFlyerFramework".into()),
                swiftpm: Some("https://github.com/appsflyer/AppsFlyerFramework.git".into()),
            },
            init_anchors: vec![],
        }]
    }

    #[test]
    fn finds_gradle_coordinate() {
        let text = "dependencies {\n    implementation 'com.appsflyer:appsflyer-sdk:6.12.0'\n}";
        let masked = mask_with(text, QuoteStyle::Str, MaskMode::CommentsOnly);
        let off = find_coordinate(&masked, "com.appsflyer:appsflyer-sdk").unwrap();
        assert_eq!(line_col(text, off).0, 2);
    }

    #[test]
    fn does_not_match_longer_artifact() {
        let text = "implementation 'com.appsflyer:appsflyer-sdk-ua:1.0'";
        let masked = mask_with(text, QuoteStyle::Str, MaskMode::CommentsOnly);
        assert!(find_coordinate(&masked, "com.appsflyer:appsflyer-sdk").is_none());
    }

    #[test]
    fn finds_pod_name() {
        let text = "pod 'AppsFlyerFramework', '~> 6.12'";
        let masked = mask_with(text, QuoteStyle::Str, MaskMode::CommentsOnly);
        assert!(find_coordinate(&masked, "AppsFlyerFramework").is_some());
    }

    #[test]
    fn finds_swiftpm_url() {
        let text = ".package(url: \"https://github.com/appsflyer/AppsFlyerFramework.git\", from: \"6.13.0\")";
        let masked = mask_with(text, QuoteStyle::Char, MaskMode::CommentsOnly);
        assert!(find_coordinate(&masked, "https://github.com/appsflyer/AppsFlyerFramework.git").is_some());
    }

    #[test]
    fn relative_path_uses_slashes() {
        let root = Path::new("/tmp/proj");
        let p = Path::new("/tmp/proj/app/build.gradle");
        assert_eq!(relative_path(root, p), "app/build.gradle");
    }

    #[test]
    fn scans_a_project_end_to_end() {
        let dir = tempfile::tempdir().expect("temp dir");
        let root = dir.path();
        std::fs::create_dir_all(root.join("app")).expect("mkdir");
        std::fs::write(
            root.join("app").join("build.gradle"),
            "dependencies {\n    implementation 'com.appsflyer:appsflyer-sdk:6.12.0'\n    \
             implementation 'com.onesignal:onesignal-sdk:5.2.0'\n}\n",
        )
        .expect("write");
        // A commented-out dependency must NOT be found.
        std::fs::write(
            root.join("app").join("build.gradle.kts"),
            "// implementation 'com.google.firebase:firebase-analytics:21.0.0'\n",
        )
        .expect("write");

        let scan = scan_project(root, &sdks());
        let names: Vec<&str> = scan.hits.iter().map(|h| h.sdk_name.as_str()).collect();
        assert_eq!(names, vec!["appsflyer"], "found: {names:?}");
        assert_eq!(scan.hits[0].file, "app/build.gradle");
        assert_eq!(scan.hits[0].line, 2);
    }
}
