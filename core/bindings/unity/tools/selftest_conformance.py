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

# 仓库根（包根往上三层：`core/bindings/unity` → 仓库根）。
REPO_ROOT = os.path.abspath(os.path.join(PACKAGE_ROOT, "..", "..", ".."))

# Unity CI 的 workflow（相对仓库根）。
UNITY_CI_WORKFLOW_REL = os.path.join(".github", "workflows", "unity-tests.yml")
PACKAGE_DIR_NAME = "unity"
HARNESS_DIR_NAME = "unity-ci"

# 待办标记（拆开写，避免本文件本身被 C9 扫成「留待办」）。
TODO_MARK = "TO" + "DO"

# C26 需要读的 **Kotlin 源码**（相对仓库根）。
#
# ⚠️ 只列 Java 桥 import 的那几个 —— C26 判「这个 Kotlin 类型是不是 `object`」
#    就靠读它们。复制整个 Kotlin 工程太慢（自检每个用例都要重拷一遍）。
KOTLIN_SOURCES_FOR_C26 = (
    "core/kotlin/src/main/kotlin/com/ro/core/host/RoUnityTelemetry.kt",
    "core/kotlin/src/main/kotlin/com/ro/core/host/PlanLoader.kt",
    "core/kotlin/src/main/kotlin/com/ro/core/RoCore.kt",
)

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
    (
        # C24：把编译路径改回那个 **不存在的** 目录 ——
        # 这正是 2026-11-05 修 `dotnet test` 时发现的真实缺陷。
        # ⚠️ MSBuild 对「glob 匹配 0 个文件」**不报错** → 工程照样「编译成功」
        #    → 一个用例都不跑 → **静默假绿**。所以 C24 必须靠「真的展开 glob」
        #    才抓得住，光比对字符串是抓不住的。
        "C24",
        "Tests/Standalone/RoUnity.Standalone.Tests.csproj",
        '<Compile Include="../../Runtime/Core/**/*.cs" />',
        '<Compile Include="../../Core/**/*.cs" />',
    ),
    (
        # C25：把 MSBuild 属性名写回带点号的形式 ——
        # 这也是 2026-11-05 修 `dotnet test` 时发现的真实缺陷：
        # 解析阶段直接报 MSB5016，整个工程编不过。
        "C25",
        "Tests/Standalone/RoUnity.Standalone.Tests.csproj",
        "<NUnitNumberOfTestWorkers>1</NUnitNumberOfTestWorkers>",
        "<NUnit.NumberOfTestWorkers>1</NUnit.NumberOfTestWorkers>",
    ),
    (
        # C26：把 Kotlin `object` 的调用写回「当静态方法调」——
        # 这正是 2026-11-05 实编 javac 时抓到的真实缺陷（HEAD 版编译不过）。
        # ⚠️ 注入点必须在 **修好后** 的形态上（`RoUnityTelemetry.INSTANCE.xxx`），
        #    否则替换的是不存在的东西 → 变成「用例过期」而不是「抓到缺陷」。
        "C26",
        "Plugins/Android/RoUnityBridge.java",
        "RoUnityTelemetry.INSTANCE.uninstall();",
        "RoUnityTelemetry.uninstall();",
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
    (
        # C18：把「片段」又放回旧位置 —— 两份 YAML 必然漂移
        "C18",
        "../unity-ci/unity-tests.yml",
        "name: 片段副本（GitHub 不会跑它）\n",
    ),
)


# 每个检查项的 **期望理由**（输出里必须逐字出现）。
#
# ⚠️ 只对「一个文件的一次改写 ↔ 一个检查项」的用例有意义；
#    WORKFLOW_CASES 自带 reason（同一作业里有多条缺陷共用一个检查项）。
#
# ⚠️ C24 / C25 必须点名理由 —— 因为它们的注入点都在 **同一个 csproj 文件** 里，
#    而那个文件一旦有别的毛病，检查器也会红 → 「因为别的理由红了」照样算过
#    → 这条用例就「证明了一个从没被验证过的保护」。
CASE_REASONS = {
    "C24": "匹配不到任何文件",
    "C25": "MSB5016",
    "C26": "INSTANCE",
}


# C18 / C19 的注入点：改 **workflow 文件**。
#
# ⚠️ workflow **不在包目录里**，所以它不能走 CASES 那套「相对包根」的机制 ——
#    单开一套。
#
# 每条用例：
#   (检查项 ID, 标签, 作业 id 或 None=workflow 级, 要改掉的原文,
#    **期望输出点名的理由**（全部命中才算抓到）, 替换成什么（None = 删掉）)
#
# ⚠️ **必须限定在作业块内**：`max-parallel: 1` 与 `UNITY_LICENSE: ...` 在
#    两个作业里 **各出现一次**；不限定的话「删掉 il2cpp 的」实际删的是
#    editmode 的 —— 用例名不副实，而它**仍然会红** → 自检看不出这个错。
#
# ⚠️ **必须断言输出点名了正确的理由**（2026-10-26 补上）：
#    同一个作业里可能同时存在好几条缺陷，检查器抓到的是**另一条**照样会红 ——
#    那样这条用例就「证明了一个从没被验证过的保护」。
#    只对 workflow 用例做这个断言，是因为**只有它们**有多条规则共用一个检查项；
#    CASES 里每条都是「一个文件的一次改写 ↔ 一个检查项」，抓到 C9 就够了。
#
# ⚠️ 注入点要用的**原文片段**必须与 workflow 逐字一致；对不上时自检会打印
#    BROKEN「注入点不存在」—— 那是**正确**的信号（用例过期了），不是静默通过。
DISK_STEP_TEXT = """      - name: 腾磁盘 + 记录水位（GameCI 官方 build 模板的做法）
        run: |
          set -euo pipefail
          echo "== 拉镜像之前的磁盘 =="
          df -h /
          df -i /
          # GameCI 官方 build 模板删的也是这几个（这个作业用不到）
          sudo rm -rf /usr/share/dotnet /usr/local/lib/android /opt/ghc
          sudo rm -rf /opt/hostedtoolcache/CodeQL
          docker image prune --all --force
          echo "== 清理之后的磁盘 =="
          df -h /
          df -i /
"""

DIAG_STEP_TEXT = """      - name: 诊断（只在失败时跑）：把真正的原因打出来
        if: failure()
        run: |
          set +e
          echo "===== 1. 磁盘水位 ====="
          df -h /
          df -i /
          echo "===== 2. docker 占用 ====="
          docker system df
          echo "===== 3. 本地镜像 ====="
          docker images
          echo "===== 4. GameCI 产物目录 ====="
          for d in $(find . -maxdepth 4 -type d -name "unity-artifacts*"); do
            echo "----- $d -----"
            ls -la "$d"
            find "$d" -type f | head -30
          done
          echo "===== 5. 产物里的测试结果 / 日志 ====="
          for f in $(find . -maxdepth 6 -type f \\( -name "*.xml" -o -name "*.log" \\) -not -path "./.git/*" -not -path "*/Library/*" -not -path "*/Temp/*" | head -20); do
            echo "----- $f -----"
            tail -60 "$f"
          done
          echo "===== 6. docker daemon 日志 ====="
          sudo journalctl -u docker --no-pager -n 150
"""

IL2CPP_ACTION_TEXT = """      - name: 跑 PlayMode 测试（IL2CPP 后端）
        uses: game-ci/unity-test-runner@v4
        env:
          UNITY_EMAIL: ${{ secrets.UNITY_EMAIL }}
          UNITY_PASSWORD: ${{ secrets.UNITY_PASSWORD }}
        with:
          projectPath: core/bindings/unity-ci/TestProject
          unityVersion: ${{ matrix.unityVersion }}
          testMode: playmode
          customParameters: -scriptingBackend IL2CPP
          artifactsPath: unity-artifacts-il2cpp-${{ matrix.unityVersion }}
"""

# C21 的注入点：licence 还没被解码（run 里没有 base64 -d）。
#
# ⚠️ 用**整行**做注入点：`_edit_in_job` 是按「整行相等」替换的，
#    半行替换会静默失配（用例看着在跑，其实注入的是别的东西）。
PREP_STEP_TEXT = """      # ------------------------------------------------------------------
      # ⚠️ 准备 licence：**secret 里的内容必须变成 .ulf 的 XML 原文**
      # ------------------------------------------------------------------
      # 2026-10-30 实测的真因：GameCI 的 CLI 会把 `$UNITY_LICENSE` 的内容
      # **原样**写成 `UnityLicenseFile.ulf` 再让 Unity 去加载它。而 secret 里存的是
      # **base64** → Unity 的 XML 解析器在第 1 个字符就失败：
      #   [Licensing::Client] Error: Code 400 ... (status: Cannot load ULF license:
      #       Data at the root level is invalid. Line 1, position 1.)
      # （base64 文本的第一个字符是 `P`，不是 `<` → 「root level 无效」）
      #
      # GameCI 官方 FAQ 对同一类问题的处置就是「CI 里存 base64，**流水线里先解码**」。
      # → 这里两种都兼容：raw XML 直接用；base64 先解码。
      #    并且**先校验是不是合法 XML** —— 不合法就在这里**立刻**报红，
      #    而不是让 Unity 跑 5 分钟后才吐一句谁都看不懂的 licensing 错误。
      #
      # ⚠️ 解码后的内容**不是** secret 的字面值 → GitHub 不会自动遮蔽它
      #    → 所以先把每一行登记成 runtime mask。
      - name: 准备 licence（base64 → .ulf 原文，并校验是合法 XML）
        env:
          UNITY_LICENSE: ${{ secrets.UNITY_LICENSE }}
        run: |
          set -euo pipefail
          src="$RUNNER_TEMP/Unity_lic.ulf"
          if [ "${UNITY_LICENSE:0:1}" = "<" ]; then
            echo "::notice::licence 已是 .ulf 原文（XML），原样使用"
            printf '%s' "$UNITY_LICENSE" > "$src"
          else
            echo "::notice::licence 是 base64 —— 先解码（GameCI FAQ 的做法）"
            if ! printf '%s' "$UNITY_LICENSE" | tr -d '\\r\\n ' | base64 -d > "$src"; then
              echo "::error::UNITY_LICENSE 既不是 XML、也不是合法 base64 —— 请确认 secret 的内容"
              exit 1
            fi
          fi
          if [ ! -s "$src" ]; then
            echo "::error::licence 内容为空（secret 没配好？）"
            exit 1
          fi
          # 先遮蔽，再校验 —— 免得报错的时候把 licence 内容打进日志
          # ⚠️ `.ulf` 原文**结尾没有换行符**（本机实测：2541 字节，以 `</root>` 收尾）
          #    → `read` 读到最后一行时返回非 0 → 不加 `|| [ -n "$line" ]` 的话
          #    **最后一行不会被登记成 mask**（可能随报错打进日志）。
          while IFS= read -r line || [ -n "$line" ]; do
            if [ -n "$line" ]; then echo "::add-mask::$line"; fi
          done < "$src"
          # 校验：必须是**合法 XML**（Unity 报的就是这个错，只是它报得太晚）
          if ! python3 -c "import sys,xml.etree.ElementTree as ET; ET.parse(sys.argv[1])" "$src"; then
            echo "::error::licence 不是合法 XML"
            exit 1
          fi
          # 交给后面的步骤（Unity action）—— 必须走 GITHUB_ENV，
          # 因为 action 步骤自己的 env 会**覆盖**这里的值。
          # ⚠️ GITHUB_ENV 的多行值用 heredoc 写法：结束分隔符**必须独占一行**。
          #    而 `.ulf` 原文**结尾没有换行符** → 直接 `cat` 的话，
          #    `RO_LIC_EOF` 会**粘在 `</root>` 后面** →
          #      Error: Invalid value. Matching delimiter not found 'RO_LIC_EOF'
          #    → runner 是在步骤**结束之后**解析环境文件时才报这个错
          #    → 报错位置离原因很远（上一轮就是这么白查了一轮）。
          #    → 所以这里必须先把内容补一个换行符。
          {
            echo "UNITY_LICENSE<<RO_LIC_EOF"
            cat "$src"
            printf '\\n'
            echo "RO_LIC_EOF"
          } >> "$GITHUB_ENV"
          # 自检：结束分隔符必须**恰好**在独立的一行上。
          #   0 行 = 没写进去；2 行 = licence 内容里混进了同名行
          #        → runner 在第一处同名行就截断 → 值被**截短** → Unity 加载不了。
          # 这一条把「runner 在步骤之后才报的错」变成「这一步当场报红」。
          lic_eof_count=$(grep -cx 'RO_LIC_EOF' "$GITHUB_ENV" || true)
          if [ "$lic_eof_count" != "1" ]; then
            echo "::error::GITHUB_ENV 里的 heredoc 结束分隔符不在独立行上（找到 $lic_eof_count 行）"
            exit 1
          fi
"""

LICENCE_DECODE_LINE = (
    "            if ! printf '%s' \"$UNITY_LICENSE\" | tr -d '\\r\\n ' "
    "| base64 -d > \"$src\"; then\n"
)

# Unity CI 矩阵的三个版本（**两个作业都必须是这一份** —— C23 盯着）。
#
# ⚠️ 这份清单是**用例的注入点**，所以它必须与 workflow 里的原文**逐字一致**；
# 对不上时自检会打印 BROKEN「注入点不存在」—— 那是**正确**的信号（用例过期了）。
UNITY_MATRIX_THREE_VERSIONS = (
    "          - \"2021.3.45f2\"\n"
    "          - \"2022.3.62f1\"\n"
    "          - \"6000.3.25f1\"\n"
)

WORKFLOW_CASES = (
    (
        "C18",
        "unity-editmode 的 max-parallel 被删掉（矩阵内并发激活）",
        "unity-editmode",
        "      max-parallel: 1\n",
        ("unity-editmode", "max-parallel"),
        None,
    ),
    (
        "C18",
        "unity-il2cpp 的 max-parallel 被删掉",
        "unity-il2cpp",
        "      max-parallel: 1\n",
        ("unity-il2cpp", "max-parallel"),
        None,
    ),
    (
        "C18",
        "unity-il2cpp 的 needs 被删掉（跨作业并发激活）",
        "unity-il2cpp",
        "    needs: [unity-editmode]\n",
        ("unity-il2cpp", "needs"),
        None,
    ),
    (
        "C18",
        "workflow 的 concurrency 组被删掉（跨运行并发激活）",
        None,
        "concurrency:\n  group: unity-licence\n  cancel-in-progress: false\n",
        ("concurrency",),
        None,
    ),
    (
        "C18",
        "unity-editmode 的 unityVersion 矩阵被清空（什么都不跑却显示绿）",
        "unity-editmode",
        # ⚠️ 矩阵放开成三个版本后，这条 needle **必须跟着改**：
        #    原来只删得掉一行 → 矩阵里还剩两个 → **矩阵并不空** →
        #    那条断言不会红 → 这条变异就会「逃过」（而自检会显示 BROKEN/逃过，
        #    不会显示「用例过期」）。所以这里删的是**整个列表**。
        UNITY_MATRIX_THREE_VERSIONS,
        ("unity-editmode", "unityVersion"),
        None,
    ),
    (
        "C18",
        "unity-editmode 的 UNITY_LICENSE 引用被删掉（跑起来必红）",
        "unity-editmode",
        "          UNITY_LICENSE: ${{ secrets.UNITY_LICENSE }}\n",
        ("UNITY_LICENSE",),
        None,
    ),
    (
        "C18",
        "unity-editmode 的矩阵里被塞进从来没有发布过的版本号 2021.3.62f1",
        "unity-editmode",
        "          - \"2022.3.62f1\"\n",
        ("linux-il2cpp", "2021.3.62f1"),
        "          - \"2021.3.62f1\"\n          - \"2022.3.62f1\"\n",
    ),
    # --- C23：矩阵覆盖与两个作业的一致性 ---------------------------------
    (
        "C23",
        "unity-editmode 的矩阵里被删掉了最低支持版本 2021.3",
        "unity-editmode",
        "          - \"2021.3.45f2\"\n",
        ("没有覆盖 package.json 声明的最低支持版本", "unity-editmode"),
        None,
    ),
    (
        "C23",
        "unity-il2cpp 的版本表与 unity-editmode 不一致（少跑一个版本）",
        "unity-il2cpp",
        UNITY_MATRIX_THREE_VERSIONS,
        ("版本表不一致", "unity-il2cpp"),
        "          - \"2021.3.45f2\"\n          - \"2022.3.62f1\"\n",
    ),
    # --- C19：磁盘余量与失败诊断 -------------------------------------------
    (
        "C19",
        "unity-editmode 的腾磁盘步骤被删掉（拉镜像前不腾空间）",
        "unity-editmode",
        DISK_STEP_TEXT,
        ("unity-editmode", "回收空间"),
        None,
    ),
    (
        "C19",
        "unity-il2cpp 的腾磁盘步骤被挪到 Unity action 之后（顺序错了）",
        "unity-il2cpp",
        DISK_STEP_TEXT + "\n" + PREP_STEP_TEXT + "\n" + IL2CPP_ACTION_TEXT,
        ("unity-il2cpp", "之后"),
        PREP_STEP_TEXT + "\n" + IL2CPP_ACTION_TEXT + "\n" + DISK_STEP_TEXT,
    ),
    (
        "C19",
        "unity-il2cpp 的失败诊断步骤被删掉（红了也不知道真实原因）",
        "unity-il2cpp",
        DIAG_STEP_TEXT,
        ("unity-il2cpp", "daemon"),
        None,
    ),
    (
        "C19",
        "unity-editmode 的诊断步骤不再打印 docker daemon 日志",
        "unity-editmode",
        "          sudo journalctl -u docker --no-pager -n 150\n",
        ("unity-editmode", "daemon"),
        None,
    ),
    # --- C20：check run 权限 ---------------------------------------------------
    (
        "C20",
        "workflow 的 checks: write 权限被删掉（GameCI 建 check run 会 403）",
        None,
        "  checks: write\n",
        ("checks", "403"),
        None,
    ),
    # --- C21：licence 必须先解码成 .ulf 原文 ----------------------------------
    (
        "C21",
        "unity-editmode 的 licence 没有被解码（secret 里是 base64 → Unity 加载不了）",
        "unity-editmode",
        LICENCE_DECODE_LINE,
        ("准备 licence",),
        "            if false; then\n",
    ),
    # --- C22：GITHUB_ENV 的结束分隔符必须独占一行 ----------------------------
    # ⚠️ 下面三条的注入片段**必须与 workflow 原文逐字节一致** ——
    #    片段对不上时 `_edit_in_job` 会返回 None → 用例被标成 BROKEN →
    #    自检「全绿」但那条保护**从没被验证过**。
    # ⚠️ 片段里的 `\n` 必须写成 `\\n` —— 否则 Python 会把它当成**真换行**，
    #    片段就与原文对不上了（第一版就是这么 BROKEN 的）。
    (
        "C22",
        "unity-editmode 写 GITHUB_ENV 时没补换行（结束分隔符粘在 </root> 后面）",
        "unity-editmode",
        """            cat "$src"
            printf '\\n'
            echo "RO_LIC_EOF"
""",
        ("换行", "RO_LIC_EOF"),
        """            cat "$src"
            echo "RO_LIC_EOF"
""",
    ),
    (
        "C22",
        "unity-il2cpp 没有自检 GITHUB_ENV 里的结束分隔符是否独占一行",
        "unity-il2cpp",
        """          lic_eof_count=$(grep -cx 'RO_LIC_EOF' "$GITHUB_ENV" || true)
          if [ "$lic_eof_count" != "1" ]; then
            echo "::error::GITHUB_ENV 里的 heredoc 结束分隔符不在独立行上（找到 $lic_eof_count 行）"
            exit 1
          fi
""",
        ("自检", "GITHUB_ENV"),
        None,
    ),
    (
        "C22",
        "unity-editmode 遮蔽 licence 时没处理最后一行（.ulf 结尾没有换行符）",
        "unity-editmode",
        """          while IFS= read -r line || [ -n "$line" ]; do
""",
        ("最后一行",),
        """          while IFS= read -r line; do
""",
    ),
    (
        "C21",
        "unity-il2cpp 的 Unity action 又从 secret 直取 licence（会覆盖解码后的值）",
        "unity-il2cpp",
        "        env:\n          UNITY_EMAIL: ${{ secrets.UNITY_EMAIL }}\n",
        ("覆盖",),
        "        env:\n"
        "          UNITY_LICENSE: ${{ secrets.UNITY_LICENSE }}\n"
        "          UNITY_EMAIL: ${{ secrets.UNITY_EMAIL }}\n",
    ),
)


def _job_line_ranges(lines):
    """找出 `jobs:` 段里每个作业的 (起始行, 结束行) 区间。"""
    starts = []
    in_jobs = False
    for i, ln in enumerate(lines):
        if re.match(r"^jobs:\s*$", ln):
            in_jobs = True
            continue
        if not in_jobs:
            continue
        m = re.match(r"^  ([A-Za-z0-9_-]+):\s*$", ln)
        if m:
            starts.append((m.group(1), i))
    ranges = {}
    for idx, (jid, start) in enumerate(starts):
        end = starts[idx + 1][1] if idx + 1 < len(starts) else len(lines)
        ranges[jid] = (start, end)
    return ranges


def _edit_in_job(text, job_id, needle, replacement=""):
    """在作业块内把一段原文替换成 `replacement`（默认 = 删掉），返回新文本；找不到返回 None。

    `job_id` 为 None 时改整份文件里的第一处；否则**只在那个作业的块里**改。

    ⚠️ 「只在那个作业的块里」不是洁癖 —— 同名片段在两个作业里各出现一次，
       不限定的话「删掉 il2cpp 的」实际删的是 editmode 的。
    """
    lines = text.splitlines(keepends=True)
    n = needle.count("\n")

    if job_id is None:
        chunk = "".join(lines)
        if needle not in chunk:
            return None
        return chunk.replace(needle, replacement, 1)

    ranges = _job_line_ranges(lines)
    if job_id not in ranges:
        return None
    start, end = ranges[job_id]
    for i in range(start, end):
        if "".join(lines[i:i + n]) == needle:
            lines[i:i + n] = replacement.splitlines(keepends=True)
            return "".join(lines)
    return None


IGNORED = shutil.ignore_patterns(
    ".git", "build", "obj", "__pycache__", "*.pyc",
    # Unity 生成的目录（自检用不到，拷贝很慢）
    "Library", "Temp", "Logs", "UserSettings",
)


def copy_package(destination: str) -> str:
    """把 **包**、**CI 测试工程** 与 **Unity CI 的 workflow** 复制到 destination。

    布局必须与真实仓库一致：

        <destination>/core/bindings/unity/               ← 包
        <destination>/core/bindings/unity-ci/            ← CI 测试工程（包的兄弟）
        <destination>/.github/workflows/unity-tests.yml  ← Unity CI 的 workflow

    ⚠️ 这一条不是洁癖：
      · C17 会检查「测试工程在包目录之外」且「`file:` 路径解析到包根」；
      · C18 会检查「workflow 在 `.github/workflows/` 下」且「licence 串行三道闸齐全」。
    若这里不复制测试工程与 workflow，C17 / C18 在自检里就会 **恒红** →
    **每个用例都会「被抓住」** → 自检变成「什么都能抓」，等于没有。
    """
    bindings = os.path.join(destination, "core", "bindings")
    os.makedirs(bindings, exist_ok=True)

    package_dest = os.path.join(bindings, PACKAGE_DIR_NAME)
    shutil.copytree(PACKAGE_ROOT, package_dest, ignore=IGNORED, dirs_exist_ok=True)

    if os.path.isdir(HARNESS_SOURCE):
        shutil.copytree(
            HARNESS_SOURCE,
            os.path.join(bindings, HARNESS_DIR_NAME),
            ignore=IGNORED,
            dirs_exist_ok=True,
        )

    wf_src = os.path.join(REPO_ROOT, UNITY_CI_WORKFLOW_REL)
    if os.path.isfile(wf_src):
        wf_dst = os.path.join(destination, UNITY_CI_WORKFLOW_REL)
        os.makedirs(os.path.dirname(wf_dst), exist_ok=True)
        shutil.copy2(wf_src, wf_dst)

    # C26 需要读 **Kotlin 源码** 才能判「这个类是不是 `object`」。
    # 只复制被 Java 桥 import 的那几个文件（复制整个 Kotlin 工程太慢）。
    for rel in KOTLIN_SOURCES_FOR_C26:
        src = os.path.join(REPO_ROOT, rel.replace("/", os.sep))
        if not os.path.isfile(src):
            continue
        dst = os.path.join(destination, rel.replace("/", os.sep))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy2(src, dst)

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


def judge(check_id: str, label: str, code: int, output: str, verbose: bool,
          reason=None) -> bool:
    """断言：检查器 **抓到了** 这条注入的缺陷，且输出点名了 **正确的检查项与理由**。

    ⚠️ 必须点名具体检查项 —— 只看「退出码非 0」是不够的：
    那只能证明「有东西坏了」，不能证明「坏的是我注入的那一条」。

    ⚠️ 还必须点名**正确的理由**（`reason`）：同一个作业里可能同时存在
    好几条缺陷，检查器抓到的是**另一条**照样会红 —— 那样这条用例就
    「证明了一个从没被验证过的保护」。
    """
    hits = re.findall(r"^HIT\t%s\t(.*)$" % check_id, output, re.M)
    if code == 0 or not hits:
        print("MISSED\t%s\t%s\t检查器没有抓住这个缺陷" % (check_id, label))
        if verbose:
            print(output)
        return False

    if reason:
        need = (reason,) if isinstance(reason, str) else tuple(reason)
        if not [h for h in hits if all(part in h for part in need)]:
            print("WRONGREASON\t%s\t%s\t抓到了，但没有一条同时点名 %s"
                  % (check_id, label, " + ".join(need)))
            if verbose:
                for h in hits:
                    print("        HIT\t%s\t%s" % (check_id, h))
            return False

    print("CAUGHT\t%s\t%s" % (check_id, label))
    if verbose:
        for line in output.splitlines():
            if line.startswith("HIT"):
                print("        %s" % line)
    return True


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
            if not judge(check_id, rel, code, output, args.verbose,
                         reason=CASE_REASONS.get(check_id)):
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

    # --- 用例三：改 workflow（它不在包目录里，单独一套机制）------------------
    for check_id, label, job_id, needle, reason, replacement in WORKFLOW_CASES:
        temp_root = tempfile.mkdtemp(prefix="ro-unity-selftest-")
        try:
            package_root = copy_package(temp_root)
            target = os.path.join(temp_root, UNITY_CI_WORKFLOW_REL)
            with open(target, "r", encoding="utf-8") as fh:
                text = fh.read()

            mutated = _edit_in_job(text, job_id, needle, replacement or "")
            if mutated is None:
                print("BROKEN\t%s\t%s\t注入点不存在（用例本身过期）" % (check_id, label))
                failures += 1
                continue

            with open(target, "w", encoding="utf-8") as fh:
                fh.write(mutated)

            code, output = run_checker(package_root)
            if not judge(check_id, label, code, output, args.verbose, reason):
                failures += 1
        finally:
            shutil.rmtree(temp_root, ignore_errors=True)

    # --- 用例四：原样不动时必须**保持绿** ------------------------------------
    # ⚠️ 没有这一条，门禁就可能变成「什么都能抓」——
    #    那样它报红时没人会当真（一个不被相信的门禁等于没有门禁）。
    temp_root = tempfile.mkdtemp(prefix="ro-unity-selftest-green-")
    try:
        package_root = copy_package(temp_root)
        code, output = run_checker(package_root)
        if code == 0:
            print("GREEN\tC19\t原样不动时检查器必须全绿\tOK")
        else:
            print("MISSED\tC19\t原样不动时检查器报红了 —— 检查项对真实仓库过严")
            failures += 1
            if args.verbose:
                print(output)
    finally:
        shutil.rmtree(temp_root, ignore_errors=True)

    total = len(CASES) + len(CREATE_CASES) + len(WORKFLOW_CASES) + 1
    print(
        "SELFTEST\tcases=%d\tcaught=%d\tmissed=%d"
        % (total, total - failures, failures)
    )
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
