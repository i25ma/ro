//! `extends` inheritance expansion.
//!
//! Rules (see `spec/plan-format.md`):
//!
//! * single inheritance, chainable, depth limit 8
//! * scalar fields: child overrides parent
//! * `sdks`: merged **by id**, field level deep merge; child-only entries are appended
//! * `dependsOn`: **list field -> replaced wholesale** by the child (never union)
//! * merge happens **before** validation, and validation runs again on the merged result

use crate::error::{BuildError, Diagnostic, ErrorCode};
use crate::parse::{check_document_shape, parse_file};
use serde_yaml_ng::{Mapping, Value};
use std::collections::HashSet;
use std::path::{Path, PathBuf};

pub const MAX_INHERIT_DEPTH: usize = 8;

/// Resolve `path` and all of its ancestors into a single merged document.
pub fn resolve(path: &Path) -> Result<Value, BuildError> {
    resolve_with(path, true)
}

/// Resolve `path`, optionally **ignoring** `extends`.
///
/// `allow_extends == false` is the `--no-inherit` debug switch: the file is
/// parsed and shape-checked on its own, but the inheritance chain is not
/// walked. Useful to see what a single file actually says.
pub fn resolve_with(path: &Path, allow_extends: bool) -> Result<Value, BuildError> {
    let mut diags = Vec::new();
    let value = resolve_inner(path, &mut Vec::new(), &mut diags, allow_extends)?;
    if !diags.is_empty() {
        return Err(BuildError::new(diags));
    }
    Ok(value)
}

fn resolve_inner(
    path: &Path,
    seen: &mut Vec<PathBuf>,
    diags: &mut Vec<Diagnostic>,
    allow_extends: bool,
) -> Result<Value, BuildError> {
    let file = path.display().to_string();

    // Cycle detection on the inheritance chain.
    if seen.iter().any(|p| p == path) {
        let chain: Vec<String> = seen
            .iter()
            .map(|p| p.display().to_string())
            .chain(std::iter::once(file.clone()))
            .collect();
        return Err(BuildError::single(
            Diagnostic::new(
                ErrorCode::E006,
                "extends",
                file.clone(),
                format!("inheritance cycle detected: {}", chain.join(" -> ")),
            )
            .with_actual(chain.join(" -> "))
            .with_suggestion("break the cycle by inlining one of the files"),
        ));
    }
    if seen.len() > MAX_INHERIT_DEPTH {
        return Err(BuildError::single(
            Diagnostic::new(
                ErrorCode::E008,
                "extends",
                file.clone(),
                format!(
                    "inheritance chain deeper than {MAX_INHERIT_DEPTH} levels ({} so far)",
                    seen.len()
                ),
            )
            .with_suggestion("flatten the base / team / game chain"),
        ));
    }

    let doc = parse_file(path)?;

    // Unknown-field check runs at every level of the chain, before merging.
    check_document_shape(&doc, &file, diags);
    if !diags.is_empty() {
        return Err(BuildError::new(std::mem::take(diags)));
    }

    let extends = if allow_extends {
        doc.get("extends")
            .and_then(|v| v.as_str())
            .map(|s| s.to_string())
    } else {
        None
    };

    let Some(rel) = extends else {
        return Ok(doc);
    };

    // `extends` must be a relative path.
    if Path::new(&rel).is_absolute() || rel.contains('\\') || rel.contains(':') {
        return Err(BuildError::single(
            Diagnostic::new(
                ErrorCode::E001,
                "extends",
                file.clone(),
                "`extends` must be a relative path with forward slashes",
            )
            .with_actual(rel.clone())
            .with_suggestion("use e.g. `extends: ./base.yaml`"),
        ));
    }

    let base_path = path
        .parent()
        .unwrap_or_else(|| Path::new("."))
        .join(&rel);
    if !base_path.exists() {
        return Err(BuildError::single(
            Diagnostic::new(
                ErrorCode::E007,
                "extends",
                file.clone(),
                format!("inheritance target not found: {rel}"),
            )
            .with_actual(rel.clone())
            .with_suggestion("check the relative path from this file's directory"),
        ));
    }

    seen.push(path.to_path_buf());
    let base = resolve_inner(&base_path, seen, diags, allow_extends)?;
    seen.pop();

    if !diags.is_empty() {
        return Err(BuildError::new(std::mem::take(diags)));
    }

    Ok(merge(&base, &doc))
}

/// Merge a child document onto a base document.
///
/// * `sdks` is merged **by id**, field level
/// * every other key: child wins
pub fn merge(base: &Value, child: &Value) -> Value {
    let (Value::Mapping(base_m), Value::Mapping(child_m)) = (base, child) else {
        return child.clone();
    };

    let mut out = base_m.clone();
    for (k, v) in child_m {
        let key = match k {
            Value::String(s) => s.clone(),
            other => {
                out.insert(other.clone(), v.clone());
                continue;
            }
        };
        if key == "sdks" {
            out.insert(Value::String(key), merge_sdks(base_m.get("sdks"), v));
        } else {
            out.insert(Value::String(key), v.clone());
        }
    }
    Value::Mapping(out)
}

/// Merge the `sdks` arrays of two documents, keyed by `id`.
fn merge_sdks(base: Option<&Value>, child: &Value) -> Value {
    let empty = Vec::new();
    let base_items = match base {
        Some(Value::Sequence(s)) => s.as_slice(),
        _ => empty.as_slice(),
    };
    let child_items = match child {
        Value::Sequence(s) => s.as_slice(),
        _ => empty.as_slice(),
    };

    // Preserve base order, merge in place, then append child-only entries.
    let mut order: Vec<String> = Vec::new();
    let mut merged: Vec<(String, Value)> = Vec::new();

    for item in base_items {
        let id = item
            .get("id")
            .and_then(|v| v.as_str())
            .unwrap_or_default()
            .to_string();
        if !order.contains(&id) {
            order.push(id.clone());
            merged.push((id, item.clone()));
        }
    }
    for item in child_items {
        let id = item
            .get("id")
            .and_then(|v| v.as_str())
            .unwrap_or_default()
            .to_string();
        match merged.iter_mut().find(|(k, _)| *k == id) {
            Some((_, existing)) => {
                *existing = merge_entry(existing, item);
            }
            None => {
                order.push(id.clone());
                merged.push((id, item.clone()));
            }
        }
    }

    Value::Sequence(merged.into_iter().map(|(_, v)| v).collect())
}

/// Field level merge of two SDK entries.
///
/// List fields (`requires`, `dependsOn`) are **replaced** by the child, never unioned:
/// unioning would silently spread a parent's dependency graph into a child config.
fn merge_entry(base: &Value, child: &Value) -> Value {
    let (Value::Mapping(base_m), Value::Mapping(child_m)) = (base, child) else {
        return child.clone();
    };
    let mut out: Mapping = base_m.clone();
    for (k, v) in child_m {
        out.insert(k.clone(), v.clone());
    }
    Value::Mapping(out)
}

/// Collect every file that participates in the inheritance chain of `path`.
/// Used by `ro-cli validate --show-chain` and by tests.
pub fn inheritance_chain(path: &Path) -> Vec<PathBuf> {
    let mut chain = Vec::new();
    let mut seen: HashSet<PathBuf> = HashSet::new();
    let mut current = path.to_path_buf();
    loop {
        if !seen.insert(current.clone()) {
            break;
        }
        chain.push(current.clone());
        let Ok(doc) = parse_file(&current) else { break };
        let Some(rel) = doc.get("extends").and_then(|v| v.as_str()) else { break };
        let next = current
            .parent()
            .unwrap_or_else(|| Path::new("."))
            .join(rel);
        if !next.exists() {
            break;
        }
        current = next;
    }
    chain
}
