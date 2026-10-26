//! `ro-cli bypass-scan` - find SDK init calls that bypass the RO gate.
//!
//! # Capability level: **source text only**
//!
//! This scans `.kt` / `.java` / `.swift` / `.m` / `.cs` / ... source files for
//! calls to known SDK init entry points. It has **no DEX / Mach-O parsing**:
//! ADR-006 puts bytecode-level detection in the cloud service, not in this
//! binary. That is a deliberate boundary - a text scanner is not a general
//! reverse-engineering tool.
//!
//! # What a clean report means
//!
//! > "No obvious direct init call was found."
//!
//! It does **not** mean "the gate cannot be bypassed". Reflection, dynamic
//! dispatch and indirection all defeat a text scanner. Every report carries
//! that caveat, and so does this file.

use crate::output::{self, CommandError, OutputFormat};
use ro_build::spec::SpecTables;
use ro_scan::bypass::{scan_bypass, Verdict};
use serde::Serialize;
use std::path::PathBuf;

/// `ro-cli bypass-scan`
#[derive(Debug, clap::Args)]
pub struct BypassScanArgs {
    /// The directory to scan. Defaults to the current directory.
    #[arg(long, default_value = ".")]
    pub path: PathBuf,

    /// Restrict to one platform: `android` or `ios`.
    #[arg(long)]
    pub platform: Option<String>,

    /// When to fail: `bypass` (default), `suspect`, or `never`.
    #[arg(long, default_value = "bypass")]
    pub fail_on: String,

    /// Write the JSON report to this file as well as to stdout.
    #[arg(long)]
    pub report_out: Option<PathBuf>,
}

/// The JSON payload of a bypass scan.
#[derive(Debug, Serialize)]
struct ScanPayload {
    root: String,
    files_scanned: usize,
    bypass_count: usize,
    suspect_count: usize,
    compliant_count: usize,
    /// SDK ids with at least one bypass finding.
    bypassed_sdk_ids: Vec<u32>,
    findings: Vec<ro_scan::bypass::BypassFinding>,
    caveat: &'static str,
    fail_on: String,
}

pub fn run(args: BypassScanArgs, format: OutputFormat) -> Result<(), CommandError> {
    if !args.path.is_dir() {
        return Err(CommandError::io(format!(
            "扫描路径不是一个目录: {}",
            args.path.display()
        )));
    }
    let platform = match args.platform.as_deref() {
        None | Some("any") => None,
        Some("android") => Some("android"),
        Some("ios") => Some("ios"),
        Some(other) => {
            return Err(CommandError::validation(
                "bad_platform",
                format!("`--platform` 只接受 android / ios，收到 `{other}`"),
            ))
        }
    };

    let fail_on = match args.fail_on.as_str() {
        "bypass" => Verdict::Bypass,
        "suspect" => Verdict::Suspect,
        "never" => Verdict::Bypass, // handled separately
        other => {
            return Err(CommandError::validation(
                "bad_fail_on",
                format!("`--fail-on` 只接受 bypass / suspect / never，收到 `{other}`"),
            ))
        }
    };
    let never_fail = args.fail_on == "never";

    let tables = SpecTables::load().map_err(CommandError::internal)?;
    let report = scan_bypass(&args.path, &tables.sdk_file.sdks, platform);

    let bypass_count = report.count(Verdict::Bypass);
    let suspect_count = report.count(Verdict::Suspect);
    let compliant_count = report.count(Verdict::Compliant);
    let bypassed: Vec<u32> = ro_scan::bypassed_sdk_ids(&report).into_iter().collect();

    let payload = ScanPayload {
        root: args.path.display().to_string(),
        files_scanned: report.files_scanned,
        bypass_count,
        suspect_count,
        compliant_count,
        bypassed_sdk_ids: bypassed.clone(),
        findings: report.findings.clone(),
        caveat: ro_scan::SCAN_CAVEAT,
        fail_on: args.fail_on.clone(),
    };

    if let Some(p) = &args.report_out {
        let json = serde_json::to_vec_pretty(&payload)
            .map_err(|e| CommandError::internal(format!("无法序列化报告: {e}")))?;
        output::write_file(p, &json)?;
    }

    match format {
        OutputFormat::Json => output::emit("bypass-scan", payload),
        OutputFormat::Text => {
            if report.findings.is_empty() {
                eprintln!(
                    "未发现任何已知 SDK 的 init 调用（扫描了 {} 个源文件）",
                    report.files_scanned
                );
            } else {
                for f in &report.findings {
                    let tag = match f.verdict {
                        Verdict::Bypass => "绕过",
                        Verdict::Suspect => "可疑",
                        Verdict::Compliant => "合规",
                    };
                    eprintln!(
                        "[{tag}] {}:{}:{}  {} · {} (sdk_id={})",
                        f.file,
                        f.line,
                        f.column,
                        f.snippet,
                        f.display_name,
                        f.sdk_id
                    );
                    eprintln!("        {}", f.note);
                }
                eprintln!(
                    "\n合计：绕过 {} · 可疑 {} · 合规 {}（扫描了 {} 个源文件）",
                    bypass_count, suspect_count, compliant_count, report.files_scanned
                );
            }
            eprintln!();
            eprintln!("⚠ {}", ro_scan::SCAN_CAVEAT);
        }
    }

    if !never_fail {
        let triggered = match fail_on {
            Verdict::Bypass => bypass_count > 0,
            Verdict::Suspect => bypass_count > 0 || suspect_count > 0,
            _ => false,
        };
        if triggered {
            return Err(CommandError::validation(
                "bypass_detected",
                format!(
                    "发现 {} 处门闩绕过（另有 {} 处可疑）；`--fail-on {}` 生效，判定为失败",
                    bypass_count, suspect_count, args.fail_on
                ),
            ));
        }
    }
    Ok(())
}
