//! Process-level determinism checks.
//!
//! These live in the `ro-cli` package because they need
//! `CARGO_BIN_EXE_ro-cli` - an env var that Cargo only provides to tests
//! **inside** the package that owns the binary.
//!
//! What they prove:
//!
//! * the CLI and the library agree byte for byte,
//! * the output does not depend on the working directory, the timezone, the
//!   locale or any other environment variable (master plan V7),
//! * the CLI's exit code is the CI gate: 0 on success, 1 on a validation
//!   failure, 2 on an I/O failure.

// 辅助函数不在 `#[test]` 函数体内，clippy 的 `allow-*-in-tests` 管不到它们；
// 测试里的失败就该直接 panic。
#![allow(clippy::unwrap_used, clippy::expect_used)]

use sha2::{Digest, Sha256};
use std::path::PathBuf;
use std::process::Command;

fn repo_root() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .and_then(|p| p.parent())
        .unwrap()
        .to_path_buf()
}

fn golden_dir() -> PathBuf {
    repo_root().join("golden").join("build")
}

fn sha256_hex(bytes: &[u8]) -> String {
    let mut s = String::with_capacity(64);
    for b in Sha256::digest(bytes) {
        s.push_str(&format!("{b:02x}"));
    }
    s
}

fn cli() -> Command {
    Command::new(env!("CARGO_BIN_EXE_ro-cli"))
}

#[test]
fn the_cli_and_the_library_agree_byte_for_byte() {
    let input = golden_dir().join("v002_full_fields").join("input.yaml");
    let out = cli()
        .arg("build")
        .arg(&input)
        .output()
        .expect("the CLI must run");
    assert!(
        out.status.success(),
        "the CLI failed: {}",
        String::from_utf8_lossy(&out.stderr)
    );

    let expected =
        std::fs::read_to_string(golden_dir().join("v002_full_fields").join("expect.sha256"))
            .expect("expect.sha256 must exist");
    assert_eq!(
        sha256_hex(&out.stdout),
        expected.trim(),
        "the CLI output must match the blessed sha256"
    );
}

#[test]
fn the_output_does_not_depend_on_the_environment() {
    // V7: a different machine, a different time, a different timezone.
    let input = golden_dir().join("v002_full_fields").join("input.yaml");
    let elsewhere = std::env::temp_dir().join("ro-determinism-cwd");
    std::fs::create_dir_all(&elsewhere).expect("temp dir");

    let out = cli()
        .arg("build")
        .arg(&input)
        .arg("--out")
        .arg(elsewhere.join("plan.bin"))
        .current_dir(&elsewhere)
        .env("TZ", "Pacific/Kiritimati")
        .env("HOME", "/nonexistent-home")
        .env("USERPROFILE", "C:\\nonexistent-home")
        .env("LANG", "tr_TR.UTF-8")
        .env("LC_ALL", "tr_TR.UTF-8")
        .env("SOURCE_DATE_EPOCH", "1")
        .output()
        .expect("the CLI must run");
    assert!(
        out.status.success(),
        "the CLI failed: {}",
        String::from_utf8_lossy(&out.stderr)
    );

    let from_elsewhere = std::fs::read(elsewhere.join("plan.bin")).expect("plan must exist");
    let direct = cli()
        .arg("build")
        .arg(&input)
        .output()
        .expect("the CLI must run");
    assert!(
        direct.status.success(),
        "the CLI failed: {}",
        String::from_utf8_lossy(&direct.stderr)
    );

    assert_eq!(
        sha256_hex(&direct.stdout),
        sha256_hex(&from_elsewhere),
        "the output must not depend on the working directory, the timezone or the environment"
    );
}

#[test]
fn building_the_same_input_ten_times_yields_identical_bytes() {
    let input = golden_dir().join("v002_full_fields").join("input.yaml");
    let mut first: Option<String> = None;
    for i in 0..10 {
        let out = cli()
            .arg("build")
            .arg(&input)
            .output()
            .expect("the CLI must run");
        assert!(out.status.success(), "build #{i} failed");
        let sha = sha256_hex(&out.stdout);
        match &first {
            None => first = Some(sha),
            Some(f) => assert_eq!(f, &sha, "build #{i} produced different bytes"),
        }
    }
}

#[test]
fn the_exit_code_is_the_ci_gate() {
    // A broken config -> exit code 1 (validation failure).
    let broken = golden_dir()
        .join("errors")
        .join("e003_bad_enum")
        .join("input.yaml");
    let out = cli()
        .arg("build")
        .arg(&broken)
        .output()
        .expect("the CLI must run");
    assert_eq!(
        out.status.code(),
        Some(1),
        "a validation failure must exit with 1"
    );

    // A missing file -> exit code 2 (I/O failure).
    let out = cli()
        .arg("build")
        .arg(golden_dir().join("does-not-exist.yaml"))
        .output()
        .expect("the CLI must run");
    assert_eq!(
        out.status.code(),
        Some(2),
        "an I/O failure must exit with 2"
    );

    // A good config -> exit code 0.
    let good = golden_dir().join("v001_minimal").join("input.yaml");
    let out = cli()
        .arg("build")
        .arg(&good)
        .output()
        .expect("the CLI must run");
    assert_eq!(out.status.code(), Some(0));
}

#[test]
fn json_output_requires_an_out_path() {
    // The contract: in JSON mode the binary may not also go to stdout.
    let good = golden_dir().join("v001_minimal").join("input.yaml");
    let out = cli()
        .arg("build")
        .arg(&good)
        .arg("--format")
        .arg("json")
        .output()
        .expect("the CLI must run");
    assert_eq!(
        out.status.code(),
        Some(2),
        "`--format json` without `--out` must exit with 2"
    );
}
