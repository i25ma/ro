//! YAML -> raw document (`serde_yaml_ng::Value`).
//!
//! Parsing is deliberately kept at the *document* level (not the typed level) because
//! `extends` merging has to happen **before** typed validation:
//! merging two typed structs cannot express "child overrides parent, field by field"
//! for a nested list of objects.

use crate::error::{BuildError, Diagnostic, ErrorCode};
use serde_yaml_ng::Value;
use std::path::Path;

pub const TOP_FIELDS: &[&str] = &["version", "extends", "budgets", "consent", "sdks"];
pub const BUDGET_FIELDS: &[&str] = &[
    "coldStartP95Ms",
    "initBudgetMs",
    "sizeBudgetKb",
    "initTimeoutMs",
];
pub const CONSENT_FIELDS: &[&str] = &[
    "mode",
    "timeoutMs",
    "onTimeout",
    "onDeny",
    "onRevoke",
];
pub const SDK_FIELDS: &[&str] = &[
    "id",
    "adapter",
    "priority",
    "trigger",
    "requires",
    "dependsOn",
    "conditionTimeoutMs",
    "onConditionTimeout",
    "onMainThread",
    "timeoutMs",
    "enabled",
];

/// Parse a YAML file into a mapping.
pub fn parse_file(path: &Path) -> Result<Value, BuildError> {
    let text = std::fs::read_to_string(path).map_err(|e| {
        BuildError::single(
            Diagnostic::new(
                ErrorCode::E001,
                "",
                path.display().to_string(),
                format!("cannot read file: {e}"),
            )
            .with_suggestion("check the path and file permissions"),
        )
    })?;
    parse_str(&text, path)
}

/// Parse YAML text into a mapping. Windows line endings (CRLF) are accepted.
pub fn parse_str(text: &str, path: &Path) -> Result<Value, BuildError> {
    let file = path.display().to_string();
    let value: Value = serde_yaml_ng::from_str(text).map_err(|e| {
        let loc = e.location().map(|l| (l.line() as u32, l.column() as u32)).unwrap_or((0, 0));
        BuildError::single(
            Diagnostic::new(ErrorCode::E001, "", file.clone(), format!("invalid YAML: {e}"))
                .at(loc.0, loc.1)
                .with_suggestion("check indentation, quoting and the '-' list markers"),
        )
    })?;

    let mapping = match value {
        Value::Mapping(m) => m,
        Value::Null => return Ok(Value::Mapping(Default::default())),
        other => {
            return Err(BuildError::single(
                Diagnostic::new(
                    ErrorCode::E001,
                    "",
                    file,
                    format!("document root must be a mapping, found {}", kind_of(&other)),
                )
                .with_suggestion("the file must contain `version: 1` at the top level"),
            ))
        }
    };
    Ok(Value::Mapping(mapping))
}

pub fn kind_of(v: &Value) -> &'static str {
    match v {
        Value::Null => "null",
        Value::Bool(_) => "boolean",
        Value::Number(_) => "number",
        Value::String(_) => "string",
        Value::Sequence(_) => "sequence",
        Value::Mapping(_) => "mapping",
        Value::Tagged(_) => "tagged",
    }
}

/// Reject any field that the schema does not define.
///
/// Unknown fields are an **error**, never a silent no-op: a typo in a config file is the
/// single most common way to believe a setting is applied when it is not.
pub fn check_unknown_fields(
    value: &Value,
    allowed: &[&str],
    path: &str,
    file: &str,
    diags: &mut Vec<Diagnostic>,
) {
    let mapping = match value {
        Value::Mapping(m) => m,
        _ => return,
    };
    for (k, _) in mapping {
        let key = match k {
            Value::String(s) => s.as_str(),
            other => {
                diags.push(
                    Diagnostic::new(
                        ErrorCode::E002,
                        path,
                        file,
                        format!("field name must be a string, found {}", kind_of(other)),
                    ),
                );
                continue;
            }
        };
        if !allowed.contains(&key) {
            let full = if path.is_empty() {
                key.to_string()
            } else {
                format!("{path}.{key}")
            };
            let mut suggestion = Vec::new();
            for a in allowed {
                if a.starts_with(key) || key.starts_with(a) {
                    suggestion.push(*a);
                }
            }
            let d = Diagnostic::new(
                ErrorCode::E002,
                full.clone(),
                file,
                format!("unknown field `{key}`"),
            )
            .with_actual(key.to_string());
            let d = if suggestion.is_empty() {
                d.with_suggestion(format!(
                    "allowed fields here: {}",
                    allowed.join(", ")
                ))
            } else {
                d.with_suggestion(format!("did you mean: {}?", suggestion.join(", ")))
            };
            diags.push(d);
        }
    }
}

/// Validate the top-level shape of a document: known fields + section types.
pub fn check_document_shape(value: &Value, file: &str, diags: &mut Vec<Diagnostic>) {
    check_unknown_fields(value, TOP_FIELDS, "", file, diags);
    let mapping = match value {
        Value::Mapping(m) => m,
        _ => return,
    };
    for (k, v) in mapping {
        let key = k.as_str().unwrap_or("");
        match key {
            "budgets" => check_unknown_fields(v, BUDGET_FIELDS, "budgets", file, diags),
            "consent" => check_unknown_fields(v, CONSENT_FIELDS, "consent", file, diags),
            "sdks" => {
                if let Value::Sequence(items) = v {
                    for (i, item) in items.iter().enumerate() {
                        check_unknown_fields(item, SDK_FIELDS, &format!("sdks[{i}]"), file, diags);
                    }
                }
            }
            _ => {}
        }
    }
}
