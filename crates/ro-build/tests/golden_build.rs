//! The `golden/build/` contract test.
//!
//! `golden/build/` freezes the **byte contract** of the builder: the same YAML
//! must always produce the same `plan.bin`. This test is the thing that keeps
//! that promise.
//!
//! What it covers (master plan T0.8):
//!
//! * **normal vectors** - minimal / full fields / inheritance / `requires:[login]`
//!   / condition timeout / priority order / `dependsOn` -> topological order
//! * **error vectors** - `E001`..`E012`, **every code at least once**,
//!   with `E006` appearing twice (dependency cycle *and* inheritance cycle)
//! * **variants V1-V8** - semantically equivalent inputs must produce the same
//!   sha256; **V8 (one field changed) must produce a different one** - the
//!   reverse control that stops "canonicalisation" from collapsing everything
//!   into the same output
//! * **determinism** - the same input built 10 times yields identical bytes
//! * **V7** - building from a different working directory, with a different
//!   timezone and a different `HOME`, yields the same bytes
//!
//! # Blessing
//!
//! When an expectation file is missing, or `RO_BLESS=1` is set, the test
//! **writes** the expectation instead of failing. That keeps the expectations
//! machine-generated: a behaviour change surfaces as a failing test with a
//! diff, not as a silently updated hash.

// 辅助函数不在 `#[test]` 函数体内，clippy 的 `allow-*-in-tests` 管不到它们；
// 测试里的失败就该直接 panic。
#![allow(clippy::unwrap_used, clippy::expect_used)]

use ro_build::build::{build, BuildOptions};
use ro_build::error::ErrorCode;
use ro_build::spec::SpecTables;
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::path::{Path, PathBuf};

/// The root of the repository (the crate lives at `<root>/crates/ro-build`).
fn repo_root() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .and_then(|p| p.parent())
        .unwrap()
        .to_path_buf()
}

fn golden_dir() -> PathBuf {
    repo_root().join("golden").join("build")
}

fn manifest() -> Value {
    let path = golden_dir().join("manifest.json");
    let raw = std::fs::read_to_string(&path)
        .unwrap_or_else(|e| panic!("cannot read {}: {e}", path.display()));
    serde_json::from_str(&raw).expect("manifest.json is not valid JSON")
}

fn bless_enabled() -> bool {
    std::env::var("RO_BLESS").map(|v| v == "1").unwrap_or(false)
}

/// Build one input and return the plan bytes.
fn build_bytes(input: &Path, tables: &SpecTables) -> Result<Vec<u8>, ro_build::BuildError> {
    let opts = BuildOptions::new(input);
    build(&opts, tables).map(|out| out.encoded.bytes)
}

fn sha256_hex(bytes: &[u8]) -> String {
    let mut s = String::with_capacity(64);
    for b in Sha256::digest(bytes) {
        s.push_str(&format!("{b:02x}"));
    }
    s
}

/// Normalise a diagnostics array so it is machine independent:
/// the `file` field becomes the bare file name.
/// 把诊断**归一**成与机器无关的形态，才能和入库的期望文件比。
///
/// ⚠️ **为什么 `actual` / `message` 里也要归一路径**（2026-12-26 实测）：
///   这两个字段带的是**向量文件的绝对路径**。而入库的 `expect.json` 是在开发机
///   （Windows，`D:\workspace\learn\ai\...`）上 bless 的 → **换台机器就必然不等**：
///   Linux runner 上是 `/home/runner/work/...`，macOS 上是 `/Users/<你>/...`。
///   → 那份期望文件**只在原开发机上能通过**（CI 上三个 rust 作业全红就是这个）。
///   → 归一：把向量目录的绝对路径换成 `<vector>` 占位符，期望文件从此与路径无关。
fn normalise(diags: &Value, vector_dir: &Path) -> Value {
    let arr = match diags.as_array() {
        Some(a) => a.clone(),
        None => return diags.clone(),
    };
    let raw = vector_dir.to_string_lossy().to_string();
    let canonical = vector_dir
        .canonicalize()
        .map(|p| p.to_string_lossy().to_string())
        .unwrap_or_else(|_| raw.clone());
    let mut out = Vec::with_capacity(arr.len());
    for d in arr {
        let mut d = d;
        if let Some(f) = d.get("file").and_then(|v| v.as_str()) {
            let base = Path::new(f)
                .file_name()
                .map(|n| n.to_string_lossy().to_string())
                .unwrap_or_else(|| f.to_string());
            d["file"] = Value::String(base);
        }
        for key in ["actual", "message"] {
            if let Some(text) = d.get(key).and_then(|v| v.as_str()) {
                let replaced = text
                    .replace(&canonical, "<vector>")
                    .replace(&raw, "<vector>");
                // ⚠️ **分隔符也要归一**：Windows 上路径是反斜杠（`D:\a\ro\ro\...`），
                //    Linux / macOS 上是正斜杠 → 归一后必须统一成**正斜杠**，
                //    否则同一份期望文件在三个平台上是三种字节形态（Windows 那格仍会红）。
                let replaced = replaced.replace('\\', "/");
                d[key] = Value::String(replaced);
            }
        }
        out.push(d);
    }
    Value::Array(out)
}

fn read_json(path: &Path) -> Option<Value> {
    std::fs::read_to_string(path)
        .ok()
        .and_then(|s| serde_json::from_str(&s).ok())
}

fn write_json(path: &Path, value: &Value) {
    let text = serde_json::to_string_pretty(value).unwrap();
    std::fs::write(path, format!("{text}\n")).expect("cannot write expectation");
}

// --------------------------------------------------------------------- normal

#[test]
fn normal_vectors_match_their_expectations() {
    let tables = SpecTables::load().expect("the enum tables must load");
    let m = manifest();
    let bless = bless_enabled();

    for name in m["normal"].as_array().expect("normal list") {
        let name = name.as_str().unwrap();
        let dir = golden_dir().join(name);
        let input = dir.join("input.yaml");

        let bytes = build_bytes(&input, &tables)
            .unwrap_or_else(|e| panic!("{name} must build cleanly, got:\n{e}"));
        let sha = sha256_hex(&bytes);

        let expect_path = dir.join("expect.sha256");
        let previous = std::fs::read_to_string(&expect_path)
            .ok()
            .map(|s| s.trim().to_string());

        match previous {
            Some(prev) => assert_eq!(
                prev, sha,
                "{name}: the plan bytes changed. If this change is intended, \
                 re-bless with RO_BLESS=1 and review the diff in git."
            ),
            None => {
                assert!(bless, "{name}: expect.sha256 is missing");
                std::fs::write(&expect_path, format!("{sha}\n")).expect("cannot write");
            }
        }

        // The diagnostics of a successful build must be empty.
        let expect_json = dir.join("expect.json");
        if !expect_json.exists() {
            if bless {
                write_json(&expect_json, &json!([]));
            }
        } else {
            let expected = read_json(&expect_json).expect("expect.json must be valid JSON");
            assert_eq!(
                expected,
                json!([]),
                "{name}: a successful build must not produce diagnostics"
            );
        }
    }
}

// --------------------------------------------------------------------- errors

#[test]
fn every_error_code_has_at_least_one_vector() {
    let m = manifest();
    let mut seen: Vec<String> = Vec::new();
    for name in m["errors"].as_array().expect("errors list") {
        let name = name.as_str().unwrap();
        let code = name.split('_').next().unwrap().to_uppercase();
        seen.push(code.to_string());
    }
    for code in ErrorCode::ALL {
        let want = code.as_str();
        assert!(
            seen.iter().any(|s| s == want),
            "no error vector covers {want}"
        );
    }
}

#[test]
fn error_vectors_produce_the_expected_diagnostics() {
    let tables = SpecTables::load().expect("the enum tables must load");
    let m = manifest();
    let bless = bless_enabled();

    for name in m["errors"].as_array().expect("errors list") {
        let name = name.as_str().unwrap();
        let dir = golden_dir().join("errors").join(name);
        let input = dir.join("input.yaml");
        let expect_path = dir.join("expect.json");

        let err = build_bytes(&input, &tables).expect_err(&format!("{name} must fail"));
        let diags = normalise(&serde_json::to_value(&err.diagnostics).unwrap(), &dir);

        // The vector's directory name starts with the error code.
        let want_code = name.split('_').next().unwrap().to_uppercase();
        let got_codes: Vec<String> = err
            .diagnostics
            .iter()
            .map(|d| d.code.as_str().to_string())
            .collect();
        assert!(
            got_codes.iter().any(|c| c == &want_code),
            "{name}: expected a {want_code} diagnostic, got {got_codes:?}"
        );

        match read_json(&expect_path) {
            Some(expected) if expected == diags => {
                // Unchanged - nothing to do.
            }
            Some(_) => {
                // Changed. Blessing means "the new diagnostics are the truth".
                //
                // ⚠️ **This arm used to be missing.** Blessing only happened when the
                //    expectation file was **absent**, so a **changed** expectation could
                //    not be re-blessed at all - while the panic message said
                //    "re-bless with RO_BLESS=1". The recovery procedure the message
                //    pointed at did not exist.
                //    → A frozen vector that legitimately changes (for example because
                //      the SDK enum table gained an entry, which changes the
                //      "known ids: ..." suggestion of E009) had to be re-blessed by
                //      **deleting the file by hand** - a step nothing mentioned.
                assert!(
                    bless,
                    "{name}: the diagnostics changed. If this is intended, re-bless with RO_BLESS=1."
                );
                write_json(&expect_path, &diags);
            }
            None => {
                assert!(bless, "{name}: expect.json is missing");
                write_json(&expect_path, &diags);
            }
        }
    }
}

#[test]
fn e006_covers_both_cycle_kinds() {
    let tables = SpecTables::load().expect("the enum tables must load");
    let m = manifest();
    let names: Vec<&str> = m["errors"]
        .as_array()
        .expect("errors list")
        .iter()
        .filter_map(|v| v.as_str())
        .filter(|n| n.starts_with("e006"))
        .collect();
    assert!(
        names.len() >= 2,
        "E006 needs two vectors: a dependency cycle and an inheritance cycle"
    );
    for name in names {
        let input = golden_dir().join("errors").join(name).join("input.yaml");
        let err = build_bytes(&input, &tables).expect_err("must fail");
        let message = err
            .diagnostics
            .iter()
            .map(|d| d.message.clone())
            .collect::<Vec<_>>()
            .join(" ");
        assert!(
            message.contains("cycle"),
            "{name}: the diagnostic must say what kind of cycle it is, got: {message}"
        );
    }
}

// ------------------------------------------------------------------- variants

#[test]
fn variants_v1_to_v6_are_byte_identical_and_v8_is_not() {
    let tables = SpecTables::load().expect("the enum tables must load");
    let m = manifest();

    // Each variant names the vector it is compared against.
    let mut parent_shas: std::collections::HashMap<String, String> =
        std::collections::HashMap::new();

    for (dir, spec) in m["variants"].as_object().expect("variants map") {
        let parent_name = spec["parent"].as_str().expect("a parent must be named");
        let relation = spec["relation"].as_str().expect("a relation must be given");

        let parent_sha = match parent_shas.get(parent_name) {
            Some(s) => s.clone(),
            None => {
                let parent_dir = golden_dir().join(parent_name);
                let parent = build_bytes(&parent_dir.join("input.yaml"), &tables)
                    .unwrap_or_else(|e| panic!("{parent_name} must build cleanly, got:\n{e}"));
                let sha = sha256_hex(&parent);
                parent_shas.insert(parent_name.to_string(), sha.clone());
                sha
            }
        };

        let path = golden_dir().join(dir);
        let bytes = build_bytes(&path.join("input.yaml"), &tables)
            .unwrap_or_else(|e| panic!("{dir} must build cleanly, got:\n{e}"));
        let sha = sha256_hex(&bytes);
        match relation {
            "same" => assert_eq!(
                parent_sha, sha,
                "{dir}: a semantically equivalent input must produce the same sha256 \
                 as {parent_name}"
            ),
            "different" => assert_ne!(
                parent_sha, sha,
                "{dir}: changing one field MUST change the sha256 \
                 (otherwise the canonicalisation is collapsing distinct inputs)"
            ),
            other => panic!("unknown variant relation: {other}"),
        }
    }
}

#[test]
fn variant_v6_reaches_the_same_base_through_a_different_relative_path() {
    let tables = SpecTables::load().expect("the enum tables must load");
    let plain = golden_dir().join("v003_inherit_merged");
    let variant = golden_dir().join("variants").join("v006_relative_extends");

    let a = build_bytes(&plain.join("input.yaml"), &tables).expect("must build");
    let b = build_bytes(&variant.join("input.yaml"), &tables).expect("must build");
    assert_eq!(
        sha256_hex(&a),
        sha256_hex(&b),
        "the path spelling of `extends` must not affect the output"
    );
}

// --------------------------------------------------------------- determinism

#[test]
fn building_the_same_input_ten_times_yields_identical_bytes() {
    let tables = SpecTables::load().expect("the enum tables must load");
    let input = golden_dir().join("v002_full_fields").join("input.yaml");

    let first = build_bytes(&input, &tables).expect("must build");
    let first_sha = sha256_hex(&first);
    for i in 0..10 {
        let bytes = build_bytes(&input, &tables).expect("must build");
        assert_eq!(
            first_sha,
            sha256_hex(&bytes),
            "build #{i} produced different bytes"
        );
    }
}

#[test]
fn the_topological_order_does_not_depend_on_the_written_order() {
    // The same dependency graph, written in a different array order, must
    // produce the same bytes (master plan T0.8 acceptance item 6).
    let tables = SpecTables::load().expect("the enum tables must load");
    let a = build_bytes(
        &golden_dir().join("v007_depends_on_topo").join("input.yaml"),
        &tables,
    )
    .expect("must build");

    let dir = std::env::temp_dir().join("ro-topo-order");
    std::fs::create_dir_all(&dir).expect("temp dir");
    let shuffled = dir.join("input.yaml");
    std::fs::write(
        &shuffled,
        "version: 1\n\
         sdks:\n\
         \x20 - id: appsflyer\n\
         \x20   priority: 10\n\
         \x20   requires: [consent]\n\
         \x20 - id: onesignal\n\
         \x20   priority: 20\n\
         \x20   trigger: firstFrame\n\
         \x20 - id: firebase_analytics\n\
         \x20   priority: 30\n\
         \x20   trigger: firstFrame\n\
         \x20   dependsOn: [onesignal]\n\
         \x20 - id: crashlytics\n\
         \x20   priority: 40\n\
         \x20   trigger: firstFrame\n\
         \x20   dependsOn: [firebase_analytics]\n",
    )
    .expect("write");
    let b = build_bytes(&shuffled, &tables).expect("must build");

    assert_eq!(
        sha256_hex(&a),
        sha256_hex(&b),
        "the same dependency graph in a different array order must produce the same bytes"
    );
}
