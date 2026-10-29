#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""检查器自检 —— 证明 `check_unity_conformance.py` **不是空转**。

一个永远通过的检查器比没有检查器更危险：它给人「已经验过了」的错觉。
因此本脚本对每个检查项 **故意注入一个缺陷**，再断言检查器 **确实报出来**。

做法
----
1. 把整个 Unity 包复制到临时目录（**不动真实文件**）；
2. 注入一个针对某个检查项的缺陷；
3. 跑检查器，断言：退出码非 0，且输出里出现了 **预期的那一项**；
4. 删掉临时目录。

用法
----
    python tools/selftest_conformance.py
    python tools/selftest_conformance.py --verbose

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
PACKAGE_ROOT = os.path.abspath(os.path.join(HERE, ".."))
CHECKER = os.path.join(HERE, "check_unity_conformance.py")

# 待办标记（拆开写，避免本文件本身被 C9 扫成「留待办」）。
TODO_MARK = "TO" + "DO"

# 每个用例：(检查项 ID, 相对文件, 原文, 改写后)
CASES = (
    (
        "C1",
        "Plugins/Android/RoUnityBridge.java",
        "public static long createSession(byte[] planBytes) {",
        "public static long createSessionX(byte[] planBytes) {",
    ),
    (
        "C2",
        "Runtime/Interop/RoNativeBridge.iOS.cs",
        '[DllImport("__Internal", EntryPoint = "ro_unity_evaluate")]',
        '[DllImport("__Internal", EntryPoint = "ro_unity_evaluateX")]',
    ),
    (
        "C3",
        "Plugins/iOS/RoUnityBridge.mm",
        '#include "ro_core.h"',
        '#include "ro_core_v2.h"',
    ),
    (
        "C4",
        "Plugins/Android/RoUnityBridge.java",
        "public static int entryCount(long handle) {",
        "public static int entryCount(long handle, int extra) {",
    ),
    (
        "C5",
        "Runtime/RoUnityBootstrap.cs",
        "private static void OnSubsystemRegistration()",
        "private void OnSubsystemRegistration()",
    ),
    (
        "C6",
        "Runtime/Core/RoAbi.cs",
        "namespace RoUnity.Core",
        "using UnityEngine;\n\nnamespace RoUnity.Core",
    ),
    (
        "C7",
        "Runtime/RoUnityIdleMonitor.cs",
        "Thread.Sleep(PollIntervalMs);",
        "UnityEngine.Time.realtimeSinceStartup;\n                    Thread.Sleep(PollIntervalMs);",
    ),
    (
        "C8",
        "Runtime/Interop/RoNativeBridge.Android.cs",
        '        private const string BridgeClassName = "com.ro.unity.RoUnityBridge";',
        '        private const string BridgeClassName = "com.ro.unity.RoUnityBridge";\n'
        "\n"
        "        private void Probe()\n"
        "        {\n"
        "            try\n"
        "            {\n"
        "            }\n"
        "        }",
    ),
    (
        "C9",
        "Runtime/Core/RoAbi.cs",
        "namespace RoUnity.Core",
        "// %s: 这是自检注入的\nnamespace RoUnity.Core" % TODO_MARK,
    ),
    (
        "C10",
        "Runtime/RoUnity.Runtime.asmdef",
        '"RoUnity.Core"',
        '"RoUnity.DoesNotExist"',
    ),
    (
        "C11",
        "package.json",
        '"unity": "2021.3",',
        '"unity": "not-a-version",',
    ),
    (
        "C12",
        "Runtime/Core/RoState.cs",
        "// =============================================================================",
        "using System;",
    ),
    (
        "C13",
        "Runtime/Core/RoAction.cs",
        "    public struct RoAction\n    {",
        "    public struct RoAction\n    {\n        public void Broken() {",
    ),
    (
        "C14",
        "Runtime/Core/RoOrchestrator.cs",
        "            Dispatch(RoAbi.EventConsentChanged);",
        "            telemetryForwarder.sessionStart();\n"
        "            Dispatch(RoAbi.EventConsentChanged);",
    ),
    (
        "C15",
        "Runtime/Core/IRoTelemetryForwarder.cs",
        "        bool SessionStart();",
        "        bool SessionStartX();",
    ),
    (
        "C16",
        "Runtime/Interop/RoNativeBridge.Android.cs",
        "        public void Flush()\n        {\n            if (!installed)",
        "        public void Flush()\n        {\n"
        "            Thread worker = new Thread(() => { });\n"
        "            if (!installed)",
    ),
    (
        # 同一条规则的 **第二种写法**：全限定的 `System.Threading.Thread`。
        # ⚠️ 这一条是被 **变异测试**逼出来的：检查器原本只认 `new Thread(`，
        #    写全限定名就能绕过去（等于没查）。
        "C16",
        "Runtime/Interop/RoNativeBridge.Android.cs",
        "        public void Flush()\n        {\n            if (!installed)",
        "        public void Flush()\n        {\n"
        "            var worker = new System.Threading.Thread(() => { });\n"
        "            if (!installed)",
    ),
)


def copy_package(destination: str) -> None:
    shutil.copytree(
        PACKAGE_ROOT,
        destination,
        ignore=shutil.ignore_patterns(".git", "build", "obj", "__pycache__", "*.pyc"),
        dirs_exist_ok=True,
    )


def run_checker(root: str):
    proc = subprocess.run(
        [sys.executable, CHECKER, "--root", root],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return proc.returncode, proc.stdout


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Unity 绑定检查器的自检")
    parser.add_argument("--verbose", action="store_true", help="打印每个用例的完整输出")
    args = parser.parse_args(argv)

    if not os.path.isfile(CHECKER):
        sys.stderr.write("找不到检查器: %s\n" % CHECKER)
        return 2

    failures = 0
    for check_id, rel, old, new in CASES:
        temp_root = tempfile.mkdtemp(prefix="ro-unity-selftest-")
        try:
            copy_package(temp_root)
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
            caught = code != 0 and re.search(r"^HIT\t%s\t" % check_id, output, re.M) is not None

            if caught:
                print("CAUGHT\t%s\t%s" % (check_id, rel))
                if args.verbose:
                    for line in output.splitlines():
                        if line.startswith("HIT"):
                            print("        " + line)
            else:
                print("MISSED\t%s\t%s\t检查器没有抓住这个缺陷" % (check_id, rel))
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
