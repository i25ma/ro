#!/usr/bin/env bash
# =============================================================================
# Swift 侧静态自洽检查（三项）。
#
# 为什么需要它
# ------------
# 这个脚本把「不需要编译器就能判定的三类问题」提前到本地：
#
#   ① **模块依赖自洽**（check_swift_imports.py）
#      SwiftPM 里「import 了一个自己没有声明依赖的模块」是编译期错误。
#      读 Package.swift 拿到每个 target 的依赖表，再扫该 target 下所有
#      `import`，凡是 import 了一个既不是系统模块、也不是自己、
#      也不在依赖表里的模块 → 失败。
#
#   ② **分隔符配平**（check_swift_braces.py）
#      不是解析器，只是把字符串字面量与注释剥掉后数括号是否配平。
#      抓的是「少写一个右括号」这类最常见的手误。
#
#   ③ **跨端组件对等**（check_platform_parity.py）
#      Kotlin 的组件层（trigger / login / govern / content）每有一个类型，
#      Swift 侧就必须有对应物。iOS 少一个组件 = iOS 少一个能力，
#      而这种缺口在「两端各自跑各自的测试」时是看不见的。
#
# 它**不能**替代编译器：类型错误、语法错误、并发标注等仍然只有
# `swift build` / `swift test` 能发现。
#
# ⚠️ **本机现在有 Swift 工具链了**（Swift 6.4.1）——
#    写这个脚本的时候本机没有 `swiftc`，那句话当时是对的，现在**过时了**。
#    「编译器那一层」由 **`scripts/check-swift-build.sh`** 补上：
#    整包编译 + **全量**测试 + **空转判定**（`swift test` 退出码 0 ≠ 它跑了测试）
#    + 判定器自检。
#    → 本门禁（不需要编译器的三类）与那道门禁（要编译器）**各管一头**。
#
# 用法
# ----
#   scripts/check-swift-static.sh [仓库根目录]
#   默认仓库根 = 本脚本所在目录的上一级。
#   环境变量：
#     RO_PYTHON=...   指定 Python 3 解释器
#
# 失败方式
# --------
#   任一检查失败 → 打印 [FAIL] 并以非 0 退出码结束。
#   Swift 目录不存在 → 打印 [SKIP] 并以 0 退出。
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/common.sh
. "$SCRIPT_DIR/lib/common.sh"

ROOT="${1:-$RO_REPO_ROOT}"
SWIFT_DIR="$ROOT/core/swift"

if [ ! -d "$SWIFT_DIR" ]; then
  ro_skip "Swift 目录不存在（${SWIFT_DIR}）"
  exit 0
fi

PY="$(ro_need_python)"
TOOLS="$SWIFT_DIR/tools"

FAILED=0

run_check() {
  local script="$1"
  local title="$2"
  if [ ! -f "$TOOLS/$script" ]; then
    ro_fail "检查脚本不存在：$TOOLS/$script"
    FAILED=1
    return 0
  fi
  printf '\n--- %s ---\n' "$title"
  local out rc
  out="$(mktemp)"
  set +e
  "$PY" "$TOOLS/$script" 2>&1 | tee "$out"
  rc="${PIPESTATUS[0]}"
  set -e
  if [ "$rc" -ne 0 ]; then
    ro_fail "$title 失败"
    FAILED=1
  else
    ro_pass "$title 通过"
  fi
  rm -f "$out"
}

run_check "check_swift_imports.py" "Swift 模块依赖自洽"
run_check "check_swift_braces.py" "Swift 分隔符配平"
run_check "selftest_swift_braces.py" "Swift 分隔符检查器的自检（注入用例 → 必须判对）"
run_check "check_platform_parity.py" "跨端组件对等（Kotlin ↔ Swift）"

if [ "$FAILED" -ne 0 ]; then
  exit 1
fi
exit 0
