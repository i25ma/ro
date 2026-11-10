#!/usr/bin/env bash
# =============================================================================
# check-gate-manifest.sh —— 门禁清单 ↔ 实际执行顺序 对账门禁 + 检查器自检
#
# ## 它管什么
# ----------
# `scripts/run-all.sh` 的头部有一份「脚本清单」——那是**人怎么知道
# 门禁总线会跑什么、什么顺序跑**的唯一入口。
#
# 2026-11-10 实测发现：这份清单**已经和脚本里的实际执行顺序脱节**
# （头部写 `perf-gate` 是第 13 项，实际是第 21 项；条件执行的
# `check-determinism` 在头部被排在中间）。
# 而同期台账里还有 10 处**写死的门禁编号**，其中大半是错的 ——
# 两类缺陷的共同点：**它们都是「只有人会发现」的东西**。
#
# 这道门禁挡六类漂移：
#
#   ① 清单与 `run_one` 调用**逐条对账**（顺序 / 数量 / 条件项）；
#   ② 清单里的每个脚本**必须真的存在**；
#   ③ 清单里**不许有重复登记**；
#   ④ 仓里每个门禁脚本（`check-*.sh` / `assert-*.sh` / `perf-gate.sh`）
#      **必须登记在清单里**（写好了却没接进总线 = 一次都不会跑）；
#   ⑤ 清单里的**序号必须等于它的位置**（新增一道门禁后面全部 +1，
#      手写编号必然漂）；
#   ⑥ **文档里不许把门禁编号写死** —— 同一行里既有门禁脚本名、
#      又有「第 N 项」→ 报红（编号必须由**脚本名**推导）。
#
# ## 为什么还要跑自检
# ------------------
# 守卫自己全绿**不等于**它真的会红。
# 自检把真仓库拷进暂存目录，逐个注入 13 类漂移（顺序对调 / 少登记 /
# 多跑 / 序号错 / 脚本不存在 / 重复登记 / 没登记 / 条件项挪段 /
# 格式坏 / 标记缺失 / 文档写死编号 + 1 条必须放行的对照），
# 要求检查器**报红、只红一条、并点名正确的理由**。
#
# 用法
# ----
#   scripts/check-gate-manifest.sh [仓库根目录]
#   环境变量：
#     RO_PYTHON=...   指定 Python 3 解释器
#
# 失败方式
# --------
#   检查器发现漂移 → [FAIL] + 非 0 退出码。
#   自检没抓满     → 同上（**自检没过说明检查器本身坏了**）。
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/common.sh
. "$SCRIPT_DIR/lib/common.sh"

ROOT="${1:-$RO_REPO_ROOT}"
CHECKER="$ROOT/tools/check_gate_manifest.py"
SELFTEST="$ROOT/tools/selftest_gate_manifest.py"

if [ ! -f "$CHECKER" ]; then
  ro_fail "找不到检查器：tools/check_gate_manifest.py"
  exit 1
fi
if [ ! -f "$SELFTEST" ]; then
  ro_fail "找不到检查器自检：tools/selftest_gate_manifest.py"
  exit 1
fi

PY="$(ro_need_python)"

# ---- 1. 检查器本身 ----------------------------------------------------------
ro_info "对账门禁清单：scripts/run-all.sh 头部 ↔ run_one 实际调用"

set +e
CHECK_OUT="$("$PY" "$CHECKER" --root "$ROOT" 2>&1)"
CHECK_RC=$?
set -e
printf '%s\n' "$CHECK_OUT"

if [ "$CHECK_RC" -ne 0 ]; then
  ro_fail "门禁清单与实际执行顺序对不上（清单漂了 / 编号写死 / 有门禁没登记）"
  exit 1
fi
ro_pass "门禁清单 ↔ 实际执行顺序对账通过（顺序 / 存在性 / 重复 / 登记 / 序号 / 文档）"

# ---- 2. 检查器自检 ----------------------------------------------------------
# 这一步的作用是**证明检查器不是空转**：注入漂移，它必须抓到并点名理由。
set +e
SELFTEST_OUT="$("$PY" "$SELFTEST" "$ROOT" 2>&1)"
SELFTEST_RC=$?
set -e
printf '%s\n' "$SELFTEST_OUT"

if [ "$SELFTEST_RC" -ne 0 ]; then
  ro_fail "检查器自检未通过 —— 检查器的「全绿」不可信（检查器本身可能坏了）"
  exit 1
fi
ro_pass "检查器自检通过（每条漂移都报红且只红一条，基线不误报）"

ro_pass "门禁清单对账门禁 + 检查器自检通过"
exit 0
