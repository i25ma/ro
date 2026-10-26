//! `build`, `validate` and `plan list`.
//!
//! All three go through the same pipeline (`ro_build::build`), they differ only
//! in what they do with the result.

use crate::output::{self, CommandError, OutputFormat};
use ro_build::build::{build, BuildOptions, BuildOutput};
use ro_build::decode::{decode, DecodedPlan};
use ro_build::error::BuildError;
use ro_build::spec::SpecTables;
use serde::Serialize;
use std::path::PathBuf;

/// `ro-cli build <input.yaml>`
#[derive(Debug, clap::Args)]
pub struct BuildArgs {
    /// The `orchestrator.yaml` to compile.
    pub input: PathBuf,

    /// Where to write `plan.bin`. Defaults to stdout.
    #[arg(long)]
    pub out: Option<PathBuf>,

    /// Ignore `extends` (debugging only).
    #[arg(long)]
    pub no_inherit: bool,

    /// Print the canonicalised IR instead of the plan.
    #[arg(long)]
    pub print_ir: bool,

    /// Print a human readable plan summary to stderr.
    #[arg(long)]
    pub print_plan: bool,

    /// Print the sha256 of the produced plan to stderr.
    #[arg(long)]
    pub sha256: bool,
}

/// `ro-cli validate <input.yaml>`
#[derive(Debug, clap::Args)]
pub struct ValidateArgs {
    /// The `orchestrator.yaml` to validate.
    pub input: PathBuf,

    /// Ignore `extends` (debugging only).
    #[arg(long)]
    pub no_inherit: bool,
}

/// `ro-cli plan ...`
#[derive(Debug, clap::Args)]
pub struct PlanArgs {
    #[command(subcommand)]
    pub command: PlanCommand,
}

#[derive(Debug, clap::Subcommand)]
pub enum PlanCommand {
    /// List the SDKs and the orchestration inside a plan.
    List {
        /// The `plan.bin` to inspect.
        plan: PathBuf,
    },
}

// --------------------------------------------------------------------------- build

/// The JSON payload of a successful build.
#[derive(Debug, Serialize)]
struct BuildPayload {
    input: String,
    out: Option<String>,
    plan_id: String,
    static_hash: String,
    sha256: String,
    bytes: usize,
    format_version: u16,
    core_abi_version: u16,
    entry_count: u32,
    /// The canonicalised IR, only when `--print-ir` was given.
    #[serde(skip_serializing_if = "Option::is_none")]
    ir: Option<serde_yaml_ng::Value>,
}

pub fn run_build(args: BuildArgs, format: OutputFormat) -> Result<(), CommandError> {
    // The output contract: in JSON mode the binary must not go to stdout.
    if format == OutputFormat::Json && args.out.is_none() {
        return Err(CommandError::io(
            "`--format json` 必须配合 `--out`：JSON 输出走 stdout，plan.bin 也走 stdout 会互相污染".to_string(),
        ));
    }

    let tables = SpecTables::load().map_err(|e| CommandError::internal(e))?;
    let out = compile(&args.input, args.no_inherit, &tables)?;

    let plan_id = output::uuid(&out.encoded.plan_id);
    let static_hash = output::hex(&out.encoded.static_hash);
    let sha256 = sha256_hex(&out.encoded.bytes);
    let bytes = out.encoded.bytes.len();

    if args.print_ir {
        let ir = serde_yaml_ng::to_string(&out.plan)
            .map_err(|e| CommandError::internal(format!("无法序列化 IR: {e}")))?;
        eprintln!("{ir}");
    }
    if args.print_plan {
        eprintln!("{}", plan_summary(&out));
    }
    if args.sha256 {
        eprintln!("sha256: {sha256}");
    }

    match &args.out {
        Some(path) => {
            output::write_file(path, &out.encoded.bytes)?;
            if format == OutputFormat::Json {
                output::emit(
                    "build",
                    BuildPayload {
                        input: args.input.display().to_string(),
                        out: Some(path.display().to_string()),
                        plan_id,
                        static_hash,
                        sha256,
                        bytes,
                        format_version: ro_build::encode::FORMAT_VERSION,
                        core_abi_version: ro_build::encode::CORE_ABI_VERSION,
                        entry_count: out.plan.sdks.len() as u32,
                        ir: None,
                    },
                );
            } else {
                eprintln!(
                    "已写出 {}（{} 字节，plan_id={}）",
                    path.display(),
                    bytes,
                    plan_id
                );
            }
        }
        None => {
            use std::io::Write;
            std::io::stdout()
                .write_all(&out.encoded.bytes)
                .map_err(|e| CommandError::io(format!("无法写入 stdout: {e}")))?;
        }
    }
    Ok(())
}

// --------------------------------------------------------------------------- validate

/// The JSON payload of a successful validation.
#[derive(Debug, Serialize)]
struct ValidatePayload {
    input: String,
    ok: bool,
    sdk_count: usize,
    warnings: Vec<String>,
    /// The inheritance chain that was walked.
    inheritance_chain: Vec<String>,
}

pub fn run_validate(args: ValidateArgs, format: OutputFormat) -> Result<(), CommandError> {
    let tables = SpecTables::load().map_err(CommandError::internal)?;
    let chain: Vec<String> = ro_build::resolve::inheritance_chain(&args.input)
        .iter()
        .map(|p| p.display().to_string())
        .collect();

    let out = compile(&args.input, args.no_inherit, &tables).map_err(|e| {
        // A validation failure is exit code 1 - that is the CI gate.
        e
    })?;

    if format == OutputFormat::Json {
        output::emit(
            "validate",
            ValidatePayload {
                input: args.input.display().to_string(),
                ok: true,
                sdk_count: out.plan.sdks.len(),
                warnings: Vec::new(),
                inheritance_chain: chain,
            },
        );
    } else {
        eprintln!(
            "校验通过：{} 个 SDK，{} 条继承链",
            out.plan.sdks.len(),
            chain.len()
        );
        for f in chain {
            eprintln!("  · {f}");
        }
    }
    Ok(())
}

// --------------------------------------------------------------------------- plan list

/// The JSON payload of `plan list`.
#[derive(Debug, Serialize)]
struct PlanListPayload {
    plan: String,
    plan_id: String,
    static_hash: String,
    format_version: u16,
    core_abi_version: u16,
    entry_count: u32,
    consent: ConsentSummary,
    budgets: BudgetSummary,
    sdks: Vec<SdkSummary>,
}

#[derive(Debug, Serialize)]
struct ConsentSummary {
    mode: &'static str,
    timeout_ms: u32,
    on_timeout_deny: bool,
    on_deny: bool,
    on_revoke: bool,
}

#[derive(Debug, Serialize)]
struct BudgetSummary {
    cold_start_p95_ms: u32,
    init_budget_ms: u32,
    size_budget_kb: u32,
    init_timeout_ms: u32,
}

#[derive(Debug, Serialize)]
struct SdkSummary {
    sdk_id: u32,
    adapter_id: u32,
    priority: u32,
    trigger: &'static str,
    requires: Vec<&'static str>,
    depends_on: Vec<u32>,
    enabled: bool,
    on_main_thread: bool,
    timeout_ms: u32,
    condition_timeout_ms: u32,
    on_condition_timeout: &'static str,
}

pub fn run_plan(args: PlanArgs, format: OutputFormat) -> Result<(), CommandError> {
    let PlanCommand::List { plan } = args.command;
    let bytes = output::read_file(&plan)?;
    let decoded = decode(&bytes).map_err(|e| CommandError::validation("malformed_plan", e.to_string()))?;

    let payload = PlanListPayload {
        plan: plan.display().to_string(),
        plan_id: output::uuid(&decoded.header.plan_id),
        static_hash: output::hex(&decoded.header.static_hash),
        format_version: decoded.header.format_version,
        core_abi_version: decoded.header.core_abi_version,
        entry_count: decoded.static_segment.entry_count,
        consent: ConsentSummary {
            mode: consent_mode_name(decoded.static_segment.consent_mode),
            timeout_ms: decoded.static_segment.consent_timeout_ms,
            on_timeout_deny: decoded.static_segment.on_timeout_deny,
            on_deny: decoded.static_segment.on_deny,
            on_revoke: decoded.static_segment.on_revoke,
        },
        budgets: BudgetSummary {
            cold_start_p95_ms: decoded.static_segment.cold_start_p95_ms,
            init_budget_ms: decoded.static_segment.init_budget_ms,
            size_budget_kb: decoded.static_segment.size_budget_kb,
            init_timeout_ms: decoded.static_segment.init_timeout_ms,
        },
        sdks: decoded
            .entries
            .iter()
            .map(|e| SdkSummary {
                sdk_id: e.sdk_id,
                adapter_id: e.adapter_id,
                priority: e.priority,
                trigger: trigger_name(e.trigger),
                requires: requires_names(e.requires_mask),
                depends_on: mask_to_ids(e.deps_mask),
                enabled: e.enabled,
                on_main_thread: e.on_main_thread,
                timeout_ms: e.timeout_ms,
                condition_timeout_ms: e.condition_timeout_ms,
                on_condition_timeout: if e.on_condition_timeout == 1 {
                    "init_anyway"
                } else {
                    "skip"
                },
            })
            .collect(),
    };

    if format == OutputFormat::Json {
        output::emit("plan.list", payload);
    } else {
        print_plan_summary(&decoded, &plan.display().to_string());
    }
    Ok(())
}

// --------------------------------------------------------------------------- helpers

/// Compile a config file. Validation failures become exit code 1.
fn compile(
    input: &PathBuf,
    no_inherit: bool,
    tables: &SpecTables,
) -> Result<BuildOutput, CommandError> {
    // A missing input is an I/O failure (exit code 2), not a validation
    // failure (exit code 1). The distinction matters: CI treats 1 as "the
    // config is wrong" and 2 as "the environment is broken".
    if !input.exists() {
        return Err(CommandError::io(format!(
            "找不到输入文件: {}",
            input.display()
        )));
    }
    let mut opts = BuildOptions::new(input.clone());
    opts.no_inherit = no_inherit;
    build(&opts, tables).map_err(build_error_to_command_error)
}

/// Turn a build error into a command error with the right exit code.
///
/// A `BuildError` carries one or more diagnostics. The exit code is
/// **validation (1)** - the config is wrong, not the tool.
fn build_error_to_command_error(e: BuildError) -> CommandError {
    let details = serde_json::to_value(&e.diagnostics).ok();
    let first = e
        .diagnostics
        .first()
        .map(|d| format!("{}: {}", d.path, d.message))
        .unwrap_or_else(|| "未知错误".to_string());
    let count = e.diagnostics.len();
    let message = if count > 1 {
        format!("{first}（共 {count} 条诊断）")
    } else {
        first
    };
    CommandError::validation("invalid_config", message).with_details(details.unwrap_or_default())
}

/// sha256 of the produced plan.
fn sha256_hex(bytes: &[u8]) -> String {
    use sha2::{Digest, Sha256};
    output::hex(&Sha256::digest(bytes))
}

/// The human readable summary printed by `--print-plan`.
fn plan_summary(out: &BuildOutput) -> String {
    let mut s = String::new();
    s.push_str(&format!(
        "plan_id: {}\n",
        output::uuid(&out.encoded.plan_id)
    ));
    s.push_str(&format!("sdk 数量: {}\n", out.plan.sdks.len()));
    s.push_str("编排顺序（拓扑序）:\n");
    for e in &out.plan.sdks {
        let requires: Vec<&str> = e
            .requires
            .iter()
            .map(|c| match c {
                ro_build::ir::Condition::Consent => "consent",
                ro_build::ir::Condition::Login => "login",
            })
            .collect();
        let deps = if e.depends_on.is_empty() {
            "-".to_string()
        } else {
            e.depends_on.join(", ")
        };
        s.push_str(&format!(
            "  - {:<14} trigger={:<10} requires=[{}] dependsOn=[{}] priority={} {}\n",
            e.id,
            trigger_name(e.trigger.numeric()),
            requires.join(","),
            deps,
            e.priority,
            if e.enabled { "" } else { "(disabled)" }
        ));
    }
    s
}

/// The human readable summary printed by `plan list`.
fn print_plan_summary(plan: &DecodedPlan, path: &str) {
    println!("plan: {path}");
    println!("  plan_id:        {}", output::uuid(&plan.header.plan_id));
    println!("  static_hash:    {}", output::hex(&plan.header.static_hash));
    println!(
        "  format_version: {}   core_abi_version: {}",
        plan.header.format_version, plan.header.core_abi_version
    );
    println!(
        "  consent:        mode={} timeout={}ms onTimeoutDeny={}",
        consent_mode_name(plan.static_segment.consent_mode),
        plan.static_segment.consent_timeout_ms,
        plan.static_segment.on_timeout_deny
    );
    println!(
        "  budgets:        coldStartP95={}ms initBudget={}ms size={}KB initTimeout={}ms",
        plan.static_segment.cold_start_p95_ms,
        plan.static_segment.init_budget_ms,
        plan.static_segment.size_budget_kb,
        plan.static_segment.init_timeout_ms
    );
    println!("  sdks ({}):", plan.entries.len());
    for e in &plan.entries {
        let requires = requires_names(e.requires_mask).join(",");
        let deps = mask_to_ids(e.deps_mask);
        let deps = if deps.is_empty() {
            "-".to_string()
        } else {
            deps
                .iter()
                .map(|d| d.to_string())
                .collect::<Vec<_>>()
                .join(",")
        };
        println!(
            "    sdk_id={:<3} adapter_id={:<3} priority={:<4} trigger={:<10} requires=[{}] dependsOn=[{}] enabled={}",
            e.sdk_id, e.adapter_id, e.priority, trigger_name(e.trigger), requires, deps, e.enabled
        );
    }
    if !plan.dynamic.is_empty() {
        println!("  overrides ({}):", plan.dynamic.len());
        for o in plan.dynamic.iter() {
            println!(
                "    sdk_id={} mask={} trigger={} priority={} enabled={} conditionTimeoutMs={}",
                o.sdk_id, o.field_mask, o.trigger, o.priority, o.enabled, o.condition_timeout_ms
            );
        }
    }
}

pub fn trigger_name(v: u32) -> &'static str {
    match v {
        0 => "consent",
        1 => "firstFrame",
        2 => "idle",
        3 => "manual",
        _ => "unknown",
    }
}

pub fn consent_mode_name(v: u32) -> &'static str {
    match v {
        0 => "att",
        1 => "cmp",
        2 => "manual",
        _ => "unknown",
    }
}

pub fn requires_names(mask: u32) -> Vec<&'static str> {
    let mut out = Vec::new();
    if mask & 0b01 != 0 {
        out.push("consent");
    }
    if mask & 0b10 != 0 {
        out.push("login");
    }
    out
}

pub fn mask_to_ids(mask: u32) -> Vec<u32> {
    (0..32u32).filter(|i| mask & (1u32 << i) != 0).collect()
}
