#!/usr/bin/env bash
# =============================================================================
# Unity 绑定的静态一致性检查 + 检查器自检（主计划 T3.1 的可闭合那一半）。
#
# 为什么需要它
# ------------
# T3.1 的验收标准是「Unity 2021.3 / 2022.3 / 6000 三个版本均可编译运行；
# IL2CPP 与 Mono 两种后端均通过」。这一条**本机与普通 CI 都闭合不了**：
#
#   · EditMode / IL2CPP 真编译需要 `game-ci/unity-test-runner`，
#     它在容器里装 Unity Editor —— **必须先有有效的 `UNITY_LICENSE`**；
#   · 而真编译那两半的 workflow 现在是 `.github/workflows/unity-tests.yml`
#     （**2026-10-30 从 `core/bindings/unity-ci/` 移过来** —— 之前那份不在
#     `.github/workflows/` 下，GitHub 从来没跑过它）。启用步骤与 licence
#     串行化的三道闸见 `core/bindings/unity-ci/README.md`。
#
# 但「静态一致性检查」那一半**不需要 Unity，也不需要 licence** ——
# 它是纯文本检查，任何 runner 都能跑，而且挡住的是三类**真机上才会炸**的问题：
#
#   ① C# 与原生胶水的名字对不上（`RoNativeBridge` / `RoNativeNames` 与
#      `ro_core.h` 的导出符号必须逐字一致）；
#   ② 工作线程里调用了 Unity API（Unity API 只能在主线程调用）；
#   ③ 托管异常逃出原生边界（异常必须被拦住，不能穿进 C++ 栈）。
#
# 所以这一半**现在就接**，不等 licence。
#
# 它**不能**替代编译器：类型错误、语法错误、IL2CPP 后端差异仍然只有
# `game-ci/unity-test-runner` 能发现。
#
# 用法
# ----
#   scripts/check-unity-conformance.sh
#   环境变量：
#     RO_PYTHON=...   指定 Python 3 解释器
#
# 失败方式
# --------
#   静态检查有违规 → 打印 [FAIL] 并以非 0 退出码结束。
#   检查器自检没抓满 → 同上（**自检没过说明检查器本身坏了**）。
#   Unity 包目录不存在 → 打印 [SKIP] 并以 0 退出。
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/common.sh
. "$SCRIPT_DIR/lib/common.sh"

ROOT="$RO_REPO_ROOT"
UNITY_DIR="$ROOT/core/bindings/unity"

if [ ! -d "$UNITY_DIR" ]; then
  ro_skip "Unity 绑定静态检查跳过：找不到 core/bindings/unity/"
  exit 0
fi

PY="$(ro_need_python)"

ro_info "Unity 绑定目录: $(ro_rel "$UNITY_DIR")"

# ---- 1. 静态一致性检查 -----------------------------------------------------
# ⚠️ **编号范围不要写死在这里**。
#    以前这里写死了「C1–C13」，检查器加到 C16 之后就不对劲了：
#    门禁照样全绿，但**输出点名了错误的范围** —— 一个报红时点名错的门禁，
#    下一个人会去查错的那几项，浪费的正是最贵的时间（排查）。
#    → 范围**从检查器自己的 SUMMARY 行里取**（`range=C1-C16`）；
#      人加一项检查，输出自动跟着变，不需要回来改这里。
set +e
CONFORMANCE_OUT="$("$PY" "$UNITY_DIR/tools/check_unity_conformance.py" 2>&1)"
CONFORMANCE_RC=$?
set -e
printf '%s\n' "$CONFORMANCE_OUT"

CONFORMANCE_RANGE="$(printf '%s\n' "$CONFORMANCE_OUT" | grep -oE 'range=C[0-9]+-C[0-9]+' | head -1)"
# 去掉机器可读的 `range=` 前缀，人读的文案里只要范围本身。
CONFORMANCE_RANGE="${CONFORMANCE_RANGE#range=}"
[ -n "$CONFORMANCE_RANGE" ] || CONFORMANCE_RANGE="C?-C?"

if [ "$CONFORMANCE_RC" -ne 0 ]; then
  ro_fail "Unity 静态一致性检查未通过（${CONFORMANCE_RANGE} 存在违规）"
  exit 1
fi
ro_pass "Unity 静态一致性检查通过（${CONFORMANCE_RANGE}）"

# ---- 2. 检查器自检 ---------------------------------------------------------
# 这一步的作用是**证明检查器不是空转**：往源码里注入缺陷，检查器必须抓到。
# 如果自检抓不满，那么上面那一步的「全绿」是**没有意义的** ——
# 一个永远返回 0 的检查器也会全绿。
set +e
"$PY" "$UNITY_DIR/tools/selftest_conformance.py"
SELFTEST_RC=$?
set -e

if [ "$SELFTEST_RC" -ne 0 ]; then
  ro_fail "检查器自检未通过 —— 静态检查的「全绿」不可信（检查器本身可能坏了）"
  exit 1
fi
ro_pass "检查器自检通过（注入缺陷全部被抓到）"

ro_pass "Unity 绑定静态一致性 + 检查器自检通过"
exit 0
