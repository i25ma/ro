#!/usr/bin/env bash
# =============================================================================
# check-task-matrix.sh —— Phase 1 任务矩阵的结构自检门禁 + 检查器自检
#
# ## 它管什么
# ----------
# `docs/plan/phase-1-task-matrix.md` 是 Phase 1 的**唯一台账**：
# 47 个任务的状态、产物路径、未闭环子项都在里面。
#
# 但它同时也是一份**手写的 Markdown 表格** —— 手写的东西会漂，
# 而且漂了**没人会发现**（表格看起来还是那么齐整）。
#
# 这道门禁挡的是三类「看起来没问题、实际上错了」的缺陷：
#
#   1. **「分布」行与 47 行状态各写各的**
#      → 汇总数字和逐行状态对不上时，表格看着还是齐整。
#      （2026-11-03 实测：T2.3 从「已实现」订正为「部分实现」时，
#      分布行若不同步，全表仍然「看着对」。）
#
#   2. **单元格里塞了硬换行**（作者为了长单元格可读）
#      → GFM 表格**一行 = 一个物理行**，续行不是合法表格行时，
#      cmark-gfm **当场关掉整张表** → 后半张表在 GitHub 上渲染成裸文本。
#      （2026-11-03 实踩：T3.1 的状态格里有 4 个硬换行
#      → **M3 那张表从 T3.1 处断开**，T3.2~T3.9 八行任务不再是表格。）
#      ⚠️ 连「4 个空格缩进 + `|`」也算断表（那是缩进代码块）。
#
#   3. **单元格里出现未转义的 `|`**（比如代码块里的 shell 管道
#      `| tr -d '\r'`）→ GFM 按它切列 → 状态列被挤到第二列。
#
# ## 为什么还要跑自检
# ------------------
# 守卫自己全绿**不等于**它真的会红。
# 自检把**真矩阵**拷进临时目录，逐个注入 7 类缺陷（改状态 / 删行 /
# 未转义竖线 / 断行 / 缩进竖线 / 改表头条数 / 原样基线），
# 要求检查器**报红并点名正确的理由** ——
# 只断言「退出了非 0」是不够的（那可能是因为文件读不出来）。
#
# 用法
# ----
#   scripts/check-task-matrix.sh [仓库根目录]
#   环境变量：
#     RO_PYTHON=...   指定 Python 3 解释器
#
# 失败方式
# --------
#   检查器发现结构问题 → [FAIL] + 非 0 退出码。
#   自检没抓满         → 同上（**自检没过说明检查器本身坏了**）。
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/common.sh
. "$SCRIPT_DIR/lib/common.sh"

ROOT="${1:-$RO_REPO_ROOT}"
CHECKER="$ROOT/tools/check_task_matrix.py"
SELFTEST="$ROOT/tools/selftest_task_matrix.py"
MATRIX="$ROOT/docs/plan/phase-1-task-matrix.md"

if [ ! -f "$CHECKER" ]; then
  ro_fail "找不到检查器：tools/check_task_matrix.py"
  exit 1
fi
if [ ! -f "$SELFTEST" ]; then
  ro_fail "找不到检查器自检：tools/selftest_task_matrix.py"
  exit 1
fi
if [ ! -f "$MATRIX" ]; then
  ro_fail "找不到任务矩阵：docs/plan/phase-1-task-matrix.md"
  exit 1
fi

PY="$(ro_need_python)"

# ---- 1. 检查器本身 ----------------------------------------------------------
ro_info "扫描台账：$(ro_rel "$MATRIX")"

set +e
CHECK_OUT="$("$PY" "$CHECKER" --matrix "$MATRIX" 2>&1)"
CHECK_RC=$?
set -e
printf '%s\n' "$CHECK_OUT"

if [ "$CHECK_RC" -ne 0 ]; then
  ro_fail "任务矩阵结构自检未通过（分布行与逐行状态对不上 / 表格断裂 / 列被切歪）"
  exit 1
fi
ro_pass "任务矩阵结构自检通过（47 行 / 分布行逐行一致 / 无表格断裂 / 无未转义竖线）"

# ---- 2. 检查器自检 ----------------------------------------------------------
# 这一步的作用是**证明检查器不是空转**：注入缺陷，它必须抓到并点名理由。
set +e
SELFTEST_OUT="$("$PY" "$SELFTEST" "$ROOT" 2>&1)"
SELFTEST_RC=$?
set -e
printf '%s\n' "$SELFTEST_OUT"

if [ "$SELFTEST_RC" -ne 0 ]; then
  ro_fail "检查器自检未通过 —— 检查器的「全绿」不可信（检查器本身可能坏了）"
  exit 1
fi
ro_pass "检查器自检通过（每条变异都报红并点名理由，且基线不误报）"

ro_pass "任务矩阵结构门禁 + 检查器自检通过"
exit 0
