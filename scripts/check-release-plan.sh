#!/usr/bin/env bash
# =============================================================================
# check-release-plan.sh —— 发布计划门禁
#
# ## 它管什么
# ------------
# 每个**发布产物**的**渠道归属**与**环境需求**（工具链 / runner / 归档 / 谁发布 /
# 谁验签），声明在 `release-targets.json`；这个脚本核对那份声明与
# `.github/workflows/release.yml` 一致，并断言三组不变量：
#
#   1. **某一类产物的构建环境不得成为其它产物发布的前置条件。**
#      翻译成人话：**Windows 的 ro-cli 不需要 Xcode**，macOS 的 XCFramework
#      也不需要 MSVC。判据是「发布 job 所在 runner 的能力」——
#      不是「这个产物自己需要什么」。
#
#   2. **同类产物的处理逻辑必须逐项一致。**
#      翻译成人话：**Windows 与 Linux 的支持必须一致** —— 同样的构建步骤、
#      归档格式、签名参数、发布与验签路径；差别只在「哪台机器、什么 target」。
#
#   3. **Apple 专属工具链只允许出现在 apple 渠道。**
#      翻译成人话：**macOS 仅仅针对 Apple 渠道** —— Xcode / SwiftPM / ditto
#      是 Apple 渠道的特权，不得外溢到通用渠道。
#
# ## 为什么需要它
# --------------
# 曾经 `collect` job 写着 `needs: [build, xcframework]` 且没有 `if`。
# 后果是 macOS 上 Xcode 一坏，**Windows 的 CLI 产物也发不出去** ——
# Windows 机器上根本没装 Xcode，却要替它操心。
#
# 这类耦合**不会自己暴露**：workflow 平时跑得好好的，直到某天
# macOS runner 的 Xcode 升级了、或者 Apple 改了签名规则。
# 同样地，「Windows 归档走 python zip」「Windows 产物从不被验签」这类
# **平台间不一致**也不会自己暴露 —— 它们不报错，只是悄悄不同。
#
# 所以它必须由一道机械守卫盯着 —— 而且守卫自己要被变异验证过
# （把 `if` 删掉、把归档改回按 OS 分叉、把 Windows 从验签矩阵里删掉，
# 每一个都必须当场报红）。
#
# ## 本门禁**不需要**任何平台工具链
# ----------------------------------
# 它只读两个文本文件（JSON + YAML），因此可以在**任何**平台跑 ——
# 包括 Windows 开发机。**Xcode 之类的要求只属于「构建」，不属于「检查」。**
#
# 退出码：0 = 通过；1 = 失败。
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/common.sh
. "$SCRIPT_DIR/lib/common.sh"

ROOT="${1:-$RO_REPO_ROOT}"
PY="$(ro_need_python)"

PLAN="$ROOT/release-targets.json"
if [ ! -f "$PLAN" ]; then
  ro_fail "找不到发布计划声明：release-targets.json"
  exit 1
fi

if ! "$PY" "$ROOT/tools/check_release_plan.py" --root "$ROOT"; then
  ro_fail "发布计划与 release.yml 不一致，或产物之间的处理逻辑 / 环境依赖出了问题"
  exit 1
fi
ro_pass "发布计划门禁通过"

exit 0
