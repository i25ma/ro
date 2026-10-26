#!/usr/bin/env bash
# =============================================================================
# 遥测线格式三方对账（规范 ↔ Kotlin ↔ Swift）。
#
# 为什么需要它
# ------------
# `spec/telemetry-spec.md` §3 的字段字典是 **合同**：它规定每个字段的 **类型**。
# 两端客户端按它写，服务端按它收——三方对不上，后果不是「看起来不一样」：
#
#   * 服务端把 `trigger` / `reason` 解进 **Go 的 string 字段**；
#   * Go 的 `encoding/json` **不会**把 JSON 数字解进 string 字段，
#     会报 `cannot unmarshal number into Go struct field ... of type string`；
#   * 于是 **整条事件（乃至整批）被拒收**——iOS 的遥测在服务端一条都进不去，
#     而客户端 **看不到任何错误**（它以为发出去了）。
#
# 这类缺陷靠人 review 抓不住：Android 一直是对的，iOS 一直是对的（各自自洽），
# 只有「把两端的载荷放到一起对着规范看」才会暴露。
#
# 服务端那一侧（Go）由私有仓的 `spec_consistency_test.go` 对同一份公开规范校验，
# 于是形成完整链条：**规范 ↔ Kotlin ↔ 规范 ↔ Go** 与 **规范 ↔ Swift**。
#
# 本脚本只做编排，判定逻辑在 `scripts/lib/telemetry_wire.py`。
#
# 用法
# ----
#   scripts/check-telemetry-wire.sh [仓库根目录]
#   默认仓库根 = 本脚本所在目录的上一级。
#   环境变量：
#     RO_PYTHON=...   指定 Python 3 解释器
#
# 失败方式
# --------
#   三方不一致 → 打印 [FAIL] 并以非 0 退出码结束。
#   缺少被检查的源码文件 → 打印 [SKIP] 并以 0 退出（端尚未接入时不算失败）。
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/common.sh
. "$SCRIPT_DIR/lib/common.sh"

ROOT="${1:-$RO_REPO_ROOT}"
CHECKER="$SCRIPT_DIR/lib/telemetry_wire.py"

SPEC_FILE="$ROOT/spec/telemetry-spec.md"
KOTLIN_FILE="$ROOT/core/kotlin/src/main/kotlin/com/ro/core/telemetry/TelemetryEvent.kt"
SWIFT_FILE="$ROOT/core/swift/Sources/RoTelemetry/RoTelemetry.swift"
SWIFT_TYPES_FILE="$ROOT/core/swift/Sources/RoTelemetry/TelemetryTypes.swift"

if [ ! -f "$CHECKER" ]; then
  ro_fail "对账脚本不存在：$CHECKER"
  exit 1
fi

# 三方里有任何一方不在（例如该端尚未接入），就跳过而不是误判失败。
MISSING=""
for f in "$SPEC_FILE" "$KOTLIN_FILE" "$SWIFT_FILE" "$SWIFT_TYPES_FILE"; do
  if [ ! -f "$f" ]; then
    MISSING="$MISSING $(ro_rel "$f")"
  fi
done
if [ -n "$MISSING" ]; then
  ro_skip "缺少被检查的源文件：$MISSING"
  exit 0
fi

PY="$(ro_need_python)"

printf '\n--- 遥测线格式三方对账 ---\n'
set +e
"$PY" "$CHECKER" wire --root "$ROOT"
RC=$?
set -e

if [ "$RC" -ne 0 ]; then
  ro_fail "遥测线格式三方对账不一致（规范 ↔ Kotlin ↔ Swift）"
  exit 1
fi

ro_pass "遥测线格式三方对账通过（规范 ↔ Kotlin ↔ Swift）"
exit 0
