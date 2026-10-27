#!/usr/bin/env bash
# =============================================================================
# C ABI 四方对账（Swift 导出 ↔ C 头 ↔ Unity 头 ↔ Unity 转发层）。
#
# 为什么需要它
# ------------
# 本机的开发机是 Windows —— **没有 `swiftc`**。也就是说，Swift 侧的
# `@_cdecl` 导出与 C 头 **逐字一致** 这件事，本地 **根本无法验证**。
#
# 而它一旦不一致，后果是 **静默** 的：
#
#   * 少一个符号 → 链接期才发现（还算好）；
#   * 参数类型不一致（`int32_t` 写成 `int64_t`）→ **链接期完全发现不了**，
#     真机上读到的是 **错位的参数**（掩码错、句柄错），
#     表现为「动作莫名全部被跳过」这种 **极难定位** 的行为。
#
# 这个脚本把四个地方 **交叉核对** 一遍：
#
#   ① Swift 侧 `core/swift/Sources/RoCoreC/*.swift` 的 `@_cdecl` 导出；
#   ② `core/swift/include/ro_core.h`（**唯一声明真源**）；
#   ③ `core/bindings/unity/Plugins/iOS/ro_core.h` 必须与 ② **逐字节相同**；
#   ④ `core/bindings/unity/Plugins/iOS/RoUnityBridge.mm` 的转发映射：
#      每个 `ro_core_*` 都得被用到，且 `.mm` 里调用的 `ro_core_*` 必须真实存在。
#
# 判定逻辑在 `core/swift/tools/check_c_abi.py`，本脚本只做编排。
#
# 它 **不能** 替代编译器：Swift 代码 **能否编译**、C 头 **能否被 C/C++ 编译**，
# 仍然只有 CI（macOS runner 上的 `swift build` / `swift test`）能闭合。
#
# 用法
# ----
#   scripts/check-c-abi.sh [仓库根目录]
#   默认仓库根 = 本脚本所在目录的上一级。
#   环境变量：
#     RO_PYTHON=...   指定 Python 3 解释器
#
# 失败方式
# --------
#   四方不一致 / 解析失败 / 缺文件 → 打印 [FAIL] 并以非 0 退出码结束。
#
#   ⚠️ 这里 **不** SKIP：与 `check-telemetry-wire.sh` 不同，
#   **缺文件 = 门禁失效 = 失败**。ABI 对账一旦「因为文件不在就跳过」，
#   它就再也拦不住任何东西了。
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/common.sh
. "$SCRIPT_DIR/lib/common.sh"

ROOT="${1:-$RO_REPO_ROOT}"
CHECKER="$ROOT/core/swift/tools/check_c_abi.py"

SWIFT_DIR="$ROOT/core/swift/Sources/RoCoreC"
HEADER="$ROOT/core/swift/include/ro_core.h"
UNITY_HEADER="$ROOT/core/bindings/unity/Plugins/iOS/ro_core.h"
UNITY_BRIDGE="$ROOT/core/bindings/unity/Plugins/iOS/RoUnityBridge.mm"
SPEC_FILE="$ROOT/spec/core-abi.md"

if [ ! -f "$CHECKER" ]; then
  ro_fail "对账脚本不存在：$CHECKER"
  exit 1
fi

# 缺任何一方 = 门禁失效 → 失败（**不** SKIP）。
MISSING=""
for f in "$HEADER" "$UNITY_HEADER" "$UNITY_BRIDGE" "$SPEC_FILE"; do
  if [ ! -f "$f" ]; then
    MISSING="$MISSING $(ro_rel "$f")"
  fi
done
if [ ! -d "$SWIFT_DIR" ]; then
  MISSING="$MISSING $(ro_rel "$SWIFT_DIR")/"
fi
if [ -n "$MISSING" ]; then
  ro_fail "缺少被检查的文件：$MISSING"
  exit 1
fi

PY="$(ro_need_python)"

printf '\n--- C ABI 四方对账 ---\n'
set +e
"$PY" "$CHECKER" --root "$ROOT"
RC=$?
set -e

if [ "$RC" -ne 0 ]; then
  ro_fail "C ABI 四方对账不一致（Swift 导出 ↔ C 头 ↔ Unity 头 ↔ Unity 转发层）"
  exit 1
fi

ro_pass "C ABI 四方对账通过（Swift 导出 ↔ C 头 ↔ Unity 头 ↔ Unity 转发层）"
exit 0
