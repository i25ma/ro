#!/usr/bin/env bash
# =============================================================================
# CI 性能闸门（主计划 T4.2 · §6.2 关键指标定义）。
#
# 为什么需要它
# ------------
# RO 的卖点是「省下来的冷启动时间」和「不涨包体」。如果这两个数字悄悄回退，
# 客户会在下一个版本才发现 —— 所以必须由 CI 拦住，而不是由人记得看。
# 本脚本是**闸门**，测量与采集由 `harness/{android,ios}`（Android Macrobenchmark /
# iOS XCTest）产出 JSON 报告，本脚本只负责**读报告 + 比阈值 + 给结论**。
#
# 用法
# ----
#   scripts/perf-gate.sh [报告 JSON 路径] [阈值 YAML 路径]
#   默认报告 = <仓库根>/harness/reports/perf-report.json
#   默认阈值 = <仓库根>/harness/perf-thresholds.yaml
#   环境变量：
#     RO_PYTHON=...   指定 Python 3 解释器
#
# 阈值文件格式（朴素 `key: value`，不依赖 yq）
# ----------------------------------------------
#     cold_start_p95_ms: 100        # p95 冷启动 delta 上限（毫秒）
#     package_size_bytes: 1048576   # 包体 delta 上限（字节）
#     memory_peak_kb: 512           # 内存峰值 delta 上限（KB）
#   `#` 开头为注释；键名别名见下方 METRIC 定义。
#
# 报告 JSON（与 harness/PERF-REPORT-SCHEMA.md 对齐；schema 文档尚未发布时
# 按本注释里的结构解析，两种结构都支持）
# ----------------------------------------------
#     {
#       "metrics": {
#         "cold_start_p95_ms": { "baseline": 2100, "current": 1950, "delta_ms": -150 },
#         "package_size_bytes": { "baseline": 12000000, "current": 12200000, "delta_bytes": 200000 },
#         "memory_peak_kb":     { "baseline": 51200,  "current": 51500,  "delta_kb": 300 }
#       }
#     }
#   也接受顶层直接给 delta 的简写：`"cold_start_p95_delta_ms": -150`。
#
# 判定内容
# --------
#   P-1 p95 冷启动 delta 超过阈值 → FAIL
#   P-2 包体 delta 超过阈值 → FAIL
#   P-3 内存峰值 delta 超过阈值 → FAIL
#   （delta 为正 = 变差；变好（负 delta）永远不失败）
#
# 缺失时的行为
# ------------
#   报告或阈值文件缺失 → 打印 [SKIP] 并以 0 退出
#   （真机报告在普通 CI 环境里不存在；这属于「环境不具备」，不是「检查失败」）。
#
# 失败方式
# --------
#   任一指标超阈值 → 打印 [FAIL] 并以非 0 退出码结束（CI 阻断合并）。
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/common.sh
. "$SCRIPT_DIR/lib/common.sh"

ROOT="$RO_REPO_ROOT"
REPORT="${1:-$ROOT/harness/reports/perf-report.json}"
THRESHOLDS="${2:-$ROOT/harness/perf-thresholds.yaml}"

if [ ! -f "$REPORT" ]; then
  ro_skip "性能闸门跳过：未找到性能报告（${REPORT}）"
  ro_note "真机报告由 harness/{android,ios} 产出，本环境不具备真机条件"
  exit 0
fi
if [ ! -f "$THRESHOLDS" ]; then
  ro_skip "性能闸门跳过：未找到阈值文件（${THRESHOLDS}）"
  exit 0
fi

PY="$(ro_need_python)"

# ---- 朴素 YAML 读取：取第一个匹配键的值 ----------------------------------
threshold_get() {
  local file="$1"
  local key="$2"
  awk '
    { line = $0 }
    line ~ /^[[:space:]]*#/ { next }
    {
      idx = index(line, ":")
      if (idx == 0) next
      k = substr(line, 1, idx - 1)
      v = substr(line, idx + 1)
      gsub(/^[[:space:]]+|[[:space:]]+$/, "", k)
      h = index(v, "#")
      if (h > 0) v = substr(v, 1, h - 1)
      gsub(/^[[:space:]]+|[[:space:]]+$/, "", v)
      if (k == KEY && v != "") { print v; exit }
    }
  ' KEY="$key" "$file" 2>/dev/null || true
}

report_get() {
  "$PY" "$RO_LIB_DIR/jsonmin.py" get "$REPORT" "$@" 2>/dev/null || true
}

# 报告里**有没有**基线可比（任何一项的 delta 都在不在）。
#
# ⚠️ `harness/PERF-REPORT-SCHEMA.md` §2.6：`baseline` / `delta` **都是可选的**
#    （"只测一次、没有对照时，两者都省略"）→ 一份**没有基线**的报告是**合法形态**，
#    这时门禁应当**跳过**增量比较（与 `ro-cli perf-gate` 的行为一致：缺该指标就跳过），
#    而不是报红。反过来：报告里**有** delta、只是**其中一项**缺失 → 那是报告坏了 → 必须红
#    （`scripts/check-perf-gate-selftest.sh` 用例 3 就是这一条）。
report_has_delta() {
  local path
  for path in \
    metrics.cold_start_p95_ms.delta_ms metrics.cold_start_p95.delta_ms \
    metrics.package_size_bytes.delta_bytes metrics.package_size.delta_bytes \
    metrics.memory_peak_kb.delta_kb metrics.memory_peak.delta_kb \
    delta.p95_ms delta.p50_ms delta.kb delta.mb; do
    if [ -n "$(report_get "$REPORT" "$path")" ]; then
      return 0
    fi
  done
  return 1
}

# 数值比较：a > b 则返回 0（true）
num_gt() {
  awk -v a="$1" -v b="$2" 'BEGIN { exit !(a + 0 > b + 0) }'
}

num_ge() {
  awk -v a="$1" -v b="$2" 'BEGIN { exit !(a + 0 >= b + 0) }'
}

FAILED=0

# ---------------------------------------------------------------------------
# 指标定义
# ---------------------------------------------------------------------------
# check_metric <标签> <报告单位> <阈值键:倍数>... -- <报告路径>...
#   倍数 = 把阈值换算到报告单位需要乘的系数（阈值本身就是报告单位时为 1；
#          例如包体阈值写成 KB 而报告是字节 → 1024）。
check_metric() {
  local label="$1" unit="$2"
  shift 2
  local threshold="" threshold_key="" multiplier=1
  local mode=threshold
  local report_paths=()

  for arg in "$@"; do
    if [ "$arg" = "--" ]; then mode=report; continue; fi
    if [ "$mode" = threshold ]; then
      if [ -z "$threshold" ]; then
        local k="${arg%%:*}" m="${arg##*:}" v
        v="$(threshold_get "$THRESHOLDS" "$k")"
        if [ -n "$v" ]; then
          threshold="$v"
          threshold_key="$k"
          multiplier="$m"
        fi
      fi
    else
      report_paths+=("$arg")
    fi
  done

  if [ -z "$threshold" ]; then
    ro_skip "${label}：阈值文件中未配置该项（键名见脚本注释）"
    return 0
  fi

  local value
  value="$(report_get "$REPORT" "${report_paths[@]}")"
  if [ -z "$value" ]; then
    if [ "$HAS_DELTA" -eq 0 ]; then
      ro_skip "${label}：报告里没有基线可比（schema §2.6：baseline / delta 均可选）→ 本项跳过"
      return 0
    fi
    ro_fail "${label}：性能报告中找不到对应字段（尝试过：${report_paths[*]}）"
    FAILED=1
    return 0
  fi

  local limit_in_report
  limit_in_report="$(awk -v t="$threshold" -v m="$multiplier" 'BEGIN { printf "%.6f", (t + 0) * (m + 0) }')"

  if num_gt "$value" "$limit_in_report"; then
    ro_fail "${label}：delta = $value $unit 超过阈值 ${limit_in_report} ${unit}（阈值文件键 ${threshold_key}）"
    FAILED=1
  else
    ro_pass "${label}：delta = $value ${unit}，未超过阈值 ${limit_in_report} ${unit}（阈值文件键 ${threshold_key}）"
  fi
}

ro_info "性能报告: $(ro_rel "$REPORT")"
ro_info "阈值文件: $(ro_rel "$THRESHOLDS")"

# 报告里有没有基线可比 —— 决定「缺字段」是**跳过**（没有基线的合法报告）还是**报红**（报告坏了）。
# 放在这里（`report_has_delta` 定义之后）才能调用。
HAS_DELTA=0
if report_has_delta; then
  HAS_DELTA=1
fi

# ⚠️ **别名顺序 = 优先级**（`check_metric` 取**第一个命中**的键）。
#    所以**规范键**必须排在前面：`cold_start_p95_delta_ms`（增量预算）才是意图；
#    旧的 `cold_start_p95_ms` 在平台阈值文件里指的是**绝对预算**（2000ms），
#    排在前面会把增量预算**遮蔽**掉 —— 8ms 的预算从来没生效过（2026-12-26 本机实测）。
check_metric "P-1 p95 冷启动" "ms" \
  cold_start_p95_delta_ms:1 max_cold_start_delta_ms:1 \
  cold_start_p95_ms:1 coldStartP95Ms:1 \
  -- \
  metrics.cold_start_p95_ms.delta_ms metrics.cold_start_p95.delta_ms \
  metrics.cold_start_p95_ms.delta cold_start_p95_delta_ms cold_start.delta_ms

check_metric "P-2 包体" "bytes" \
  package_size_delta_kb:1024 package_size_kb:1024 \
  package_size_bytes:1 packageSizeBytes:1 package_size_delta_bytes:1 \
  max_package_size_delta_bytes:1 \
  -- \
  metrics.package_size_bytes.delta_bytes metrics.package_size.delta_bytes \
  metrics.package_size_bytes.delta package_size_delta_bytes

# ⚠️ **别名顺序 = 优先级**（`check_metric` 取**第一个命中**的键）。
#    所以**规范键**必须排在前面：
#    · `memory_peak_delta_mb` 是 CLI 的键（MB），报告里是 KB → 乘数 1024；
#      平台阈值文件写的就是它，之前脚本只认 KB 键 → **这一项一直匹配不上、被跳过**。
#    · 旧的 `memory_peak_kb` / `memoryPeakKb` 留在后面，只在没有规范键时兜底。
check_metric "P-3 内存峰值" "KB" \
  memory_peak_delta_mb:1024 memory_peak_delta_kb:1 max_memory_peak_delta_kb:1 \
  memory_peak_kb:1 memoryPeakKb:1 \
  -- \
  metrics.memory_peak_kb.delta_kb metrics.memory_peak.delta_kb \
  metrics.memory_peak_kb.delta memory_peak_delta_kb

if [ "$FAILED" -ne 0 ]; then
  ro_fail "性能闸门未通过：存在超标指标"
  exit 1
fi
ro_pass "性能闸门通过：全部指标在阈值内"
exit 0
