#!/usr/bin/env bash
# =============================================================================
# Unity 遥测链路的 **四层对账** 门禁（主计划 T1.5 · 欠账②）。
#
# 为什么需要它
# ------------
# Unity 的遥测链路是 **四层** 的：
#
#     C# 宿主层   IRoTelemetryForwarder.cs   （转发编排事实）
#       → Java 桥  RoUnityBridge.java        （JNI）
#       → Kotlin 门面  RoUnityTelemetry.kt    （产出 **规范格式** 事件）
#       ↔ Swift 门面  RoUnityTelemetry.swift  （对等物）
#
# 这四层 **任何一层单独写错**，后果都是 **静默失效**：
# 调用点编译不过（Unity 侧）或运行时报「方法不存在」（JNI 侧），
# 而 **遥测会安静地一条都不报** —— 这是最难在真机上发现的那类缺陷。
#
# 本门禁把四层 **逐个方法** 对账：
#
#   ① 四层的遥测操作词汇 **完全一致**（每个操作都必须存在，且没有残留）；
#   ② Java 桥 ↔ C# 名字表 ↔ `CallStatic` 实参数，三者一致；
#   ③ Kotlin 门面 ↔ Swift 门面的 **参数个数** 逐个一致；
#   ④ 门面 **默认关闭**：没装上时立刻返回（不产生事件、不分配）。
#
# 配套的自检（`tools/selftest_telemetry.py`）会 **故意注入缺陷**，
# 断言上面每一条 **确实报得出来** —— 一个永远通过的检查器等于没有检查器。
#
# ⚠️ **它不能替代编译器**：C# 能否编译、Java 能否编过、Swift 能否编过，
#    仍然只有真机 / CI 能闭合（见 `core/bindings/unity/README.md` §7）。
#
# 用法
# ----
#   scripts/check-unity-telemetry.sh
#   环境变量：
#     RO_PYTHON=...   指定 Python 3 解释器
#
# 失败 / 跳过方式
# --------------
#   对账不一致 / 自检没抓满 → 打印 [FAIL] 并以非 0 退出码结束。
#   **被检查的文件不在** → 打印 [SKIP] + [NOTE] 并以 0 退出
#   （输入不全 = 这道门禁没有对象，**不算失败**——但必须 **说清楚** 缺了什么）。
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/common.sh
. "$SCRIPT_DIR/lib/common.sh"

ROOT="$RO_REPO_ROOT"
UNITY_DIR="$ROOT/core/bindings/unity"
CHECKER="$UNITY_DIR/tools/check_unity_telemetry.py"
SELFTEST="$UNITY_DIR/tools/selftest_telemetry.py"

# ---- 输入是否齐全（缺文件 = SKIP，不是 FAIL）--------------------------------
MISSING=""
for f in "$CHECKER" "$SELFTEST" \
         "$UNITY_DIR/Runtime/Core/IRoTelemetryForwarder.cs" \
         "$UNITY_DIR/Runtime/Interop/RoNativeNames.Android.cs" \
         "$UNITY_DIR/Runtime/Interop/RoNativeBridge.Android.cs" \
         "$UNITY_DIR/Plugins/Android/RoUnityBridge.java" \
         "$ROOT/core/kotlin/src/main/kotlin/com/ro/core/host/RoUnityTelemetry.kt" \
         "$ROOT/core/swift/Sources/RoCoreHost/RoUnityTelemetry.swift" \
         "$ROOT/core/swift/include/ro_core.h" \
         "$UNITY_DIR/Runtime/Interop/RoNativeNames.iOS.cs" \
         "$UNITY_DIR/Runtime/Interop/RoNativeBridge.iOS.cs" \
         "$UNITY_DIR/Plugins/iOS/RoUnityBridge.mm"; do
  if [ ! -f "$f" ]; then
    MISSING="$MISSING $(ro_rel "$f")"
  fi
done

if [ -n "$MISSING" ]; then
  ro_skip "Unity 遥测链路对账跳过：缺少被检查的文件：$MISSING"
  ro_note "这不是「通过」——是 **没有对象可查**；遥测链路一旦落地，这些文件必须齐全"
  exit 0
fi

PY="$(ro_need_python)"

ro_info "Unity 遥测链路对账：四层（C# / Java / Kotlin / Swift）逐方法对齐 + iOS 链路（C ABI 头 → .mm → C# 名表 → C# 转发器）"

# ---- 1. 四层对账 ------------------------------------------------------------
set +e
"$PY" "$CHECKER" --repo-root "$ROOT"
TELEMETRY_RC=$?
set -e

if [ "$TELEMETRY_RC" -ne 0 ]; then
  ro_fail "Unity 遥测链路对账不一致（C# / Java / Kotlin / Swift + iOS 那一链）"
  exit 1
fi
ro_pass "Unity 遥测链路对账通过（四层 + iOS 那一链）"

# ---- 2. 检查器自检 -----------------------------------------------------------
# 这一步的作用是**证明 1 不是空转**：往源码里注入缺陷，检查器必须抓到，
# 而且必须 **点名** 那个方法 / 事件。
set +e
"$PY" "$SELFTEST"
SELFTEST_RC=$?
set -e

if [ "$SELFTEST_RC" -ne 0 ]; then
  ro_fail "遥测对账检查器的自检未通过 —— 上面的「全绿」不可信（检查器本身可能坏了）"
  exit 1
fi
ro_pass "遥测对账检查器的自检通过（注入缺陷全部被抓到且点名了原因）"

ro_pass "Unity 遥测链路（分层对账 + 检查器自检）通过"
exit 0
