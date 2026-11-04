//! Build-time diagnostics.
//!
//! The 12 error codes are a **stable contract**: the code and the path are frozen,
//! the human-readable message may be reworded at any time.
//!
//! See `spec/plan-format.md` for the full table.

use serde::Serialize;
use std::fmt;

/// Build error codes. `E001`..`E012`.
///
/// The numeric values are part of the public contract - never renumber.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum ErrorCode {
    /// Type error / missing required field / illegal path.
    E001,
    /// A field not defined by the schema appeared.
    E002,
    /// Enum value is not legal.
    E003,
    /// Numeric value out of range.
    E004,
    /// Dependency declaration is invalid.
    E005,
    /// Cycle detected (dependency graph or inheritance chain).
    E006,
    /// `extends` target file does not exist.
    E007,
    /// Inheritance chain deeper than the limit.
    E008,
    /// `sdk_id` is not in the predefined enum.
    E009,
    /// Adapter missing or does not match `id`.
    E010,
    /// Budgets contradict each other.
    E011,
    /// Duplicate `id` after merging.
    E012,
}

impl ErrorCode {
    pub const ALL: [ErrorCode; 12] = [
        ErrorCode::E001,
        ErrorCode::E002,
        ErrorCode::E003,
        ErrorCode::E004,
        ErrorCode::E005,
        ErrorCode::E006,
        ErrorCode::E007,
        ErrorCode::E008,
        ErrorCode::E009,
        ErrorCode::E010,
        ErrorCode::E011,
        ErrorCode::E012,
    ];

    pub fn as_str(self) -> &'static str {
        match self {
            ErrorCode::E001 => "E001",
            ErrorCode::E002 => "E002",
            ErrorCode::E003 => "E003",
            ErrorCode::E004 => "E004",
            ErrorCode::E005 => "E005",
            ErrorCode::E006 => "E006",
            ErrorCode::E007 => "E007",
            ErrorCode::E008 => "E008",
            ErrorCode::E009 => "E009",
            ErrorCode::E010 => "E010",
            ErrorCode::E011 => "E011",
            ErrorCode::E012 => "E012",
        }
    }

    pub fn name(self) -> &'static str {
        match self {
            ErrorCode::E001 => "SCHEMA_INVALID",
            ErrorCode::E002 => "UNKNOWN_FIELD",
            ErrorCode::E003 => "ENUM_INVALID",
            ErrorCode::E004 => "RANGE_INVALID",
            ErrorCode::E005 => "DEPENDENCY_INVALID",
            ErrorCode::E006 => "CYCLE_DETECTED",
            ErrorCode::E007 => "INHERIT_NOT_FOUND",
            ErrorCode::E008 => "INHERIT_DEPTH_EXCEEDED",
            ErrorCode::E009 => "SDK_ID_UNKNOWN",
            ErrorCode::E010 => "ADAPTER_MISSING",
            ErrorCode::E011 => "BUDGET_CONFLICT",
            ErrorCode::E012 => "DUPLICATE_SDK_ID",
        }
    }
}

impl fmt::Display for ErrorCode {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "{} {}", self.as_str(), self.name())
    }
}

/// One diagnostic. Serialized verbatim by `ro-cli --format json`.
#[derive(Debug, Clone, Serialize)]
pub struct Diagnostic {
    pub code: ErrorCode,
    /// Dotted path inside the config, e.g. `sdks[2].onConditionTimeout`.
    pub path: String,
    /// Config file the problem was found in.
    pub file: String,
    /// 1-based line number, 0 when unknown.
    pub line: u32,
    /// 1-based column number, 0 when unknown.
    pub column: u32,
    pub message: String,
    /// The offending value, rendered as text.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub actual: Option<String>,
    /// Actionable hint.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub suggestion: Option<String>,
}

impl Diagnostic {
    pub fn new(
        code: ErrorCode,
        path: impl Into<String>,
        file: impl Into<String>,
        message: impl Into<String>,
    ) -> Self {
        Diagnostic {
            code,
            path: path.into(),
            file: file.into(),
            line: 0,
            column: 0,
            message: message.into(),
            actual: None,
            suggestion: None,
        }
    }

    pub fn with_actual(mut self, actual: impl Into<String>) -> Self {
        self.actual = Some(actual.into());
        self
    }

    pub fn with_suggestion(mut self, suggestion: impl Into<String>) -> Self {
        self.suggestion = Some(suggestion.into());
        self
    }

    pub fn at(mut self, line: u32, column: u32) -> Self {
        self.line = line;
        self.column = column;
        self
    }
}

impl fmt::Display for Diagnostic {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        writeln!(f, "error[{}]: {}", self.code.as_str(), self.path)?;
        writeln!(f, "  文件: {}", self.file)?;
        if self.line > 0 {
            writeln!(f, "  位置: {}:{}", self.line, self.column)?;
        }
        writeln!(f, "  原因: {}", self.message)?;
        if let Some(a) = &self.actual {
            writeln!(f, "  当前值: {}", a)?;
        }
        if let Some(s) = &self.suggestion {
            writeln!(f, "  建议: {}", s)?;
        }
        Ok(())
    }
}

/// A build failure carrying one or more diagnostics.
#[derive(Debug, Clone)]
pub struct BuildError {
    pub diagnostics: Vec<Diagnostic>,
}

impl BuildError {
    pub fn new(diagnostics: Vec<Diagnostic>) -> Self {
        BuildError { diagnostics }
    }

    pub fn single(d: Diagnostic) -> Self {
        BuildError {
            diagnostics: vec![d],
        }
    }

    pub fn is_empty(&self) -> bool {
        self.diagnostics.is_empty()
    }
}

impl fmt::Display for BuildError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        for d in &self.diagnostics {
            write!(f, "{}", d)?;
        }
        Ok(())
    }
}

impl std::error::Error for BuildError {}

pub type BuildResult<T> = Result<T, BuildError>;
