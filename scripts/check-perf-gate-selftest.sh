#!/usr/bin/env bash
# =============================================================================
# CI 性能闸门的**失败路径**自检。
#
# 为什么需要它
# ------------
# `scripts/perf-gate.sh` 是主计划 T4.2 的硬门禁：读真机产出的
# `perf-report.json`，比阈值，超了就让 CI 变红。
#
# 但它有一条**从来没被执行过的分支**：
#
#   · 真机报告不存在 → 打印 [SKIP] 并以 **0** 退出；
#   · 真机报告存在且超标 → 打印 [FAIL] 并以 **1** 退出。
#
# 在接上设备农场之前，**只有第一条分支被跑过**。也就是说：
# **这个闸门能不能拦住回归，到现在为止一次都没被验证过。**
# 一个从未被触发过的失败路径，和一个不存在的失败路径，在证据上没有区别。
#
# 本脚本用**合成报告**把那三条分支都跑一遍，而且——
#
# ⚠️ **断言「失败原因」，不只断言「失败了」。**
#    只断言「退出码非 0」是不够的：报告文件缺失时 perf-gate 走的是 SKIP 分支，
#    也是退 0；而报告里字段缺失时它会以别的理由变红。
#    所以每次失败都要断言**输出里点名了是哪个指标、阈值是多少** ——
#    否则这个自检就可能「因为错误的原因而通过」。
#
# 用法
# ----
#   scripts/check-perf-gate-selftest.sh
#
# 失败方式
# --------
#   任一用例的预期不符 → 打印 [FAIL] 并以非 0 退出码结束。
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/common.sh
. "$SCRIPT_DIR/lib/common.sh"

ROOT="$RO_REPO_ROOT"
GATE="$SCRIPT_DIR/perf-gate.sh"

if [ ! -f "$GATE" ]; then
  ro_fail "找不到性能闸门脚本: $GATE"
  exit 1
fi

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

THRESHOLDS="$TMP/thresholds.yaml"

# 阈值刻意取「整」的值，便于断言输出里出现了哪个数字。
cat >"$THRESHOLDS" <<'YAML'
cold_start_p95_ms: 100
package_size_bytes: 1048576
memory_peak_kb: 512
YAML

# ---- 工具函数 --------------------------------------------------------------

# run_gate <报告路径> → 把 perf-gate 的输出与退出码放进全局变量
RUN_OUT=""
RUN_RC=0
run_gate() {
  local report="$1"
  set +e
  RUN_OUT="$(bash "$GATE" "$report" "$THRESHOLDS" 2>&1)"
  RUN_RC=$?
  set -e
}

# expect_fail <用例名> <报告路径> <必须出现在输出里的片段>...
expect_fail() {
  local name="$1" report="$2"
  shift 2
  run_gate "$report"
  if [ "$RUN_RC" -eq 0 ]; then
    ro_fail "${name}：期望闸门变红，但它退出了 0"
    printf '%s\n' "$RUN_OUT"
    FAILED=1
    return
  fi
  local missing=""
  local frag
  for frag in "$@"; do
    case "$RUN_OUT" in
      *"$frag"*) ;;
      *) missing="$missing [$frag]" ;;
    esac
  done
  if [ -n "$missing" ]; then
    ro_fail "${name}：变红了，但输出里没有点名失败原因，缺少：$missing"
    printf '%s\n' "$RUN_OUT"
    FAILED=1
    return
  fi
  ro_pass "${name}：变红且点名了失败原因（$# 段关键信息齐全）"
}

expect_pass() {
  local name="$1" report="$2"
  run_gate "$report"
  if [ "$RUN_RC" -ne 0 ]; then
    ro_fail "${name}：期望闸门放行，但它退出了 $RUN_RC"
    printf '%s\n' "$RUN_OUT"
    FAILED=1
    return
  fi
  case "$RUN_OUT" in
    *"[PASS]"*) ro_pass "${name}：放行且给出 PASS" ;;
    *)
      ro_fail "${name}：退出码是 0，但输出里没有 PASS —— 它可能走的是 SKIP 分支（这不算放行）"
      printf '%s\n' "$RUN_OUT"
      FAILED=1
      ;;
  esac
}

FAILED=0

# ---- 用例 1：p95 冷启动超标 → 必须变红，且点名 P-1 与阈值 ------------------
cat >"$TMP/report-over.json" <<'JSON'
{
  "schema_version": 1,
  "metrics": {
    "cold_start_p95_ms": { "baseline": 2100, "current": 2350, "delta_ms": 250 },
    "package_size_bytes": { "baseline": 12000000, "current": 12001000, "delta_bytes": 1000 },
    "memory_peak_kb": { "baseline": 51200, "current": 51210, "delta_kb": 10 }
  }
}
JSON

expect_fail "P-1 冷启动超标" "$TMP/report-over.json" \
  "P-1 p95 冷启动" "超过阈值" "100" "250"

# ---- 用例 2：包体超标 → 必须变红，且点名 P-2 与阈值 ------------------------
cat >"$TMP/report-pkg.json" <<'JSON'
{
  "schema_version": 1,
  "metrics": {
    "cold_start_p95_ms": { "baseline": 2100, "current": 2050, "delta_ms": -50 },
    "package_size_bytes": { "baseline": 12000000, "current": 14000000, "delta_bytes": 2000000 },
    "memory_peak_kb": { "baseline": 51200, "current": 51210, "delta_kb": 10 }
  }
}
JSON

expect_fail "P-2 包体超标" "$TMP/report-pkg.json" \
  "P-2 包体" "超过阈值" "1048576" "2000000"

# ---- 用例 3：报告里缺字段 → 必须变红，且点名「找不到字段」 -------------------
# 这一条要防的是「因为别的理由而变红」：如果只断言「退出了非 0」，
# 那么「报告整个读不出来」也会被当成「阈值拦住了」。
cat >"$TMP/report-missing.json" <<'JSON'
{
  "schema_version": 1,
  "metrics": {
    "cold_start_p95_ms": { "baseline": 2100, "current": 2050, "delta_ms": -50 },
    "memory_peak_kb": { "baseline": 51200, "current": 51210, "delta_kb": 10 }
  }
}
JSON

expect_fail "P-2 字段缺失" "$TMP/report-missing.json" \
  "P-2 包体" "找不到对应字段"

expect_skip() {
  local name="$1" report="$2"
  shift 2
  run_gate "$report"
  if [ "$RUN_RC" -ne 0 ]; then
    ro_fail "${name}：期望闸门跳过，但它退出了 $RUN_RC"
    printf '%s\n' "$RUN_OUT"
    FAILED=1
    return
  fi
  local missing=""
  local frag
  for frag in "$@"; do
    case "$RUN_OUT" in
      *"$frag"*) ;;
      *) missing="$missing [$frag]" ;;
    esac
  done
  if [ -n "$missing" ]; then
    ro_fail "${name}：退出了 0，但输出里没有点名跳过原因，缺少：$missing"
    printf '%s\n' "$RUN_OUT"
    FAILED=1
    return
  fi
  ro_pass "${name}：跳过且点名了原因（$# 段关键信息齐全）"
}

# ---- 用例 4：全部达标 → 必须放行，且给的是 PASS 而不是 SKIP ----------------
cat >"$TMP/report-ok.json" <<'JSON'
{
  "schema_version": 1,
  "metrics": {
    "cold_start_p95_ms": { "baseline": 2100, "current": 1950, "delta_ms": -150 },
    "package_size_bytes": { "baseline": 12000000, "current": 11999000, "delta_bytes": -1000 },
    "memory_peak_kb": { "baseline": 51200, "current": 51210, "delta_kb": 10 }
  }
}
JSON

expect_pass "三指标全部达标" "$TMP/report-ok.json"

# ---- 用例 5：报告里**没有基线** → 必须**跳过**而不是变红 ---------------------
# 这一条防的是「把『只测一次、没有对照』的合法报告判成红」。
# `harness/PERF-REPORT-SCHEMA.md` §2.6：`baseline` / `delta` **都是可选的**
# （"只测一次、没有对照时，两者都省略"）→ 这种报告应当**跳过**增量比较
# （与 `ro-cli perf-gate` 的行为一致：报告里没这个指标就跳过）。
cat >"$TMP/report-nobaseline.json" <<'JSON'
{
  "schema_version": 1,
  "platform": "ios",
  "device": { "model": "arm64", "os_version": "26.3.1", "ram_class": "8gb" },
  "metric": "cold_start_p95_ms",
  "samples": [ { "iteration": 1, "value_ms": 946.2 } ],
  "stats": { "p50": 944.4, "p95": 957.0, "variance_pct": 0.6 }
}
JSON

expect_skip "无基线报告" "$TMP/report-nobaseline.json" \
  "没有基线可比" "跳过"

# ---- 汇总 ------------------------------------------------------------------
if [ "$FAILED" -ne 0 ]; then
  ro_fail "性能闸门自检未通过"
  exit 1
fi

ro_pass "性能闸门自检通过：失败路径被真正执行过（超标 / 缺字段各变红一次，达标放行一次）"
exit 0
