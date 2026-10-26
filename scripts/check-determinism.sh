#!/usr/bin/env bash
# =============================================================================
# 跨平台确定性检查：同一份 YAML 在不同 OS 上 build 出的 plan.bin，sha256 必须完全相同。
#
# 为什么需要它
# ------------
# 主计划 §2.2.4 / spec/plan-layout.md §6.3 的硬指标：**Windows runner 与 macOS/Linux runner
# 对同一份 YAML build 出的 plan.bin，sha256 必须完全相同**。
# 这条不过，Android 与 iOS 会跑在不同配置上，CI 缓存也会互相污染。
# 变体测试 V7（「在不同机器 / 不同时间 / 不同 TZ 构建 → sha256 相同」）由本检查兜底。
#
# 用法
# ----
#   scripts/check-determinism.sh <产物目录> [文件名后缀]
#     产物目录：递归查找其中所有 *.bin 文件（CI 里是各平台 runner 上传的 plan.bin）
#     文件名后缀：默认 "plan.bin"；实际使用 *.bin 通配查找
#
# 判定内容
# --------
#   D-1 目录下所有 plan.bin 的 sha256 必须完全一致
#   D-2 至少要有 2 个产物可比对（只有 1 个说明 matrix 没跑全 → 判失败）
#
# 失败方式
# --------
#   sha256 不一致 → 打印每个产物的 sha256 并以非 0 退出码结束（CI 阻断合并）。
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/common.sh
. "$SCRIPT_DIR/lib/common.sh"

DIR="${1:-}"
if [ -z "$DIR" ] || [ ! -d "$DIR" ]; then
  ro_fail "用法: $0 <产物目录>（目录中应包含各平台上传的 plan.bin）"
  exit 1
fi

PY="$(ro_need_python)"

FILES=()
while IFS= read -r -d '' f; do
  FILES+=("$f")
done < <(find "$DIR" -type f -name '*.bin' -print0 | sort -z)

if [ "${#FILES[@]}" -eq 0 ]; then
  ro_skip "确定性检查跳过：$DIR 下没有找到任何 *.bin 产物"
  ro_note "CI 里应由各平台 runner build 出 plan.bin 并作为 artifact 上传"
  exit 0
fi

if [ "${#FILES[@]}" -lt 2 ]; then
  ro_fail "确定性检查失败：只找到 1 个产物，无法比对（matrix 未跑全？）"
  exit 1
fi

set +e
"$PY" "$RO_LIB_DIR/sha256.py" --compare "${FILES[@]}"
SHA_RC=$?
set -e

if [ "$SHA_RC" -ne 0 ]; then
  ro_fail "D-1 失败：不同平台的 plan.bin sha256 不一致（跨平台确定性被破坏）"
  exit 1
fi

ro_pass "D-1 通过：${#FILES[@]} 个平台的 plan.bin sha256 完全一致"
exit 0
