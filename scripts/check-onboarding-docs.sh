#!/usr/bin/env bash
# =============================================================================
# check-onboarding-docs.sh —— 客户接入文档 ↔ 实现 对账门禁（主计划 T5.3）
#
# ## 它管什么
# ----------
# 接入文档是**唯一会离开这个仓**的产物：客户照着它写代码、照着它接 CI，
# **照抄错的代价由客户承担**，而本仓没有任何编译期手段能发现「文档写错了」。
#
# 2026-11-06 照着 `docs/onboarding/` **逐条真跑实测**，当场抓到 7 类缺陷，
# 其中 5 类是「照抄必失败」：
#
#   1. `ro-cli bypass-scan path/to/your/project` —— CLI 只认 `--path <PATH>`；
#   2. `com.ro:ro-core-android:1.0.0` 等 5 个 Gradle 坐标 **仓里根本不存在**；
#   3. `.product(name: "ROOrchestrator", package: "ro")` —— product 名与包名都错；
#   4. `https://github.com/<org>/ro.git` —— 占位符没替换；
#   5. Unity §1.2 要求放的 **AAR / XCFramework 至今没有任何流水线产出**。
#
# 这 5 类缺陷有一个共同点：**它们全都不会让本仓的任何一道门禁变红**。
# 文档里的坐标、product 名、命令行，**没有一个字进入编译期或运行期** ——
# 所以「文档看起来对」与「文档真的对」在结果上长得一模一样。
#
# 这道门禁把其中**可机械判定**的部分变成硬断言（8 项）：
#
#   C1 `ro-cli` 调用语法   —— 真源 = `crates/ro-cli/src/*.rs` 的 clap 声明
#   C2 SwiftPM product      —— 真源 = `core/swift/Package.swift`
#   C3 Gradle 坐标          —— 真源 = `core/kotlin` 与 `adapters` 的 Gradle 构建
#   C4 仓库地址             —— 真源 = `release-targets.json` 的 `install.repo`
#   C5 符号引用             —— 真源 = `core/bindings/unity/Runtime/**/*.cs` 等实现
#   C6 相对链接             —— 真源 = 仓内文件系统
#   C7 URL 占位符           —— `<org>` 这类没替换的占位符
#   C8 iOS 发布件状态陈述   —— 真源 = `release/README.md` 的**发布史**
#                              （「那条作业没跑过」与发布史矛盾 → 判红）
#
# **每一个真源都是从实现里现读的**，没有一处写死清单。
#
# ⚠️ **它替代不了「真人实测」**：它能证明「文档引用的东西都存在、写法对得上实现」，
# 但证不了「客户照着能在 1 小时内接完」——那件事要真客户 + 真机。
# 它能做的是：**把「照抄必失败」的那一类缺陷，从「靠人记得检查」变成「必然报红」**。
#
# ## 为什么还要跑自检
# ------------------
# 守卫自己全绿**不等于**它真的会红。
# 自检把**真文档**拷进临时树，逐个注入上面那几类缺陷，
# 要求检查器**报红、点名正确的理由、并且只红一条**。
#
# 用法
# ----
#   scripts/check-onboarding-docs.sh [仓库根目录]
#   环境变量：
#     RO_PYTHON=...   指定 Python 3 解释器
#
# 失败方式
# --------
#   文档与实现对不上 → [FAIL] + 非 0 退出码。
#   自检没抓满         → 同上（**自检没过说明检查器本身坏了**）。
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/common.sh
. "$SCRIPT_DIR/lib/common.sh"

ROOT="${1:-$RO_REPO_ROOT}"
CHECKER="$ROOT/tools/check_onboarding_docs.py"
SELFTEST="$ROOT/tools/selftest_onboarding_docs.py"

MISSING=""
for f in "$CHECKER" "$SELFTEST" \
         "$ROOT/docs/onboarding/quickstart-5min.md" \
         "$ROOT/docs/onboarding/unity.md" \
         "$ROOT/docs/onboarding/README.md" \
         "$ROOT/docs/client-profiles.md" \
         "$ROOT/core/bindings/unity/README.md" \
         "$ROOT/core/bindings/unity/Plugins/README.md" \
         "$ROOT/crates/ro-cli/src/main.rs" \
         "$ROOT/core/swift/Package.swift" \
         "$ROOT/release-targets.json"; do
  if [ ! -f "$f" ]; then
    MISSING="$MISSING $(ro_rel "$f")"
  fi
done

if [ -n "$MISSING" ]; then
  ro_skip "客户接入文档对账跳过：缺少被检查的文件：$MISSING"
  ro_note "这不是「通过」——是 **没有对象可查**；这些文件必须齐全"
  exit 0
fi

PY="$(ro_need_python)"

ro_info "对账客户接入文档 ↔ 实现（ro-cli 语法 / SPM product / Gradle 坐标 / 仓库地址 / 符号 / 链接 / 占位符 / iOS 发布件状态）"

# ---- 1. 文档 ↔ 实现对账 ------------------------------------------------------
set +e
CHECK_OUT="$("$PY" "$CHECKER" --root "$ROOT" 2>&1)"
CHECK_RC=$?
set -e
printf '%s\n' "$CHECK_OUT"

if [ "$CHECK_RC" -ne 0 ]; then
  ro_fail "客户接入文档与实现对不上（照抄会失败的那一类缺陷）"
  exit 1
fi
ro_pass "客户接入文档 ↔ 实现对账通过（8 项检查）"

# ---- 2. 检查器自检 -----------------------------------------------------------
# 这一步的作用是**证明 1 不是空转**：注入缺陷，它必须抓到并点名理由。
set +e
SELFTEST_OUT="$("$PY" "$SELFTEST" "$ROOT" 2>&1)"
SELFTEST_RC=$?
set -e
printf '%s\n' "$SELFTEST_OUT"

if [ "$SELFTEST_RC" -ne 0 ]; then
  ro_fail "检查器自检未通过 —— 上面的「全绿」不可信（检查器本身可能坏了）"
  exit 1
fi
ro_pass "检查器自检通过（每条变异都报红、点名理由，且只红一条）"

ro_pass "客户接入文档对账 + 检查器自检通过"
exit 0
