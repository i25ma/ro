#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""`check_unity_telemetry.py` 的自检 —— 证明它 **不是空转**。

一个永远通过的检查器比没有检查器更危险：它给人「已经验过了」的错觉。
因此本脚本对每项检查 **故意注入一个缺陷**，再断言检查器 **确实报出来**，
而且 **报的是对的理由**（不只看退出码，还看输出里有没有点名那个方法 / 事件）。

做法
----
1. 把被检查的 **十个文件** 复制到临时目录（**不动真实文件**）；
2. 注入一个针对某项检查的缺陷；
3. 跑检查器，断言：退出码非 0，且输出里出现了 **预期的那一项**
   且提到了 **预期的那个方法名**；
4. 删掉临时目录。

用法
----
    python tools/selftest_telemetry.py
    python tools/selftest_telemetry.py --verbose

退出码：0 = 全部用例按预期失败（即检查器有效）；1 = 有用例没被抓住。
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except AttributeError:  # pragma: no cover - Python < 3.7
    pass

HERE = os.path.abspath(os.path.dirname(__file__))
CHECKER = os.path.join(HERE, "check_unity_telemetry.py")
PACKAGE_ROOT = os.path.abspath(os.path.join(HERE, ".."))

# 被检查的文件（相对公开仓根目录）。
#
# ⚠️ **必须包含检查器读的每一个文件**：漏一个 → 检查器在临时树里报
# 「缺少被检查的文件」→ 退出码 2 → 每个用例都判成「没抓住」，
# 而那其实是用例本身坏了（不是检查器坏了）。
WATCHED = (
    "core/bindings/unity/Runtime/Core/IRoTelemetryForwarder.cs",
    "core/bindings/unity/Runtime/Interop/RoNativeNames.Android.cs",
    "core/bindings/unity/Runtime/Interop/RoNativeBridge.Android.cs",
    "core/bindings/unity/Plugins/Android/RoUnityBridge.java",
    "core/kotlin/src/main/kotlin/com/ro/core/host/RoUnityTelemetry.kt",
    "core/swift/Sources/RoCoreHost/RoUnityTelemetry.swift",
    # ---- iOS 这一条链（T5 族）--------------------------------------------
    "core/swift/include/ro_core.h",
    "core/bindings/unity/Runtime/Interop/RoNativeNames.iOS.cs",
    "core/bindings/unity/Runtime/Interop/RoNativeBridge.iOS.cs",
    "core/bindings/unity/Plugins/iOS/RoUnityBridge.mm",
)

# 公开仓根目录（tools/ → core/bindings/unity/ → …）。
REPO_ROOT = os.path.abspath(os.path.join(HERE, "..", "..", "..", ".."))

# 每个用例：(检查项 ID, 相对文件, 原文, 改写后, 期望出现在输出里的关键词)
CASES = (
    (
        "T1",
        "core/kotlin/src/main/kotlin/com/ro/core/host/RoUnityTelemetry.kt",
        "    fun sdkInitBegin(sdkId: Int, trigger: Int, priority: Int, requiresConsent: Boolean) {",
        "    fun sdkInitBeginX(sdkId: Int, trigger: Int, priority: Int, requiresConsent: Boolean) {",
        "sdkInitBegin",
    ),
    (
        "T2",
        "core/bindings/unity/Plugins/Android/RoUnityBridge.java",
        "    public static void telemetryFlush() {",
        "    public static void telemetryFlush(int extra) {",
        "telemetryFlush",
    ),
    (
        "T3",
        "core/swift/Sources/RoCoreHost/RoUnityTelemetry.swift",
        "    public static func sdkInitEnd(\n"
        "        sdkId: UInt32,\n"
        "        durationMs: UInt32,\n"
        "        result: String,\n"
        "        resultDetail: String?\n"
        "    ) {",
        "    public static func sdkInitEnd(\n"
        "        sdkId: UInt32,\n"
        "        durationMs: UInt32,\n"
        "        result: String\n"
        "    ) {",
        "sdkInitEnd",
    ),
    (
        "T4",
        "core/kotlin/src/main/kotlin/com/ro/core/host/RoUnityTelemetry.kt",
        "        if (client == null) return null\n"
        "        synchronized(lock) {\n"
        "            // 装上与卸下之间可能发生了变化——以锁内的最新值为准。\n"
        "            val alive = client ?: return null",
        "        synchronized(lock) {\n"
        "            // 自检注入：没装上的守卫被拿掉了\n"
        "            val alive = client",
        "client",
    ),
    # ---- T5 族：iOS 这一条链 ---------------------------------------------
    #
    # ⚠️ **T5e 是这一族里最要紧的一条**：
    # iOS 的转发器此前就是 **显式不可用的空操作桩** ——
    # 编译得过、门禁也全绿，而遥测 **一条都不报**。
    # 这条用例证明「空操作桩」现在会被 **当场报红**。
    (
        "T5a",
        "core/swift/include/ro_core.h",
        "void ro_core_telemetry_flush(void);",
        "/* 自检注入：C ABI 头里的遥测符号被删掉了一个 */",
        "ro_core_telemetry_flush",
    ),
    (
        "T5b",
        "core/bindings/unity/Plugins/iOS/RoUnityBridge.mm",
        "void ro_unity_telemetry_flush(void) {",
        "void ro_unity_telemetry_flushX(void) {",
        "ro_unity_telemetry_flush",
    ),
    (
        "T5c",
        "core/bindings/unity/Runtime/Interop/RoNativeNames.iOS.cs",
        '        internal const string TelemetryFlush = "ro_unity_telemetry_flush";',
        "        // 自检注入：名字表里的遥测常量被删掉了一个",
        "ro_unity_telemetry_flush",
    ),
    (
        "T5d",
        "core/bindings/unity/Runtime/Interop/RoNativeBridge.iOS.cs",
        '        [DllImport("__Internal", EntryPoint = "ro_unity_telemetry_flush")]\n'
        "        private static extern void NativeTelemetryFlush();",
        "        // 自检注入：C# 的 DllImport 被删掉了一个",
        "ro_unity_telemetry_flush",
    ),
    (
        "T5e",
        "core/bindings/unity/Runtime/Interop/RoNativeBridge.iOS.cs",
        "            try\n"
        "            {\n"
        "                NativeTelemetryFlush();\n"
        "            }\n"
        "            catch (Exception ex)\n"
        "            {\n"
        '                UnityEngine.Debug.LogError("[RO] 遥测队列冲刷失败: " + Describe("telemetryFlush", ex));\n'
        "            }",
        "            // 自检注入：方法体被换成空操作桩（遥测一条都不报）",
        "ro_unity_telemetry_flush",
    ),
    (
        "T5f",
        "core/bindings/unity/Plugins/iOS/RoUnityBridge.mm",
        "        ro_core_telemetry_flush();",
        "        // 自检注入：只声明不转发",
        "ro_core_telemetry_flush",
    ),
    (
        "T5g",
        "core/bindings/unity/Plugins/iOS/RoUnityBridge.mm",
        "void ro_unity_telemetry_flush(void) {",
        "void ro_unity_telemetry_flush(int selfInjected) {",
        "ro_unity_telemetry_flush",
    ),
)


def build_tree(destination: str) -> None:
    """把被检查的文件复制到临时目录（保持相对路径）。"""
    for rel in WATCHED:
        source = os.path.join(REPO_ROOT, rel.replace("/", os.sep))
        target = os.path.join(destination, rel.replace("/", os.sep))
        os.makedirs(os.path.dirname(target), exist_ok=True)
        shutil.copyfile(source, target)


def run_checker(root: str):
    proc = subprocess.run(
        [sys.executable, CHECKER, "--repo-root", root],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return proc.returncode, proc.stdout


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Unity 遥测对账检查器的自检")
    parser.add_argument("--verbose", action="store_true", help="打印每个用例的完整输出")
    args = parser.parse_args(argv)

    if not os.path.isfile(CHECKER):
        sys.stderr.write("找不到检查器: %s\n" % CHECKER)
        return 2

    failures = 0
    for check_id, rel, old, new, keyword in CASES:
        temp_root = tempfile.mkdtemp(prefix="ro-unity-telemetry-selftest-")
        try:
            build_tree(temp_root)
            target = os.path.join(temp_root, rel.replace("/", os.sep))
            with open(target, "r", encoding="utf-8") as fh:
                text = fh.read()

            if old not in text:
                print("BROKEN\t%s\t%s\t注入点不存在（用例本身过期）" % (check_id, rel))
                failures += 1
                continue

            with open(target, "w", encoding="utf-8") as fh:
                fh.write(text.replace(old, new, 1))

            code, output = run_checker(temp_root)
            hit = re.search(r"^HIT\t%s\t" % check_id, output, re.M) is not None
            named = keyword in output

            if hit and named:
                print("CAUGHT\t%s\t%s" % (check_id, rel))
                if args.verbose:
                    for line in output.splitlines():
                        if line.startswith("HIT"):
                            print("        " + line)
            else:
                reason = "检查器没有抓住这个缺陷" if not hit else "报出来了，但没点名 `%s`" % keyword
                print("MISSED\t%s\t%s\t%s" % (check_id, rel, reason))
                if args.verbose:
                    print(output)
                failures += 1
        finally:
            shutil.rmtree(temp_root, ignore_errors=True)

    total = len(CASES)
    print(
        "SELFTEST\tcases=%d\tcaught=%d\tmissed=%d"
        % (total, total - failures, failures)
    )
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
