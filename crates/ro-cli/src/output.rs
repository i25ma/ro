//! Output helpers: the JSON envelope, the exit codes, and the text renderer.
//!
//! # Exit codes (frozen contract, see `spec/plan-format.md` §7)
//!
//! | code | meaning |
//! |---|---|
//! | 0 | success |
//! | 1 | validation failure (the config or the artifact is wrong) |
//! | 2 | I/O failure (file missing, unreadable, network down) |
//! | 3 | internal error (a bug in this tool) |
//!
//! The point of this table is that **`ro-cli build`'s exit code is the CI
//! gate**: anything non-zero blocks the merge. There is no third state.

use serde::Serialize;

/// Exit codes.
pub mod exit {
    pub const OK: i32 = 0;
    pub const VALIDATION: i32 = 1;
    pub const IO: i32 = 2;
    pub const INTERNAL: i32 = 3;
}

/// How diagnostics are rendered.
#[derive(Debug, Clone, Copy, PartialEq, Eq, clap::ValueEnum)]
pub enum OutputFormat {
    /// Human readable, to stderr for diagnostics and stdout for payloads.
    Text,
    /// A machine readable JSON envelope, to stdout.
    Json,
}

/// A command failed.
#[derive(Debug)]
pub struct CommandError {
    pub code: i32,
    pub kind: String,
    pub message: String,
    /// Extra JSON context (only used in `--format json`).
    pub details: Option<serde_json::Value>,
}

impl CommandError {
    pub fn validation(kind: impl Into<String>, message: impl Into<String>) -> Self {
        CommandError {
            code: exit::VALIDATION,
            kind: kind.into(),
            message: message.into(),
            details: None,
        }
    }

    pub fn io(message: impl Into<String>) -> Self {
        CommandError {
            code: exit::IO,
            kind: "io_error".to_string(),
            message: message.into(),
            details: None,
        }
    }

    pub fn internal(message: impl Into<String>) -> Self {
        CommandError {
            code: exit::INTERNAL,
            kind: "internal_error".to_string(),
            message: message.into(),
            details: None,
        }
    }

    pub fn with_details(mut self, details: serde_json::Value) -> Self {
        self.details = Some(details);
        self
    }

    /// Render the error and return the exit code.
    pub fn report(&self, format: OutputFormat) -> i32 {
        match format {
            OutputFormat::Json => {
                let payload = serde_json::json!({
                    "ok": false,
                    "error": {
                        "kind": self.kind,
                        "message": self.message,
                        "details": self.details,
                    }
                });
                println!(
                    "{}",
                    serde_json::to_string_pretty(&payload).unwrap_or_default()
                );
            }
            OutputFormat::Text => {
                eprintln!("错误[{}]: {}", self.kind, self.message);
                if let Some(d) = &self.details {
                    eprintln!("  详情: {}", serde_json::to_string(d).unwrap_or_default());
                }
            }
        }
        self.code
    }
}

/// The standard JSON envelope for a successful command.
#[derive(Debug, Serialize)]
pub struct Envelope<T: Serialize> {
    pub ok: bool,
    pub command: &'static str,
    #[serde(flatten)]
    pub data: T,
}

impl<T: Serialize> Envelope<T> {
    pub fn new(command: &'static str, data: T) -> Self {
        Envelope {
            ok: true,
            command,
            data,
        }
    }
}

/// Print a JSON envelope to stdout.
pub fn emit<T: Serialize>(command: &'static str, data: T) {
    let env = Envelope::new(command, data);
    match serde_json::to_string_pretty(&env) {
        Ok(s) => println!("{s}"),
        Err(e) => eprintln!("内部错误: 无法序列化 JSON 输出: {e}"),
    }
}

/// Format a byte slice as lowercase hex.
pub fn hex(bytes: &[u8]) -> String {
    let mut s = String::with_capacity(bytes.len() * 2);
    for b in bytes {
        s.push_str(&format!("{b:02x}"));
    }
    s
}

/// Format a uuid (16 raw bytes) in the canonical dashed form.
pub fn uuid(bytes: &[u8; 16]) -> String {
    let h = hex(bytes);
    format!(
        "{}-{}-{}-{}-{}",
        &h[0..8],
        &h[8..12],
        &h[12..16],
        &h[16..20],
        &h[20..32]
    )
}

/// Write bytes to a file, creating parent directories as needed.
pub fn write_file(path: &std::path::Path, bytes: &[u8]) -> Result<(), CommandError> {
    if let Some(parent) = path.parent() {
        if !parent.as_os_str().is_empty() && !parent.exists() {
            std::fs::create_dir_all(parent)
                .map_err(|e| CommandError::io(format!("无法创建目录 {}: {e}", parent.display())))?;
        }
    }
    std::fs::write(path, bytes)
        .map_err(|e| CommandError::io(format!("无法写入 {}: {e}", path.display())))
}

/// Read a file into memory.
pub fn read_file(path: &std::path::Path) -> Result<Vec<u8>, CommandError> {
    std::fs::read(path).map_err(|e| CommandError::io(format!("无法读取 {}: {e}", path.display())))
}
