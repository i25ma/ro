# shellcheck shell=bash
# ro/scripts/lib/common.sh —— ro/scripts/ 下所有脚本共用的小工具。
#
# 内容仅限：仓库根目录解析、Python 解释器定位、统一的 PASS/FAIL/SKIP 输出助手。
# **不含任何断言逻辑**（断言逻辑一律写在各自的脚本里，便于单独审阅）。
#
# 用法：在脚本里 `set -euo pipefail` 之后 source 本文件：
#     . "$(dirname "${BASH_SOURCE[0]}")/lib/common.sh"

# 目录解析（全部转绝对路径，便于在任意 cwd 下调用）。
RO_LIB_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RO_SCRIPTS_DIR="$(cd "$RO_LIB_DIR/.." && pwd)"
RO_REPO_ROOT="$(cd "$RO_SCRIPTS_DIR/.." && pwd)"

# 让 Python 子进程一律以 UTF-8 输出（Windows 默认走本地代码页，中文会乱码）。
export PYTHONIOENCODING="${PYTHONIOENCODING:-utf-8}"

# 定位 Python 3 解释器：优先 $RO_PYTHON，其次 python3，最后 python。
ro_pick_python() {
  if [ -n "${RO_PYTHON:-}" ]; then
    printf '%s\n' "$RO_PYTHON"
    return 0
  fi
  local candidate
  for candidate in python3 python; do
    if command -v "$candidate" >/dev/null 2>&1; then
      printf '%s\n' "$candidate"
      return 0
    fi
  done
  return 1
}

# 断言类脚本必须真正跑起来才算通过，因此找不到 Python 属于**失败**而不是跳过。
ro_need_python() {
  local py
  if ! py="$(ro_pick_python)"; then
    echo "[FAIL] 找不到 Python 3 解释器（python3 / python）；断言无法执行 = 门禁无法保证" >&2
    return 1
  fi
  printf '%s\n' "$py"
}

# ---- 输出助手 -------------------------------------------------------------

ro_pass() { printf '[PASS] %s\n' "$*"; }
ro_fail() { printf '[FAIL] %s\n' "$*"; }
ro_skip() { printf '[SKIP] %s\n' "$*"; }
ro_note() { printf '[NOTE] %s\n' "$*"; }
ro_info() { printf '[INFO] %s\n' "$*"; }

# 把绝对路径转成相对仓库根的展示路径（找不到就原样返回）。
ro_rel() {
  local p="$1"
  case "$p" in
    "$RO_REPO_ROOT"/*) printf '%s\n' "${p#"$RO_REPO_ROOT"/}" ;;
    *) printf '%s\n' "$p" ;;
  esac
}
