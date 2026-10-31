#!/usr/bin/env bash
# =============================================================================
# check-shell-portability.sh —— Shell 代码的可移植性门禁 + 守卫自检
#
# ## 它管什么
# ----------
# 「`$VAR` 紧跟一个非 ASCII 字符」这一类写法。
#
# 2026-10-31，release 流水线的 XCFramework 作业在 macOS runner 上红：
#
#     scripts/build-xcframework.sh: line 117: PRODUCT?: unbound variable
#
# 根因是 `echo "...（product=$PRODUCT，类型=$LIB_TYPE）"` —— `$PRODUCT` 后面
# 紧跟一个**全角逗号**，bash 会把那个字符**吃进变量名** → 变量名变成
# `PRODUCT，` → 在 `set -u` 下就是未绑定变量 → 整条脚本当场退出。
#
# ⚠️ **本机抓不到它**：本机是 Git Bash（bash 5.x + MSYS2），
#    那里不会把多字节字符吃进变量名 —— 同一行代码本机跑**全绿**
#    （实测 C / POSIX / en_US.UTF-8 / C.UTF-8 四种 locale 全都正常），
#    只有 macOS runner 上的 bash 会。
#
# → 所以这道门禁**只能**是**静态**的：扫文本。
#    任何「靠本机跑一遍来发现」的检查，在本机都会返回「没问题」。
#
# ## 为什么还要跑自检
# ------------------
# 守卫自己全绿**不等于**它真的会红。一条从没被触发过的检查，
# 和一条根本没有的检查，在结果上长得一模一样。
#
# 自检把守卫亲手拆掉一次（把事故形态注入回去），要求它当场报红**并点名**
# 被注入的文件与片段；同时用一串「必须保持绿」的对照钉住误报边界
# （`${VAR}` / `\$VAR` / `$VAR/` / 注释 / 带引号的 heredoc / Kotlin / PowerShell）。
#
# 用法
# ----
#   scripts/check-shell-portability.sh [仓库根目录]
#   环境变量：
#     RO_PYTHON=...   指定 Python 3 解释器
#
# 失败方式
# --------
#   守卫发现违规 → 打印 [FAIL] 并以非 0 退出码结束。
#   自检没抓满   → 同上（**自检没过说明守卫本身坏了**）。
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/common.sh
. "$SCRIPT_DIR/lib/common.sh"

ROOT="${1:-$RO_REPO_ROOT}"
GUARD="$ROOT/tools/check_shell_portability.py"
SELFTEST="$ROOT/tools/selftest_shell_portability.py"

if [ ! -f "$GUARD" ]; then
  ro_fail "找不到守卫：tools/check_shell_portability.py"
  exit 1
fi
if [ ! -f "$SELFTEST" ]; then
  ro_fail "找不到守卫自检：tools/selftest_shell_portability.py"
  exit 1
fi

PY="$(ro_need_python)"

# ---- 1. 守卫本身 ------------------------------------------------------------
ro_info "扫描仓库：$(ro_rel "$ROOT")"

set +e
GUARD_OUT="$("$PY" "$GUARD" --root "$ROOT" 2>&1)"
GUARD_RC=$?
set -e
printf '%s\n' "$GUARD_OUT"

if [ "$GUARD_RC" -ne 0 ]; then
  ro_fail "Shell 可移植性守卫未通过（存在「\$VAR 紧跟多字节字符」的写法）"
  exit 1
fi
ro_pass "Shell 可移植性守卫通过（没有会被 bash 吃进变量名的写法）"

# ---- 2. 守卫自检 ------------------------------------------------------------
# 这一步的作用是**证明守卫不是空转**：注入缺陷，守卫必须抓到。
# 如果自检抓不满，上面那一步的「全绿」是**没有意义的** ——
# 一个永远返回 0 的守卫也会全绿。
set +e
SELFTEST_OUT="$("$PY" "$SELFTEST" "$ROOT" 2>&1)"
SELFTEST_RC=$?
set -e
printf '%s\n' "$SELFTEST_OUT"

if [ "$SELFTEST_RC" -ne 0 ]; then
  ro_fail "守卫自检未通过 —— 守卫的「全绿」不可信（守卫本身可能坏了）"
  exit 1
fi
ro_pass "守卫自检通过（注入缺陷全部被抓到，且不误报）"

ro_pass "Shell 可移植性门禁 + 守卫自检通过"
exit 0
