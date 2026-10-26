//! # ro-cli
//!
//! The Runtime Orchestrator command line tool.
//!
//! ## Subcommands
//!
//! | subcommand | what it does | where it runs |
//! |---|---|---|
//! | `init` | scan a project for known SDKs -> emit an `orchestrator.yaml` template | local |
//! | `validate` | validate a config (inheritance, enums, dependency cycles, budgets) | CI |
//! | `build` | YAML -> `plan.bin` (deterministic) | CI |
//! | `diff` | human readable diff of two `plan.bin` files | local / CI |
//! | `apply` | write a plan into a project (assets / package output) | CI |
//! | `bypass-scan` | find SDK init calls that bypass the RO gate (**source text level**) | CI |
//! | `upload` | publish a plan to a server (see `spec/upload-protocol.md`) | local / CI |
//! | `perf-gate` | performance gate (cold start / size / memory) | CI |
//! | `plan list` | summarise the SDKs and the orchestration inside a plan | local |
//!
//! ## Exit codes
//!
//! `0` success · `1` validation failure · `2` I/O failure · `3` internal error.
//!
//! **`build`'s exit code is the CI gate.** Anything non-zero blocks the merge.

mod cmd_apply;
mod cmd_build;
mod cmd_init;
mod cmd_perf;
mod cmd_scan;
mod cmd_upload;
mod output;

use clap::{Parser, Subcommand};
use output::OutputFormat;

/// Runtime Orchestrator CLI.
#[derive(Debug, Parser)]
#[command(
    name = "ro-cli",
    version,
    about = "Runtime Orchestrator CLI",
    long_about = "Runtime Orchestrator CLI —— SDK 初始化编排工具。\n\
                  所有子命令的退出码即 CI 门禁：0 成功 / 1 校验失败 / 2 IO 错误 / 3 内部错误。",
    propagate_version = true
)]
struct Cli {
    /// Diagnostic output format.
    #[arg(long, value_enum, global = true, default_value = "text")]
    format: OutputFormat,

    #[command(subcommand)]
    command: Command,
}

#[derive(Debug, Subcommand)]
enum Command {
    /// Scan a project for known SDKs and emit an `orchestrator.yaml` template.
    Init(cmd_init::InitArgs),
    /// Validate a config: inheritance, enums, dependency cycles, budgets.
    Validate(cmd_build::ValidateArgs),
    /// Compile an `orchestrator.yaml` into a deterministic `plan.bin`.
    Build(cmd_build::BuildArgs),
    /// Compare two `plan.bin` files.
    Diff(cmd_apply::DiffArgs),
    /// Write a plan into a project (assets / package output).
    Apply(cmd_apply::ApplyArgs),
    /// Find SDK init calls that bypass the RO gate (source text level).
    BypassScan(cmd_scan::BypassScanArgs),
    /// Publish a plan to a server (see `spec/upload-protocol.md`).
    Upload(cmd_upload::UploadArgs),
    /// Performance gate: cold start / package size / memory peak.
    PerfGate(cmd_perf::PerfGateArgs),
    /// Inspect a plan.
    Plan(cmd_build::PlanArgs),
}

fn main() {
    let cli = Cli::parse();
    let format = cli.format;

    let result = match cli.command {
        Command::Init(args) => cmd_init::run(args, format),
        Command::Validate(args) => cmd_build::run_validate(args, format),
        Command::Build(args) => cmd_build::run_build(args, format),
        Command::Diff(args) => cmd_apply::run_diff(args, format),
        Command::Apply(args) => cmd_apply::run_apply(args, format),
        Command::BypassScan(args) => cmd_scan::run(args, format),
        Command::Upload(args) => cmd_upload::run(args, format),
        Command::PerfGate(args) => cmd_perf::run(args, format),
        Command::Plan(args) => cmd_build::run_plan(args, format),
    };

    let code = match result {
        Ok(()) => output::exit::OK,
        Err(e) => e.report(format),
    };
    std::process::exit(code);
}
