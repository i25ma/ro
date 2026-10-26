//! The build pipeline.
//!
//! ```text
//! 1. parse      YAML -> raw document
//! 2. resolve    inheritance expansion          (E002 / E006 / E007 / E008)
//! 3. validate   full validation                (E001 / E003 / E004 / E005 / E009 / E010 / E011 / E012)
//! 4. topo       dependency topological sort    (E006 - dependency graph cycle)
//! 5. canonical  normalization                  (see canonical.rs)
//! 6. encode     static segment -> bytes
//! 7. hash       static_hash = sha256(static_bytes)
//! 8. plan_id    plan_id = uuidv5(NS_RO, static_hash)
//! 9. assemble   HEADER + static + dynamic -> plan.bin
//! ```
//!
//! Steps 1-5 are the *only* steps that can fail with a diagnostic; steps 6-9 are
//! infallible by construction.

use crate::canonical::canonicalize;
use crate::encode::{self, EncodedPlan, Override};
use crate::error::BuildResult;
use crate::ir::PlanIr;
use crate::parse::parse_file;
use crate::resolve::resolve;
use crate::spec::SpecTables;
use crate::topo::topological_sort;
use crate::validate::Validator;
use std::path::{Path, PathBuf};

/// Inputs of a build.
#[derive(Debug, Clone)]
pub struct BuildOptions {
    /// The entry config (`orchestrator.yaml`).
    pub file: PathBuf,
    /// Dynamic-segment overrides (hot-updatable scheduling knobs).
    pub overrides: Vec<Override>,
    /// Ignore `extends` (the `--no-inherit` debug switch).
    pub no_inherit: bool,
}

impl BuildOptions {
    pub fn new(file: impl Into<PathBuf>) -> Self {
        BuildOptions {
            file: file.into(),
            overrides: Vec::new(),
            no_inherit: false,
        }
    }
}

/// Outputs of a build.
#[derive(Debug, Clone)]
pub struct BuildOutput {
    /// The validated, canonical IR.
    pub plan: PlanIr,
    /// The encoded plan.
    pub encoded: EncodedPlan,
}

/// Run the full pipeline.
pub fn build(opts: &BuildOptions, tables: &SpecTables) -> BuildResult<BuildOutput> {
    let file = opts.file.display().to_string();

    // 1. parse (raw) - done inside resolve so that every level of the chain is parsed
    //    and unknown-field checked.
    // 2. resolve
    let doc = crate::resolve::resolve_with(&opts.file, !opts.no_inherit)?;

    // 3. validate
    let mut plan = Validator::new(file.clone(), tables).validate(&doc)?;

    // 4. topo
    //    `take` first: the sort borrows the old slice while producing a new one.
    let sorted = topological_sort(&std::mem::take(&mut plan.sdks), &file)?;
    plan.sdks = sorted;

    // 5. canonical
    canonicalize(&mut plan);

    // 6..9 encode / hash / plan_id / assemble
    let encoded = encode::assemble(&plan, &opts.overrides);

    Ok(BuildOutput { plan, encoded })
}

/// Validate only (no encoding). Used by `ro-cli validate`.
pub fn validate(file: &Path, tables: &SpecTables) -> BuildResult<PlanIr> {
    let doc = resolve(file)?;
    let mut plan = Validator::new(file.display().to_string(), tables).validate(&doc)?;
    let sorted = topological_sort(&std::mem::take(&mut plan.sdks), &file.display().to_string())?;
    plan.sdks = sorted;
    canonicalize(&mut plan);
    Ok(plan)
}

/// Parse a single file without resolving inheritance (used by `ro-cli init`).
pub fn parse_raw(file: &Path) -> BuildResult<serde_yaml_ng::Value> {
    parse_file(file)
}
