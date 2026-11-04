// Build-time pruning of the embedded spec tables.
//
// ## Why
//
// `spec/sdk-enum.json` and `spec/adapter-enum.json` carry a `$comment` explaining
// *why* they contain structure only. That comment names the four forbidden
// judgement fields (`init_cost`, `suggested_trigger`, `regional_risk`,
// `maturity_score`) so that a reader of the JSON knows the rule.
//
// But `include_str!` embeds the **raw bytes** of the file. The comment
// therefore ends up as a string in the shipped binary — and the release-gate
// assertion (the "re-scan the public product" check on the private-repo side)
// then reports the product as containing judgement fields. It does not contain
// judgement *data*; it contains the *names* of the forbidden fields, in prose.
//
// That is still worth fixing, for three reasons:
//
//  1. a customer running their own compliance scanner over our binary would
//     see the string `init_cost` and could reasonably ask what it means;
//  2. the binary has no business carrying a paragraph of internal rationale;
//  3. the assertion should not need a false-positive exemption to pass.
//
// So the JSON files stay readable on GitHub (prose and all), and **only the
// data** is embedded.
//
// ## What is pruned
//
// Keys whose *name* marks them as prose rather than data:
//
//   * anything starting with `$` (the JSON convention for "not part of the data"),
//   * a small documented set of prose keys: `title`, `description`, `rationale`,
//     `capability_limits`, `comment`, `note`.
//
// Data keys are untouched. The pruned file is byte-stable for a given input, so
// the embedded bytes do not change from run to run.

use std::collections::BTreeMap;
use std::path::{Path, PathBuf};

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

fn embed(spec_dir: &Path, out_dir: &Path, file_name: &str) {
    let source = spec_dir.join(file_name);
    println!("cargo:rerun-if-changed={}", source.display());
    let raw = std::fs::read_to_string(&source)
        .unwrap_or_else(|e| panic!("cannot read {}: {e}", source.display()));
    let parsed: serde_json::Value = serde_json::from_str(&raw)
        .unwrap_or_else(|e| panic!("cannot parse {}: {e}", source.display()));
    let pruned = prune(&parsed);
    let mut text = serde_json::to_string_pretty(&pruned)
        .unwrap_or_else(|e| panic!("cannot serialise {}: {e}", source.display()));
    text.push('\n');
    let target = out_dir.join(file_name);
    std::fs::write(&target, text)
        .unwrap_or_else(|e| panic!("cannot write {}: {e}", target.display()));
}

fn main() {
    let manifest_dir =
        PathBuf::from(std::env::var("CARGO_MANIFEST_DIR").expect("CARGO_MANIFEST_DIR"));
    let spec_dir = manifest_dir.join("..").join("..").join("spec");
    let out_dir = PathBuf::from(std::env::var("OUT_DIR").expect("OUT_DIR"));
    embed(&spec_dir, &out_dir, "sdk-enum.json");
    embed(&spec_dir, &out_dir, "adapter-enum.json");
}
