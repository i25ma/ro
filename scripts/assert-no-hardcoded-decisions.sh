#!/usr/bin/env bash
# =============================================================================
# 断言 ②（主计划 §2.7.2）：开源仓的**端上产物与规范表**中**无硬编码的经验判断**。
#
# 为什么需要它
# ------------
# ADR-007 规则 1：端上只能有「机制」，不能有「我们的判断」。
# 经验判断（初始化耗时、建议触发时机、地区风险、成熟度评分）是真正的商业资产，
# 只能留在闭源服务端；一旦写进 `spec/`（会被 `ro-cli init` 带进客户 YAML → 进包体）
# 或写进 `core/`（直接进端上二进制），就等于把判断编进了端上。
#
# 用法
# ----
#   scripts/assert-no-hardcoded-decisions.sh [仓库根目录]
#   默认仓库根 = 本脚本所在目录的上一级。
#   环境变量：
#     RO_PYTHON=...   指定 Python 3 解释器
#
# 判定内容
# --------
#   ②-A `spec/*.json` 里不得出现经验判断类字段名（递归检查所有层级的 key）：
#       init_cost / suggested_trigger / regional_risk / maturity_score /
#       priority_hint，以及 init_cost* / suggested_* / regional_* / maturity_* /
#       recommend* / judgement_* / judgment_* 等前缀形式。
#       （只检查**字段名**；`$comment` 之类的说明文字里提到这些名字不算违规。）
#   ②-B `core/` 与 `adapters/` 的源码里不得出现**按 SDK 排期**的硬编码决策：
#       · 对具体 SDK 做控制流分支（`when ("appsflyer")` / `case "max":` /
#         `"appsflyer" ->` / `sdk_id == 0` / `when (sdkId) { 0 -> }` /
#         `switch sdkId { case 0: }` 之类）；
#       · 一张「若干 SDK 名 + priority/trigger 等排期参数」并存的硬编码表；
#       · 空集合不算通过：枚举表读不出 SDK 标识、或一个源码文件都没扫到 → 报红。
#
# 自检（证明上面的断言真的会红）
# ----------------------------
#   两段检查全绿后，脚本会调用 `tools/selftest_assert_no_hardcoded_decisions.py`：
#   它把门禁与扫描器拷进临时树，逐条注入缺陷（②-A 字段名 / ②-B 分支与表 /
#   空转 / SDK 枚举表不可用），要求门禁**报红、只红一条、并点名正确理由**；
#   另含负向对照（`$comment` 提到禁用词、字符串字面量里的 `sdk_id == 0` 等不许误报）。
#
#   ⚠️ 自检内部会再调用本门禁 → 用环境变量哨兵 `RO_HARDCODED_SELFTEST=0`
#      断开回边（否则无限递归）；`RO_HARDCODED_SELFTEST_DEPTH` 是深度守卫，
#      哨兵万一被摘掉会当场报红而不是无声套娃。
#
# 失败方式
# --------
#   任一硬性检查失败 → 打印 [FAIL] 并以非 0 退出码结束。
#   自检未通过       → 同上（**自检没过说明扫描器本身坏了**）。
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

SPEC_DIR="$ROOT/spec"
CORE_DIR="$ROOT/core"
ADAPTERS_DIR="$ROOT/adapters"
SDK_ENUM="$SPEC_DIR/sdk-enum.json"

FAILED=0

# ---------------------------------------------------------------------------
# ②-A：spec/*.json 的字段名检查
# ---------------------------------------------------------------------------
if [ ! -d "$SPEC_DIR" ]; then
  ro_fail "断言 ②-A 失败：spec/ 目录不存在（${SPEC_DIR}）"
  FAILED=1
else
  TMP="$(mktemp)"
  trap 'rm -f "$TMP"' EXIT
  set +e
  "$PY" "$RO_LIB_DIR/specscan.py" forbidden-keys --root "$SPEC_DIR" >"$TMP" 2>&1
  KEYS_RC=$?
  set -e
  cat "$TMP"
  if [ "$KEYS_RC" -ne 0 ]; then
    ro_fail "断言 ②-A 失败：spec/ 中出现经验判断类字段名"
    FAILED=1
  else
    ro_pass "断言 ②-A 通过：spec/ 只含结构事实与枚举，无经验判断字段"
  fi
fi

# ---------------------------------------------------------------------------
# ②-B：core/ 与 adapters/ 的源码扫描
# ---------------------------------------------------------------------------
if [ ! -d "$CORE_DIR" ] && [ ! -d "$ADAPTERS_DIR" ]; then
  ro_skip "断言 ②-B 跳过：core/ 与 adapters/ 尚未建立（端上实现由另一条工作流交付）"
  ro_note "目录出现后本检查会自动生效：禁止按 SDK 硬编码排期决策"
elif [ ! -f "$SDK_ENUM" ]; then
  ro_fail "断言 ②-B 失败：缺少 spec/sdk-enum.json，无法识别已知 SDK 标识"
  FAILED=1
else
  TMP2="$(mktemp)"
  trap 'rm -f "$TMP2"' EXIT
  set +e
  "$PY" "$RO_LIB_DIR/specscan.py" source-decisions \
    --core "$CORE_DIR" --adapters "$ADAPTERS_DIR" --sdk-enum "$SDK_ENUM" >"$TMP2" 2>&1
  SRC_RC=$?
  set -e
  cat "$TMP2"
  if [ "$SRC_RC" -ne 0 ]; then
    ro_fail "断言 ②-B 失败：core/ 或 adapters/ 中出现按 SDK 硬编码的排期决策（或 SDK 枚举表不可用 / 空扫描）"
    FAILED=1
  else
    ro_pass "断言 ②-B 通过：core/ 与 adapters/ 中无按 SDK 硬编码的排期决策"
  fi
fi

if [ "$FAILED" -ne 0 ]; then
  exit 1
fi

# ---------------------------------------------------------------------------
# 断言 ② 的变异自检：证明上面那些断言 **真的会红**
# ---------------------------------------------------------------------------
#
# ⚠️ **必须用哨兵断开回边**：门禁 → 自检 → 门禁 → … 不加哨兵就是无限递归
#    （症状是临时树里报「找不到自检脚本」，看着像路径传错了）。
#    自检调用门禁时设 `RO_HARDCODED_SELFTEST=0`；本门禁见到它就不再调自检。
# ⚠️ 哨兵判断必须排在「文件存在」检查**之前**；深度守卫排在文件检查之前，
#    这样哨兵被摘掉时给出的是「递归进入第二层」而不是误导性的「脚本不存在」。
SELFTEST="$ROOT/tools/selftest_assert_no_hardcoded_decisions.py"
if [ "${RO_HARDCODED_SELFTEST:-1}" != "1" ]; then
  ro_note "自检内部再调用门禁的那一层，递归到此为止（哨兵 RO_HARDCODED_SELFTEST=0）"
  exit 0
fi
if [ "${RO_HARDCODED_SELFTEST_DEPTH:-0}" -ge 1 ]; then
  ro_fail "递归进入第二层 —— 哨兵 RO_HARDCODED_SELFTEST 失效（门禁自身的缺陷）"
  exit 1
fi
if [ ! -f "$SELFTEST" ]; then
  ro_fail "断言 ② 自检脚本不存在：tools/selftest_assert_no_hardcoded_decisions.py"
  exit 1
fi

printf '\n--- 断言 ② 变异自检（证明每条规则真的会红）---\n'
set +e
RO_HARDCODED_SELFTEST_DEPTH=1 "$PY" -X utf8 "$SELFTEST" "$ROOT"
SELFTEST_RC=$?
set -e
if [ "$SELFTEST_RC" -ne 0 ]; then
  ro_fail "断言 ② 自检未通过 —— 上面「通过」不可信（扫描器本身可能坏了）"
  exit 1
fi
ro_pass "断言 ② 自检通过（变异全部命中、负向对照不误报）"

exit 0
