// Build-time pruning of the embedded gate whitelist.
//
// ## Why
//
// `spec/gate-whitelist.json` carries prose keys (`title`, `description`,
// `rationale`, `capability_limits`) so that a human reading it on GitHub knows
// what each rule means and what the scanner can and cannot prove.
//
// `include_str!` embeds the raw bytes, so that prose would ship inside the
// binary. It is small, but the same principle as in `ro-build/build.rs` applies:
// **the embedded artifact must contain data only**.
//
// The identical helper lives in `ro/crates/ro-build/build.rs`; build scripts
// cannot share code across crates, so it is duplicated on purpose. Keep the two
// in sync — the rule is "a key starting with `$`, or one of the documented
// prose keys, is not data".

use std::collections::BTreeMap;
use std::path::PathBuf;

/// Keys that hold prose rather than data.
const PROSE_KEYS: &[&str] = &[
    "title",
    "description",
    "rationale",
    "capability_limits",
    "comment",
    "note",
];

fn is_prose_key(key: &str) -> bool {
    key.starts_with('$') || PROSE_KEYS.contains(&key)
}

/// Remove every prose key, recursively.
///
/// Keys are re-inserted in **sorted order** so the embedded bytes are stable
/// regardless of whether `serde_json` was built with the `preserve_order`
/// feature (IndexMap) or without it (BTreeMap).
fn prune(value: &serde_json::Value) -> serde_json::Value {
    match value {
        serde_json::Value::Object(map) => {
            let mut sorted: BTreeMap<&str, &serde_json::Value> = BTreeMap::new();
            for (key, child) in map {
                if is_prose_key(key) {
                    continue;
                }
                sorted.insert(key.as_str(), child);
            }
            let mut out = serde_json::Map::new();
            for (key, child) in sorted {
                out.insert(key.to_string(), prune(child));
            }
            serde_json::Value::Object(out)
        }
        serde_json::Value::Array(items) => {
            serde_json::Value::Array(items.iter().map(prune).collect())
        }
        other => other.clone(),
    }
}

fn main() {
    let manifest_dir =
        PathBuf::from(std::env::var("CARGO_MANIFEST_DIR").expect("CARGO_MANIFEST_DIR"));
    let source = manifest_dir
        .join("..")
        .join("..")
        .join("spec")
        .join("gate-whitelist.json");
    println!("cargo:rerun-if-changed={}", source.display());

    let raw = std::fs::read_to_string(&source)
        .unwrap_or_else(|e| panic!("cannot read {}: {e}", source.display()));
    let parsed: serde_json::Value = serde_json::from_str(&raw)
        .unwrap_or_else(|e| panic!("cannot parse {}: {e}", source.display()));
    let pruned = prune(&parsed);

    let mut text =
        serde_json::to_string_pretty(&pruned).unwrap_or_else(|e| panic!("cannot serialise: {e}"));
    text.push('\n');

    let out_dir = PathBuf::from(std::env::var("OUT_DIR").expect("OUT_DIR"));
    let target = out_dir.join("gate-whitelist.json");
    std::fs::write(&target, text)
        .unwrap_or_else(|e| panic!("cannot write {}: {e}", target.display()));
}
