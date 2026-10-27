//! # ro-build
//!
//! The `YAML -> IR -> plan.bin` compiler of the Runtime Orchestrator.
//!
//! This crate is the **only** place where a plan is turned into bytes. Everything the
//! on-device Core consumes comes from here, which is why the output is required to be
//! **deterministic**: the same YAML must always produce the same `plan.bin` byte
//! sequence, on every machine, in every timezone, at every point in time.
//!
//! ## Determinism rules
//!
//! * no absolute paths, hostnames, timestamps, git hashes or random ids in the output
//! * no floating point numbers anywhere
//! * stable ordering (topological, then `(priority, sdk_id)`)
//! * `plan_id` is derived from the content hash, never generated
//!
//! ## Error codes
//!
//! `E001`..`E012` are a frozen contract - see [`error::ErrorCode`] and
//! `spec/plan-format.md`.

pub mod build;
pub mod canonical;
pub mod decode;
pub mod encode;
pub mod error;
pub mod ir;
pub mod parse;
pub mod resolve;
pub mod spec;
pub mod topo;
pub mod validate;

pub use build::{build, BuildOptions, BuildOutput};
pub use decode::{decode, DecodeError, DecodedEntry, DecodedPlan};
pub use encode::{EncodedPlan, Override, PlanHeader};
pub use error::{BuildError, BuildResult, Diagnostic, ErrorCode};
pub use ir::{PlanIr, SdkEntryIr};
pub use spec::SpecTables;

/// The byte format of `plan.bin`, shared with the cloud services.
///
/// Re-exported so that anything depending on this crate can reach the format
/// definitions without having to know the crate name.
pub use ro_plan_format as plan_format;

/// Format a diagnostic the way the CLI prints it (human readable).
pub fn format_diagnostic(d: &Diagnostic) -> String {
    d.to_string()
}

/// The JSON envelope produced by `--format json`.
#[derive(Debug, Clone, serde::Serialize)]
pub struct JsonDiagnostics {
    pub ok: bool,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub errors: Vec<Diagnostic>,
}

impl JsonDiagnostics {
    pub fn ok() -> Self {
        JsonDiagnostics {
            ok: true,
            errors: Vec::new(),
        }
    }

    pub fn err(diagnostics: Vec<Diagnostic>) -> Self {
        JsonDiagnostics {
            ok: false,
            errors: diagnostics,
        }
    }
}
