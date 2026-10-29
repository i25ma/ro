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
# 本脚本做 **三轮**对账：
#
#   ① `wire`    —— **字段字典**（§3）的逐字段类型对账；
#   ② `catalog` —— **事件目录**（§2，8 个封闭事件）、**severity**、
#                  **传输分级**（§6.1 的 P0/P1/P2）、**reason 枚举**（§2.2）、
#                  以及 reason 的 **数值 ↔ 名称恒等映射**（core-abi §4.3）的对账。
#   ③ `carriers`—— **逐事件携带者矩阵**（§2 的「必填字段 / 可选字段」两列
#                  ↔ 两端声明 ↔ 两端 **实际写入点**）的对账。
#
# ② 存在的理由：事件目录是 **封闭集合**，而服务端只认规范里的 8 个。
# 端上多一个 `ro.login.state`，服务端会 **整条拒收**，客户端 **看不到错误**，
# 而此前 **没有任何门禁** 会发现这件事（字段字典没变，字段类型对账照样全绿）。
#
# ③ 存在的理由：前两轮对的是「**有哪些字段**」与「**有哪些事件**」，
# 但规范 §2 还有第三维——「**每个事件能带哪些字段**」。
# 那一维最容易悄悄分叉：
#   * `variant_id` 只在 4 个事件上可选，Kotlin 曾在 **所有** 事件上无条件写；
#   * `platform` 曾只有 `ro.session.start` 一个携带者，于是 init 事件到服务端时
#     **一条会话上下文都不带**（而 `ro.session.start` 是 P2，还 **没有生产调用点**）；
#   * 字段字典 33 个、事件目录 8 个，两份实现 **各自自洽**，
#     但「事件 × 字段」的 **矩阵**没人对过账。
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
KOTLIN_CLIENT_FILE="$ROOT/core/kotlin/src/main/kotlin/com/ro/core/telemetry/TelemetryClient.kt"
SWIFT_FILE="$ROOT/core/swift/Sources/RoTelemetry/RoTelemetry.swift"
SWIFT_TYPES_FILE="$ROOT/core/swift/Sources/RoTelemetry/TelemetryTypes.swift"

if [ ! -f "$CHECKER" ]; then
  ro_fail "对账脚本不存在：$CHECKER"
  exit 1
fi

# 三方里有任何一方不在（例如该端尚未接入），就跳过而不是误判失败。
MISSING=""
for f in "$SPEC_FILE" "$KOTLIN_FILE" "$KOTLIN_CLIENT_FILE" "$SWIFT_FILE" "$SWIFT_TYPES_FILE"; do
  if [ ! -f "$f" ]; then
    MISSING="$MISSING $(ro_rel "$f")"
  fi
done
if [ -n "$MISSING" ]; then
  ro_skip "缺少被检查的源文件：$MISSING"
  exit 0
fi

PY="$(ro_need_python)"

FAILED=0

run_round() {
  local sub="$1"
  local title="$2"
  printf '\n--- %s ---\n' "$title"
  local rc
  set +e
  "$PY" "$CHECKER" "$sub" --root "$ROOT"
  rc=$?
  set -e
  if [ "$rc" -ne 0 ]; then
    ro_fail "$title 不一致"
    FAILED=1
  else
    ro_pass "$title 通过"
  fi
}

run_round "wire" "遥测线格式三方对账（字段字典）"
run_round "catalog" "遥测闭集三方对账（事件目录 / severity / 传输分级 / reason）"
run_round "carriers" "遥测逐事件携带者对账（规范 §2 ↔ 声明 ↔ 实际写入点）"

if [ "$FAILED" -ne 0 ]; then
  exit 1
fi
exit 0
