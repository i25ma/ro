#!/usr/bin/env bash
# =============================================================================
# check-adapters-conformance.sh —— RO 适配器层（Kotlin）门禁
#
# ## 它闭合六件事
# ------------------
#   ⓪  CI 接线：断言 `ci.yml` 与 `scripts/run-all.sh` 里**各恰好一处**调用了它。
#   ①  结构对账（**六方**，逐个点名差集）：
#         磁盘上的适配器模块目录
#       ↔ `settings.gradle.kts` 的 `include`
#       ↔ `RoAdapterRegistry.registeredAdapterIds`
#       ↔ 注册表 `create()` 的 `when` 映射
#       ↔ `spec/adapter-enum.json`
#       ↔ conformance 的被测清单
#   ②  每个适配器模块都声明了 `mainClass`（否则它的 `roTest` 被 SKIPPED → 空转）。
#   ③  conformance 套件**真跑**，且**真的跑出了检查项**（空转不算通过）。
#   ④  适配器全量测试**真跑**，且**每个适配器模块都有真跑过的用例**。
#   ⑤  变异自检：注入缺陷 → 上面每一轮都必须报红**并点名正确的理由**。
#
# ## 为什么这道门禁之前不存在（而这是个真缺口）
# ----------------------------------------------
# 本仓曾有 **32 道门禁，一道也没有**指向 `ro/adapters/` ——
# 第 5 个适配器（`ro-adapter-crashlytics-android`）建出来之后，
# 它在 CI 里**完全没有任何保护**：改坏了没人拦、单测烂了没人知道。
#
# ## 为什么结构对账不能省（Kotlin 单测证不了的那几条）
# --------------------------------------------------
# conformance 的 Kotlin 单测守住了「注册表 == 被测清单」，但它**读不到**
# `settings.gradle.kts`，也**看不见**磁盘上的目录：
#
#   · **模块目录存在、却没被 `include`** → gradle 根本不编译它 →
#     它不在注册表里 → 客户按 `spec/adapter-enum.json` 配了它 →
#     宿主报 `adapter_not_found` → **适配器静默缺席**。
#   · **注册表的 `when` 多了一个分支、而 `registeredAdapterIds` 没有** →
#     `create(id)` 能返回适配器，但注册表说「没注册」→ **两份清单漂了**。
#   · **适配器模块没声明 `mainClass`** → 它的 `roTest` 被 `SKIPPED` →
#     **一个用例都没跑**，而 `roTestAll` 照样 BUILD SUCCESSFUL。
#
# 这三条都是「**各写各的、看着都齐整**」的漂移 —— 必须机械守住。
#
# ## ⚠️ 为什么「空转」要单独判
# --------------------------
# `gradle roTestAll` 退出码 0 **不等于**它跑了测试：
#   · 某个模块没声明 `mainClass` → 它的 `roTest` 被 `SKIPPED` → 一个用例都没跑；
#   · 套件里的用例被删空 → `通过 0 / 失败 0` → 也是绿的。
# → 所以这一层**必须从输出里把真实用例数算出来**，且逐模块断言 > 0。
#
# ## ⚠️ gradle 输出不是 UTF-8
# ---------------------------
# Windows 上 gradle 把子进程输出**重编码成控制台代码页**（GBK），Linux 上是 UTF-8。
# → 判定器**逐行容错解码**（UTF-8 → GBK → 替换字符），复用
#   `scripts/lib/summary.py` 的 `decode_line`（**唯一真源**）。
#
# 用法
# ----
#   scripts/check-adapters-conformance.sh [仓库根目录]
#
# 环境变量：
#   RO_PYTHON=...           指定 Python 3 解释器
#   RO_ADAPTERS_REQUIRED=1  缺 Gradle 时算**失败**而不是跳过（CI 用）
#   RO_ADAPTERS_SELFTEST=0  不跑变异自检（自检内部用，防无限递归）
#
# 失败方式
# --------
#   任一环节失败 → 打印 [FAIL] 并以非 0 退出码结束。
#   本机没有 Gradle → 该环节 [SKIP]，并点名由 CI 的 adapters 作业闭合。
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/common.sh
. "$SCRIPT_DIR/lib/common.sh"

ROOT="${1:-$RO_REPO_ROOT}"
ADAPTERS_DIR="$ROOT/adapters"
CHECKER="$ROOT/tools/check_adapters_conformance.py"
SELFTEST="$ROOT/tools/selftest_adapters_conformance.py"

if [ ! -d "$ROOT" ]; then
  ro_fail "仓库根目录不存在: $ROOT"
  exit 1
fi
if [ ! -d "$ADAPTERS_DIR" ]; then
  ro_fail "找不到适配器层目录: $ADAPTERS_DIR"
  exit 1
fi
if [ ! -f "$CHECKER" ]; then
  ro_fail "找不到门禁检查器: tools/check_adapters_conformance.py"
  exit 1
fi

PY="$(ro_need_python)"

# 路径转换：Windows 上的 Git Bash（MSYS）给出的路径形如 /d/workspace/...，
# 但 Windows 版 Python / Gradle **不认**这种形式 —— 它们只认 D:\workspace\...。
to_native_path() {
  if command -v cygpath >/dev/null 2>&1; then
    cygpath -w "$1"
  else
    printf '%s' "$1"
  fi
}

PY_ROOT="$(to_native_path "$ROOT")"
PY_CHECKER="$(to_native_path "$CHECKER")"
PY_SELFTEST="$(to_native_path "$SELFTEST")"

# ---- ⓪ CI 接线断言（放最前面：坏接线要**快速**失败，别白烧一次构建）---------
ro_info "CI 接线断言（ci.yml 与 scripts/run-all.sh 各恰好一处） ..."
set +e
"$PY" -X utf8 "$PY_CHECKER" wiring --root "$PY_ROOT"
WIRING_RC=$?
set -e
if [ "$WIRING_RC" -ne 0 ]; then
  ro_fail "CI 接线断言失败 —— 这道门禁没接进流水线（它的价值有一半在 CI）"
  exit 1
fi
ro_pass "CI 接线断言通过"

# ---- ① ② 结构对账 + mainClass 检查 -----------------------------------------
ro_info "结构对账（六方）+ 每个适配器模块的 mainClass 检查 ..."
set +e
"$PY" -X utf8 "$PY_CHECKER" layout --root "$PY_ROOT"
LAYOUT_RC=$?
set -e
if [ "$LAYOUT_RC" -ne 0 ]; then
  ro_fail "结构对账失败 —— 模块目录 / include / 注册表 / 枚举表 / 被测清单对不上"
  exit 1
fi
ro_pass "结构对账通过"

# ---- ③④ 真跑适配器层全量测试 ------------------------------------------------
#
# 走仓库自带的转发脚本（它负责挑 JDK 17 与 Gradle）——
# **不要**在这里自己拼 gradle 命令行：那份「挑工具链」的逻辑只该有一处。
#
# ⚠️ **POSIX 上必须经 `sh` 调用，不能直接执行** ——
#    仓里的 `.sh` 一律是 **100644**（**没有可执行位**：`git add` 不会补 +x），
#    直接执行在 ubuntu / macOS runner 上就是一句 `Permission denied`（退出码 126）
#    → 这一格必挂，而失败形态是「权限」，看着像「环境没配好」，真因是执行位。
#    Windows 的 `.cmd` 不受执行位影响，照旧直接执行。
case "$(uname -s 2>/dev/null || echo unknown)" in
  MINGW* | MSYS* | CYGWIN* | Windows_NT)
    GRADLE_WRAPPER="$ADAPTERS_DIR/gradlew.cmd"
    GRADLE_RUN=""
    ;;
  *)
    GRADLE_WRAPPER="$ADAPTERS_DIR/gradlew.sh"
    GRADLE_RUN="sh"
    ;;
esac
if [ ! -f "$GRADLE_WRAPPER" ]; then
  ro_fail "找不到 gradle 转发脚本: $(ro_rel "$GRADLE_WRAPPER")"
  exit 1
fi

TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT
GRADLE_LOG="$TMP_DIR/gradle.log"

ro_info "跑适配器层全量测试（gradle roTestAll：conformance 套件 + 全部适配器单测） ..."
ro_note "wrapper: $(ro_rel "$GRADLE_WRAPPER")"
set +e
$GRADLE_RUN "$GRADLE_WRAPPER" --project-dir "$(to_native_path "$ADAPTERS_DIR")" \
  --no-daemon --console=plain roTestAll >"$GRADLE_LOG" 2>&1
GRADLE_RC=$?
set -e

if [ "$GRADLE_RC" -ne 0 ]; then
  # ⚠️ **「本机没有 Gradle」与「构建真的坏了」必须分开** ——
  #    前者是环境限制（SKIP，由 CI 闭合），后者是缺陷（FAIL）。
  #    区分靠转发脚本打的那行 **ASCII** 标记（中文会走本地代码页，不能用来匹配）。
  if grep -q '\[RO-GRADLE-MISSING\]' "$GRADLE_LOG"; then
    if [ "${RO_ADAPTERS_REQUIRED:-0}" = "1" ]; then
      ro_fail "本机没有可用的 Gradle —— CI 必须有（这一环不能跳过）"
      exit 1
    fi
    ro_skip "适配器层门禁跳过：本机没有可用的 Gradle"
    ro_note "这一环由 CI 的 **adapters** 作业闭合（它会 setup-java 17 + setup-gradle）"
    exit 0
  fi
  ro_fail "适配器层 gradle 构建 / 测试失败（退出码 ${GRADLE_RC}）"
  ro_note "日志末尾（容错解码）："
  set +e
  "$PY" -X utf8 "$PY_CHECKER" dump --root "$PY_ROOT" --file "$(to_native_path "$GRADLE_LOG")" --tail 60
  set -e
  exit 1
fi

ro_info "判定 gradle 输出（空转 / 漏跑 / 扫描违例） ..."
set +e
"$PY" -X utf8 "$PY_CHECKER" report --root "$PY_ROOT" --file "$(to_native_path "$GRADLE_LOG")"
REPORT_RC=$?
set -e
if [ "$REPORT_RC" -ne 0 ]; then
  ro_fail "gradle 输出判定不通过 —— 套件没真跑 / 有模块漏跑 / 扫描有违例"
  exit 1
fi
ro_pass "gradle 输出判定通过（套件真跑 + 每个适配器模块都有用例）"

# ---- ⑤ 变异自检：证明上面那些断言 **真的会红** --------------------------------
#
# ⚠️ 本自检调的是**判定器**（不调门禁脚本本身）→ 不会无限递归。
#    但仍留一道哨兵，防「哨兵失效 → 无限套娃」。
if [ "${RO_ADAPTERS_SELFTEST:-1}" != "1" ]; then
  ro_note "自检内部再调用门禁的那一层，递归到此为止（哨兵 RO_ADAPTERS_SELFTEST=0）"
  exit 0
fi
if [ ! -f "$SELFTEST" ]; then
  ro_fail "门禁自检脚本不存在：$(ro_rel "$SELFTEST")"
  exit 1
fi

printf '\n--- 适配器层门禁自检（变异验证）---\n'
set +e
"$PY" -X utf8 "$PY_SELFTEST" "$PY_ROOT"
SELFTEST_RC=$?
set -e
if [ "$SELFTEST_RC" -ne 0 ]; then
  ro_fail "适配器层门禁自检未通过 —— 上面那次「全绿」不可信"
  exit 1
fi
ro_pass "适配器层门禁自检通过（每条变异都验证过会红，且不误报）"

exit 0
