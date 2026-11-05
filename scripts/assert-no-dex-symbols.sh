#!/usr/bin/env bash
# =============================================================================
# 断言 ①（主计划 §2.7.2）：开源仓 `ro` 的产物中**无任何 DEX / Mach-O 解析符号**。
#
# 为什么需要它
# ------------
# ADR-006 规定：开源二进制里**物理上不存在** DEX 解析器，字节码级扫描能力
# 只允许存在于闭源服务端。断言 ① 把「能力边界」从口头承诺变成可机器判定的约束，
# 也保证了 `ro-cli bypass-scan` 永远只是**源码文本级**工具。
#
# 用法
# ----
#   scripts/assert-no-dex-symbols.sh [仓库根目录]
#   默认仓库根 = 本脚本所在目录的上一级。
#   环境变量：
#     RO_PYTHON=...            指定 Python 3 解释器
#     RO_CLI_BIN=path[:path]   显式指定已构建的 ro-cli 产物（冒号分隔）。
#                               用于 cargo 的 target-dir 不在仓库内时
#                               （例如全局 CARGO_TARGET_DIR）。
#     CARGO_TARGET_DIR=...     cargo 的 target 目录；脚本会自动在其中找产物。
#     RO_NATIVE_SCAN_EXTRA_EXCLUDE=dir1,dir2
#                                额外排除的目录名（冒号/逗号分隔），默认空。
#                                例：fixtures/bytecode 用于存放自建合成 APK/IPA 的场景。
#
# 判定内容
# --------
#   ①-A 源码树里没有 DEX / Mach-O / ELF / Windows PE / Java class 等原生二进制
#       （按**文件头魔数**判定，不依赖 `file` 命令，三平台行为一致）
#   ①-B 源码树里没有禁止的打包产物：*.so *.aar *.apk *.ipa *.dylib *.a
#       以及 .framework / .xcframework 目录
#   ①-C 已构建的产物二进制（如 target/release/ro-cli）里没有 DEX / Mach-O
#       **解析器符号**（DexFile / ClassDefItem / MachoHeader / LC_SEGMENT 等）
#   ①-D 排除表（magic.py 的 DEFAULT_EXCLUDE_DIRS / DEFAULT_EXCLUDE_PATHS）
#       盖住了各 `.gitignore` 声明的**全部产物目录**
#       —— 否则 ①-A 会因为**本机构建产物**而假红（新加一类工具链就会踩到）
#
# 排除目录
# --------
#   **默认排除表在 `scripts/lib/magic.py`**（`DEFAULT_EXCLUDE_DIRS` /
#   `DEFAULT_EXCLUDE_PATHS`）—— 那是**唯一真源**，本脚本不再自己抄一份
#   （抄一份就会漂移：曾经把 `.venv` / `venv` / Unity 的 `Library` 全丢掉了）。
#   默认包含：.git/ target/ build/ node_modules/ .gradle/ .build/ DerivedData/
#   dist/ tmp/ .idea/ .vscode/ __pycache__/ .venv/ venv/ .mypy_cache/ .pytest_cache/
#   以及 gradle/wrapper/ 与 Unity 的 Library/ Temp/ Logs/ UserSettings/。
#
#   本脚本只负责**追加**额外排除项（`RO_NATIVE_SCAN_EXTRA_EXCLUDE`）。
#
#   ⚠️ **排除表会漂移，而漂移的方向是「假红」不是「漏扫」** ——
#      排除表是手写的，「哪些目录是产物」的真源是各 `.gitignore`；
#      两者一脱节（比如新引入 .NET 的 `bin/` `obj/`），
#      任何人跑一次构建就会让 ①-A 报红，而那个红指向的其实是**构建产物**。
#      → 断言 ①-D 就是为此存在的：**排除表没跟上，①-D 先报出来**，
#        而不是让人去「修一个不存在的缺陷」。
#
# 失败方式
# --------
#   任一硬性检查失败 → 打印 [FAIL] 并以非 0 退出码结束。
#   ①-A / ①-B 是硬性检查：源码树里出现原生二进制即失败，不存在「跳过」分支
#   （否则门禁形同虚设）。
#   ①-C 需要**已构建的产物**才有意义；找不到产物时跳过并提示如何构建——
#   这不是「无法判定就放过」，而是「这一项此刻没有可检查的对象」。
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

EXTRA_EXCLUDE="${RO_NATIVE_SCAN_EXTRA_EXCLUDE:-}"
if [ -n "$EXTRA_EXCLUDE" ]; then
  EXTRA_EXCLUDE="$(printf '%s' "$EXTRA_EXCLUDE" | tr ':' ',')"
fi

FAILED=0

# ---------------------------------------------------------------------------
# ①-D：排除表必须覆盖各 .gitignore 声明的产物目录
# ---------------------------------------------------------------------------
# ⚠️ **放在 ①-A 之前**：①-A 扫的就是「排除后的树」。
#    若排除表没跟上（新加一类工具链的产物目录），
#    ①-A 的红指向的是**构建产物**而不是源码违规 —— 那是**假红**，
#    最坏的结果是让人去「修一个不存在的缺陷」。
#    → 先判排除表，①-A 的红才可信。
set +e
"$PY" "$RO_LIB_DIR/magic.py" excludes --root "$ROOT"
EXCL_RC=$?
set -e
if [ "$EXCL_RC" -ne 0 ]; then
  ro_fail "断言 ①-D 失败：排除表未覆盖 .gitignore 声明的产物目录（上面的 MISSING 行 = 缺什么；STALE-EXEMPT 行 = 哪条豁免已失效）"
  FAILED=1
else
  ro_pass "断言 ①-D 通过：排除表覆盖了所有 .gitignore 产物目录"
fi

# ---------------------------------------------------------------------------
# ①-A / ①-B：源码树扫描
# ---------------------------------------------------------------------------
TMP_MAGIC="$(mktemp)"
TMP_EXT="$(mktemp)"
trap 'rm -f "$TMP_MAGIC" "$TMP_EXT"' EXIT

# ⚠️ **用 `--exclude-*-extra`（追加），不要用 `--exclude-*`（覆盖）**。
#    覆盖会把 `magic.py` 默认表里**已经有的**项丢掉
#    （`.venv` / `venv` / `.mypy_cache` / `.pytest_cache` / Unity 的 `Library` …）
#    —— 那些同样是**构建产物**目录。
#    → 默认表在 `scripts/lib/magic.py`，**那是唯一真源**。
set +e
"$PY" "$RO_LIB_DIR/magic.py" scan --root "$ROOT" \
  --exclude-dir-extra "$EXTRA_EXCLUDE" >"$TMP_MAGIC" 2>&1
MAGIC_RC=$?
"$PY" "$RO_LIB_DIR/magic.py" ext --root "$ROOT" \
  --exclude-dir-extra "$EXTRA_EXCLUDE" >"$TMP_EXT" 2>&1
EXT_RC=$?
set -e

if [ "$MAGIC_RC" -ne 0 ]; then
  cat "$TMP_MAGIC"
  ro_fail "断言 ①-A 失败：开源仓源码树中存在原生二进制（DEX / Mach-O / ELF / PE / class）"
  FAILED=1
else
  ro_pass "断言 ①-A 通过：源码树中无原生二进制（魔数检查）"
fi

if [ "$EXT_RC" -ne 0 ]; then
  cat "$TMP_EXT"
  ro_fail "断言 ①-B 失败：开源仓源码树中存在禁止的打包产物（*.so/*.aar/*.apk/*.ipa/*.dylib/*.a/.framework）"
  FAILED=1
else
  ro_pass "断言 ①-B 通过：源码树中无禁止的打包产物扩展名"
fi

# ---------------------------------------------------------------------------
# ①-C：已构建产物里的解析器符号
# ---------------------------------------------------------------------------
ARTIFACTS=""
# ⚠️ **存在性判定用 Python，而不是 bash 的 `[ -f ]`** ——
#    bash 在 Windows 上走 Win32 语义（没有扩展名时**自动补 `.exe`**），
#    而真正去读文件的是 Python（**不补**）→ 于是会挑中一个**Python 打不开**的路径。
#    配合 `magic.py symbols` 现在对「打不开的路径」**报红**，
#    这道断言就不会再「扫了 0 个文件却报通过」。
for candidate in \
  "$ROOT/target/release/ro-cli" \
  "$ROOT/target/release/ro-cli.exe" \
  "$ROOT/target/debug/ro-cli" \
  "$ROOT/target/debug/ro-cli.exe" \
  "${CARGO_TARGET_DIR:+$CARGO_TARGET_DIR/release/ro-cli}" \
  "${CARGO_TARGET_DIR:+$CARGO_TARGET_DIR/release/ro-cli.exe}" \
  "${CARGO_TARGET_DIR:+$CARGO_TARGET_DIR/debug/ro-cli}" \
  "${CARGO_TARGET_DIR:+$CARGO_TARGET_DIR/debug/ro-cli.exe}"
do
  if "$PY" -c "import os,sys; sys.exit(0 if os.path.isfile(sys.argv[1]) else 1)" "$candidate"; then
    ARTIFACTS="$ARTIFACTS $candidate"
  fi
done

# 显式指定（用于 cargo target-dir 在仓库外的场景）。
if [ -n "${RO_CLI_BIN:-}" ]; then
  IFS=':' read -r -a explicit_bins <<<"$RO_CLI_BIN"
  for candidate in "${explicit_bins[@]}"; do
    if "$PY" -c "import os,sys; sys.exit(0 if os.path.isfile(sys.argv[1]) else 1)" "$candidate"; then
      ARTIFACTS="$ARTIFACTS $candidate"
    fi
  done
fi

if [ -z "$ARTIFACTS" ]; then
  ro_skip "断言 ①-C 跳过：未找到已构建的 ro-cli 二进制（target/{release,debug}/ro-cli）"
  ro_note "CI 中请在执行 cargo build 之后再跑本脚本，符号扫描才有意义"
  ro_note "target-dir 不在仓库内时可用 RO_CLI_BIN=/path/to/ro-cli 指定产物"
else
  # shellcheck disable=SC2086
  set +e
  # shellcheck disable=SC2086
  "$PY" "$RO_LIB_DIR/magic.py" symbols $ARTIFACTS
  SYM_RC=$?
  set -e
  if [ "$SYM_RC" -ne 0 ]; then
    ro_fail "断言 ①-C 失败：产物二进制中发现 DEX / Mach-O 解析器符号"
    FAILED=1
  else
    ro_pass "断言 ①-C 通过：产物二进制中无 DEX / Mach-O 解析器符号"
  fi
fi

if [ "$FAILED" -ne 0 ]; then
  exit 1
fi
exit 0
