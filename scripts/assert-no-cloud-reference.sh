#!/usr/bin/env bash
# =============================================================================
# 断言 ③（主计划 §2.7.2）：开源仓 `ro` 的源码树中**无任何对闭源私有仓的引用**。
#
# 为什么需要它
# ------------
# 依赖方向是单向且不可协商的：闭源仓只读引用本仓的 spec/ golden/ fixtures/，
# 本仓**永不**引用闭源仓。断言 ③ 把这条纪律从「靠人 review」变成「构建必然失败」，
# 也正是 `ro-cli upload` 能够安全地留在开源 CLI 里的前提。
#
# 用法
# ----
#   scripts/assert-no-cloud-reference.sh [仓库根目录]
#   默认仓库根 = 本脚本所在目录的上一级。
#   环境变量：
#     RO_SCAN_MODE=refs|strict   默认 refs
#        refs   —— 代码/配置里出现私有仓名 → 失败；Markdown 散文里的「纯提及」→ 仅告警
#        strict —— 任何文件里的任何出现都算失败
#     RO_PYTHON=...                     指定 Python 3 解释器
#
# 判定内容
# --------
#   ③-A 私有仓名（连字符 / 下划线 / 驼峰等各种书写形式）出现在
#       **代码与配置文件**里 → FAIL
#   ③-B 私有仓名以 **URL** 形式出现（任何文件类型）→ FAIL
#   ③-C 私有仓名在 Markdown 散文里被**纯提及** → 仅告警（不阻断）
#   ③-D UPPER_SNAKE 写法（服务端地址 / 令牌从环境变量来，是公开约定的正常形态）
#       → 仅告警
#
# 关于「散文纯提及」
# ----------------
# 本仓根目录的 README / CONTRIBUTING 以及 docs/adr/ 会以散文形式陈述
# 「本仓永不引用闭源仓」这条纪律，散文提及**不构成依赖**，因此默认模式只告警并列出。
# 需要完全严格时用 RO_SCAN_MODE=strict（此时散文提及也判 FAIL）。
#
# 失败方式
# --------
#   任一硬性检查失败 → 打印 [FAIL] 并以非 0 退出码结束（CI 即阻断合并）。
#
# 自身实现约定
# ------------
#   本脚本**不允许**出现私有仓名的连字符写法（否则会被自己扫出来），
#   因此统一用 shell 的字符串拼接（"ro""-cloud"）在运行时构造该名字。
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/common.sh
. "$SCRIPT_DIR/lib/common.sh"

ROOT="${1:-$RO_REPO_ROOT}"
MODE="${RO_SCAN_MODE:-refs}"

if [ ! -d "$ROOT" ]; then
  ro_fail "仓库根目录不存在: $ROOT"
  exit 1
fi

PY="$(ro_need_python)"

# 运行时拼接私有仓名，避免该字面量出现在本仓任何文件里。
PRIVATE_REPO_NAME="ro""-cloud"

TMP_OUT="$(mktemp)"
trap 'rm -f "$TMP_OUT"' EXIT

set +e
"$PY" "$RO_LIB_DIR/cloudscan.py" scan \
  --root "$ROOT" \
  --name "$PRIVATE_REPO_NAME" \
  --mode "$MODE" >"$TMP_OUT" 2>&1
SCAN_RC=$?
set -e

cat "$TMP_OUT"

HARD_COUNT="$(grep -c '^HIT' "$TMP_OUT" || true)"
ADVISORY_COUNT="$(grep -c '^ADVISORY' "$TMP_OUT" || true)"

if [ "$SCAN_RC" -eq 2 ]; then
  ro_fail "断言 ③ 失败：扫描器自身执行出错（退出码 2），无法判定"
  exit 1
fi

if [ "$SCAN_RC" -ne 0 ] || [ "$HARD_COUNT" -gt 0 ]; then
  ro_fail "断言 ③ 失败：开源仓中发现 $HARD_COUNT 处对私有仓的引用（mode=${MODE}）"
  ro_note "修复指引：删除对私有仓的 import / URL / 路径 / schema 标识符；服务端地址一律从配置或环境变量读取"
  exit 1
fi

ro_pass "断言 ③ 通过：开源仓中无对私有仓的引用（mode=${MODE}，告警 ${ADVISORY_COUNT} 处）"
if [ "$ADVISORY_COUNT" -gt 0 ]; then
  ro_note "存在 $ADVISORY_COUNT 处 Markdown 散文纯提及（不构成依赖）；"
  ro_note "若要完全禁止，用 RO_SCAN_MODE=strict 运行本脚本"
fi
exit 0
