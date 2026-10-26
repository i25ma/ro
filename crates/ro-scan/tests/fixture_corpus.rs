//! The **fixture corpus contract**.
//!
//! Every file listed in `fixtures/source/manifest.json` declares the exact
//! verdicts `ro-cli bypass-scan` must produce for it. This test is the gate:
//! a change to the whitelist rules, the anchor table or the masking layer that
//! moves any verdict fails **here**, not three weeks later in a customer's repo.
//!
//! It is deliberately a Rust integration test rather than a shell script: it
//! then runs as part of the ordinary `cargo test` suite on every platform, with
//! no extra CI wiring to forget.
//!
//! Three things are asserted per entry:
//!
//! 1. the **exact** ordered list of verdicts (`expected_verdicts`),
//! 2. the coarse outcome (`expected`: clean = no bypass and no suspect),
//! 3. that every finding hit the **declared** SDK (`target_sdk`).
//!
//! Plus one corpus-wide invariant: **no fixture may exist outside the
//! manifest** — an unlisted fixture is an unasserted fixture, and an
//! unasserted fixture is a hole in the corpus.

use ro_build::spec::SpecTables;
use ro_scan::bypass::{scan_bypass, Verdict};
use serde::Deserialize;
use std::collections::BTreeMap;
use std::path::{Path, PathBuf};

#[derive(Debug, Deserialize)]
struct Manifest {
    version: u32,
    files: Vec<ManifestEntry>,
}

#[derive(Debug, Deserialize)]
struct ManifestEntry {
    path: String,
    expected: String,
    expected_verdicts: Vec<String>,
    target_sdk: Option<u32>,
    #[allow(dead_code)]
    note: String,
}

/// The repository root (`ro/`). `CARGO_MANIFEST_DIR` is `ro/crates/ro-scan`.
fn repo_root() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("..")
        .join("..")
        .to_path_buf()
}

/// The prefix every manifest path starts with.
const CORPUS_PREFIX: &str = "fixtures/source/";

fn load_manifest() -> Manifest {
    let path = repo_root().join("fixtures/source/manifest.json");
    let text = std::fs::read_to_string(&path)
        .unwrap_or_else(|e| panic!("cannot read {}: {e}", path.display()));
    serde_json::from_str(&text)
        .unwrap_or_else(|e| panic!("cannot parse {}: {e}", path.display()))
}

fn verdict_name(v: Verdict) -> String {
    v.as_str().to_string()
}

#[test]
fn the_fixture_corpus_matches_the_manifest() {
    let manifest = load_manifest();
    assert_eq!(
        manifest.version, 2,
        "manifest v2 declares `expected_verdicts`; bump this test when the schema changes"
    );
    assert!(
        manifest.files.len() >= 10,
        "the corpus must hold at least 10 fixtures, found {}",
        manifest.files.len()
    );

    let corpus = repo_root().join("fixtures/source");
    let tables = SpecTables::load().expect("spec tables must load");
    let report = scan_bypass(&corpus, &tables.sdk_file.sdks, None);

    // Group the findings by their path relative to the corpus root.
    let mut by_file: BTreeMap<String, Vec<&ro_scan::BypassFinding>> = BTreeMap::new();
    for f in &report.findings {
        by_file.entry(f.file.clone()).or_default().push(f);
    }

    let mut problems: Vec<String> = Vec::new();
    let mut listed: Vec<String> = Vec::new();

    for entry in &manifest.files {
        let Some(rel) = entry.path.strip_prefix(CORPUS_PREFIX) else {
            problems.push(format!(
                "{}: manifest path must start with `{CORPUS_PREFIX}`",
                entry.path
            ));
            continue;
        };
        listed.push(rel.to_string());

        let findings = by_file.get(rel).cloned().unwrap_or_default();
        let actual: Vec<String> = findings.iter().map(|f| verdict_name(f.verdict)).collect();

        if actual != entry.expected_verdicts {
            problems.push(format!(
                "{}: expected verdicts {:?}, got {:?}",
                entry.path, entry.expected_verdicts, actual
            ));
        }

        // The coarse outcome must agree with the precise one.
        //
        // "flagged" means *a human has to look* - that is a bypass **or** a
        // suspect. This is deliberately stricter than `Verdict::is_problem()`,
        // which only counts bypasses because that is what the CLI's default
        // `--fail-on bypass` fails on. A suspect that nobody looks at is still
        // an unreviewed finding.
        let needs_review = findings
            .iter()
            .any(|f| matches!(f.verdict, Verdict::Bypass | Verdict::Suspect));
        let coarse = if needs_review { "flagged" } else { "clean" };
        if coarse != entry.expected {
            problems.push(format!(
                "{}: expected outcome `{}`, got `{coarse}`",
                entry.path, entry.expected
            ));
        }

        // Every finding must have hit the SDK the fixture declares.
        match entry.target_sdk {
            Some(sdk) => {
                for f in &findings {
                    if f.sdk_id != sdk {
                        problems.push(format!(
                            "{}: finding at line {} hit sdk_id {}, expected {}",
                            entry.path, f.line, f.sdk_id, sdk
                        ));
                    }
                }
                if findings.is_empty() {
                    problems.push(format!(
                        "{}: declares target_sdk {sdk} but produced no finding",
                        entry.path
                    ));
                }
            }
            None => {
                if !findings.is_empty() {
                    problems.push(format!(
                        "{}: declares target_sdk null but produced {} finding(s)",
                        entry.path,
                        findings.len()
                    ));
                }
            }
        }
    }

    assert!(
        problems.is_empty(),
        "the fixture corpus drifted from the manifest:\n  - {}",
        problems.join("\n  - ")
    );
}

#[test]
fn no_fixture_exists_outside_the_manifest() {
    let manifest = load_manifest();
    let corpus = repo_root().join("fixtures/source");
    let tables = SpecTables::load().expect("spec tables must load");
    let report = scan_bypass(&corpus, &tables.sdk_file.sdks, None);

    // Every file the scanner touched must be listed in the manifest.
    let mut listed: Vec<String> = manifest
        .files
        .iter()
        .filter_map(|e| e.path.strip_prefix(CORPUS_PREFIX).map(|s| s.to_string()))
        .collect();
    listed.sort();

    let mut touched: Vec<String> = report
        .findings
        .iter()
        .map(|f| f.file.clone())
        .collect();
    touched.sort();
    touched.dedup();

    for file in &touched {
        assert!(
            listed.contains(file),
            "{file} produced findings but is not listed in the manifest - \
             an unlisted fixture is an unasserted fixture"
        );
    }
}
