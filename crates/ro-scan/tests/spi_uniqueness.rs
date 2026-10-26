//! The **adapter SPI must exist exactly once**.
//!
//! `com.ro.adapter` is the package of the adapter SPI (`RoAdapter`, `RoContext`,
//! `RoAdapterException`, `RoAdapterFactory`, `RoAdapterRegistry`,
//! `RoAdapterDeclaration`, `RoConsentHook`, `RoIosPlatformGuard`).
//!
//! Two copies of the same type in the same package on one classpath is a
//! **JVM-level landmine**: the failure surfaces as `NoSuchMethodError` or
//! `ClassFormatError` in code that has nothing to do with the duplication —
//! usually "some SDK method mysteriously does not exist".
//!
//! The canonical copy lives in `ro/adapters/adapter-api/`. The Kotlin runtime
//! (`ro/core/kotlin`) consumes it as a **Gradle composite-build dependency**;
//! it must never define a second copy, neither by copying the source nor by
//! embedding it with `srcDir`.
//!
//! This test is the gate. It fails the moment a second copy appears.

use std::collections::BTreeMap;
use std::path::{Path, PathBuf};

/// The repository root (`ro/`). `CARGO_MANIFEST_DIR` is `ro/crates/ro-scan`.
fn repo_root() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("..")
        .join("..")
        .to_path_buf()
}

/// Directories that never contain first-party source.
const SKIP_DIRS: &[&str] = &[
    ".git",
    ".gradle",
    ".gradle.kts",
    ".idea",
    ".build",
    ".probe",
    "build",
    "target",
    "node_modules",
    "DerivedData",
    "Pods",
    "__pycache__",
];

/// The package that must be declared in exactly one place.
const SPI_PACKAGE: &str = "com.ro.adapter";

/// The directory that owns the SPI.
const SPI_HOME: &str = "adapters/adapter-api/";

fn collect_kotlin_files(dir: &Path, out: &mut Vec<PathBuf>) {
    let Ok(entries) = std::fs::read_dir(dir) else {
        return;
    };
    let mut names: Vec<_> = entries.flatten().collect();
    names.sort_by_key(|e| e.path());
    for entry in names {
        let path = entry.path();
        let Ok(meta) = std::fs::metadata(&path) else {
            continue;
        };
        if meta.is_dir() {
            let skip = path
                .file_name()
                .and_then(|n| n.to_str())
                .map(|n| SKIP_DIRS.contains(&n))
                .unwrap_or(false);
            if skip {
                continue;
            }
            collect_kotlin_files(&path, out);
        } else if meta.is_file() && path.extension().and_then(|e| e.to_str()) == Some("kt") {
            out.push(path);
        }
    }
}

/// The exact `package` a Kotlin source declares.
///
/// Must be an **exact** match, not a substring: `com.ro.adapter.registry` is a
/// different package that legitimately holds a type with the same simple name
/// (`RoAdapterRegistry` — the build-time generated one). Matching by substring
/// would report that as a collision.
fn kotlin_package(source: &str) -> Option<String> {
    for line in source.lines() {
        let trimmed = line.trim();
        if let Some(rest) = trimmed.strip_prefix("package ") {
            return Some(rest.trim().trim_end_matches(';').trim().to_string());
        }
    }
    None
}

/// The top-level type names a Kotlin source file declares in `package com.ro.adapter`.
///
/// Deliberately a **line-level** scan rather than a full parser: it only has to
/// recognise the handful of declaration shapes the SPI actually uses
/// (`interface X`, `class X`, `object X`, `enum class X`, `data class X`).
fn declared_types(source: &str) -> Vec<String> {
    let mut out = Vec::new();
    for line in source.lines() {
        let trimmed = line.trim_start();
        if trimmed.starts_with("//") || trimmed.starts_with("*") || trimmed.starts_with("/*") {
            continue;
        }
        let words: Vec<&str> = trimmed.split_whitespace().collect();
        let Some(pos) = words
            .iter()
            .position(|w| matches!(*w, "class" | "interface" | "object"))
        else {
            continue;
        };
        let Some(next) = words.get(pos + 1) else {
            continue;
        };
        // `companion object {` / `object : Foo` have no name here.
        let name: String = next
            .chars()
            .take_while(|c| c.is_ascii_alphanumeric() || *c == '_')
            .collect();
        if name.is_empty() || name.starts_with(|c: char| c.is_ascii_digit()) {
            continue;
        }
        // A keyword must not be the tail of a longer word (`myclass`).
        if words[pos].len() != "class".len() && words[pos].len() != "interface".len() && words[pos].len() != "object".len() {
            continue;
        }
        out.push(name);
    }
    out
}

#[test]
fn the_adapter_spi_is_declared_in_exactly_one_place() {
    let root = repo_root();
    let mut files = Vec::new();
    collect_kotlin_files(&root, &mut files);
    assert!(
        !files.is_empty(),
        "no Kotlin sources found under {} - the walk is broken",
        root.display()
    );

    // type name -> the files that declare it
    let mut declarations: BTreeMap<String, Vec<String>> = BTreeMap::new();
    let mut spi_files: Vec<String> = Vec::new();

    for file in &files {
        let Ok(source) = std::fs::read_to_string(file) else {
            continue;
        };
        if kotlin_package(&source).as_deref() != Some(SPI_PACKAGE) {
            continue;
        }
        let rel = file
            .strip_prefix(&root)
            .unwrap_or(file)
            .to_string_lossy()
            .replace('\\', "/");
        spi_files.push(rel.clone());
        for name in declared_types(&source) {
            declarations
                .entry(name)
                .or_default()
                .push(rel.clone());
        }
    }

    assert!(
        !spi_files.is_empty(),
        "no `package {SPI_PACKAGE}` source found - the package was renamed away?"
    );

    // (1) No type may be declared twice.
    let duplicated: Vec<String> = declarations
        .iter()
        .filter(|(_, files)| files.len() > 1)
        .map(|(name, files)| format!("{name} declared in {files:?}"))
        .collect();
    assert!(
        duplicated.is_empty(),
        "duplicate `package {SPI_PACKAGE}` declarations would collide on the classpath:\n  - {}",
        duplicated.join("\n  - ")
    );

    // (2) Every declaration must live in the canonical directory.
    let outside: Vec<String> = spi_files
        .iter()
        .filter(|f| !f.starts_with(SPI_HOME))
        .cloned()
        .collect();
    assert!(
        outside.is_empty(),
        "`package {SPI_PACKAGE}` must only be declared under `{SPI_HOME}`.\n\
         The runtime consumes the SPI as a Gradle dependency; a second copy \
         (copied source or a `srcDir` embed) collides on the classpath.\n  - {}",
        outside.join("\n  - ")
    );
}

#[test]
fn the_canonical_spi_types_are_all_present() {
    let root = repo_root();
    let mut files = Vec::new();
    collect_kotlin_files(&root, &mut files);

    let mut found: BTreeMap<String, String> = BTreeMap::new();
    for file in &files {
        let Ok(source) = std::fs::read_to_string(file) else {
            continue;
        };
        if kotlin_package(&source).as_deref() != Some(SPI_PACKAGE) {
            continue;
        }
        let rel = file
            .strip_prefix(&root)
            .unwrap_or(file)
            .to_string_lossy()
            .replace('\\', "/");
        for name in declared_types(&source) {
            found.insert(name, rel.clone());
        }
    }

    // The SPI surface the runtime and the adapters both rely on.
    for required in [
        "RoAdapter",
        "RoContext",
        "RoAdapterException",
        "RoAdapterFactory",
        "RoAdapterRegistry",
        "RoAdapterDeclaration",
        "RoConsentHook",
    ] {
        let where_ = found
            .get(required)
            .unwrap_or_else(|| panic!("SPI type `{required}` is missing from the repo"));
        assert!(
            where_.starts_with(SPI_HOME),
            "SPI type `{required}` must live under `{SPI_HOME}`, found it in {where_}"
        );
    }
}
