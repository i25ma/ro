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

# CI 测试工程在真实仓库里位于包的 **兄弟** 目录（`core/bindings/unity-ci`）。
# 自检的临时目录必须 **复刻这个布局** —— 否则 C17 在自检里恒红，
# 那样**每个用例都会「被抓住」**，自检就失去意义了（等于「什么都能抓」）。
HARNESS_SOURCE = os.path.join(os.path.dirname(PACKAGE_ROOT), "unity-ci")
PACKAGE_DIR_NAME = "unity"
HARNESS_DIR_NAME = "unity-ci"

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

# 需要 **新建文件**（而不是替换文本）的用例：(检查项 ID, 相对路径, 文件内容)
#
# ⚠️ C17 的注入点是「把一个 Unity 工程塞回包目录里」——
#    这正是 2026-10-30 本机真跑时踩到的自引用递归。
CREATE_CASES = (
    (
        "C17",
        "ci/TestProject/Packages/manifest.json",
        '{\n  "dependencies": {\n    "com.ro.unity": "file:../../"\n  }\n}\n',
    ),
)


IGNORED = shutil.ignore_patterns(
    ".git", "build", "obj", "__pycache__", "*.pyc",
    # Unity 生成的目录（自检用不到，拷贝很慢）
    "Library", "Temp", "Logs", "UserSettings",
)


def copy_package(destination: str) -> str:
    """把 **包** 与 **CI 测试工程** 复制到 destination，返回包的根目录。

    布局必须与真实仓库一致（两者是 **兄弟**）：

        <destination>/unity/          ← 包
        <destination>/unity-ci/       ← CI 测试工程

    ⚠️ 这一条不是洁癖：C17 会检查「测试工程在包目录之外」且「`file:` 路径
    解析到包根」。若这里只复制包、不复制测试工程，C17 在自检里就会 **恒红** →
    **每个用例都会「被抓住」** → 自检变成「什么都能抓」，等于没有。
    """
    package_dest = os.path.join(destination, PACKAGE_DIR_NAME)
    shutil.copytree(PACKAGE_ROOT, package_dest, ignore=IGNORED, dirs_exist_ok=True)

    if os.path.isdir(HARNESS_SOURCE):
        shutil.copytree(
            HARNESS_SOURCE,
            os.path.join(destination, HARNESS_DIR_NAME),
            ignore=IGNORED,
            dirs_exist_ok=True,
        )

    return package_dest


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


def judge(check_id: str, label: str, code: int, output: str, verbose: bool) -> bool:
    """断言：检查器 **抓到了** 这条注入的缺陷，且输出点名了 **正确的检查项**。

    ⚠️ 必须点名具体检查项 —— 只看「退出码非 0」是不够的：
    那只能证明「有东西坏了」，不能证明「坏的是我注入的那一条」。
    """
    caught = code != 0 and re.search(r"^HIT\t%s\t" % check_id, output, re.M) is not None
    if caught:
        print("CAUGHT\t%s\t%s" % (check_id, label))
        if verbose:
            for line in output.splitlines():
                if line.startswith("HIT"):
                    print("        %s" % line)
    else:
        print("MISSED\t%s\t%s\t检查器没有抓住这个缺陷" % (check_id, label))
        if verbose:
            print(output)
    return caught


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Unity 绑定检查器的自检")
    parser.add_argument("--verbose", action="store_true", help="打印每个用例的完整输出")
    args = parser.parse_args(argv)

    if not os.path.isfile(CHECKER):
        sys.stderr.write("找不到检查器: %s\n" % CHECKER)
        return 2

    failures = 0

    # --- 用例一：替换文本 -----------------------------------------------------
    for check_id, rel, old, new in CASES:
        temp_root = tempfile.mkdtemp(prefix="ro-unity-selftest-")
        try:
            package_root = copy_package(temp_root)
            target = os.path.join(package_root, rel.replace("/", os.sep))
            with open(target, "r", encoding="utf-8") as fh:
                text = fh.read()

            if old not in text:
                print("BROKEN\t%s\t%s\t注入点不存在（用例本身过期）" % (check_id, rel))
                failures += 1
                continue

            with open(target, "w", encoding="utf-8") as fh:
                fh.write(text.replace(old, new, 1))

            code, output = run_checker(package_root)
            if not judge(check_id, rel, code, output, args.verbose):
                failures += 1
        finally:
            shutil.rmtree(temp_root, ignore_errors=True)

    # --- 用例二：新建文件 -----------------------------------------------------
    for check_id, rel, content in CREATE_CASES:
        temp_root = tempfile.mkdtemp(prefix="ro-unity-selftest-")
        try:
            package_root = copy_package(temp_root)
            target = os.path.join(package_root, rel.replace("/", os.sep))
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with open(target, "w", encoding="utf-8") as fh:
                fh.write(content)

            code, output = run_checker(package_root)
            if not judge(check_id, rel, code, output, args.verbose):
                failures += 1
        finally:
            shutil.rmtree(temp_root, ignore_errors=True)

    total = len(CASES) + len(CREATE_CASES)
    print(
        "SELFTEST\tcases=%d\tcaught=%d\tmissed=%d"
        % (total, total - failures, failures)
    )
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
