//! The public-repo boundary gate — executable as part of a plain `cargo test`.
//!
//! ## Why this file exists
//!
//! The master plan (§2.7.2) defines four CI assertions about the open-source
//! repository boundary. Assertions ③ / ④ live in shell scripts under
//! `scripts/`, which means they only run when somebody remembers to run them
//! (or when CI runs on a schedule).
//!
//! This test moves the checks that matter most **into the ordinary test run**,
//! so `cargo test` on its own already fails when the boundary is broken:
//!
//!   1. the compiled `ro-cli` binary carries **no reference** to the sibling
//!      private repository, in any of the five written forms the scanner knows;
//!   2. the compiled `ro-cli` binary carries **no "experiential judgement"**
//!      field name — those live in the cloud, never in a shipped artifact;
//!   3. **no non-prose file** in the public source tree references the private
//!      repository.
//!
//! Prose (`.md` / `.txt`) is exempt, mirroring `scripts/lib/cloudscan.py`:
//! the docs are *supposed* to state the boundary, and stating a boundary is
//! not a dependency on the other side of it.
//!
//! ## Why the private repository name is assembled at runtime
//!
//! The same discipline the shell scripts follow applies here: the contiguous
//! literal must not appear in this file either, or the file would itself be a
//! hit. So the name is joined from two parts — the same trick
//! `scripts/assert-private-rescan.sh` uses.

// 辅助函数不在 `#[test]` 函数体内，clippy 的 `allow-*-in-tests` 管不到它们；
// 测试里的失败就该直接 panic。
#![allow(clippy::unwrap_used, clippy::expect_used)]

use std::fs;
use std::path::{Path, PathBuf};

/// Directory names that never contain first-party source.
const SKIP_DIRS: &[&str] = &[
    ".git",
    "target",
    "build",
    "node_modules",
    ".gradle",
    ".build",
    "DerivedData",
    "dist",
    "tmp",
    ".idea",
    ".vscode",
    "__pycache__",
    ".venv",
    "venv",
];

/// Extensions whose mentions are advisory only (prose).
const PROSE_EXTS: &[&str] = &["md", "markdown", "mdx", "txt"];

/// Files larger than this are build artifacts, not source.
const MAX_SCANNED_BYTES: u64 = 16 * 1024 * 1024;

/// The sibling private repository's name.
///
/// Assembled at runtime so that the contiguous literal never appears in this
/// file — otherwise this file would be the very hit it is looking for.
fn private_repo_name() -> String {
    ["ro", "cloud"].join("-")
}

/// The five written forms the boundary scanner derives from the private name.
///
/// Mirrors `scripts/lib/cloudscan.py::build_variants`:
/// hyphenated, upper-case hyphenated, snake_case, camelCase, UPPER_SNAKE.
///
/// The UPPER_SNAKE form is the subtle one — it is exactly how "read the
/// endpoint from the environment" normally gets spelled, so it is also the
/// form most likely to collide with the private repository's name by
/// accident. Public configuration keys therefore live in a namespace that has
/// nothing to do with the private repository (see `spec/upload-protocol.md`
/// for the `RO_UPLOAD_*` family).
fn private_repo_variants() -> Vec<String> {
    let name = private_repo_name();
    let parts: Vec<&str> = name.split('-').collect();
    if parts.is_empty() {
        return vec![name];
    }
    let snake = parts.join("_");
    let camel = format!(
        "{}{}",
        parts[0],
        parts[1..]
            .iter()
            .map(|p| {
                let mut chars = p.chars();
                match chars.next() {
                    Some(first) => first.to_uppercase().collect::<String>() + chars.as_str(),
                    None => String::new(),
                }
            })
            .collect::<String>()
    );
    vec![
        name.clone(),
        name.to_uppercase(),
        snake.clone(),
        camel,
        snake.to_uppercase(),
    ]
}

/// Field names that must never reach a shipped artifact.
///
/// Mirrors `scripts/lib/specscan.py::JUDGEMENT_TOKENS`. These are the names of
/// the *empirical judgements* (initialisation cost, suggested trigger,
/// regional risk, maturity score) that the cloud owns — the public artifact
/// may not even carry the words.
const JUDGEMENT_TOKENS: &[&str] = &[
    "init_cost",
    "suggested_trigger",
    "regional_risk",
    "maturity_score",
    "maturity_level",
    "priority_hint",
    "recommend_trigger",
    "recommended_trigger",
];

/// Find `needle` in `haystack`; returns the byte offset of the first hit.
fn find_bytes(haystack: &[u8], needle: &[u8]) -> Option<usize> {
    if needle.is_empty() || needle.len() > haystack.len() {
        return None;
    }
    haystack.windows(needle.len()).position(|w| w == needle)
}

/// The repository root (`ro/`), derived from this crate's manifest directory.
fn repo_root() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("..")
        .join("..")
        .canonicalize()
        .expect("cannot resolve the repository root")
}

/// Collect every file under `root`, skipping build output directories.
fn collect_files(root: &Path, out: &mut Vec<PathBuf>) {
    let Ok(entries) = fs::read_dir(root) else {
        return;
    };
    let mut items: Vec<_> = entries.filter_map(|e| e.ok()).collect();
    items.sort_by_key(|e| e.file_name());
    for entry in items {
        let name = entry.file_name().to_string_lossy().to_string();
        let path = entry.path();
        if path.is_dir() {
            if SKIP_DIRS.contains(&name.as_str()) {
                continue;
            }
            collect_files(&path, out);
        } else {
            out.push(path);
        }
    }
}

/// Is this a prose file (mentions are advisory, not failures)?
fn is_prose(path: &Path) -> bool {
    let ext = path
        .extension()
        .map(|e| e.to_string_lossy().to_lowercase())
        .unwrap_or_default();
    PROSE_EXTS.contains(&ext.as_str())
}

/// The compiled `ro-cli` binary, as built for this test run.
fn cli_binary() -> PathBuf {
    PathBuf::from(env!("CARGO_BIN_EXE_ro-cli"))
}

/// 1. The shipped binary must not name the private repository.
#[test]
fn binary_carries_no_private_repo_reference() {
    let bin = cli_binary();
    let data = fs::read(&bin).unwrap_or_else(|e| panic!("cannot read {}: {e}", bin.display()));

    let mut hits: Vec<String> = Vec::new();
    for variant in private_repo_variants() {
        if find_bytes(&data, variant.as_bytes()).is_some() {
            hits.push(variant);
        }
    }
    assert!(
        hits.is_empty(),
        "the compiled ro-cli binary references the private repository: {hits:?}\n\
         (binary: {})\n\
         Public configuration keys must not embed the private repository's name — \
         use the RO_UPLOAD_* namespace instead.",
        bin.display()
    );
}

/// 2. The shipped binary must not carry the names of the cloud-owned
///    judgement fields — not even as prose inside a spec comment.
#[test]
fn binary_carries_no_judgement_field_names() {
    let bin = cli_binary();
    let data = fs::read(&bin).unwrap_or_else(|e| panic!("cannot read {}: {e}", bin.display()));

    let mut hits: Vec<&str> = Vec::new();
    for token in JUDGEMENT_TOKENS {
        if find_bytes(&data, token.as_bytes()).is_some() {
            hits.push(token);
        }
    }
    assert!(
        hits.is_empty(),
        "the compiled ro-cli binary carries cloud-owned judgement field names: {hits:?}\n\
         (binary: {})\n\
         The spec tables are pruned of their prose keys at build time \
         (crates/ro-build/build.rs) — a hit means a table was embedded unpruned.",
        bin.display()
    );
}

/// 3. No non-prose file in the public source tree may reference the private
///    repository. Prose is exempt: the documentation is supposed to state the
///    boundary, and stating it is not a dependency.
#[test]
fn source_tree_carries_no_private_repo_reference() {
    let root = repo_root();
    let mut files = Vec::new();
    collect_files(&root, &mut files);
    assert!(
        !files.is_empty(),
        "no files found under {} — the walker is broken",
        root.display()
    );

    let variants = private_repo_variants();
    let mut hits: Vec<String> = Vec::new();
    for path in &files {
        if is_prose(path) {
            continue;
        }
        let Ok(meta) = fs::metadata(path) else {
            continue;
        };
        if meta.len() > MAX_SCANNED_BYTES {
            continue;
        }
        let Ok(data) = fs::read(path) else {
            continue;
        };
        for variant in &variants {
            if find_bytes(&data, variant.as_bytes()).is_some() {
                let rel = path
                    .strip_prefix(&root)
                    .unwrap_or(path)
                    .to_string_lossy()
                    .replace('\\', "/");
                hits.push(format!("{rel} contains {variant:?}"));
            }
        }
    }
    assert!(
        hits.is_empty(),
        "the public source tree references the private repository:\n  {}\n\
         Only prose (.md / .txt) may mention it.",
        hits.join("\n  ")
    );
}

/// 4. The private repository name must not appear in any **file name** either.
///
///    A file name shows up in `git ls-files`, in release tarballs and in
///    bug reports — so it is held to the same discipline as file content.
#[test]
fn no_file_name_embeds_the_private_repo_name() {
    let root = repo_root();
    let mut files = Vec::new();
    collect_files(&root, &mut files);

    let variants = private_repo_variants();
    let mut hits: Vec<String> = Vec::new();
    for path in &files {
        let name = path
            .file_name()
            .unwrap_or_default()
            .to_string_lossy()
            .to_string();
        for variant in &variants {
            if name.contains(variant.as_str()) {
                let rel = path
                    .strip_prefix(&root)
                    .unwrap_or(path)
                    .to_string_lossy()
                    .replace('\\', "/");
                hits.push(format!("{rel} (name contains {variant:?})"));
            }
        }
    }
    assert!(
        hits.is_empty(),
        "a file name in the public tree embeds the private repository's name:\n  {}\n\
         Use a generic word instead (for example `private`).",
        hits.join("\n  ")
    );
}
