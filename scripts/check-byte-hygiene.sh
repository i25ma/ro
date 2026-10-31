#!/usr/bin/env bash
# =============================================================================
# check-byte-hygiene.sh —— 字节卫生门禁 + 守卫自检
#
# ## 它管什么
# ----------
# 入库内容的**字节级**卫生：编码符号（BOM）、行尾、末尾换行、
# 以及「已跟踪却被 .gitignore 忽略」这种索引漂移。
#
# 为什么它是**硬门禁**而不是「顺手检查一下」：
# 本仓有一条跨平台确定性的硬要求 —— 同一份输入在 Linux / macOS / Windows
# 三个 runner 上必须产出**逐字节相同**的 `plan.bin`。字节级的脏东西
# 会**静默地**破坏它，而且破坏点往往离原因很远：
#
#   · install.sh 带 BOM → `sh` 把 BOM 当命令的一部分
#     → `syntax error near unexpected token`（报错位置在**第 1 行**，
#       而真正的原因是**文件编码**）。
#   · install.ps1 无 BOM → PowerShell 5.1 按**本地代码页**（中文 Windows
#     是 GBK）读 → 中文全乱码 → 语法错误（报错位置在**乱码那一行**）。
#   · CRLF → `set -eu\r` 变成「命令名带 \\r」→ 找不到命令。
#
# ⚠️ 这三条**都不是**「本机跑一遍就能发现」的：
#    Windows 本机的 PowerShell 5.1 恰好就是那个坏环境（所以那条能本地验），
#    但 sh / CI runner 的组合只有真环境能验 → 只能**静态**判。
#
# ## 为什么还要跑自检
# ------------------
# 守卫自己全绿**不等于**它真的会红。一条从没被触发过的检查，
# 和一条根本没有的检查，在结果上长得一模一样。
#
# 自检对每条规则各造一个**假仓库树**，要求守卫当场报红**并点名**正确的
# 理由；同时用一串「必须保持绿」的对照钉住误报边界
# （`.cmd` 的 CRLF 是 `.gitattributes` 声明的 / 二进制文件该被跳过 /
# 空文件没有行尾可言 / `install.ps1` 的**一个** BOM 是合法的）。
#
# 另外还钉死一条最容易出的错：**空仓库必须报红**。
# 「扫了 0 个文件」的守卫返回 0，看起来和「全部检查通过」完全一样。
#
# 用法
# ----
#   scripts/check-byte-hygiene.sh [仓库根目录]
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
GUARD="$ROOT/tools/check_byte_hygiene.py"
SELFTEST="$ROOT/tools/selftest_byte_hygiene.py"

if [ ! -f "$GUARD" ]; then
  ro_fail "找不到守卫：tools/check_byte_hygiene.py"
  exit 1
fi
if [ ! -f "$SELFTEST" ]; then
  ro_fail "找不到守卫自检：tools/selftest_byte_hygiene.py"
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
  ro_fail "字节卫生守卫未通过（存在编码 / 行尾 / 末尾换行 / 索引漂移问题）"
  exit 1
fi
ro_pass "字节卫生守卫通过（编码 / 行尾 / 末尾换行 / 索引一致性）"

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
ro_pass "守卫自检通过（每条规则都验证过会红，且不误报）"

ro_pass "字节卫生门禁 + 守卫自检通过"
exit 0
