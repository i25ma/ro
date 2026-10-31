#!/usr/bin/env bash
# =============================================================================
# 规范一致性检查：冻结的契约与实现/spec 是否对得上。
#
# 为什么需要它
# ------------
# 规范是「合同」，实现是「履约」。两者一旦漂移，CI 会绿但客户拿到的行为是错的。
# 本脚本把最容易漂移的几处钉死：
#   ① 12 个构建期错误码（E001..E012）是**冻结契约**：代码里改了、规范里没改，
#      或者反过来，诊断输出就会和文档对不上；
#   ② SDK / adapter 编号是**只增不改不复用**的契约：编号错位会让所有历史 plan.bin 静默失效；
#   ③ `golden/core/vectors.json` 是跨端行为契约：自身必须自洽，
#      否则它锁不住任何东西。
#
# 用法
# ----
#   scripts/check-spec-consistency.sh [仓库根目录]
#   默认仓库根 = 本脚本所在目录的上一级。
#   环境变量：
#     RO_PYTHON=...   指定 Python 3 解释器
#
# 判定内容
# --------
#   S-1 crates/ro-build/src/error.rs 的错误码集合 == E001..E012（完整且连续）
#   S-2 spec/orchestrator.schema.json 与 spec/plan-format.md（若存在）引用的错误码
#       与实现完全一致；两者都没引用时只提示、跳过集合比对（规范未内嵌错误码）
#   S-3 spec/sdk-enum.json：sdk_id 唯一、落在 [0, max_sdk_id]、max_sdk_id ≤ 31
#   S-4 spec/adapter-enum.json：adapter_id 唯一、落在 [0, max_adapter_id]，
#       且每个 adapter 指向的 sdk_id 在 sdk-enum 中存在
#   S-5 golden/core/vectors.json：entry_count == entries.length；
#       每个 entry 的 sdk_id 存在于枚举表；deps_mask 的每个置位 bit 指向存在的 sdk_id；
#       trigger ∈ [0,3]、action ∈ [0,3]、reason ∈ [0,11]、event ∈ [0,4]
#   S-6 熔断阈值：spec/core-abi.md §5.6 的 T-1 / T-2 数值
#       == Kotlin / Swift 两端实现里的常量（**四处全等**）
#
# 失败方式
# --------
#   任一检查失败 → 打印 [FAIL] 并以非 0 退出码结束。
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/common.sh
. "$SCRIPT_DIR/lib/common.sh"

ROOT="${1:-$RO_REPO_ROOT}"

if [ ! -d "$ROOT" ]; then
  ro_fail "仓库根目录不存在: $ROOT"
  exit 1
fi

PY="$(ro_need_python)"

FAILED=0

# ---------------------------------------------------------------------------
# S-1 ~ S-4：错误码 + 枚举表
# ---------------------------------------------------------------------------
TMP_ENUMS="$(mktemp)"
trap 'rm -f "$TMP_ENUMS"' EXIT
set +e
"$PY" "$RO_LIB_DIR/specscan.py" enums --root "$ROOT" >"$TMP_ENUMS" 2>&1
ENUMS_RC=$?
set -e
cat "$TMP_ENUMS"
if [ "$ENUMS_RC" -ne 0 ]; then
  ro_fail "S-1~S-4 失败：错误码或枚举表一致性不满足"
  FAILED=1
else
  ro_pass "S-1~S-4 通过：错误码冻结表与 SDK / adapter 枚举表一致"
fi

# ---------------------------------------------------------------------------
# S-5：golden/core/vectors.json 自洽性
# ---------------------------------------------------------------------------
VECTORS="$ROOT/golden/core/vectors.json"
if [ ! -f "$VECTORS" ]; then
  ro_fail "S-5 失败：golden 向量文件不存在（${VECTORS}）"
  FAILED=1
else
  TMP_VEC="$(mktemp)"
  trap 'rm -f "$TMP_ENUMS" "$TMP_VEC"' EXIT
  set +e
  "$PY" "$RO_LIB_DIR/specscan.py" vectors \
    --vectors "$VECTORS" \
    --sdk-enum "$ROOT/spec/sdk-enum.json" >"$TMP_VEC" 2>&1
  VEC_RC=$?
  set -e
  cat "$TMP_VEC"
  if [ "$VEC_RC" -ne 0 ]; then
    ro_fail "S-5 失败：golden/core/vectors.json 自身不自洽"
    FAILED=1
  else
    ro_pass "S-5 通过：golden/core/vectors.json 自洽"
  fi
fi

# ---------------------------------------------------------------------------
# S-6：熔断阈值（规范 §5.6 ↔ Kotlin ↔ Swift）
# ---------------------------------------------------------------------------
# 为什么需要它：规范把两个阈值写死成 3，两端实现各写一个常量——
# **三处各写各的**，而「都是 3」这件事此前没有任何检查保证。
# 阈值漂移的后果是「规范说 3 次熔断，端上 2 次就熔断」，客户按规范验证必然失败。
TMP_THRESH="$(mktemp)"
trap 'rm -f "$TMP_ENUMS" "$TMP_VEC" "$TMP_THRESH"' EXIT
set +e
"$PY" "$RO_LIB_DIR/specscan.py" thresholds --root "$ROOT" >"$TMP_THRESH" 2>&1
THRESH_RC=$?
set -e
cat "$TMP_THRESH"
if [ "$THRESH_RC" -ne 0 ]; then
  ro_fail "S-6 失败：熔断阈值与规范 §5.6 不一致"
  FAILED=1
else
  ro_pass "S-6 通过：熔断阈值（规范 §5.6 ↔ Kotlin ↔ Swift）一致"
fi

if [ "$FAILED" -ne 0 ]; then
  exit 1
fi
exit 0
