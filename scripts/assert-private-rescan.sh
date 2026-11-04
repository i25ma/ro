#!/usr/bin/env bash
# =============================================================================
# 断言 ④（主计划 §2.7.2）：**从发布产物侧**复扫开源产物，确认应当被剥离的东西确实没被带出去。
#
# 定位
# ----
# 断言 ①/②/③ 站在「本仓源码树」这一侧看；断言 ④ 站在**消费侧**看：
# 闭源服务在拉取公开仓的发布产物（release tarball / ro-cli 二进制 / AAR）之后，
# 独立复扫一遍，确认产物里既没有私有仓引用，也没有 DEX/Mach-O 解析能力，
# 更没有把「我们的判断」固化进二进制。
#
# 文件名约定
# ----------
# 本脚本**刻意不把私有仓名写进自己的文件名**（用「private」这个通用词指代）。
# 纪律是「公开仓的任何文件（含文件名）都不出现私有仓的名字」——文件名同样会被
# `git ls-files` 列出来，所以它和文件内容受同一条纪律约束。
#
# 用法
# ----
#   <本脚本> [产物路径]
#   不带参数时按顺序寻找：位置参数 → RO_CLI_BIN → target/{release,debug}/ro-cli
#   → $CARGO_TARGET_DIR/{release,debug}/ro-cli。
#   产物可以是 release tarball / .zip / .aar / 任意目录。
#   环境变量：
#     RO_PYTHON=...            指定 Python 3 解释器
#     RO_CLI_BIN=path[:path]   显式指定已构建的 ro-cli 产物（冒号分隔）。
#                               用于 cargo 的 target-dir 不在仓库内时
#                               （例如全局 CARGO_TARGET_DIR）。
#     CARGO_TARGET_DIR=...     cargo 的 target 目录；脚本会自动在其中找产物。
#
# 判定内容
# --------
#   ④-A 产物中无对私有仓的引用（连字符 / 下划线 / 驼峰 / URL / 标识符各种形式）
#   ④-B 产物中无 DEX / Mach-O 解析器符号
#   ④-C 产物中无「经验判断」字段名，且无按 SDK 排期的硬编码表
#
# 失败方式
# --------
#   任一硬性检查失败 → 打印 [FAIL] 并以非 0 退出码结束（CI 即阻断发布）。
#   产物不存在 → 打印 [SKIP] 并以 0 退出（本地没有构建产物属正常情况）。
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/common.sh
. "$SCRIPT_DIR/lib/common.sh"

ROOT="$RO_REPO_ROOT"

# ⚠️ **存在性判定必须用「读取方同一套」的路径语义** ——
#    bash 的 `[ -e ]` 在 Windows 上走 **Win32 语义**：路径没有扩展名时它
#    **会自动补 `.exe`**；而 Python 的 `os.path.exists()` / `open()` **不会**。
#    于是会出这种事：
#      产物其实只有 `ro-cli.exe`（cargo 在 Windows 上就是这么产的），
#      而 `[ -e ".../release/ro-cli" ]` 判定为**存在** →
#      门禁把一个**Python 打不开**的路径交给扫描器 →
#      ④-C 报「读取失败 ... No such file or directory」。
#    ⚠️ 这在 **Windows CI 上同样是红的**（矩阵作业里 Windows 也跑这道断言）。
#    → 存在性判定也交给 Python：**判定与读取必须是同一套语义**。
#    （副作用：找不到 Python 现在会在这一步就失败，而不是等到后面 ——
#      这与 `scripts/lib/common.sh` 的立场一致：断言类脚本找不到 Python 属于**失败**。）
PY="$(ro_need_python)"

path_exists() {
  "$PY" -c "import os,sys; sys.exit(0 if os.path.exists(sys.argv[1]) else 1)" "$1"
}

# 产物定位顺序：位置参数 → RO_CLI_BIN → 仓库内 target → $CARGO_TARGET_DIR。
ARTIFACT=""
if [ -n "${1:-}" ]; then
  ARTIFACT="$1"
else
  # 显式指定（冒号分隔，取第一个存在的）。
  if [ -n "${RO_CLI_BIN:-}" ]; then
    IFS=':' read -r -a explicit_bins <<<"$RO_CLI_BIN"
    for candidate in "${explicit_bins[@]}"; do
      [ -n "$candidate" ] || continue
      if path_exists "$candidate"; then
        ARTIFACT="$candidate"
        break
      fi
    done
  fi
  if [ -z "$ARTIFACT" ]; then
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
      if path_exists "$candidate"; then
        ARTIFACT="$candidate"
        break
      fi
    done
  fi
fi

if [ -z "$ARTIFACT" ] || ! path_exists "$ARTIFACT"; then
  ro_skip "断言 ④ 跳过：产物不存在（${ARTIFACT:-<未找到>}）"
  ro_note "先执行 cargo build --release -p ro-cli，或传入已下载的发布产物路径"
  exit 0
fi

SDK_ENUM="$ROOT/spec/sdk-enum.json"

# 运行时拼接私有仓名，避免该字面量出现在本仓任何文件里。
PRIVATE_REPO_NAME="ro""-cloud"

FAILED=0

# ---------------------------------------------------------------------------
# ④-A：私有仓引用
# ---------------------------------------------------------------------------
TMP_REF="$(mktemp)"
trap 'rm -f "$TMP_REF"' EXIT
set +e
"$PY" "$RO_LIB_DIR/cloudscan.py" scan \
  --root "$ARTIFACT" --name "$PRIVATE_REPO_NAME" --mode strict >"$TMP_REF" 2>&1
REF_RC=$?
set -e
cat "$TMP_REF"
if [ "$REF_RC" -ne 0 ]; then
  ro_fail "断言 ④-A 失败：发布产物中出现对私有仓的引用"
  FAILED=1
else
  ro_pass "断言 ④-A 通过：发布产物中无私有仓引用"
fi

# ---------------------------------------------------------------------------
# ④-B：DEX / Mach-O 解析器符号
# ---------------------------------------------------------------------------
set +e
"$PY" "$RO_LIB_DIR/magic.py" symbols "$ARTIFACT"
SYM_RC=$?
set -e
if [ "$SYM_RC" -ne 0 ]; then
  ro_fail "断言 ④-B 失败：发布产物中存在 DEX / Mach-O 解析器符号"
  FAILED=1
else
  ro_pass "断言 ④-B 通过：发布产物中无 DEX / Mach-O 解析器符号"
fi

# ---------------------------------------------------------------------------
# ④-C：经验判断残留
# ---------------------------------------------------------------------------
TMP_JUDGE="$(mktemp)"
trap 'rm -f "$TMP_JUDGE"' EXIT
set +e
"$PY" "$RO_LIB_DIR/specscan.py" judgement \
  --file "$ARTIFACT" --sdk-enum "$SDK_ENUM" >"$TMP_JUDGE" 2>&1
JUDGE_RC=$?
set -e
cat "$TMP_JUDGE"
if [ "$JUDGE_RC" -ne 0 ]; then
  ro_fail "断言 ④-C 失败：发布产物中残留经验判断字段或按 SDK 排期表"
  FAILED=1
else
  ro_pass "断言 ④-C 通过：发布产物中无经验判断残留"
fi

ro_info "复扫产物: $ARTIFACT"
if [ "$FAILED" -ne 0 ]; then
  exit 1
fi
exit 0
