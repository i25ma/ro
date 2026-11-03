#!/usr/bin/env bash
# =============================================================================
# check-swift-build.sh —— Swift 包的**编译 + 全量测试**门禁 + 判定器自检
#
# ## 它管什么
# ----------
# 把 `core/swift` 整个包**编译一遍**、并把**全部测试**跑一遍。
#
# ## 为什么需要它（本机现在有 Swift 工具链了）
# ----------------------------------------------
# 本仓的本地门禁**只跑选中的几个 Swift 测试**：
#   · `check-golden.sh` 的 golden runner
#   · `check-event-id.sh` 的 `EventIdVectorTests`（4 个）
# 其余 ~170 个测试**只有 CI 会跑** → 一处 Swift 回归在本地**看不见**，
# 要等推送之后由 CI 报出来。
#
# ⚠️ **而每一次推送都会触发流水线 → CI 额度。**
#    把全量 Swift 测试搬到本地，就是在**烧额度之前**把它拦住。
#
# `scripts/check-swift-static.sh` 的文件头曾写着「本项目的开发机是 Windows ——
# 没有 `swiftc`」—— **那句话现在过时了**（本机已装 Swift 6.4.1），
# 而且那道门禁自己就承认：「它**不能**替代编译器」。
# → 这道门禁就是那个缺口。
#
# ## 最要紧的一条：断言「真的跑了测试」
# -----------------------------------
# `swift test` 的**退出码 0 不等于它跑了测试**。
# 本仓用的是 **XCTest**，而输出末尾是 **swift-testing** 框架的行：
#
#     √ Test run with 0 tests in 0 suites passed after 0.001 seconds.
#
# 那是 swift-testing 那一套**找不到用例**（它不是 XCTest 的总数）。
# 只看最后一行、或只看退出码，就会得出「0 个测试也通过」的空转结论。
# → 判定器从 XCTest 的 `Executed N tests` 行取真实数字，
#   并且 **> 0** 才算通过；两个独立算法（聚合行 / 逐条用例行）必须**相等**。
#
# ## 为什么还要跑自检
# ------------------
# 守卫自己全绿**不等于**它真的会红。
# 自检造四个**极小的假 SwiftPM 包**，逐个要求判定器给出正确判定**并点名理由**：
# 正常包（绿）/ 语法错误（红·编译失败）/ **一个测试都没有**（红·空转）/ 断言失败（红）。
# 第三个是核心 —— 一个「0 个测试也算通过」的判定器，等于没有判定器。
#
# 另有三条 **CI 接线**用例：判定器会断言 `ci.yml` 里**恰好一处**调用了这道门禁
# （接两处 = 可能有一处没接在 swift 作业上；只写在注释里 = 根本没接）。
# 这三条**不需要 Swift 工具链** → 本机没装 Swift 时它们照样跑。
#
# ## 「CI 必须真的接上」也是一条断言
# -----------------------------------
# 这道门禁的价值有两半：① 本地跑全量（省 CI 额度）；② CI 跑**同样的**断言。
# 后一半靠 `ci.yml` 里那一行接线 —— 而**接线断了没人会注意到**（门禁照样全绿）。
# → 所以接线本身必须由判定器机械断言，且被自检覆盖。
#
# 用法
# ----
#   scripts/check-swift-build.sh [仓库根目录]
#   环境变量：
#     RO_PYTHON=...       指定 Python 3 解释器
#     RO_SWIFT=...        指定 swift 可执行文件（不给就在 PATH 与常见安装位置里找）
#     RO_SWIFT_REQUIRED=1 没有 Swift 工具链时算**失败**而不是跳过（CI 用）
#
# 失败方式
# --------
#   编译 / 测试失败 / CI 接线断了 → [FAIL] + 非 0 退出码。
#   本机没有 Swift 工具链 → [SKIP] + 退出码 0（**环境限制**，点名说明）；
#   CI 上（RO_SWIFT_REQUIRED=1）则按**失败**处理 —— runner 没装 Swift 不是环境限制。
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/common.sh
. "$SCRIPT_DIR/lib/common.sh"

ROOT="${1:-$RO_REPO_ROOT}"
CHECKER="$ROOT/tools/check_swift_build.py"
SELFTEST="$ROOT/tools/selftest_swift_build.py"
PACKAGE="$ROOT/core/swift"

if [ ! -f "$CHECKER" ]; then
  ro_fail "找不到判定器：tools/check_swift_build.py"
  exit 1
fi
if [ ! -f "$SELFTEST" ]; then
  ro_fail "找不到判定器自检：tools/selftest_swift_build.py"
  exit 1
fi
if [ ! -f "$PACKAGE/Package.swift" ]; then
  ro_skip "找不到 SwiftPM 包：$PACKAGE/Package.swift"
  exit 0
fi

PY="$(ro_need_python)"

# ---- 1. 判定器本身 ----------------------------------------------------------
ro_info "扫描仓库：$(ro_rel "$ROOT")"

set +e
CHECK_OUT="$("$PY" "$CHECKER" --package "$PACKAGE" --repo-root "$ROOT" 2>&1)"
CHECK_RC=$?
set -e
printf '%s\n' "$CHECK_OUT"

case "$CHECK_RC" in
  0)
    ro_pass "Swift 包编译 + 全量测试通过"
    ;;
  3)
    # 退出码 3 = 本机没有 Swift 工具链 = **环境限制**，不是缺陷。
    # 静默跳过 = 没有门禁 → 必须点名说明。
    #
    # ⚠️ 但 CI 里不一样：**runner 没装 Swift 是 runner 的问题**，不是环境限制
    #    → `RO_SWIFT_REQUIRED=1` 时把它算成**失败**（否则这一格会「假绿」）。
    if [ "${RO_SWIFT_REQUIRED:-0}" = "1" ]; then
      ro_fail "Swift 编译 + 全量测试：CI runner 上没有 Swift 工具链 —— 这一层**必须**在 CI 里跑"
      exit 1
    fi
    ro_skip "Swift 编译 + 全量测试：本机没有 Swift 工具链 → 这一层无法在本机验证"
    ro_note "这一层由 CI 的 swift 作业闭合（ubuntu / macOS runner 自带 Swift 工具链）"
    ;;
  *)
    ro_fail "Swift 包编译或测试未通过"
    exit 1
    ;;
esac

# ---- 2. 判定器自检 ----------------------------------------------------------
# 这一步的作用是**证明判定器不是空转**：注入缺陷，它必须抓到并点名。
# 如果自检抓不满，上面那一步的「全绿」是**没有意义的** ——
# 一个永远返回 0 的判定器也会全绿。
set +e
SELFTEST_OUT="$("$PY" "$SELFTEST" "$ROOT" 2>&1)"
SELFTEST_RC=$?
set -e
printf '%s\n' "$SELFTEST_OUT"

if [ "$SELFTEST_RC" -ne 0 ]; then
  ro_fail "判定器自检未通过 —— 判定器的「全绿」不可信（判定器本身可能坏了）"
  exit 1
fi
# ⚠️ **别把「跳过了」说成「验证过了」**。
#    本机没有 Swift 工具链时，四条编译路径用例是**没跑**的 ——
#    这时候说「四条路径都判对」就是撒谎，而撒谎的门禁比没有门禁更坏。
if printf '%s\n' "$SELFTEST_OUT" | grep -q '^\[SKIP\]'; then
  ro_pass "判定器自检通过（**有路径因本机无 Swift 工具链而未验证** —— 详见上方）"
else
  ro_pass "判定器自检通过（每条路径都判对，且接线断言不误报）"
fi

ro_pass "Swift 编译 + 全量测试门禁 + 判定器自检通过"
exit 0
