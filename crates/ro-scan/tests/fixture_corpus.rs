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
//!
//! ## Permanent mutation self-test
//!
//! The gate was first verified by mutating the manifest on disk and running
//! `cargo test` (six defects + one note-only control). That coverage is now
//! permanent: [`the_gate_rejects_every_manifest_mutation`] injects the same
//! six defects into in-memory copies of the manifest and feeds them to the
//! **same validation functions** the two gate tests use. Each negative case
//! must yield exactly one problem naming the reason; the note-only control
//! must yield none. It runs on every `cargo test`, touches no tracked files
//! and does not shell out to a nested cargo run.

use ro_build::spec::SpecTables;
use ro_scan::bypass::{scan_bypass, Verdict};
use ro_scan::{BypassFinding, BypassReport};
use serde::Deserialize;
use std::collections::BTreeMap;
use std::path::{Path, PathBuf};

#[derive(Debug, Clone, Deserialize)]
struct Manifest {
    version: u32,
    files: Vec<ManifestEntry>,
}

#[derive(Debug, Clone, Deserialize)]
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
    serde_json::from_str(&text).unwrap_or_else(|e| panic!("cannot parse {}: {e}", path.display()))
}

fn scan_corpus() -> BypassReport {
    let corpus = repo_root().join("fixtures/source");
    let tables = SpecTables::load().unwrap_or_else(|e| panic!("spec tables must load: {e}"));
    scan_bypass(&corpus, &tables.sdk_file.sdks, None)
}

/// Group the findings by their path relative to the corpus root.
fn group_findings(report: &BypassReport) -> BTreeMap<String, Vec<&BypassFinding>> {
    let mut by_file: BTreeMap<String, Vec<&BypassFinding>> = BTreeMap::new();
    for finding in &report.findings {
        by_file
            .entry(finding.file.clone())
            .or_default()
            .push(finding);
    }
    by_file
}

fn verdict_name(v: Verdict) -> String {
    v.as_str().to_string()
}

/// Manifest shape / schema checks (independent of the corpus scan).
fn manifest_shape_problems(manifest: &Manifest) -> Vec<String> {
    let mut problems: Vec<String> = Vec::new();
    if manifest.version != 2 {
        problems.push(format!(
            "manifest v2 declares `expected_verdicts`; bump this test when the schema changes \
             (got version {})",
            manifest.version
        ));
    }
    if manifest.files.len() < 10 {
        problems.push(format!(
            "the corpus must hold at least 10 fixtures, found {}",
            manifest.files.len()
        ));
    }
    problems
}

/// Per-entry checks: path prefix, exact verdicts, coarse outcome, target SDK.
fn corpus_problems(
    manifest: &Manifest,
    by_file: &BTreeMap<String, Vec<&BypassFinding>>,
) -> Vec<String> {
    let mut problems: Vec<String> = Vec::new();

    for entry in &manifest.files {
        let Some(rel) = entry.path.strip_prefix(CORPUS_PREFIX) else {
            problems.push(format!(
                "{}: manifest path must start with `{CORPUS_PREFIX}`",
                entry.path
            ));
            continue;
        };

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

    problems
}

/// Corpus-wide check: every file that produced findings must be listed.
fn unlisted_fixture_problems(manifest: &Manifest, touched: &[String]) -> Vec<String> {
    let mut listed: Vec<String> = manifest
        .files
        .iter()
        .filter_map(|e| e.path.strip_prefix(CORPUS_PREFIX).map(|s| s.to_string()))
        .collect();
    listed.sort();

    let mut touched_sorted: Vec<String> = touched.to_vec();
    touched_sorted.sort();
    touched_sorted.dedup();

    let mut problems: Vec<String> = Vec::new();
    for file in &touched_sorted {
        if !listed.contains(file) {
            problems.push(format!(
                "{file} produced findings but is not listed in the manifest - \
                 an unlisted fixture is an unasserted fixture"
            ));
        }
    }
    problems
}

/// Everything the gate asserts, collected in one list.
///
/// `touched` is passed separately so the mutation self-test can inject an
/// unlisted fixture without constructing a fake [`BypassReport`].
fn collect_problems(
    manifest: &Manifest,
    by_file: &BTreeMap<String, Vec<&BypassFinding>>,
    touched: &[String],
) -> Vec<String> {
    let mut problems = manifest_shape_problems(manifest);
    problems.extend(corpus_problems(manifest, by_file));
    problems.extend(unlisted_fixture_problems(manifest, touched));
    problems
}

fn touched_files(report: &BypassReport) -> Vec<String> {
    report.findings.iter().map(|f| f.file.clone()).collect()
}

fn entry_mut<'a>(manifest: &'a mut Manifest, suffix: &str) -> &'a mut ManifestEntry {
    manifest
        .files
        .iter_mut()
        .find(|entry| entry.path.ends_with(suffix))
        .unwrap_or_else(|| panic!("mutation target not found in manifest: {suffix}"))
}

#[test]
fn the_fixture_corpus_matches_the_manifest() {
    let manifest = load_manifest();
    let report = scan_corpus();
    let by_file = group_findings(&report);

    let mut problems = manifest_shape_problems(&manifest);
    problems.extend(corpus_problems(&manifest, &by_file));

    assert!(
        problems.is_empty(),
        "the fixture corpus drifted from the manifest:\n  - {}",
        problems.join("\n  - ")
    );
}

#[test]
fn no_fixture_exists_outside_the_manifest() {
    let manifest = load_manifest();
    let report = scan_corpus();
    let touched = touched_files(&report);
    let problems = unlisted_fixture_problems(&manifest, &touched);

    assert!(
        problems.is_empty(),
        "the fixture corpus contains unlisted fixtures:\n  - {}",
        problems.join("\n  - ")
    );
}

/// Permanent mutation self-test for this gate.
///
/// Six known drift classes, each injected into an in-memory copy of the real
/// manifest, must produce **exactly one** problem naming the reason. The
/// note-only control must stay green: the gate must not fire on prose edits.
#[test]
fn the_gate_rejects_every_manifest_mutation() {
    let manifest = load_manifest();
    let report = scan_corpus();
    let by_file = group_findings(&report);
    let touched = touched_files(&report);

    // Baseline first: if the untouched manifest is not clean, "caught the
    // mutation" would be meaningless (the gate could be red for another reason).
    let baseline = collect_problems(&manifest, &by_file, &touched);
    assert!(
        baseline.is_empty(),
        "baseline must be green before mutation checks:\n  - {}",
        baseline.join("\n  - ")
    );

    let expect_single = |name: &str, mutated: &Manifest, case_touched: &[String], needle: &str| {
        let problems = collect_problems(mutated, &by_file, case_touched);
        assert_eq!(
            problems.len(),
            1,
            "{name}: expected exactly one problem, got {problems:?}"
        );
        assert!(
            problems[0].contains(needle),
            "{name}: problem must name `{needle}`, got `{}`",
            problems[0]
        );
    };

    // M1: exact verdict list drifts (`expected_verdicts`).
    let mut m1 = manifest.clone();
    entry_mut(&mut m1, "compliant/RoApplication.kt").expected_verdicts = vec!["bypass".to_string()];
    expect_single(
        "M1 expected_verdicts drift",
        &m1,
        &touched,
        "fixtures/source/compliant/RoApplication.kt: expected verdicts [\"bypass\"], got []",
    );

    // M2: coarse outcome drifts (`expected`).
    let mut m2 = manifest.clone();
    entry_mut(&mut m2, "bypass/LegacyAppsFlyerApplication.kt").expected = "clean".to_string();
    expect_single(
        "M2 expected outcome drift",
        &m2,
        &touched,
        "fixtures/source/bypass/LegacyAppsFlyerApplication.kt: expected outcome `clean`, got `flagged`",
    );

    // M3: declared target SDK drifts (`target_sdk`).
    let mut m3 = manifest.clone();
    entry_mut(&mut m3, "bypass/LegacyMaxInit.kt").target_sdk = Some(2);
    expect_single(
        "M3 target_sdk drift",
        &m3,
        &touched,
        "hit sdk_id 1, expected 2",
    );

    // M4: manifest path prefix drifts (on a clean fixture, so no unlisted
    // fixture finding side effect).
    let mut m4 = manifest.clone();
    entry_mut(&mut m4, "compliant/RoConsentBridge.kt").path =
        "source/compliant/RoConsentBridge.kt".to_string();
    expect_single(
        "M4 manifest path prefix drift",
        &m4,
        &touched,
        "manifest path must start with `fixtures/source/`",
    );

    // M5: manifest schema version drifts.
    let mut m5 = manifest.clone();
    m5.version = 3;
    expect_single(
        "M5 manifest version drift",
        &m5,
        &touched,
        "manifest v2 declares `expected_verdicts`; bump this test when the schema changes",
    );

    // M6: an unlisted fixture produces a finding.
    let mut m6_touched = touched.clone();
    m6_touched.push("UnlistedProbe.kt".to_string());
    expect_single(
        "M6 unlisted fixture finding",
        &manifest,
        &m6_touched,
        "UnlistedProbe.kt produced findings but is not listed in the manifest",
    );

    // Control: editing only a `note` is prose, not a contract change.
    let mut control = manifest.clone();
    entry_mut(&mut control, "compliant/RoApplication.kt")
        .note
        .push_str(" (note-only control)");
    let control_problems = collect_problems(&control, &by_file, &touched);
    assert!(
        control_problems.is_empty(),
        "note-only control must stay green, got {control_problems:?}"
    );
}
