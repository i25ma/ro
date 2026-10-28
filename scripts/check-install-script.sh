#!/usr/bin/env bash
# =============================================================================
# check-install-script.sh —— 在线安装器门禁
#
# ## 它管什么
# ------------
# `install.sh`（POSIX 入口）与 `install.ps1`（Windows 原生入口）是**对外分发**的
# 东西 —— 客户拿到它们，装的是自己的机器。所以它必须被机械地守着：
#
#   1. **两份入口 ≡ 声明**：平台表与 `release-targets.json` 的 `platform_map`
#      双向集合相等；两份入口彼此相等。改一份忘另一份 → Windows 用户
#      下到不存在的包。
#
#   2. **校验不许降级**：SHA-256 校验是**硬失败**。清单拿不到、清单里查不到
#      这个归档 —— 都必须直接失败，绝不「拿不到就靠 TLS 蒙混过关」。
#      那种退化不报错，只是让用户拿到**没验过来源的二进制**。
#
#   3. **平台处理不分叉**：两个入口只用一种归档格式（.tar.gz）。
#      这正是发布计划那轮刚消灭掉的毛病（Windows 走 zip、Linux 走 tar）。
#
#   4. **不得依赖客户机器上不一定有的东西**：不依赖 jq、不读 stdin
#      （`curl | sh` 时 stdin 是管道，read 会挂住）、不要求 sudo。
#
#   5. **端到端**：对着**本机 mock Release** 真的跑一遍
#      「下载 → 校验 → 解压 → 原子安装 → 幂等」，并验证
#      「归档被篡改」与「清单缺失」两种情况**必须失败**。
#
# ## 它**验不了**什么
# --------------------
# 真实的 TLS、真实的 GitHub 行为、真实产物的字节。
# 在线安装是本项目**第一个真正依赖外部世界**的功能 ——
# **本门禁全绿不等于「能从网上装上」**，那要等远端与第一次 tag。
#
# ## 为什么需要它
# --------------
# 这道门禁上线当天就抓到了两个真 bug：
#   · 平台表**忘了赋值** —— `sh -n` 抓不到（裸行是合法 shell 语法），
#     是端到端测试抓到的；
#   · 平台键用**下划线**拼、表里用**连字符** —— 门禁只比表内容比不出来，
#     也是端到端测试抓到的。
#
# 退出码：0 = 通过；1 = 失败。
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/common.sh
. "$SCRIPT_DIR/lib/common.sh"

ROOT="${1:-$RO_REPO_ROOT}"
PY="$(ro_need_python)"

for f in install.sh install.ps1 release-targets.json; do
    if [ ! -f "$ROOT/$f" ]; then
        ro_fail "找不到 $f"
        exit 1
    fi
done

if ! "$PY" "$ROOT/tools/check_install_script.py" --root "$ROOT"; then
    ro_fail "两份安装入口与 release-targets.json 不一致，或校验被降级了"
    exit 1
fi

# 端到端：对着本机 mock Release 跑完整安装链
if ! bash "$SCRIPT_DIR/test-install-e2e.sh" "$ROOT"; then
    ro_fail "在线安装器端到端测试失败"
    exit 1
fi

ro_pass "在线安装器门禁通过"

exit 0
