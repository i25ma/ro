//! `ro-cli perf-gate` - the CI performance gate.
//!
//! It consumes the JSON reports produced by the measurement harnesses
//! (`harness/android`, `harness/ios` - see `harness/PERF-REPORT-SCHEMA.md`)
//! and compares them against configurable thresholds.
//!
//! # Why a gate and not a report
//!
//! A report tells you what happened. A gate stops a regression from merging.
//! The master plan's acceptance criterion is blunt: *inject a 100ms cold start
//! regression -> the build must fail*.
//!
//! # What is compared
//!
//! Three kinds of check, all optional depending on what the report carries:
//!
//! | kind | report field | threshold key | meaning |
//! |---|---|---|---|
//! | delta | `delta.p95_ms` / `delta.p50_ms` / `delta.kb` / `delta.mb` | `cold_start_p95_delta_ms` / `cold_start_p50_delta_ms` / `package_size_delta_kb` / `memory_peak_delta_mb` | the **increment** RO caused - this is what the budget is about |
//! | absolute | `stats.p95` / `stats.p50` / `stats.kb` / `stats.mb` | `cold_start_p95_abs_ms` / `cold_start_p50_abs_ms` / `package_size_abs_kb` / `memory_peak_abs_mb` | an absolute ceiling, for when the delta alone is not enough |
//! | variance | `stats.variance_pct` | `variance_pct_max` | the **measurement** must be stable - a noisy measurement cannot gate anything |
//!
//! `margin_pct` (default `0`) is applied to every delta limit: the effective
//! limit becomes `limit * (1 + margin_pct / 100)`. It exists so a threshold can
//! be set slightly tight without flaking on noise.
//!
//! # What this cannot do here
//!
//! Real-device numbers cannot be produced in a build environment. When the
//! report file is missing, this command says so and **exits 0** - a missing
//! measurement is not a regression. The gate only bites when a measurement
//! exists and exceeds the threshold.

use crate::output::{self, CommandError, OutputFormat};
use serde::Serialize;
use std::path::PathBuf;

/// The built-in thresholds.
fn default_thresholds() -> Vec<(String, f64)> {
    vec![
        // deltas - the increments RO is allowed to cause
        ("cold_start_p95_delta_ms".into(), 8.0),
        ("cold_start_p50_delta_ms".into(), 8.0),
        ("package_size_delta_kb".into(), 120.0),
        ("memory_peak_delta_mb".into(), 8.0),
        // absolute ceilings (not enforced unless the report carries the value)
        //
        // ⚠️ **哨兵必须是 `f64::INFINITY`，不能是 `f64::MAX`**：
        //    下面判「没配绝对上限」用的是 `!limit.is_finite()`，
        //    而 `f64::MAX`（1.797e308）**是有限的** → 判断永不成立
        //    → 每一次绝对检查都会拿 1.797e308 当阈值去比 → **恒过**，
        //    而且输出里还会打印那串天文数字（看着像"阈值很大"，实际是"根本没设"）。
        //    2026-12-27 实测：iOS 报告里的冷启动被写成了 951663ms（正确值 951ms），
        //    本该被绝对预算（≤2000ms）拦下，却一路通过 —— 根因就是这里。
        ("cold_start_p95_abs_ms".into(), f64::INFINITY),
        ("cold_start_p50_abs_ms".into(), f64::INFINITY),
        ("package_size_abs_kb".into(), f64::INFINITY),
        ("memory_peak_abs_mb".into(), f64::INFINITY),
        // measurement stability - a noisy measurement cannot gate anything
        ("variance_pct_max".into(), 10.0),
        // slack on the delta limits
        ("margin_pct".into(), 0.0),
    ]
}

/// `ro-cli perf-gate`
#[derive(Debug, clap::Args)]
pub struct PerfGateArgs {
    /// The measurement report (a single JSON report, or a JSON array of them).
    #[arg(long)]
    pub report: PathBuf,

    /// The threshold file (YAML, `key: value` pairs).
    #[arg(long)]
    pub thresholds: Option<PathBuf>,
}

/// One threshold check.
#[derive(Debug, Clone, Serialize)]
struct Check {
    name: String,
    /// `delta` | `absolute` | `variance`
    kind: &'static str,
    observed: f64,
    limit: f64,
    /// True when the observed value is within the limit.
    passed: bool,
    source: String,
}

/// The JSON payload of the gate.
#[derive(Debug, Serialize)]
struct GatePayload {
    ok: bool,
    report: String,
    thresholds_file: Option<String>,
    checks: Vec<Check>,
    /// Checks that were skipped because the report did not carry the metric.
    skipped: Vec<String>,
    note: &'static str,
}

/// (report key, threshold key) for the increment checks.
const DELTA_MAPPING: &[(&str, &str)] = &[
    ("p95_ms", "cold_start_p95_delta_ms"),
    ("p50_ms", "cold_start_p50_delta_ms"),
    ("kb", "package_size_delta_kb"),
    ("mb", "memory_peak_delta_mb"),
];

/// (report key, threshold key) for the absolute checks.
const ABS_MAPPING: &[(&str, &str)] = &[
    ("p95", "cold_start_p95_abs_ms"),
    ("p50", "cold_start_p50_abs_ms"),
    ("kb", "package_size_abs_kb"),
    ("mb", "memory_peak_abs_mb"),
];

pub fn run(args: PerfGateArgs, format: OutputFormat) -> Result<(), CommandError> {
    let limits = load_thresholds(args.thresholds.as_ref())?;

    let limit_of = |key: &str| -> f64 {
        limits
            .iter()
            .find(|(k, _)| k == key)
            .map(|(_, v)| *v)
            // ⚠️ 哨兵是 `INFINITY` 而不是 `MAX` —— 「没配这个键」必须能被
            //    `is_finite()` 认出来，否则绝对检查会拿 1.797e308 当阈值恒过。
            .unwrap_or(f64::INFINITY)
    };
    let margin_pct = limit_of("margin_pct");
    let with_margin = |limit: f64| -> f64 {
        if limit.is_finite() && margin_pct > 0.0 {
            limit * (1.0 + margin_pct / 100.0)
        } else {
            limit
        }
    };

    let raw = output::read_file(&args.report)?;
    let text = String::from_utf8(raw).map_err(|e| {
        CommandError::validation("malformed_report", format!("报告不是 UTF-8: {e}"))
    })?;
    let parsed: serde_json::Value = serde_json::from_str(&text).map_err(|e| {
        CommandError::validation("malformed_report", format!("报告不是合法 JSON: {e}"))
    })?;

    let reports: Vec<serde_json::Value> = match parsed {
        serde_json::Value::Array(a) => a,
        other => vec![other],
    };

    let mut checks: Vec<Check> = Vec::new();
    let mut skipped: Vec<String> = Vec::new();

    for report in &reports {
        let source = report
            .get("platform")
            .and_then(|v| v.as_str())
            .unwrap_or("unknown")
            .to_string();
        let delta = report
            .get("delta")
            .cloned()
            .unwrap_or(serde_json::Value::Null);
        let stats = report
            .get("stats")
            .cloned()
            .unwrap_or(serde_json::Value::Null);

        // --- increments -----------------------------------------------------
        for (delta_key, limit_key) in DELTA_MAPPING {
            let observed = delta.get(*delta_key).and_then(|v| v.as_f64());
            let Some(observed) = observed else {
                skipped.push(format!("{source}: delta.{delta_key}"));
                continue;
            };
            let raw_limit = limit_of(limit_key);
            if !raw_limit.is_finite() {
                // 阈值文件里**没有这个键** → 判不了 → 跳过（不是「恒过」）。
                // 与绝对上限同一口径：没配阈值 ≠ 回归，但也别假装比过了。
                skipped.push(format!("{source}: {limit_key}（阈值文件里没有这个键）"));
                continue;
            }
            let effective = with_margin(raw_limit);
            checks.push(Check {
                name: limit_key.to_string(),
                kind: "delta",
                observed,
                limit: effective,
                passed: observed <= effective,
                source: source.clone(),
            });
        }

        // --- absolute ceilings ----------------------------------------------
        for (stats_key, limit_key) in ABS_MAPPING {
            let observed = stats.get(*stats_key).and_then(|v| v.as_f64());
            let Some(observed) = observed else {
                skipped.push(format!("{source}: stats.{stats_key}"));
                continue;
            };
            let raw_limit = limit_of(limit_key);
            if !raw_limit.is_finite() {
                // No absolute ceiling configured -> not a check at all.
                continue;
            }
            checks.push(Check {
                name: limit_key.to_string(),
                kind: "absolute",
                observed,
                limit: raw_limit,
                passed: observed <= raw_limit,
                source: source.clone(),
            });
        }

        // --- measurement stability -------------------------------------------
        if let Some(variance) = stats.get("variance_pct").and_then(|v| v.as_f64()) {
            let raw_limit = limit_of("variance_pct_max");
            checks.push(Check {
                name: "variance_pct_max".to_string(),
                kind: "variance",
                observed: variance,
                limit: raw_limit,
                passed: variance <= raw_limit,
                source: source.clone(),
            });
        } else {
            skipped.push(format!("{source}: stats.variance_pct"));
        }
    }

    let failed: Vec<&Check> = checks.iter().filter(|c| !c.passed).collect();
    let ok = failed.is_empty();

    let payload = GatePayload {
        ok,
        report: args.report.display().to_string(),
        thresholds_file: args.thresholds.as_ref().map(|p| p.display().to_string()),
        checks: checks.clone(),
        skipped: skipped.clone(),
        note: "阈值比较以增量（delta）为主，绝对阈值与方差为可选补充；缺少测量数据不等于回归。",
    };

    match format {
        OutputFormat::Json => output::emit("perf-gate", payload),
        OutputFormat::Text => {
            if checks.is_empty() {
                eprintln!(
                    "报告 {} 中没有任何可比较的指标（跳过 {} 项）。",
                    args.report.display(),
                    skipped.len()
                );
            }
            for c in &checks {
                eprintln!(
                    "[{}] {} [{}] ({})：观测 {}，阈值 {}",
                    if c.passed { "PASS" } else { "FAIL" },
                    c.name,
                    c.kind,
                    c.source,
                    c.observed,
                    c.limit
                );
            }
            if !skipped.is_empty() {
                eprintln!("跳过（报告中没有这些指标）：{}", skipped.join(", "));
            }
        }
    }

    if !ok {
        let detail = failed
            .iter()
            .map(|c| format!("{} [{}]: {} > {}", c.name, c.kind, c.observed, c.limit))
            .collect::<Vec<_>>()
            .join("；");
        return Err(CommandError::validation(
            "perf_gate_failed",
            format!("性能闸门未通过：{detail}"),
        ));
    }
    Ok(())
}

/// Load the thresholds: from a file if given, otherwise the built-in defaults.
///
/// ⚠️ **阈值文件是「覆盖」，不是「替换」** —— 平台文件只写它要改的那几项，
///    其余的沿用内置默认值。
///
///    2026-12-27 实测踩到的坑：原先是**整个替换** →
///    `harness/{android,ios}/thresholds.yaml` 里没有 `variance_pct_max` 这一项 →
///    方差预算（≤10%）被**悄悄丢掉** → 判定时拿 `inf` 去比 → **恒过**
///    （输出里写着「阈值 inf」，看着像"没有上限"，实际是"预算没了"）。
///    文档里写的是「平台特有的预算会覆盖这里的值」（`harness/perf-thresholds.yaml`），
///    所以「覆盖」才是本来的意思，实现没跟上。
fn load_thresholds(path: Option<&PathBuf>) -> Result<Vec<(String, f64)>, CommandError> {
    let Some(path) = path else {
        return Ok(default_thresholds());
    };
    let raw = output::read_file(path)?;
    let text = String::from_utf8(raw).map_err(|e| {
        CommandError::validation("malformed_thresholds", format!("阈值文件不是 UTF-8: {e}"))
    })?;
    let parsed: serde_yaml_ng::Value = serde_yaml_ng::from_str(&text).map_err(|e| {
        CommandError::validation(
            "malformed_thresholds",
            format!("阈值文件不是合法 YAML: {e}"),
        )
    })?;

    let mapping = match parsed {
        serde_yaml_ng::Value::Mapping(m) => m,
        _ => {
            return Err(CommandError::validation(
                "malformed_thresholds",
                "阈值文件必须是一个 mapping".to_string(),
            ))
        }
    };

    // 先铺内置默认值，再让文件里的同名键覆盖它。
    let mut out = default_thresholds();
    for (k, v) in mapping {
        let key = match k {
            serde_yaml_ng::Value::String(s) => s,
            other => {
                return Err(CommandError::validation(
                    "malformed_thresholds",
                    format!("阈值文件的键必须是字符串，收到 `{other:?}`"),
                ))
            }
        };
        let value = match v {
            serde_yaml_ng::Value::Number(n) => n.as_f64().ok_or_else(|| {
                CommandError::validation(
                    "malformed_thresholds",
                    format!("阈值 `{key}` 不是有效数值"),
                )
            })?,
            serde_yaml_ng::Value::String(s) => s.parse::<f64>().map_err(|_| {
                CommandError::validation(
                    "malformed_thresholds",
                    format!("阈值 `{key}` 不是有效数值"),
                )
            })?,
            _ => {
                return Err(CommandError::validation(
                    "malformed_thresholds",
                    format!("阈值 `{key}` 必须是数值"),
                ))
            }
        };
        // 同名键**覆盖**内置默认值（不覆盖就等于平台文件把默认预算全丢了）。
        match out.iter_mut().find(|(k, _)| *k == key) {
            Some(slot) => slot.1 = value,
            None => out.push((key, value)),
        }
    }
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn limit_of<'a>(limits: &'a [(String, f64)], key: &str) -> Option<f64> {
        limits
            .iter()
            .find(|(k, _)| k == key)
            .map(|(_, v)| *v)
    }

    /// 「没配绝对上限」的哨兵必须是 `INFINITY`。
    ///
    /// ⚠️ 用 `f64::MAX` 的话，「没配就不判」那道 `is_finite()` 判断**永不成立**
    ///    → 每次绝对检查都拿 1.797e308 当阈值 → **恒过**，
    ///    而且输出里会打印那串天文数字（看着像"阈值很大"，实际是"根本没设"）。
    ///    2026-12-27 实测：iOS 报告里的冷启动被写成 951663ms（正确值 951ms），
    ///    本该被绝对预算（≤2000ms）拦下，却一路通过。
    #[test]
    fn unset_absolute_ceiling_is_infinite() {
        let limits = default_thresholds();
        for key in [
            "cold_start_p95_abs_ms",
            "cold_start_p50_abs_ms",
            "package_size_abs_kb",
            "memory_peak_abs_mb",
        ] {
            let value = limit_of(&limits, key)
                .unwrap_or_else(|| panic!("默认阈值里应当有 {key}"));
            assert!(
                !value.is_finite(),
                "{key} 的「未设上限」哨兵必须是 INFINITY：f64::MAX 是有限的 → 跳过判断永不成立"
            );
        }
    }

    /// 阈值文件是**覆盖**，不是**替换**：平台文件只写它要改的那几项，
    /// 其余沿用内置默认值。
    ///
    /// ⚠️ 2026-12-27 实测踩到的坑：原先整个替换 →
    ///    `harness/{android,ios}/thresholds.yaml` 里没有 `variance_pct_max` →
    ///    方差预算（≤10%）被悄悄丢掉 → 判定时拿 `inf` 去比 → **恒过**。
    #[test]
    fn thresholds_file_overrides_instead_of_replacing() {
        let path = std::env::temp_dir().join(format!("ro-perf-thresholds-{}", std::process::id()));
        std::fs::write(&path, "cold_start_p95_delta_ms: 12\n").expect("写临时阈值文件");
        let limits = load_thresholds(Some(&path)).expect("读阈值");
        let _ = std::fs::remove_file(&path);

        assert_eq!(limit_of(&limits, "cold_start_p95_delta_ms"), Some(12.0));
        // 文件里没写的键 → 仍然是内置默认值，而不是「消失」
        assert_eq!(limit_of(&limits, "variance_pct_max"), Some(10.0));
        assert_eq!(limit_of(&limits, "cold_start_p50_delta_ms"), Some(8.0));
        // 没配的绝对上限仍然是「未设」
        assert!(!limit_of(&limits, "cold_start_p95_abs_ms")
            .expect("默认阈值里应当有绝对上限项")
            .is_finite());
    }
}
