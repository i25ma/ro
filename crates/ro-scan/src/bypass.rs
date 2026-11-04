//! Gate classification: is a given init call site **bypassing** the RO gate?
//!
//! This is the semantic layer on top of [`crate::anchors`]. The anchor layer
//! answers *"where is an SDK init called?"*; this layer answers *"does that
//! call go through the RO gate, or does it bypass it?"*.
//!
//! ## The verdict comes from a rule table, not from this file
//!
//! The rules live in [`crate::whitelist`], driven by
//! `spec/gate-whitelist.json` - the machine-readable half of
//! `spec/gate-semantics.md` §8 (tasks **T2.3 / T2.4**). Keeping the table in
//! the spec means the scanner and the published contract cannot drift apart.
//!
//! | tier | rule | verdict |
//! |---|---|---|
//! | R1 | the file is adapter / runtime source | `compliant` |
//! | R2 | the call site is near an **RO orchestrator** symbol | `compliant` |
//! | R3 | the call site is near a **consent state** decision | `compliant` |
//! | R4 | the call site is near a **weak** gate word | `suspect` |
//! | R5 | nothing matched | `bypass` |
//!
//! ## What "bypassing" means
//!
//! An init call **bypasses the gate** when it is:
//!
//! * in **business code** (not in an adapter, not in the RO runtime), and
//! * not near any gate signal at all.
//!
//! ## What this can and cannot prove
//!
//! This is a **text-level** scanner (ADR-006: no bytecode capability in v1).
//! It finds *obvious* direct init calls. It **cannot prove** that no bypass
//! exists - dynamic calls, reflection, and indirection all defeat it.
//! Every report therefore says so explicitly. See
//! `ro/spec/adapter-interface.md` §5.2.

use crate::anchors::{find_anchor_calls, AnchorHit};
use crate::mask::{line_text, mask, QuoteStyle};
use crate::whitelist::GateWhitelist;
use ro_build::spec::SdkEnumEntry;
use serde::Serialize;
use std::collections::BTreeSet;
use std::path::{Path, PathBuf};

pub use crate::whitelist::{FileRole, GateDecision, Verdict};

/// Classify a file by its path, using the role rules in the whitelist table.
///
/// The path-segment rules live in `spec/gate-whitelist.json` so the scanner and
/// the published spec cannot drift apart.
pub fn classify_role(rel_path: &str) -> FileRole {
    match GateWhitelist::shared() {
        Ok(w) => w.classify_role(rel_path),
        Err(_) => FileRole::Business,
    }
}

/// The scan root's last path segment, used to anchor role classification.
///
/// Without it, pointing the scanner at `ro/adapters` instead of `ro/` would
/// change the verdict for the very same file. See
/// [`crate::whitelist::GateWhitelist::classify_role_with_base`].
fn root_segment(root: &Path) -> Option<String> {
    root.file_name()
        .and_then(|n| n.to_str())
        .map(|s| s.to_string())
}

/// One reported call site.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct BypassFinding {
    pub sdk_id: u32,
    pub sdk_name: String,
    pub display_name: String,
    pub verdict: Verdict,
    pub file: String,
    pub line: u32,
    pub column: u32,
    pub symbol: String,
    pub method: String,
    pub snippet: String,
    /// Which whitelist rule produced the verdict (`R1`..`R5`).
    pub rule: String,
    /// Why the verdict was reached.
    pub note: String,
}

/// The result of a bypass scan.
#[derive(Debug, Clone, Default, Serialize)]
pub struct BypassReport {
    pub findings: Vec<BypassFinding>,
    /// How many source files were opened.
    pub files_scanned: usize,
    /// Source extensions that were considered.
    pub extensions: Vec<String>,
}

impl BypassReport {
    /// Findings that are actual bypasses.
    pub fn bypasses(&self) -> Vec<&BypassFinding> {
        self.findings
            .iter()
            .filter(|f| f.verdict == Verdict::Bypass)
            .collect()
    }

    pub fn count(&self, v: Verdict) -> usize {
        self.findings.iter().filter(|f| f.verdict == v).count()
    }
}

/// Source file extensions that are scanned.
pub const SOURCE_EXTENSIONS: &[&str] = &[
    "kt", "kts", "java", "swift", "m", "mm", "cs", "dart", "ts", "js",
];

/// Directories that are never scanned.
const SKIP_DIRS: &[&str] = &[
    ".git",
    ".gradle",
    ".idea",
    "build",
    "node_modules",
    "Pods",
    "DerivedData",
    "Carthage",
    "vendor",
    "target",
    ".cxx",
    ".externalNativeBuild",
    "dist",
    "out",
];

/// Scan `root` for SDK init call sites and classify each one.
pub fn scan_bypass(root: &Path, sdks: &[SdkEnumEntry], platform: Option<&str>) -> BypassReport {
    let mut report = BypassReport {
        extensions: SOURCE_EXTENSIONS.iter().map(|s| s.to_string()).collect(),
        ..Default::default()
    };

    let mut files: Vec<PathBuf> = Vec::new();
    collect_source_files(root, &mut files);
    files.sort();
    let base_segment = root_segment(root);

    for path in files {
        let Some(ext) = path.extension().and_then(|e| e.to_str()) else {
            continue;
        };
        if !SOURCE_EXTENSIONS.contains(&ext) {
            continue;
        }
        let Ok(text) = std::fs::read_to_string(&path) else {
            continue;
        };
        report.files_scanned += 1;

        let rel = relative_path(root, &path);
        let masked = mask(&text, QuoteStyle::Char);

        let hits = find_anchor_calls(&text, sdks, platform, QuoteStyle::Char);
        for hit in hits {
            let decision = decide_with_base(&masked, hit.offset, &rel, base_segment.as_deref());
            let verdict = decision.verdict;
            let rule = decision.rule_id.to_string();
            let note = note_for(decision);

            let display_name = sdks
                .iter()
                .find(|s| s.sdk_id == hit.sdk_id)
                .map(|s| s.display_name.clone())
                .unwrap_or_else(|| hit.sdk_name.clone());

            report.findings.push(BypassFinding {
                sdk_id: hit.sdk_id,
                sdk_name: hit.sdk_name.clone(),
                display_name,
                verdict,
                file: rel.clone(),
                line: hit.line,
                column: hit.column,
                symbol: hit.symbol.clone(),
                method: hit.method.clone(),
                snippet: line_text(&text, hit.offset),
                rule,
                note,
            });
        }
    }

    report.findings.sort_by(|a, b| {
        a.file
            .cmp(&b.file)
            .then(a.line.cmp(&b.line))
            .then(a.sdk_id.cmp(&b.sdk_id))
    });
    report
}

/// The distinct SDK ids that have at least one bypass finding.
pub fn bypassed_sdk_ids(report: &BypassReport) -> BTreeSet<u32> {
    report.bypasses().into_iter().map(|f| f.sdk_id).collect()
}

fn collect_source_files(dir: &Path, out: &mut Vec<PathBuf>) {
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
            collect_source_files(&path, out);
        } else if ft.is_file() {
            out.push(path);
        }
    }
}

fn relative_path(root: &Path, path: &Path) -> String {
    let rel = path.strip_prefix(root).unwrap_or(path);
    rel.components()
        .map(|c| c.as_os_str().to_string_lossy().to_string())
        .collect::<Vec<_>>()
        .join("/")
}

/// Decide the verdict for one call site, using the whitelist rule table.
///
/// If the embedded rule table cannot be loaded the scanner fails **closed**
/// (everything is a bypass) rather than open.
fn decide(masked: &str, offset: usize, rel_path: &str) -> GateDecision<'static> {
    decide_with_base(masked, offset, rel_path, None)
}

/// [`decide`], but anchored to the scan root's last path segment.
fn decide_with_base(
    masked: &str,
    offset: usize,
    rel_path: &str,
    base_segment: Option<&str>,
) -> GateDecision<'static> {
    match GateWhitelist::shared() {
        Ok(w) => w.evaluate_with_base(masked, offset, rel_path, base_segment),
        Err(_) => GateDecision {
            verdict: Verdict::Bypass,
            rule_id: "R5",
            rule_name: "fallback",
            role: FileRole::Business,
        },
    }
}

/// How many lines above a call site the whitelist inspects.
fn lookback_lines() -> usize {
    GateWhitelist::shared()
        .map(|w| w.lookback_lines())
        .unwrap_or(8)
}

/// The human-readable explanation for a decision.
fn note_for(decision: GateDecision<'_>) -> String {
    let rule = format!("规则 {} · {}", decision.rule_id, decision.rule_name);
    match (decision.verdict, decision.rule_id) {
        (Verdict::Compliant, "R1") => match decision.role {
            FileRole::Adapter => "位于适配器源码内：适配器就是被门闩保护的那一层".into(),
            FileRole::Runtime => "位于 RO 运行时内".into(),
            FileRole::Business => "位于 RO 运行时内".into(),
        },
        (Verdict::Compliant, "R2") => {
            format!("{rule}：调用点附近出现 RO 编排器符号，把初始化决定权交给 RO = 已经过门闩")
        }
        (Verdict::Compliant, "R3") => {
            format!("{rule}：调用点附近出现同意状态判定符号，业务在问门闩而不是绕过门闩")
        }
        (Verdict::Compliant, _) => format!("{rule}：命中门闩白名单规则，判定为合规"),
        (Verdict::Suspect, _) => format!(
            "业务代码内出现 init 调用，且上方 {} 行内有泛化门闩词（{rule}），需人工确认是否真的经由门闩",
            lookback_lines()
        ),
        (Verdict::Bypass, _) => "业务代码直接调用 SDK init，未见任何门闩保护".into(),
    }
}

/// Convenience: turn an anchor hit list into findings for one file (used by tests
/// and by callers that already have the text).
pub fn classify_hits(
    hits: &[AnchorHit],
    masked: &str,
    rel_path: &str,
    sdks: &[SdkEnumEntry],
) -> Vec<BypassFinding> {
    hits.iter()
        .map(|hit| {
            let decision = decide(masked, hit.offset, rel_path);
            BypassFinding {
                sdk_id: hit.sdk_id,
                sdk_name: hit.sdk_name.clone(),
                display_name: sdks
                    .iter()
                    .find(|s| s.sdk_id == hit.sdk_id)
                    .map(|s| s.display_name.clone())
                    .unwrap_or_default(),
                verdict: decision.verdict,
                file: rel_path.to_string(),
                line: hit.line,
                column: hit.column,
                symbol: hit.symbol.clone(),
                method: hit.method.clone(),
                snippet: String::new(),
                rule: decision.rule_id.to_string(),
                note: note_for(decision),
            }
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn adapter_paths_are_compliant() {
        assert_eq!(
            classify_role("adapters/appsflyer/src/main/kotlin/AppsFlyerAdapter.kt"),
            FileRole::Adapter
        );
        assert_eq!(
            classify_role("core/kotlin/src/main/kotlin/com/ro/core/Orchestrator.kt"),
            FileRole::Runtime
        );
        assert_eq!(
            classify_role("app/src/main/java/com/game/GameActivity.kt"),
            FileRole::Business
        );
    }

    #[test]
    fn a_consent_decision_above_the_call_is_compliant() {
        let masked = "if (isConsentGranted()) {\n    AppsFlyerLib.init(cfg)\n}";
        let offset = masked.find("AppsFlyerLib").unwrap();
        let d = decide(masked, offset, "app/src/main/java/GameActivity.kt");
        assert_eq!(d.verdict, Verdict::Compliant);
        assert_eq!(d.rule_id, "R3");
    }

    #[test]
    fn no_gate_signal_means_bypass() {
        let masked = "override fun onCreate() {\n    AppsFlyerLib.init(cfg)\n}";
        let offset = masked.find("AppsFlyerLib").unwrap();
        let d = decide(masked, offset, "app/src/main/java/GameActivity.kt");
        assert_eq!(d.verdict, Verdict::Bypass);
        assert_eq!(d.rule_id, "R5");
    }

    #[test]
    fn verdict_strings() {
        assert_eq!(Verdict::Bypass.as_str(), "bypass");
        assert!(Verdict::Bypass.is_problem());
        assert!(!Verdict::Suspect.is_problem());
        assert!(!Verdict::Compliant.is_problem());
    }

    #[test]
    fn app_delegate_does_not_downgrade_a_bypass() {
        let masked = "class AppDelegate: NSObject {\n    func didFinishLaunching() {\n        OneSignal.initialize(self)\n    }\n}";
        let offset = masked.find("OneSignal").unwrap();
        let d = decide(masked, offset, "app/ios/AppDelegate.swift");
        assert_eq!(
            d.verdict,
            Verdict::Bypass,
            "AppDelegate must not be mistaken for a gate"
        );
    }
}
