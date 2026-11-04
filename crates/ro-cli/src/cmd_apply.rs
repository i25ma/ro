//! `ro-cli diff` and `ro-cli apply`.
//!
//! `diff` compares two `plan.bin` files and explains what changed, in a form
//! a human (or a CI comment) can read.
//!
//! `apply` writes a plan into a project so the runtime can load it as an
//! asset.

use crate::cmd_build::{consent_mode_name, mask_to_ids, requires_names, trigger_name};
use crate::output::{self, CommandError, OutputFormat};
use ro_build::decode::{decode, DecodedEntry, DecodedPlan};
use serde::Serialize;
use std::path::{Path, PathBuf};

/// `ro-cli diff <a.bin> <b.bin>`
#[derive(Debug, clap::Args)]
pub struct DiffArgs {
    /// The older plan.
    pub a: PathBuf,
    /// The newer plan.
    pub b: PathBuf,
}

/// `ro-cli apply <plan.bin>`
#[derive(Debug, clap::Args)]
pub struct ApplyArgs {
    /// The plan to apply.
    pub plan: PathBuf,

    /// The output directory (typically the game's assets folder).
    #[arg(long)]
    pub out: PathBuf,

    /// The platform this plan is for: `android` or `ios`.
    #[arg(long, default_value = "android")]
    pub platform: String,
}

// --------------------------------------------------------------------------- diff

/// One changed field.
#[derive(Debug, Clone, Serialize)]
struct FieldChange {
    sdk_id: u32,
    field: &'static str,
    before: String,
    after: String,
}

/// The JSON payload of a diff.
#[derive(Debug, Serialize)]
struct DiffPayload {
    a: String,
    b: String,
    identical: bool,
    plan_id_changed: bool,
    plan_id_a: String,
    plan_id_b: String,
    static_hash_changed: bool,
    /// SDKs that were added or removed.
    added: Vec<u32>,
    removed: Vec<u32>,
    /// Field level changes, in a stable order.
    changes: Vec<FieldChange>,
}

pub fn run_diff(args: DiffArgs, format: OutputFormat) -> Result<(), CommandError> {
    let a = load_plan(&args.a)?;
    let b = load_plan(&args.b)?;

    let added: Vec<u32> = b
        .entries
        .iter()
        .map(|e| e.sdk_id)
        .filter(|id| !a.entries.iter().any(|e| e.sdk_id == *id))
        .collect();
    let removed: Vec<u32> = a
        .entries
        .iter()
        .map(|e| e.sdk_id)
        .filter(|id| !b.entries.iter().any(|e| e.sdk_id == *id))
        .collect();

    let mut changes: Vec<FieldChange> = Vec::new();
    for ea in &a.entries {
        let Some(eb) = b.entries.iter().find(|e| e.sdk_id == ea.sdk_id) else {
            continue;
        };
        compare_entry(ea, eb, &mut changes);
    }

    let plan_id_changed = a.header.plan_id != b.header.plan_id;
    let static_hash_changed = a.header.static_hash != b.header.static_hash;
    let identical = changes.is_empty() && added.is_empty() && removed.is_empty();

    let payload = DiffPayload {
        a: args.a.display().to_string(),
        b: args.b.display().to_string(),
        identical,
        plan_id_changed,
        plan_id_a: output::uuid(&a.header.plan_id),
        plan_id_b: output::uuid(&b.header.plan_id),
        static_hash_changed,
        added: added.clone(),
        removed: removed.clone(),
        changes: changes.clone(),
    };

    match format {
        OutputFormat::Json => output::emit("diff", payload),
        OutputFormat::Text => {
            if identical {
                eprintln!("两个计划完全一致。");
                return Ok(());
            }
            eprintln!("plan_id: {} → {}", payload.plan_id_a, payload.plan_id_b);
            if static_hash_changed {
                eprintln!("静态段已变化（静态段一旦发布即不可被云端改写）。");
            }
            if !added.is_empty() {
                eprintln!("新增 SDK: {}", join_ids(&added));
            }
            if !removed.is_empty() {
                eprintln!("移除 SDK: {}", join_ids(&removed));
            }
            for c in &changes {
                eprintln!(
                    "  sdk_id={:<3} {:<22} {} → {}",
                    c.sdk_id, c.field, c.before, c.after
                );
            }
        }
    }
    Ok(())
}

/// Compare two entries field by field.
fn compare_entry(a: &DecodedEntry, b: &DecodedEntry, out: &mut Vec<FieldChange>) {
    let mut push = |field: &'static str, before: String, after: String| {
        if before != after {
            out.push(FieldChange {
                sdk_id: a.sdk_id,
                field,
                before,
                after,
            });
        }
    };
    push(
        "adapter_id",
        a.adapter_id.to_string(),
        b.adapter_id.to_string(),
    );
    push("priority", a.priority.to_string(), b.priority.to_string());
    push(
        "trigger",
        trigger_name(a.trigger).to_string(),
        trigger_name(b.trigger).to_string(),
    );
    push(
        "requires",
        requires_names(a.requires_mask).join(","),
        requires_names(b.requires_mask).join(","),
    );
    push(
        "depends_on",
        mask_to_ids(a.deps_mask)
            .iter()
            .map(|i| i.to_string())
            .collect::<Vec<_>>()
            .join(","),
        mask_to_ids(b.deps_mask)
            .iter()
            .map(|i| i.to_string())
            .collect::<Vec<_>>()
            .join(","),
    );
    push("enabled", a.enabled.to_string(), b.enabled.to_string());
    push(
        "on_main_thread",
        a.on_main_thread.to_string(),
        b.on_main_thread.to_string(),
    );
    push(
        "timeout_ms",
        a.timeout_ms.to_string(),
        b.timeout_ms.to_string(),
    );
    push(
        "condition_timeout_ms",
        a.condition_timeout_ms.to_string(),
        b.condition_timeout_ms.to_string(),
    );
    push(
        "on_condition_timeout",
        a.on_condition_timeout.to_string(),
        b.on_condition_timeout.to_string(),
    );
}

fn join_ids(ids: &[u32]) -> String {
    ids.iter()
        .map(|i| i.to_string())
        .collect::<Vec<_>>()
        .join(", ")
}

// --------------------------------------------------------------------------- apply

/// The JSON payload of `apply`.
#[derive(Debug, Serialize)]
struct ApplyPayload {
    plan: String,
    out_dir: String,
    platform: String,
    written: Vec<String>,
    plan_id: String,
    static_hash: String,
    sha256: String,
    bytes: usize,
    format_version: u16,
    core_abi_version: u16,
    entry_count: u32,
}

pub fn run_apply(args: ApplyArgs, format: OutputFormat) -> Result<(), CommandError> {
    let bytes = output::read_file(&args.plan)?;
    let decoded =
        decode(&bytes).map_err(|e| CommandError::validation("malformed_plan", e.to_string()))?;

    if args.platform != "android" && args.platform != "ios" {
        return Err(CommandError::validation(
            "bad_platform",
            format!(
                "`--platform` 只接受 android / ios，收到 `{}`",
                args.platform
            ),
        ));
    }

    let target_dir = args.out.join("ro");
    let plan_path = target_dir.join("plan.bin");
    let manifest_path = target_dir.join("plan.manifest.json");

    let mut written = Vec::new();
    output::write_file(&plan_path, &bytes)?;
    written.push(plan_path.display().to_string());

    use sha2::{Digest, Sha256};
    let sha256 = output::hex(&Sha256::digest(&bytes));

    let manifest = serde_json::json!({
        "plan_id": output::uuid(&decoded.header.plan_id),
        "static_hash": output::hex(&decoded.header.static_hash),
        "sha256": sha256,
        "bytes": bytes.len(),
        "format_version": decoded.header.format_version,
        "core_abi_version": decoded.header.core_abi_version,
        "entry_count": decoded.static_segment.entry_count,
        "platform": args.platform,
        "consent_mode": consent_mode_name(decoded.static_segment.consent_mode),
    });
    let manifest_bytes = serde_json::to_vec_pretty(&manifest)
        .map_err(|e| CommandError::internal(format!("无法序列化 manifest: {e}")))?;
    output::write_file(&manifest_path, &manifest_bytes)?;
    written.push(manifest_path.display().to_string());

    let payload = ApplyPayload {
        plan: args.plan.display().to_string(),
        out_dir: args.out.display().to_string(),
        platform: args.platform.clone(),
        written: written.clone(),
        plan_id: output::uuid(&decoded.header.plan_id),
        static_hash: output::hex(&decoded.header.static_hash),
        sha256,
        bytes: bytes.len(),
        format_version: decoded.header.format_version,
        core_abi_version: decoded.header.core_abi_version,
        entry_count: decoded.static_segment.entry_count,
    };

    match format {
        OutputFormat::Json => output::emit("apply", payload),
        OutputFormat::Text => {
            eprintln!("已写入 {} 个文件：", written.len());
            for w in &written {
                eprintln!("  · {w}");
            }
            eprintln!("plan_id: {}", payload.plan_id);
            eprintln!("sha256:  {}", payload.sha256);
        }
    }
    Ok(())
}

// --------------------------------------------------------------------------- helpers

fn load_plan(path: &Path) -> Result<DecodedPlan, CommandError> {
    let bytes = output::read_file(path)?;
    decode(&bytes)
        .map_err(|e| CommandError::validation("malformed_plan", format!("{}: {e}", path.display())))
}
