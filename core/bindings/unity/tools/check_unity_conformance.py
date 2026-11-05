#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unity 绑定的静态一致性检查 —— 「在 Unity 里会静默炸掉」的那些坑。

为什么要有这个脚本
------------------
Unity 的原生桥接有几类错误 **编译期完全发现不了**，只会在真机上炸：

  * C# 里的 `DllImport(EntryPoint = "ro_unity_xxx")` 与 `.mm` 里的 `extern "C"`
    名字对不上 → 真机运行时抛 `EntryPointNotFoundException`；
  * C# 里的 `AndroidJavaClass.CallStatic("xxx")` 与 `.java` 里的方法名对不上
    → 真机运行时抛 `AndroidJavaException`；
  * 托管异常从 JNI / P/Invoke 边界逃出去 → **直接杀进程**；
  * 在工作线程里调用 `UnityEngine.*` → 抛「只能在主线程调用」，随机崩溃；
  * 漏掉 `[RuntimeInitializeOnLoadMethod]` → 编排器根本没挂上，游戏照常跑，
    **但 RO 静默失效**（最危险的一种：不报错，只是没用）。

这些都不是「Unity Editor 测试」能可靠覆盖的——Editor 里根本没有 Android VM，
也没有 iOS 运行时。所以本脚本做 **源码级** 的静态检查，在 CI 上 **不需要 Unity**。

检查项
------
  C1  C# 名字表 ↔ Java 方法名 ↔ Java 方法元数，逐个对应
  C2  C# 名字表 ↔ `.mm` 的 `extern "C"` 符号 ↔ `DllImport` 的 `EntryPoint`，逐个对应
  C3  iOS 原生桥 **不依赖 Swift 薄壳**：`Plugins/iOS/` 下无 `.swift`、
      `.mm` 无 `NSClassFromString` / `@protocol RoUnityBridgeShim`、且包含 `ro_core.h`
  C4  `CallStatic` / `Call` 的方法名必须在 `.java` 里存在，且实参数一致
  C5  `[RuntimeInitializeOnLoadMethod]` 的方法必须是 `static`，且至少有一个 `AfterSceneLoad`
  C6  `Runtime/Core/**` 不得引用 `UnityEngine`（纯程序集的机器可判定约束）
  C7  工作线程体（`new Thread` / `Task.Run` / `QueueUserWorkItem`）不得调用 `UnityEngine.*`
  C8  原生边界不得有托管异常逃逸（`try` 必有 `catch`，且不得 `throw;` 重抛）
  C9  不得有 TODO / FIXME / `NotImplementedException` / 空方法体
  C10 `.asmdef` 合法、引用可解析、Core 程序集 `noEngineReferences`
  C11 `package.json` 合法
  C12 每个 `.cs` 都被某个 `.asmdef` 覆盖；每个 `.cs` 都有文件头注释
  C13 C# 源码的括号配平
  C14 Unity 的 C# 侧 **不得** 使用规范事件的「探测方法名」
  C15 每个 `IRoTelemetryForwarder` 实现都实现了接口的全部方法
  C16 遥测转发实现里 **不得** 有后台线程 / 定时器
  C17 CI 测试工程必须在 **包目录之外**，且用 `file:` 正确引用本包、
      并把本包列入 `testables`（否则包里的 Tests/ 不编译 → CI 跑 0 个用例还显示绿）
  C18 Unity CI 的 workflow 必须在 `.github/workflows/` 下，且 licence 串行三道闸齐全
  C19 Unity CI 拉镜像前腾磁盘，且失败时打印 daemon 日志（真正的失败原因）
  C20 Unity CI 的 `permissions` 必须给 `checks: write`（否则测试过了作业却红）
  C21 Unity CI 的 licence 必须先解码成 `.ulf` 原文并校验（存 base64 必挂）
  C22 Unity CI 写 `GITHUB_ENV` 时结束分隔符必须独占一行
  C23 Unity CI 的版本矩阵必须**覆盖 package.json 声明的最低支持版本**，
      且两个 licence 作业的版本表必须**逐项一致**

用法
----
    python tools/check_unity_conformance.py            # 检查本包
    python tools/check_unity_conformance.py --verbose  # 附带明细

退出码：0 = 全部通过；1 = 有违规；2 = 用法 / IO 错误。

约束：仅使用 Python 3 标准库（与 `ro/scripts/lib/*` 一致）。
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import re
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except AttributeError:  # pragma: no cover - Python < 3.7
    pass

# ---------------------------------------------------------------------------
# 路径
# ---------------------------------------------------------------------------

REL_CS_NAMES_ANDROID = "Runtime/Interop/RoNativeNames.Android.cs"
REL_CS_NAMES_IOS = "Runtime/Interop/RoNativeNames.iOS.cs"
REL_CS_BRIDGE_ANDROID = "Runtime/Interop/RoNativeBridge.Android.cs"
REL_CS_BRIDGE_IOS = "Runtime/Interop/RoNativeBridge.iOS.cs"
REL_JAVA = "Plugins/Android/RoUnityBridge.java"
REL_MM = "Plugins/iOS/RoUnityBridge.mm"
REL_IOS_DIR = "Plugins/iOS"
REL_PACKAGE_JSON = "package.json"

REL_CORE_DIR = "Runtime/Core"
REL_INTEROP_DIR = "Runtime/Interop"

# 独立测试工程（不依赖 Unity 的 `dotnet test` 工程）。
#
# ⚠️ 它是 **C# 代码唯一的本机编译入口** —— Unity EditMode 那条路要 Unity，
#    而 Unity CI 至今没有本机证据。所以这里的路径写错 = 静默假绿（C24）。
REL_STANDALONE_DIR = os.path.join("Tests", "Standalone")
REL_STANDALONE_PROJ = "RoUnity.Standalone.Tests.csproj"

# 本包的 UPM 包名（`package.json` 的 `name`）。
PACKAGE_NAME = "com.ro.unity"

# CI 测试工程（Unity 工程）相对 **包根** 的位置。
#
# ⚠️ 它必须在包目录 **之外** —— 理由见 `check_c17_test_harness_layout`。
#    仓库里的实际布局：`core/bindings/unity`（包）与 `core/bindings/unity-ci`
#    （测试工程）是 **兄弟**。
REL_HARNESS_DIR = os.path.join("..", "unity-ci", "TestProject")

# Unity CI 的 workflow 相对 **包根** 的位置。
#
# ⚠️ 它必须在 `.github/workflows/` 下 —— GitHub **只认那个目录**。
#    它此前放在 `core/bindings/unity-ci/unity-tests.yml`，于是 GitHub
#    **从来没跑过它**（而那段 CI 片段一直看起来是「已就位」的）。
REL_UNITY_CI_WORKFLOW = os.path.join(
    "..", "..", "..", ".github", "workflows", "unity-tests.yml"
)

# 「片段」的旧位置。**只允许存在 workflow 一份** —— 两份 YAML 迟早漂移，
# 而漂移的那份正是「真正在跑」的那份的风险来源。
REL_UNITY_CI_FRAGMENT = os.path.join("..", "unity-ci", "unity-tests.yml")

# Unity CI 里必须串行的两个 licence 作业。
UNITY_CI_LICENCE_JOBS = ("unity-editmode", "unity-il2cpp")

# GameCI 要的三个 secret。少一个就是「跑起来必红」。
UNITY_CI_SECRETS = ("UNITY_LICENSE", "UNITY_EMAIL", "UNITY_PASSWORD")

# Unity 自己生成的目录（扫描时要跳过，否则会把 `Library/` 里的东西当成源码）。
UNITY_GENERATED_DIRS = (".git", "Library", "Temp", "Logs", "UserSettings", "obj", "bin")

# 遥测转发（T1.5 欠账②）
REL_TELEMETRY_INTERFACE = "Runtime/Core/IRoTelemetryForwarder.cs"
REL_TELEMETRY_OPTIONS = "Runtime/Core/RoTelemetryOptions.cs"

# ---------------------------------------------------------------------------
# 规范事件的「探测方法名」
# ---------------------------------------------------------------------------
#
# 这份名单 **不是** 本脚本自己定的——它抄自闭源仓的成熟度门禁
# （`scripts/check-maturity-dimensions.py` 的 `event_producers[*].methods`）。
#
# 那个门禁会 **扫公开仓的生产源码** 找这些方法名的 **调用点**，
# 据此判定「哪个平台产出了哪些规范格式事件」。
#
# 而 Unity 的 C# 侧 **不产出** 规范格式事件（那是 **原生侧** 的事）：
# C# 只把编排事实转发过去。所以 C# 侧 **不得** 用这些名字——
# 一旦用了，门禁会把 Unity 判成规范事件产出方，
# 而登记表还写着「Unity 不产出」→ **登记与现实对不上，当场报红**。
#
# 抄这份名单的唯一真源是闭源仓的登记表；公开仓这边 **不允许** 有私有仓的名字，
# 因此这里只写方法名清单，并在注释里说明出处。
SPEC_EVENT_PROBE_METHODS = (
    "sessionStart",
    "emitSessionStart",
    "sessionEnd",
    "emitSessionEnd",
    "endSession",
    "sdkInitBegin",
    "emitSdkInitBegin",
    "sdkInitEnd",
    "emitSdkInitEnd",
    "sdkInitSkipped",
    "emitSdkInitSkipped",
    "circuitOpen",
    "emitCircuitOpen",
    "consentState",
    "emitConsentState",
    "budgetExceeded",
    "emitBudgetExceeded",
)

# 成员调用：`.name(`。
CS_MEMBER_CALL_RE = re.compile(r"\.\s*([A-Za-z_][A-Za-z0-9_]*)\s*\(")

# 接口方法声明：`bool Install(RoTelemetryOptions options);`
CS_INTERFACE_METHOD_RE = re.compile(
    r"^\s*(?:bool|void|int|string)\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(([^)]*)\)\s*;",
    re.M,
)

# 接口属性声明：`bool IsInstalled { get; }`
CS_INTERFACE_PROPERTY_RE = re.compile(
    r"^\s*(?:bool|void|int|string)\s+([A-Za-z_][A-Za-z0-9_]*)\s*\{\s*get;\s*\}",
    re.M,
)

# 类实现 `IRoTelemetryForwarder`。
CS_FORWARDER_IMPL_RE = re.compile(
    r"\bclass\s+([A-Za-z_][A-Za-z0-9_]*)\s*:[^{]*\bIRoTelemetryForwarder\b"
)

# 带方法体的方法声明（用来数参数）。
CS_METHOD_WITH_BODY_RE = re.compile(
    r"(?:public|internal|private|protected)\s+"
    r"(?:static\s+|override\s+|virtual\s+|sealed\s+|new\s+)*"
    r"([A-Za-z_][A-Za-z0-9_]*)\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(([^)]*)\)\s*\{"
)

# 带 getter 的属性声明（`public bool IsInstalled { get { ... } }`）。
CS_PROPERTY_WITH_BODY_RE = re.compile(
    r"(?:public|internal|private|protected)\s+"
    r"(?:static\s+|override\s+|virtual\s+|sealed\s+|new\s+)*"
    r"([A-Za-z_][A-Za-z0-9_]*)\s+([A-Za-z_][A-Za-z0-9_]*)\s*\{\s*get"
)

# 后台线程 / 定时器 —— 遥测转发实现里 **不许** 有。
#
# ⚠️ **全限定的写法同样要抓**：`new Thread(` 与 `new System.Threading.Thread(`
# 是同一件事——只认短写法的话，写全限定名就绕过去了（变异测试实测过）。
THREAD_SPAWN_RE = re.compile(
    r"(?:new\s+(?:System\.Threading\.)?Thread\s*\(|Task\.Run\s*\(|"
    r"ThreadPool\.QueueUserWorkItem\s*\(|"
    r"new\s+(?:System\.Threading\.)?Timer\s*\()"
)

# 工作线程里允许出现的 UnityEngine API（Unity 官方保证线程安全的那几个）。
WORKER_SAFE_UNITY_PREFIXES = (
    "UnityEngine.Debug.Log",
)


# ---------------------------------------------------------------------------
# 通用工具
# ---------------------------------------------------------------------------


def read_text(path: str) -> str:
    with open(path, "r", encoding="utf-8") as fh:
        return fh.read()


def strip_comments(text: str) -> str:
    """去掉 C 系语言的注释，**保留行数与列位置**（用空格替换）。

    自己写状态机而不是用正则，是因为正则分不清字符串里的 `//` 与注释里的 `"`。
    """
    out = []
    i = 0
    n = len(text)
    state = "code"
    while i < n:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ""

        if state == "code":
            if ch == "/" and nxt == "/":
                out.append("  ")
                i += 2
                state = "line"
                continue
            if ch == "/" and nxt == "*":
                out.append("  ")
                i += 2
                state = "block"
                continue
            if ch == '"':
                out.append(ch)
                i += 1
                state = "string"
                continue
            if ch == "'":
                out.append(ch)
                i += 1
                state = "char"
                continue
            out.append(ch)
            i += 1
            continue

        if state == "line":
            if ch == "\n":
                out.append("\n")
                state = "code"
            else:
                out.append(" ")
            i += 1
            continue

        if state == "block":
            if ch == "*" and nxt == "/":
                out.append("  ")
                i += 2
                state = "code"
                continue
            out.append("\n" if ch == "\n" else " ")
            i += 1
            continue

        if state == "string":
            out.append(ch)
            i += 1
            if ch == "\\" and i < n:
                out.append(text[i])
                i += 1
            elif ch == '"':
                state = "code"
            continue

        if state == "char":
            out.append(ch)
            i += 1
            if ch == "\\" and i < n:
                out.append(text[i])
                i += 1
            elif ch == "'":
                state = "code"
            continue

    return "".join(out)


def line_of(text: str, index: int) -> int:
    return text.count("\n", 0, index) + 1


def split_top_level(text: str) -> list:
    """按顶层逗号切分（忽略括号 / 方括号 / 尖括号内的逗号）。"""
    parts = []
    depth = 0
    current = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch in "([{<":
            depth += 1
        elif ch in ")]}>":
            depth -= 1
        if ch == "," and depth == 0:
            parts.append("".join(current).strip())
            current = []
            i += 1
            continue
        current.append(ch)
        i += 1
    tail = "".join(current).strip()
    if tail:
        parts.append(tail)
    return parts


def match_brace(text: str, open_index: int) -> int:
    """给定 `{` 的下标，返回配对的 `}` 的下标；找不到返回 -1。"""
    depth = 0
    i = open_index
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


# ---------------------------------------------------------------------------
# 名字表解析
# ---------------------------------------------------------------------------

CS_CONST_RE = re.compile(r"internal\s+const\s+string\s+(\w+)\s*=\s*\"([^\"]+)\"\s*;")


def parse_cs_name_table(text: str) -> dict:
    """解析 `RoNativeNames.*.cs`：{操作名: 原生方法名}。"""
    table = {}
    for match in CS_CONST_RE.finditer(strip_comments(text)):
        table[match.group(1)] = match.group(2)
    return table


# ---------------------------------------------------------------------------
# Java 解析
# ---------------------------------------------------------------------------

JAVA_METHOD_RE = re.compile(
    r"public\s+static\s+(?:final\s+)?([\w<>\[\].]+)\s+(\w+)\s*\(", re.M
)


def parse_java_methods(text: str) -> dict:
    """解析 `.java`：{方法名: 参数个数}。"""
    code = strip_comments(text)
    methods = {}
    for match in JAVA_METHOD_RE.finditer(code):
        name = match.group(2)
        args = parse_java_param_count(code, match.end() - 1)
        if name not in methods:
            methods[name] = args
    return methods


def parse_java_param_count(code: str, open_paren_index: int) -> int:
    """从 `(` 处数出参数个数（按顶层逗号切分）。"""
    depth = 0
    i = open_paren_index
    n = len(code)
    body_start = None
    while i < n:
        ch = code[i]
        if ch == "(":
            depth += 1
            if depth == 1:
                body_start = i + 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                body = code[body_start:i].strip()
                if not body:
                    return 0
                return len(split_top_level(body))
        i += 1
    return 0


# ---------------------------------------------------------------------------
# ObjC++ / Swift 解析
# ---------------------------------------------------------------------------

OBJC_EXTERN_RE = re.compile(r"extern\s+\"C\"\s*\{", re.M)


def parse_objc_extern_symbols(text: str) -> dict:
    """解析 `.mm` 的 `extern "C"` 块：{符号名: 参数个数}。"""
    code = strip_comments(text)
    start = OBJC_EXTERN_RE.search(code)
    if not start:
        return {}

    open_brace = code.index("{", start.start())
    close_brace = match_brace(code, open_brace)
    if close_brace < 0:
        return {}

    block = code[open_brace:close_brace]
    symbols = {}
    # 形如：  int64_t ro_unity_create_session(const void *bytes, int32_t length) {
    pattern = re.compile(
        r"(?:^|\n)\s*(?:const\s+)?[\w]+\s+\*?\s*(ro_unity_\w+)\s*\(", re.M
    )
    for match in pattern.finditer(block):
        name = match.group(1)
        args = count_call_args(block, match.end() - 1)
        if name not in symbols:
            symbols[name] = args
    return symbols


def count_call_args(text: str, open_paren_index: int) -> int:
    depth = 0
    i = open_paren_index
    n = len(text)
    body_start = None
    while i < n:
        ch = text[i]
        if ch == "(":
            depth += 1
            if depth == 1:
                body_start = i + 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                body = text[body_start:i].strip()
                if not body:
                    return 0
                return len(split_top_level(body))
        i += 1
    return 0


# ObjC 里这些关键字后面跟的 `{}` 是控制流块，不是方法体。
OBJC_CONTROL_KEYWORDS = (
    "catch", "if", "for", "foreach", "while", "switch", "lock", "using",
    "fixed", "else", "do", "synchronized",
)


# ---------------------------------------------------------------------------
# C# 解析
# ---------------------------------------------------------------------------

CS_DLLIMPORT_RE = re.compile(
    r"\[DllImport\(\s*\"__Internal\"\s*,\s*EntryPoint\s*=\s*\"([^\"]+)\"\s*\)\]"
)
# `CallStatic<T>("名字", ...)` 或 `CallStatic<T>(RoNativeNames.名字, ...)`。
# 方法名可以是 **字符串字面量**，也可以是 **名字表里的常量**——两种都要认。
CS_CALL_RE = re.compile(
    r"\bCall(?:Static)?(?:<[^>]*>)?\s*\(\s*(\"[^\"]+\"|[\w]+(?:\.[\w]+)*)"
)


def parse_cs_dllimports(text: str) -> dict:
    """解析 `[DllImport("__Internal", EntryPoint = "X")]`：{X: 出现次数}。"""
    code = strip_comments(text)
    found = {}
    for match in CS_DLLIMPORT_RE.finditer(code):
        found[match.group(1)] = found.get(match.group(1), 0) + 1
    return found


def parse_cs_calls(text: str) -> list:
    """解析 `CallStatic<T>(...)` / `Call<T>(...)` 调用点。

    返回 (方法名原始记号, 实参个数, 行号)；**实参个数不含方法名本身**。
    """
    code = strip_comments(text)
    results = []
    for match in CS_CALL_RE.finditer(code):
        raw = match.group(1)
        # 找到这一整个调用的记号个数。
        open_paren = code.index("(", match.start())
        total = count_call_args(code, open_paren)
        # 第 1 个记号是方法名，其余才是真实实参。
        results.append((raw, max(0, total - 1), line_of(code, match.start())))
    return results


CS_EXTERN_DECL_RE = re.compile(
    r"(?:private|public|internal)?\s*static\s+extern\s+([\w*]+)\s+(\w+)\s*\(([^)]*)\)"
)


def parse_cs_extern_decls(text: str) -> dict:
    """解析 P/Invoke 的 `static extern` 声明：{方法名: 参数个数}。"""
    code = strip_comments(text)
    decls = {}
    for match in CS_EXTERN_DECL_RE.finditer(code):
        name = match.group(2)
        params = match.group(3).strip()
        count = 0 if not params else len(split_top_level(params))
        decls[name] = count
    return decls


# ---------------------------------------------------------------------------
# 检查项
# ---------------------------------------------------------------------------


class Report:
    def __init__(self) -> None:
        self.findings = []
        self.passes = 0

    def fail(self, check: str, where: str, message: str) -> None:
        self.findings.append("%s\t%s\t%s" % (check, where, message))

    def ok(self) -> None:
        self.passes += 1


def check_c1_android_names(root: str, report: Report) -> None:
    """C# 名字表 ↔ Java 方法名 ↔ 参数个数。"""
    cs_path = os.path.join(root, REL_CS_NAMES_ANDROID)
    java_path = os.path.join(root, REL_JAVA)
    if not (os.path.isfile(cs_path) and os.path.isfile(java_path)):
        report.fail("C1", REL_CS_NAMES_ANDROID, "文件缺失")
        return

    table = parse_cs_name_table(read_text(cs_path))
    methods = parse_java_methods(read_text(java_path))

    if not table:
        report.fail("C1", REL_CS_NAMES_ANDROID, "没有解析到任何名字常量")
        return

    for op, native in sorted(table.items()):
        if native not in methods:
            report.fail("C1", REL_JAVA, "Java 缺少方法 %s（对应操作 %s）" % (native, op))
        else:
            report.ok()

    # 反向：Java 里不应有名字表之外的 public static 方法。
    for name in sorted(methods):
        if name not in table.values():
            report.fail("C1", REL_JAVA, "Java 方法 %s 不在 C# 名字表里" % name)


def check_c2_ios_names(root: str, report: Report) -> None:
    """C# 名字表 ↔ `.mm` 的 extern "C" 符号 ↔ DllImport 的 EntryPoint。"""
    cs_path = os.path.join(root, REL_CS_NAMES_IOS)
    mm_path = os.path.join(root, REL_MM)
    bridge_path = os.path.join(root, REL_CS_BRIDGE_IOS)
    if not (os.path.isfile(cs_path) and os.path.isfile(mm_path) and os.path.isfile(bridge_path)):
        report.fail("C2", REL_CS_NAMES_IOS, "文件缺失")
        return

    table = parse_cs_name_table(read_text(cs_path))
    symbols = parse_objc_extern_symbols(read_text(mm_path))
    imports = parse_cs_dllimports(read_text(bridge_path))

    if not table:
        report.fail("C2", REL_CS_NAMES_IOS, "没有解析到任何名字常量")
        return

    for op, native in sorted(table.items()):
        if native not in symbols:
            report.fail("C2", REL_MM, "缺少 extern \"C\" 符号 %s（对应操作 %s）" % (native, op))
        else:
            report.ok()

    for op, native in sorted(table.items()):
        if native not in imports:
            report.fail("C2", REL_CS_BRIDGE_IOS, "缺少 [DllImport] EntryPoint=%s（操作 %s）" % (native, op))
        else:
            report.ok()

    # 反向：`.mm` 里不应有名字表之外的符号；`DllImport` 不应指向不存在的符号。
    for name in sorted(symbols):
        if name not in table.values():
            report.fail("C2", REL_MM, "extern \"C\" 符号 %s 不在 C# 名字表里" % name)

    for name in sorted(imports):
        if name not in symbols:
            report.fail("C2", REL_CS_BRIDGE_IOS, "DllImport EntryPoint=%s 在 .mm 里不存在" % name)


def check_c3_no_swift_shell(root: str, report: Report) -> None:
    """iOS 原生桥 **不依赖 Swift 薄壳**。

    旧版这里比的是「`.mm` 的 `@protocol` 选择器 ↔ Swift 薄壳的 `@objc(...)` 选择器」。
    现在 Swift 薄壳 **已被删除**（`RoUnityBridgeSwift.swift` 不再随包提供），
    改由 Swift 包本身的 C ABI（`ro_core_*`）承担——见 `spec/c-abi.md`。

    因此这一项检查的是 **新的硬约束**：

    1. `Plugins/iOS/` 下 **不得有任何 `.swift` 源文件**
       （Unity **不保证** 编译 `Assets/Plugins/iOS/` 下的 `.swift`）；
    2. `.mm` 里 **不得** 再出现薄壳机制
       （`NSClassFromString` / `@protocol RoUnityBridgeShim` / `RoUnityBridgeSwift`）；
    3. `.mm` **必须** `#include "ro_core.h"`（C ABI 的声明真源）。
    """
    ios_dir = os.path.join(root, REL_IOS_DIR)
    if not os.path.isdir(ios_dir):
        report.fail("C3", REL_IOS_DIR, "目录缺失")
        return

    swift_files = []
    for dirpath, _dirnames, filenames in os.walk(ios_dir):
        for name in sorted(filenames):
            if name.endswith(".swift"):
                rel = os.path.relpath(os.path.join(dirpath, name), root).replace(os.sep, "/")
                swift_files.append(rel)
    if swift_files:
        report.fail("C3", REL_IOS_DIR,
                    "iOS 插件目录里不得有 .swift 源文件（Unity 不保证编译它们）：%s"
                    % ", ".join(swift_files))
    else:
        report.ok()

    mm_path = os.path.join(root, REL_MM)
    if not os.path.isfile(mm_path):
        report.fail("C3", REL_MM, "文件缺失")
        return

    code = strip_comments(read_text(mm_path))
    for token in ("NSClassFromString", "RoUnityBridgeShim", "RoUnityBridgeSwift"):
        if token in code:
            report.fail("C3", REL_MM,
                        "仍然依赖 Swift 薄壳（出现 `%s`）——应改为直接调用 `ro_core_*`" % token)
            break
    else:
        report.ok()

    if re.search(r'#include\s*"ro_core\.h"', code):
        report.ok()
    else:
        report.fail("C3", REL_MM, "没有 `#include \"ro_core.h\"`")


def check_c4_android_calls(root: str, report: Report) -> None:
    """C# 的 `CallStatic` 调用 ↔ Java 方法名与实参数。"""
    cs_path = os.path.join(root, REL_CS_BRIDGE_ANDROID)
    java_path = os.path.join(root, REL_JAVA)
    names_path = os.path.join(root, REL_CS_NAMES_ANDROID)
    if not (os.path.isfile(cs_path) and os.path.isfile(java_path) and os.path.isfile(names_path)):
        report.fail("C4", REL_CS_BRIDGE_ANDROID, "文件缺失")
        return

    methods = parse_java_methods(read_text(java_path))
    table = parse_cs_name_table(read_text(names_path))

    calls = parse_cs_calls(read_text(cs_path))
    if not calls:
        report.fail("C4", REL_CS_BRIDGE_ANDROID, "没有解析到任何 CallStatic 调用（检查器本身有问题）")
        return

    for raw, arg_count, lineno in calls:
        if raw.startswith('"'):
            name = raw[1:-1]
        else:
            # 名字表里的常量（可能是 `RoNativeNames.CreateSession`）：解析成真正的原生方法名。
            constant = raw.split(".")[-1]
            name = table.get(constant)
            if name is None:
                report.fail("C4", "%s:%d" % (REL_CS_BRIDGE_ANDROID, lineno),
                            "调用点引用了未知的名字常量 %s" % raw)
                continue

        where = "%s:%d" % (REL_CS_BRIDGE_ANDROID, lineno)
        if name not in methods:
            report.fail("C4", where, "CallStatic(\"%s\") 在 Java 里不存在" % name)
            continue

        java_count = methods[name]
        if java_count != arg_count:
            report.fail("C4", where,
                        "CallStatic(\"%s\") 传了 %d 个实参，Java 方法有 %d 个参数"
                        % (name, arg_count, java_count))
        else:
            report.ok()


def check_c5_bootstrap(root: str, report: Report) -> None:
    """`[RuntimeInitializeOnLoadMethod]` 的方法必须是 static，且有 AfterSceneLoad。"""
    found_any = False
    found_after_scene = False
    for rel in collect_cs_files(root):
        text = strip_comments(read_text(os.path.join(root, rel)))
        for match in re.finditer(
            r"\[RuntimeInitializeOnLoadMethod\s*\(\s*RuntimeInitializeLoadType\.(\w+)\s*\)\]"
            r"\s*(?:\[[^\]]*\]\s*)*((?:public|private|internal|protected|static|\s)*?)"
            r"([\w<>\[\]]+)\s+(\w+)\s*\(",
            text,
        ):
            found_any = True
            load_type = match.group(1)
            modifiers = match.group(2) or ""
            name = match.group(4)
            where = "%s:%d" % (rel, line_of(text, match.start()))
            if "static" not in modifiers:
                report.fail("C5", where, "[RuntimeInitializeOnLoadMethod] 方法 %s 必须是 static" % name)
            else:
                report.ok()
            if load_type == "AfterSceneLoad":
                found_after_scene = True

    if not found_any:
        report.fail("C5", "<package>", "没有任何 [RuntimeInitializeOnLoadMethod] 入口")
    if not found_after_scene:
        report.fail("C5", "<package>", "缺少 RuntimeInitializeLoadType.AfterSceneLoad 入口")


def check_c6_pure_core(root: str, report: Report) -> None:
    """`Runtime/Core/**` 不得引用 `UnityEngine`（纯程序集的机器可判定约束）。"""
    core_dir = os.path.join(root, REL_CORE_DIR)
    if not os.path.isdir(core_dir):
        report.fail("C6", REL_CORE_DIR, "目录缺失")
        return

    for rel in collect_cs_files(core_dir):
        text = read_text(os.path.join(core_dir, rel))
        code = strip_comments(text)
        for match in re.finditer(r"\bUnityEngine\b", code):
            report.fail("C6", "%s/%s:%d" % (REL_CORE_DIR, rel, line_of(code, match.start())),
                        "纯逻辑程序集不得引用 UnityEngine")
            break
        else:
            report.ok()


THREAD_SITE_RE = re.compile(
    r"(?:new\s+Thread\s*\(|Task\.Run\s*\(|ThreadPool\.QueueUserWorkItem\s*\()"
)


def check_c7_worker_threads(root: str, report: Report) -> None:
    """工作线程体里不得调用 `UnityEngine.*`（除 `Debug.Log*`）。"""
    for rel in collect_cs_files(root):
        path = os.path.join(root, rel)
        text = read_text(path)
        code = strip_comments(text)
        for match in THREAD_SITE_RE.finditer(code):
            open_paren = code.index("(", match.start())
            body = extract_delegate_body(code, open_paren, text)
            if body is None:
                continue
            where = "%s:%d" % (rel, line_of(code, match.start()))
            for token in re.finditer(r"\bUnityEngine\.[A-Za-z_][A-Za-z0-9_.]*", body):
                name = token.group(0)
                if name.startswith(WORKER_SAFE_UNITY_PREFIXES):
                    continue
                report.fail("C7", where,
                            "工作线程体里出现了 %s（只能在主线程调用）" % name)
                break
            else:
                report.ok()


def extract_delegate_body(code: str, open_paren_index: int, raw: str):
    """取出线程体：委托字面量的大括号体，或方法组参数指向的方法体。"""
    depth = 0
    i = open_paren_index
    n = len(code)
    while i < n:
        ch = code[i]
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                arg = code[open_paren_index + 1:i].strip()
                break
        i += 1
    else:
        return None

    if arg.startswith("delegate") or "=>" in arg:
        brace = code.find("{", open_paren_index)
        if brace < 0:
            return None
        end = match_brace(code, brace)
        if end < 0:
            return None
        return code[brace:end + 1]

    # 方法组：new Thread(WorkerLoop)
    name_match = re.match(r"^(\w+)\s*$", arg)
    if not name_match:
        return None
    method = name_match.group(1)
    signature = re.search(
        r"[\w<>\[\]]+\s+" + re.escape(method) + r"\s*\([^)]*\)\s*\{", code
    )
    if not signature:
        return None
    brace = code.index("{", signature.start())
    end = match_brace(code, brace)
    if end < 0:
        return None
    return code[brace:end + 1]


def check_c8_no_exception_escape(root: str, report: Report) -> None:
    """原生边界：每个 `try` 都要有 `catch`，且不得 `throw;` 重抛。"""
    for rel in (REL_CS_BRIDGE_ANDROID, REL_CS_BRIDGE_IOS):
        path = os.path.join(root, rel)
        if not os.path.isfile(path):
            report.fail("C8", rel, "文件缺失")
            continue
        code = strip_comments(read_text(path))

        for match in re.finditer(r"\btry\b", code):
            brace = code.find("{", match.end())
            if brace < 0:
                continue
            end = match_brace(code, brace)
            if end < 0:
                continue
            body = code[brace:end + 1]
            where = "%s:%d" % (rel, line_of(code, match.start()))

            # `catch` 在 try 块的 **后面** —— 必须往后看，不能只在块里找。
            tail = code[end + 1:]
            next_token = tail.lstrip()[:16]
            if not next_token.startswith("catch"):
                report.fail("C8", where, "try 块没有 catch：托管异常会逃出原生边界")
            else:
                report.ok()

            if re.search(r"\bthrow\s*;", body):
                report.fail("C8", where, "catch 里出现 throw;（重抛）：托管异常会逃出原生边界")


def check_c9_no_todo(root: str, report: Report) -> None:
    """不得有 TODO / FIXME / NotImplementedException / 空方法体。"""
    forbidden = (
        ("TODO", "TODO"),
        ("FIXME", "FIXME"),
        ("NotImplementedException", "NotImplementedException"),
        ("HACK", "HACK"),
    )

    for rel in collect_source_files(root):
        # 本脚本自身包含这些 token 的 **字面量**（检查规则表），排除自己。
        if rel.endswith("check_unity_conformance.py"):
            continue

        # `tools/` 是开发期工具：它的自检脚本必须 **故意** 造出这些 token
        # 来验证本检查器，所以不对它做 token 扫描。
        if rel.startswith("tools/"):
            continue

        text = read_text(os.path.join(root, rel))
        for token, label in forbidden:
            for match in re.finditer(re.escape(token), text):
                report.fail("C9", "%s:%d" % (rel, line_of(text, match.start())),
                            "出现了 %s（不得留待办）" % label)
                break

        if not rel.endswith(".cs"):
            continue

        # 空方法体：只针对 **方法**（控制流的 `{}` 不算），
        # 且允许「有意为之的空实现」——即方法体里带注释说明。
        empty_body_re = re.compile(r"\)\s*\{\s*(//[^\n]*\s*)*\}")
        for match in empty_body_re.finditer(text):
            open_paren = text.rfind("(", 0, match.start())
            if open_paren < 0:
                continue
            name_match = re.search(r"(\w+)\s*$", text[:open_paren])
            if not name_match:
                continue
            name = name_match.group(1)
            if name in OBJC_CONTROL_KEYWORDS:
                continue
            # 方法体里带注释 = 有意为之的空实现（例如「无会话可销毁」）。
            if "//" in text[match.start():match.end()]:
                continue
            report.fail("C9", "%s:%d" % (rel, line_of(text, match.start())),
                        "空方法体（占位实现）：%s" % name)


def check_c10_asmdefs(root: str, report: Report) -> None:
    """`.asmdef` 合法、引用可解析、Core 程序集 `noEngineReferences`。"""
    asmdefs = {}
    for dirpath, _dirnames, filenames in os.walk(root):
        for name in filenames:
            if name.endswith(".asmdef"):
                full = os.path.join(dirpath, name)
                rel = os.path.relpath(full, root).replace(os.sep, "/")
                try:
                    data = json.loads(read_text(full))
                except ValueError as exc:
                    report.fail("C10", rel, "JSON 非法: %s" % exc)
                    continue
                asmdefs[rel] = data

    if not asmdefs:
        report.fail("C10", "<package>", "没有任何 .asmdef")
        return

    names = set()
    for rel, data in asmdefs.items():
        name = data.get("name")
        if not name:
            report.fail("C10", rel, "缺少 name")
            continue
        names.add(name)
        if "references" not in data:
            report.fail("C10", rel, "缺少 references")
        else:
            report.ok()

    for rel, data in asmdefs.items():
        for ref in data.get("references", []):
            if ref in names:
                continue
            if ref.startswith("Unity"):
                # Unity 内置程序集（TestRunner 等）。
                continue
            report.fail("C10", rel, "引用了不存在的程序集 %s" % ref)

    core_asmdef = None
    for rel, data in asmdefs.items():
        if data.get("name") == "RoUnity.Core":
            core_asmdef = (rel, data)
            break

    if core_asmdef is None:
        report.fail("C10", "<package>", "缺少 RoUnity.Core 程序集定义")
    else:
        rel, data = core_asmdef
        if data.get("noEngineReferences") is not True:
            report.fail("C10", rel, "RoUnity.Core 必须设置 noEngineReferences: true")
        else:
            report.ok()

    editor_found = False
    for rel, data in asmdefs.items():
        if data.get("name") == "RoUnity.Editor":
            editor_found = True
            if data.get("includePlatforms") != ["Editor"]:
                report.fail("C10", rel, "RoUnity.Editor 必须限制 includePlatforms 为 [Editor]")
            else:
                report.ok()

    if not editor_found:
        report.fail("C10", "<package>", "缺少 RoUnity.Editor 程序集定义")


def check_c11_package_json(root: str, report: Report) -> None:
    """`package.json` 合法。"""
    path = os.path.join(root, REL_PACKAGE_JSON)
    if not os.path.isfile(path):
        report.fail("C11", REL_PACKAGE_JSON, "文件缺失")
        return

    try:
        data = json.loads(read_text(path))
    except ValueError as exc:
        report.fail("C11", REL_PACKAGE_JSON, "JSON 非法: %s" % exc)
        return

    for key in ("name", "version", "displayName", "unity"):
        if key not in data:
            report.fail("C11", REL_PACKAGE_JSON, "缺少字段 %s" % key)
        else:
            report.ok()

    name = data.get("name", "")
    if not re.match(r"^[a-z0-9][a-z0-9\-.]*$", name):
        report.fail("C11", REL_PACKAGE_JSON, "name 必须是 UPM 允许的小写形式: %s" % name)

    unity = str(data.get("unity", ""))
    if not re.match(r"^\d{4}\.\d+", unity):
        report.fail("C11", REL_PACKAGE_JSON, "unity 字段应是版本号形式: %s" % unity)


def check_c12_file_cover(root: str, report: Report) -> None:
    """每个 `.cs` 都被某个 `.asmdef` 覆盖，且都有文件头注释。"""
    asmdef_dirs = set()
    for dirpath, _dirnames, filenames in os.walk(root):
        for name in filenames:
            if name.endswith(".asmdef"):
                asmdef_dirs.add(os.path.abspath(dirpath))

    for rel in collect_cs_files(root):
        full = os.path.join(root, rel)
        covered = False
        current = os.path.abspath(os.path.dirname(full))
        root_abs = os.path.abspath(root)
        while current.startswith(root_abs):
            if current in asmdef_dirs:
                covered = True
                break
            if current == root_abs:
                break
            current = os.path.dirname(current)

        if not covered:
            report.fail("C12", rel, "没有任何 .asmdef 覆盖这个文件")
        else:
            report.ok()

        text = read_text(full)
        first = text.lstrip().split("\n", 1)[0] if text.strip() else ""
        if not first.startswith("//"):
            report.fail("C12", rel, "缺少文件头注释")
        else:
            report.ok()


def check_c13_braces_balanced(root: str, report: Report) -> None:
    """C# 源码的括号必须配平（配平不过 = 编译不过）。"""
    for rel in collect_cs_files(root):
        code = strip_comments(read_text(os.path.join(root, rel)))
        for opener, closer, label in (("{", "}", "brace"), ("(", ")", "paren"), ("[", "]", "bracket")):
            delta = code.count(opener) - code.count(closer)
            if delta != 0:
                report.fail("C13", rel, "%s 不配平（差 %d）" % (label, delta))
                break
        else:
            report.ok()


# ---------------------------------------------------------------------------
# 遥测转发（T1.5 欠账②）
# ---------------------------------------------------------------------------


def check_c14_no_spec_event_producer(root: str, report: Report) -> None:
    """Unity 的 C# 侧 **不得** 使用规范事件的「探测方法名」。

    **为什么**：成熟度门禁按这些方法名的 **调用点** 判定「哪个平台产出了
    哪些规范格式事件」。Unity 的 C# 侧 **不产出** 规范格式事件（它在原生侧产出），
    所以 C# 侧一旦用了这些名字，门禁会把 Unity 误判成产出方，
    登记表（写着「Unity 不产出」）与现实对不上 → **当场报红**。
    """
    for rel in collect_cs_files(root):
        code = strip_comments(read_text(os.path.join(root, rel)))
        for match in CS_MEMBER_CALL_RE.finditer(code):
            name = match.group(1)
            if name not in SPEC_EVENT_PROBE_METHODS:
                continue
            report.fail(
                "C14",
                "%s:%d" % (rel, line_of(code, match.start())),
                "C# 侧出现了规范事件的探测方法名 `%s(` —— Unity 的规范格式事件在原生侧产出，"
                "C# 侧用它会让成熟度门禁把 Unity 误判成规范事件产出方" % name,
            )
            break
        else:
            report.ok()


def parse_forwarder_interface(root: str):
    """解析 `IRoTelemetryForwarder`：{方法名: 参数个数}。"""
    path = os.path.join(root, REL_TELEMETRY_INTERFACE)
    if not os.path.isfile(path):
        return None
    code = strip_comments(read_text(path))
    methods = {}
    for match in CS_INTERFACE_METHOD_RE.finditer(code):
        params = match.group(2).strip()
        count = 0 if not params else len(split_top_level(params))
        methods.setdefault(match.group(1), count)
    for match in CS_INTERFACE_PROPERTY_RE.finditer(code):
        methods.setdefault(match.group(1), 0)
    return methods


def find_forwarder_implementations(root: str):
    """找出所有 `IRoTelemetryForwarder` 的实现类。

    返回 [(相对路径, 类名, 类体文本), ...]。
    """
    found = []
    for rel in collect_cs_files(root):
        code = strip_comments(read_text(os.path.join(root, rel)))
        for match in CS_FORWARDER_IMPL_RE.finditer(code):
            brace = code.find("{", match.end())
            if brace < 0:
                continue
            end = match_brace(code, brace)
            if end < 0:
                continue
            found.append((rel, match.group(1), code[brace:end + 1]))
    return found


def check_c15_forwarder_alignment(root: str, report: Report) -> None:
    """每个 `IRoTelemetryForwarder` 实现都实现了接口的 **全部** 方法。

    方法名与 **参数个数** 都必须一致——不一致 = 编译不过，
    而本包的真编译要 Unity Editor + licence（见 `README.md` §7）。
    """
    interface = parse_forwarder_interface(root)
    if not interface:
        report.fail("C15", REL_TELEMETRY_INTERFACE, "文件缺失或解析不出接口方法")
        return

    implementations = find_forwarder_implementations(root)
    if not implementations:
        report.fail("C15", "<package>", "没有任何类实现 IRoTelemetryForwarder")
        return

    for rel, class_name, body in implementations:
        methods = {}
        for match in CS_METHOD_WITH_BODY_RE.finditer(body):
            params = match.group(3).strip()
            count = 0 if not params else len(split_top_level(params))
            methods.setdefault(match.group(2), count)
        for match in CS_PROPERTY_WITH_BODY_RE.finditer(body):
            methods.setdefault(match.group(2), 0)

        for name, expected in sorted(interface.items()):
            if name not in methods:
                report.fail("C15", "%s (%s)" % (rel, class_name),
                            "没有实现接口方法 `%s`" % name)
                continue
            if methods[name] != expected:
                report.fail("C15", "%s (%s)" % (rel, class_name),
                            "`%s` 的参数个数是 %d，接口要求 %d"
                            % (name, methods[name], expected))
                continue
            report.ok()


def check_c16_no_telemetry_threads(root: str, report: Report) -> None:
    """遥测转发实现里 **不得** 有后台线程 / 定时器。

    **为什么**：
      · 「关闭时零成本」——遥测链路不许自己起线程；
      · **发送归原生侧**（原生遥测子系统有分级队列与重试），
        C# 侧再起一个线程发事件就是 **两份发送逻辑**，必然漂移。
    """
    implementations = find_forwarder_implementations(root)
    if not implementations:
        report.fail("C16", "<package>", "没有任何类实现 IRoTelemetryForwarder")
        return

    for rel, class_name, body in implementations:
        match = THREAD_SPAWN_RE.search(body)
        if match:
            report.fail("C16", "%s (%s)" % (rel, class_name),
                        "遥测转发实现里出现了后台线程 / 定时器（`%s`）——"
                        "发送归原生侧，关闭时也不该有额外线程"
                        % match.group(0).strip())
        else:
            report.ok()


def check_c17_test_harness_layout(root: str, report: Report) -> None:
    """CI 测试工程必须在 **包目录之外**，且用 `file:` 正确引用本包。

    **为什么需要这一项**（2026-10-30 本机真跑 Unity 才暴露出来）：

    Unity 会把 `file:` 引用的本地包 **挂进工程**（`Packages/com.ro.unity` 是个
    junction）。若测试工程在包目录**里面**，就形成 **自引用递归**：

        core/bindings/unity/           ← 包
        └── ci/TestProject/            ← 工程
            └── Packages/com.ro.unity  ← junction 指回上面那个包

    工程挂载包 → 包里又出现这个工程 → Unity 扫资源时无限下钻。实测报出四类故障：
    `Detected Library folder embedded in an asset folder`、ProjectSettings 的
    GUID 冲突、`Multiple matches found for assembly name 'UnityEngine.TestRunner'`、
    `Directory monitor buffer overflow`。

    **这不是「清一下 Library」能修的** —— 根源在目录结构上。

    另外两件事也一起守住：
      · `file:` 的相对基准是 **manifest.json 所在目录**（= `Packages/`），
        写错一层 Unity 会去找一个**不存在**的目录 —— 这条曾让 CI 片段从来跑不通；
      · `testables` 必须列出本包，否则包里的 `Tests/` 根本不编译 →
        CI **一个用例都不跑却显示绿**（最安静的一种失败）。
    """
    # --- 规则一：包目录内不得存在 Unity 工程 ---------------------------------
    for rel in find_nested_unity_projects(root):
        report.fail(
            "C17",
            rel,
            "包目录里出现了 Unity 工程（`Packages/manifest.json`）——"
            "Unity 会把本包挂进工程，包里再装工程就形成自引用递归；"
            "测试工程必须放在包目录之外",
        )

    # --- 规则二：包外的测试工程必须用 file: 正确引用本包 ---------------------
    harness = os.path.normpath(os.path.join(root, REL_HARNESS_DIR))
    manifest_path = os.path.join(harness, "Packages", "manifest.json")
    harness_rel = os.path.relpath(harness, root).replace(os.sep, "/")

    if not os.path.isfile(manifest_path):
        report.fail("C17", harness_rel,
                    "找不到 CI 测试工程的 manifest.json —— 测试工程必须放在包目录之外，"
                    "且位于 %s" % harness_rel)
        return

    try:
        data = json.loads(read_text(manifest_path))
    except ValueError as exc:
        report.fail("C17", harness_rel, "manifest.json 非法: %s" % exc)
        return

    deps = data.get("dependencies") or {}
    spec = deps.get(PACKAGE_NAME)
    if not isinstance(spec, str) or not spec.startswith("file:"):
        report.fail("C17", harness_rel,
                    "`%s` 必须用 `file:` 引用本包，实际是 %r" % (PACKAGE_NAME, spec))
        return

    # `file:` 的相对基准是 **manifest.json 所在目录**（= `Packages/`）
    resolved = os.path.normpath(
        os.path.join(os.path.dirname(manifest_path), spec[len("file:"):])
    )
    if os.path.normcase(resolved) != os.path.normcase(os.path.normpath(root)):
        report.fail("C17", harness_rel,
                    "`%s: %s` 解析到 %s，不是包根 %s"
                    % (PACKAGE_NAME, spec, resolved, root))
        return

    # --- 规则三：必须把本包列入 testables（否则 Tests/ 不编译 → 0 个用例） -----
    testables = data.get("testables") or []
    if not isinstance(testables, list) or PACKAGE_NAME not in testables:
        report.fail("C17", harness_rel,
                    "`testables` 必须列出 `%s`，否则包里的 Tests/ 不会被编译 —— "
                    "CI 会一个用例都不跑却显示绿" % PACKAGE_NAME)
        return

    report.ok()


# ---------------------------------------------------------------------------
# 文件收集
# ---------------------------------------------------------------------------


def find_nested_unity_projects(root: str) -> list:
    """包目录内所有 Unity 工程的 `Packages/manifest.json`（相对路径列表）。"""
    hits = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in UNITY_GENERATED_DIRS)
        if os.path.basename(dirpath) == "Packages" and "manifest.json" in filenames:
            hits.append(
                os.path.relpath(os.path.join(dirpath, "manifest.json"), root).replace(os.sep, "/")
            )
    return hits


def collect_cs_files(root: str) -> list:
    result = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in (".git", "build", "obj"))
        for name in sorted(filenames):
            if name.endswith(".cs"):
                result.append(os.path.relpath(os.path.join(dirpath, name), root).replace(os.sep, "/"))
    return result


def collect_source_files(root: str) -> list:
    result = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in (".git", "build", "obj"))
        for name in sorted(filenames):
            if name.endswith((".cs", ".java", ".mm", ".swift", ".json", ".yml", ".asmdef", ".py")):
                result.append(os.path.relpath(os.path.join(dirpath, name), root).replace(os.sep, "/"))
    return result


def _workflow_concurrency_group(text: str):
    """取 workflow 级 `concurrency.group` 的值；没有则返回 None。

    ⚠️ 只认 **顶层** 的 `concurrency:`，且 `group:` 必须是它的 **直接子键**
    （缩进 2 空格）—— 否则作业里随便一个叫 `group` 的键就能冒充。
    """
    m = re.search(r"^concurrency:\s*$", text, re.M)
    if not m:
        return None
    for ln in text[m.end():].splitlines():
        if not ln.strip():
            continue
        if not ln[0].isspace():
            break
        g = re.match(r"^  group:\s*(\S+)\s*$", ln)
        if g:
            return g.group(1)
    return None


def _parse_unity_ci_workflow(text: str) -> dict:
    """从 Unity CI 的 workflow 文本里抽出 C18 要看的几件事。

    只解析本门禁需要的那一小片结构，**不引入 YAML 依赖** ——
    门禁不能因为环境差异（有没有 PyYAML）而改变判定。

    返回：{作业 id: {"needs": [...], "max_parallel": str|None,
                     "versions": [...], "secrets": set()}}

    ⚠️ 三处容易写错的地方（都踩过）：
      ① **只有 `jobs:` 段里的两空格键才是作业 id** —— `on:` 段里的
         `pull_request` / `push` 同样是两空格缩进，不分段就会混进来；
      ② **版本列表上方通常有一整段注释**（「绿了之后放开成这三个版本」），
         注释行 **不结束** 列表 —— 把它当成结束 → 矩阵被误判成空 →
         真实仓库恒红；
      ③ **secret 必须按作业归属** —— 只查「整份文件里出现过」的话，
         删掉其中一个作业的引用照样查不出来。
    """
    jobs = {}
    cur = None
    in_jobs = False
    in_versions = False

    for ln in text.splitlines():
        # --- 顶层：`jobs:` 段的开始与结束 ------------------------------------
        if re.match(r"^jobs:\s*$", ln):
            in_jobs = True
            cur = None
            in_versions = False
            continue
        if in_jobs and ln and not ln[0].isspace() and not ln.startswith("#"):
            in_jobs = False
            cur = None
            in_versions = False
            continue
        if not in_jobs:
            continue

        # --- 作业头 -----------------------------------------------------------
        m = re.match(r"^  ([A-Za-z0-9_-]+):\s*$", ln)
        if m:
            cur = m.group(1)
            jobs[cur] = {
                "needs": [],
                "max_parallel": None,
                "versions": [],
                "secrets": set(),
            }
            in_versions = False
            continue

        if cur is None:
            continue
        job = jobs[cur]

        # 这一行引用的 secret（**按作业归属**）。
        for name in re.findall(r"secrets\.([A-Za-z0-9_]+)", ln):
            job["secrets"].add(name)

        m2 = re.match(r"^    needs:\s*\[(.*)\]\s*$", ln)
        if m2:
            job["needs"] = [
                x.strip().strip("'\"") for x in m2.group(1).split(",") if x.strip()
            ]
            continue

        m3 = re.match(r"^      max-parallel:\s*(\S+)\s*$", ln)
        if m3:
            job["max_parallel"] = m3.group(1)
            continue

        if re.match(r"^        unityVersion:\s*$", ln):
            in_versions = True
            continue

        if in_versions:
            stripped = ln.strip()
            # ⚠️ 注释行与空行 **不结束** 版本列表。
            if not stripped or stripped.startswith("#"):
                continue
            m5 = re.match(r"^          -\s*(.+?)\s*$", ln)
            if m5:
                job["versions"].append(m5.group(1).strip().strip("'\""))
                continue
            in_versions = False

    return jobs


# ⚠️ **矩阵里不得出现**从来没有发布过**的版本号**（2026-10-31 实测 registry）：
#   `unityci/editor:ubuntu-2021.3.62f1-linux-il2cpp-*` **404** —— 但真因是
#   **`2021.3.62f1` 这个版本号从来没发布过**（2021.3 的最后一个 patch 是 **45f2**），
#   **不是**「2021.3 缺 IL2CPP 镜像」——
#   `ubuntu-2021.3.45f2-linux-il2cpp-3` **实测存在**。
#
#   → 把它放进矩阵，`unity-il2cpp` 作业会**拉镜像就红**，而报错是
#   「找不到镜像」，**跟测试没关系** → 排查方向会被带偏。
#
# ⚠️ 这是**黑名单**而不是白名单 —— 白名单会在矩阵合法增加版本时误报，
#   黑名单只在「已实测踩到」的版本号上拦。
UNITY_CI_NONEXISTENT_VERSIONS = ("2021.3.62f1",)


def check_c18_unity_ci_workflow(root: str, report: Report) -> None:
    """Unity CI 的 workflow 必须在 `.github/workflows/` 下，且 **licence 串行三道闸**齐全。

    **为什么需要这一项**（2026-10-30 接入 Unity CI 时才暴露出来的事实）：

    Unity Personal 的 licence **一次只能激活一个**。并发激活会让 Unity 启动
    数秒内 exit -1（GameCI 官方记录的 LICENSE 类故障）→ 门禁**随机地红**。

    「随机红」比「确定地红」危险得多：确定地红只浪费一次排查；随机红会让人
    **不再相信这个信号** —— 而一个不被相信的门禁等于没有门禁。

    所以串行化必须由**三道闸**同时成立，缺一道就回到随机红：
      ① workflow 级 `concurrency` —— 不同**运行**之间不并发
         （`pull_request` 与 `push` 两轮可能同时在跑）；
      ② `unity-editmode` 的 `max-parallel: 1` —— 矩阵内部不并发；
      ③ `unity-il2cpp` 的 `needs` 含 `unity-editmode` —— 跨**作业**不并发。

    另外三条：
      · `unityVersion` 矩阵**不得为空** —— 空矩阵 = 作业什么都不跑 = **显示绿**，
        而一个用例都没跑（与 C17 的 `testables` 同一类失败）；
      · **每个** licence 作业都得引用那三个 secret —— 少一个就是「跑起来必红」；
      · **不得存在「片段」副本**。曾经那份 YAML 放在
        `core/bindings/unity-ci/unity-tests.yml` —— 不在 `.github/workflows/` 下，
        GitHub 从来没跑过它，而它在文档里一直看起来是「已就位」。
    """
    wf_path = os.path.normpath(os.path.join(root, REL_UNITY_CI_WORKFLOW))
    wf_rel = os.path.relpath(wf_path, root).replace(os.sep, "/")
    frag_path = os.path.normpath(os.path.join(root, REL_UNITY_CI_FRAGMENT))
    frag_rel = os.path.relpath(frag_path, root).replace(os.sep, "/")

    # --- 规则一：不得存在「片段」副本 ----------------------------------------
    if os.path.isfile(frag_path):
        report.fail("C18", frag_rel,
                    "这里还有一份 Unity CI 的 YAML —— 它不在 `.github/workflows/` 下，"
                    "GitHub 不会跑它；留着两份必然漂移，而漂移的那份正是"
                    "「真正在跑」的那份的风险来源")
    else:
        report.ok()

    if not os.path.isfile(wf_path):
        report.fail("C18", wf_rel,
                    "找不到 Unity CI 的 workflow —— 它必须在 `.github/workflows/` 下"
                    "（GitHub **只认那个目录**；放在别处就永远不会被跑）")
        return
    report.ok()

    text = read_text(wf_path)
    jobs = _parse_unity_ci_workflow(text)

    # --- 规则二：跨运行的并发闸（concurrency） -------------------------------
    if _workflow_concurrency_group(text):
        report.ok()
    else:
        report.fail("C18", wf_rel,
                    "workflow 没有顶层 `concurrency.group` —— `pull_request` 与 "
                    "`push` 两轮运行会**同时**去激活 licence（`max-parallel` 只管"
                    "作业内部，管不到跨运行）→ 并发激活 → Unity 启动数秒内 "
                    "exit -1 → **随机红**")

    # --- 规则三/四/五/六：逐作业 ---------------------------------------------
    for job_id in UNITY_CI_LICENCE_JOBS:
        job = jobs.get(job_id)
        if job is None:
            report.fail("C18", wf_rel, "缺少作业 `%s`" % job_id)
            continue

        if job["max_parallel"] == "1":
            report.ok()
        else:
            report.fail("C18", wf_rel,
                        "作业 `%s` 的 `max-parallel` 不是 1（实际 %r）—— "
                        "Personal licence 一次只能激活一个，并发激活会让 Unity "
                        "启动数秒内 exit -1" % (job_id, job["max_parallel"]))

        if not job["versions"]:
            report.fail("C18", wf_rel,
                        "作业 `%s` 的 `unityVersion` 矩阵是空的 —— 空矩阵 = "
                        "**什么都不跑却显示绿**（与 C17 的 `testables` 同一类失败）"
                        % job_id)
        else:
            report.ok()

        bad_vers = [v for v in job["versions"]
                    if v in UNITY_CI_NONEXISTENT_VERSIONS]
        if bad_vers:
            report.fail("C18", wf_rel,
                        "作业 `%s` 的 `unityVersion` 矩阵里有**从来没有发布过的版本号**：%s "
                        "—— `unityci/editor:ubuntu-<版本>-linux-il2cpp-3` "
                        "**不存在**（2026-10-31 实测 registry；2021.3 的最后一个 patch "
                        "是 **45f2**，`2021.3.62f1` 是把 `2022.3.62f1` 复制粘贴写错的）"
                        "→ IL2CPP 那个作业会**拉镜像就红**，而报错是「找不到镜像」，"
                        "**跟测试没关系** → 排查方向会被带偏"
                        % (job_id, "、".join(bad_vers)))
        else:
            report.ok()

        for secret in UNITY_CI_SECRETS:
            if secret in job["secrets"]:
                report.ok()
            else:
                report.fail("C18", wf_rel,
                            "作业 `%s` 没有引用 `secrets.%s` —— 少一个就是"
                            "「跑起来必红」" % (job_id, secret))

    il2cpp = jobs.get("unity-il2cpp") or {}
    if "unity-editmode" in (il2cpp.get("needs") or []):
        report.ok()
    else:
        report.fail("C18", wf_rel,
                    "`unity-il2cpp` 的 `needs` 里没有 `unity-editmode` —— "
                    "两个 licence 作业会**同时**激活 → 并发激活 → exit -1 → "
                    "**随机红**")


# ---------------------------------------------------------------------------
# C19：Unity CI 的磁盘余量 + 失败诊断
# ---------------------------------------------------------------------------
# 2026-10-26 首跑实测出来的失败形态：
#   Error: Unable to find image 'unityci/editor:ubuntu-2022.3.62f1-linux-il2cpp-3' locally
#
# 这一行**不说明任何原因** —— docker 对任何「本地没有、现去拉」的镜像都会先
# 打印它；真正的原因在**下一行**（磁盘满 / Docker Hub 限流 / 网络超时都长这样）。
#
# 已实测：镜像**确实存在**（manifest / amd64 子 manifest / config blob 全 200，
# tag_status=active，压缩 4.82 GB / 28 层）→ 失败发生在 **runner 环境**里。
#
# 所以这里守住两件**必须机械成立**的事：
#   ① **拉镜像之前**先量磁盘、先回收空间（GameCI 官方 FAQ：free runner 的余量
#      约 14 GB，而 linux-il2cpp 镜像展开后比压缩体积大得多）；
#   ② **失败时**把 docker daemon 的日志打出来（那里才有真正的错误）。
#
# ⚠️ 下面是判定用的**机制指纹**。要换实现方式（比如不再用
#    `docker image prune`），**必须同步改这里和自检里的用例** ——
#    否则门禁会对着旧指纹报红（而不是放过真缺陷）。
UNITY_CI_ACTION_MARK = "game-ci/unity-test-runner"
UNITY_CI_DISK_PROBE_MARK = "df -h"
UNITY_CI_DISK_RECLAIM_MARK = "docker image prune"
UNITY_CI_DAEMON_LOG_MARK = "journalctl"
UNITY_CI_FAILURE_COND_MARK = "failure()"


def _unity_ci_job_blocks(text: str):
    """把 `jobs:` 段切成 `{作业 id: [行]}`。"""
    blocks = {}
    cur = None
    buf = []
    in_jobs = False
    for ln in text.splitlines():
        if re.match(r"^jobs:\s*$", ln):
            in_jobs = True
            continue
        if in_jobs and ln and not ln[0].isspace() and not ln.startswith("#"):
            if cur is not None:
                blocks[cur] = buf
            in_jobs = False
            cur = None
            buf = []
            continue
        if not in_jobs:
            continue
        m = re.match(r"^  ([A-Za-z0-9_-]+):\s*$", ln)
        if m:
            if cur is not None:
                blocks[cur] = buf
            cur = m.group(1)
            buf = []
            continue
        if cur is not None:
            buf.append(ln)
    if cur is not None:
        blocks[cur] = buf
    return blocks


def _parse_unity_ci_steps(text: str) -> dict:
    """解析出每个作业的步骤序列。

    返回 `{作业 id: [{"name":…, "uses":…, "if":…, "run":…, "env": {…}}, …]}`。

    ⚠️ 手写 YAML 解析的四处坑（都踩过就会判错）：
      ① 步骤是 `      - `（**6** 空格），作业头是 `  `（**2** 空格），
         步骤的**键**是 **8** 空格，`env:` 的**子键**是 **10** 空格 ——
         四个缩进层级不能混；
      ② `run: |` 的内容行缩进 **> 8**，必须靠缩进归属，否则会把下一个步骤
         的键吃进 run 里（于是「这个步骤里有没有 journalctl」会判错）；
      ③ 作业级的键（`    runs-on:` 等，4 空格）**不属于任何步骤**；
      ④ `env:` 的子键必须归属到**它上面那个步骤** —— 不归属的话
         「哪个步骤又从 secret 直取了 UNITY_LICENSE」根本判不出来。
    """
    steps_by_job = {}
    for job_id, block in _unity_ci_job_blocks(text).items():
        steps = []
        state = {"step": None, "in_run": False, "run_lines": [], "in_env": False}

        def close_run():
            if state["in_run"] and state["step"] is not None:
                state["step"]["run"] = (
                    (state["step"].get("run") or "")
                    + "\n"
                    + "\n".join(state["run_lines"])
                )
            state["in_run"] = False
            state["run_lines"] = []

        def close_step():
            close_run()
            if state["step"] is not None:
                steps.append(state["step"])
            state["step"] = None
            state["in_env"] = False

        for ln in block:
            ms = re.match(r"^      -\s?(.*)$", ln)
            if ms:
                close_step()
                state["step"] = {
                    "name": None, "uses": None, "if": None, "run": None, "env": {},
                }
                inline = ms.group(1).strip()
                if inline:
                    mi = re.match(r"^([A-Za-z0-9_-]+):\s*(.*)$", inline)
                    if mi and mi.group(1) in state["step"]:
                        state["step"][mi.group(1)] = mi.group(2).strip()
                continue
            if state["step"] is None:
                continue
            mk = re.match(r"^        ([A-Za-z0-9_-]+):(.*)$", ln)
            if mk:
                close_run()
                key = mk.group(1)
                val = mk.group(2).strip()
                state["in_env"] = (key == "env")
                if key == "env":
                    state["step"]["env"] = {}
                elif key in state["step"]:
                    state["step"][key] = val
                    if key == "run" and val[:1] in ("|", ">"):
                        state["in_run"] = True
                continue
            if state["in_run"]:
                state["run_lines"].append(ln)
                continue
            me = re.match(r"^          ([A-Za-z0-9_]+):\s*(.*)$", ln)
            if me and state["in_env"]:
                state["step"]["env"][me.group(1)] = me.group(2).strip()
                continue
        close_step()
        steps_by_job[job_id] = steps
    return steps_by_job


def check_c19_unity_ci_disk_headroom(root: str, report: Report) -> None:
    """每个 Unity licence 作业都必须「拉镜像前先腾磁盘」+「失败时打印 daemon 日志」。

    **为什么需要这一项**（2026-10-26 起，2026-10-30 第二次首跑后订正）：

    首跑报的是
    `Unable to find image 'unityci/editor:ubuntu-2022.3.62f1-linux-il2cpp-3' locally`。
    这一行**不说明原因** —— docker 对任何「本地没有、现去拉」的镜像都会先打印它。

    ⚠️⚠️ **2026-10-30 订正**：这一行**根本不是错误**。第二次首跑的 docker
    daemon 日志里明确写着
    `msg="image pulled" digest="sha256:c86f1ca3…" remote="docker.io/unityci/editor:ubuntu-2022.3.62f1-linux-il2cpp-3"`，
    而那个 digest 正是我们从 registry **独立验到**的 index digest（两者一致），
    容器随后还跑了 5 分钟 → **镜像拉得好好的**，真错在 **Unity 那一步**。
    （第一次把它当成「拉镜像失败的第一行」是**误判** —— 教训：docker 的这行是
    **必现的提示**，不是错误码。）

    已实测的事实把「镜像不存在 / 拉不动」这一族排除掉了：Docker Hub 上这个
    标签的 manifest、amd64 子 manifest、config blob **全部 HTTP 200**，
    `tag_status=active`，压缩体积 4.82 GB / 28 层。

    但余量仍然很紧：GameCI 官方 FAQ 把这一类失败单列为「Docker image sizes and
    "no space left on device"」—— free runner 的余量约 **14 GB**，而
    linux-il2cpp 镜像压缩就 4.82 GB、**展开后更大**，IL2CPP 构建还要再吃掉
    几个 GB。

    于是两件事必须**机械成立**（不能靠「记得写」）：
      ① **拉镜像之前**先量磁盘、先回收空间 —— 顺序错了等于没做；
      ② **失败时**把 docker daemon 的日志打出来 —— 那里才有真正的错误
         （`no space left on device` / `toomanyrequests` / 超时…），
         有了它，下次红**不用再猜**。
    """
    wf_path = os.path.normpath(os.path.join(root, REL_UNITY_CI_WORKFLOW))
    wf_rel = os.path.relpath(wf_path, root).replace(os.sep, "/")
    if not os.path.isfile(wf_path):
        report.fail("C19", wf_rel, "找不到 Unity CI 的 workflow —— C19 无从判定")
        return
    report.ok()

    text = read_text(wf_path)
    steps_by_job = _parse_unity_ci_steps(text)

    for job_id in UNITY_CI_LICENCE_JOBS:
        steps = steps_by_job.get(job_id) or []
        if not steps:
            report.fail("C19", wf_rel,
                        "作业 `%s` 里一个步骤都没有 —— C19 无从判定" % job_id)
            continue

        # --- Unity action 在哪一步 -------------------------------------------
        action_idx = None
        for i, st in enumerate(steps):
            if UNITY_CI_ACTION_MARK in (st.get("uses") or ""):
                action_idx = i
                break
        if action_idx is None:
            report.fail("C19", wf_rel,
                        "作业 `%s` 里没有 `%s` —— 它现在根本不跑 Unity 测试"
                        % (job_id, UNITY_CI_ACTION_MARK))
            continue
        report.ok()

        # --- 规则一：拉镜像**之前**先量磁盘 + 回收空间 -------------------------
        disk_idx = None
        for i, st in enumerate(steps):
            run = st.get("run") or ""
            if (UNITY_CI_DISK_PROBE_MARK in run
                    and UNITY_CI_DISK_RECLAIM_MARK in run):
                disk_idx = i
                break
        if disk_idx is None:
            report.fail(
                "C19", wf_rel,
                "作业 `%s` 没有「拉镜像前先量磁盘并回收空间」的步骤"
                "（run 里要同时出现 `%s` 与 `%s`）—— GameCI 官方 FAQ 写着 "
                "free runner 的余量约 14 GB，而 linux-il2cpp 镜像压缩就 4.82 GB、"
                "展开后更大，IL2CPP 构建还要再吃掉几个 GB；余量不够时 docker 会在"
                "**注册层**那一步就失败"
                % (job_id, UNITY_CI_DISK_PROBE_MARK, UNITY_CI_DISK_RECLAIM_MARK))
        elif disk_idx > action_idx:
            report.fail(
                "C19", wf_rel,
                "作业 `%s` 的「腾磁盘」步骤排在 Unity action **之后**"
                "（第 %d 步 vs 第 %d 步）—— 镜像是在磁盘满之前拉下来的，"
                "拉完再回收空间没有意义" % (job_id, disk_idx, action_idx))
        else:
            report.ok()

        # --- 规则二：失败时把 docker daemon 的真实错误打出来 --------------------
        has_diag = False
        for st in steps:
            if (UNITY_CI_FAILURE_COND_MARK in (st.get("if") or "")
                    and UNITY_CI_DAEMON_LOG_MARK in (st.get("run") or "")):
                has_diag = True
                break
        if not has_diag:
            report.fail(
                "C19", wf_rel,
                "作业 `%s` 没有「失败时打印 docker daemon 日志」的步骤"
                "（需要 `if: %s` 且 run 里出现 `%s`）—— "
                "「Unable to find image … locally」这一行**不说明原因**"
                "（磁盘满 / Docker Hub 限流 / 网络超时都是它），"
                "真正的原因在 daemon 日志里"
                % (job_id, UNITY_CI_FAILURE_COND_MARK, UNITY_CI_DAEMON_LOG_MARK))
        else:
            report.ok()


# ---------------------------------------------------------------------------
# C20：Unity CI 的 `permissions` 必须给 `checks: write`
# ---------------------------------------------------------------------------
# GameCI 的 `unity-test-runner` v4 **默认** `githubToken: ${{ github.token }}`
# （见它的 `action.yml`），测试跑完它会去建一个叫「Test Results」的 check run。
#
# ⚠️ **没有 `checks: write` 的话那个 API 调用直接 403** →
#    `ResultsCheck.createCheck(...)` 抛异常 → 被 action 最外层的 catch 变成
#    `core.setFailed(error.message)` →
#    **测试其实过了，作业却红了**（而且红的原因与测试毫无关系）。
#
# 这就是「权限声明漏了一项 → 结果**假红**」的典型：报错指向 check run，
# 指向的人却会去查测试。
#
# ⚠️ 只认 **顶层** 的 `permissions:` 块，且键必须是它的**直接子键**
#    （缩进 2 空格）—— 否则作业里随便一个叫 `checks` 的键就能冒充。
UNITY_CI_CHECKS_PERMISSION = "checks: write"


def _workflow_permissions(text: str) -> dict:
    """取顶层 `permissions:` 块里的键值（`{键: 值}`）。"""
    out = {}
    m = re.search(r"^permissions:\s*$", text, re.M)
    if not m:
        return out
    for ln in text[m.end():].splitlines():
        if not ln.strip():
            continue
        if not ln[0].isspace():
            break
        g = re.match(r"^  ([A-Za-z0-9_-]+):\s*(\S+)\s*$", ln)
        if g:
            out[g.group(1)] = g.group(2)
    return out


def check_c20_unity_ci_check_permission(root: str, report: Report) -> None:
    """Unity CI 的 workflow 必须给 `checks: write` —— 否则 GameCI 建 check run 会 403。

    **为什么需要这一项**（2026-10-30 查 GameCI v4 源码时发现）：

    `game-ci/unity-test-runner@v4` 的 `action.yml` 里，`githubToken` 的**默认值
    就是 `${{ github.token }}`**；而它的 `src/index.ts` 在测试跑完之后会调
    `ResultsCheck.createCheck(artifactsPath, githubToken, checkName)` 去建一个
    叫「Test Results」的 check run。

    GitHub 的 `GITHUB_TOKEN` 按 workflow 的 `permissions:` 逐项授权 —— 只写
    `contents: read` 的话，`checks` 这一项就是**没有** → 那个 API 调用
    **403** → action 抛异常 → 被最外层的 catch 变成 `core.setFailed(...)`。

    → **测试可能全绿，作业却是红的**，而且红的原因（check run 建不出来）
    与测试毫无关系 —— 报错把人指向 check run，人却会去查测试。
    """
    wf_path = os.path.normpath(os.path.join(root, REL_UNITY_CI_WORKFLOW))
    wf_rel = os.path.relpath(wf_path, root).replace(os.sep, "/")
    if not os.path.isfile(wf_path):
        report.fail("C20", wf_rel, "找不到 Unity CI 的 workflow —— C20 无从判定")
        return
    report.ok()

    text = read_text(wf_path)
    perms = _workflow_permissions(text)
    if not perms:
        report.fail(
            "C20", wf_rel,
            "workflow 没有顶层 `permissions:` 块 —— `GITHUB_TOKEN` 会拿到默认权限，"
            "但依赖「显式声明」才稳；GameCI 建 check run 需要 `checks: write`")
        return

    if perms.get("checks") == "write":
        report.ok()
    else:
        report.fail(
            "C20", wf_rel,
            "workflow 的权限里没有 `%s`（实际 %r）—— GameCI 的 action **默认** "
            "`githubToken: ${{ github.token }}`，测试跑完它会去建「Test Results」"
            "check run；没有这个权限，那个 API 调用直接 **403** → action 抛异常 → "
            "**测试其实过了，作业却红了**（而且红的原因与测试无关）"
            % (UNITY_CI_CHECKS_PERMISSION, perms.get("checks")))


# ---------------------------------------------------------------------------
# C21：Unity CI 的 licence 必须在 action 之前被解码成 .ulf 原文
# ---------------------------------------------------------------------------
# 2026-10-30 拿到 Unity 的 licensing 日志，真因浮出来了：
#
#   [Licensing::Module] Loading manual activation license file UnityLicenseFile.ulf.
#   [Licensing::Client] Error: Code 400 while processing request
#       (status: Cannot load ULF license: Data at the root level is invalid.
#        Line 1, position 1.)
#
# 「Data at the root level is invalid. Line 1, position 1」= **那个文件根本不是 XML**
# —— XML 解析器在第 1 个字符就放弃了。原因：GameCI 的 CLI 会把 `$UNITY_LICENSE`
# 的内容**原样**写成 `UnityLicenseFile.ulf` 再让 Unity 加载它，而 secret 里存的是
# **base64**（base64 第一个字符是 `P`，不是 `<`）。
#
# GameCI 官方 FAQ 对同一类问题的处置就是「CI 里存 base64，**流水线里先解码**」。
#
# ⚠️ 这里守**两条**，少一条都会让修复**静默失效**：
#   ① 有一个「准备 licence」步骤，在 Unity action **之前**，它从
#      `secrets.UNITY_LICENSE` 取值、解码、**并校验是合法 XML**；
#   ② **Unity action 步骤自己的 `env` 里不得再写 `UNITY_LICENSE`** ——
#      步骤级 env 会**覆盖** GITHUB_ENV 里解码后的值 → 那个 secret 又变回 base64
#      → 修复看着在、实际没生效（而且没有任何报错会提示这一点）。
UNITY_CI_LICENCE_DECODE_MARK = "base64 -d"
UNITY_CI_XML_CHECK_MARK = "xml.etree.ElementTree"


def check_c21_unity_ci_licence_payload(root: str, report: Report) -> None:
    """licence 必须先被解码成 .ulf 原文并校验；Unity action 不得再从 secret 直取。

    **为什么需要这一项**（2026-10-30 实测）：

    第一次首跑报的是
    `Unable to find image 'unityci/editor:...' locally` —— 那**不是错误**
    （docker 对任何「本地没有、现去拉」的镜像都会先打印它）。
    第二次首跑终于露出了真因：Unity 的 licensing 客户端
    `Cannot load ULF license: Data at the root level is invalid. Line 1, position 1.`

    根因是**契约对不上**：GameCI 的 CLI 把 `$UNITY_LICENSE` 的内容**原样**写成
    `UnityLicenseFile.ulf` 再让 Unity 加载 → 那个内容**必须是 `.ulf` 的 XML 原文**；
    而 secret 里按 GameCI FAQ 的建议存的是 **base64**。
    → 必须在流水线里**先解码**，并在解码后**立刻校验是不是合法 XML**
    （不合法就当场报红，而不是让 Unity 跑 5 分钟后才吐一句 licensing 错误）。
    """
    wf_path = os.path.normpath(os.path.join(root, REL_UNITY_CI_WORKFLOW))
    wf_rel = os.path.relpath(wf_path, root).replace(os.sep, "/")
    if not os.path.isfile(wf_path):
        report.fail("C21", wf_rel, "找不到 Unity CI 的 workflow —— C21 无从判定")
        return
    report.ok()

    text = read_text(wf_path)
    steps_by_job = _parse_unity_ci_steps(text)

    for job_id in UNITY_CI_LICENCE_JOBS:
        steps = steps_by_job.get(job_id) or []
        if not steps:
            report.fail("C21", wf_rel, "作业 `%s` 里一个步骤都没有 —— C21 无从判定" % job_id)
            continue

        action_idx = None
        for i, st in enumerate(steps):
            if UNITY_CI_ACTION_MARK in (st.get("uses") or ""):
                action_idx = i
                break
        if action_idx is None:
            report.fail("C21", wf_rel,
                        "作业 `%s` 里没有 `%s` —— C21 无从判定"
                        % (job_id, UNITY_CI_ACTION_MARK))
            continue

        # --- 规则一：action 之前必须有「准备 licence」步骤 ----------------------
        prep_idx = None
        for i, st in enumerate(steps[:action_idx]):
            run = st.get("run") or ""
            env = st.get("env") or {}
            lic = env.get("UNITY_LICENSE") or ""
            if (UNITY_CI_LICENCE_DECODE_MARK in run
                    and UNITY_CI_XML_CHECK_MARK in run
                    and "secrets.UNITY_LICENSE" in lic):
                prep_idx = i
                break
        if prep_idx is None:
            report.fail(
                "C21", wf_rel,
                "作业 `%s` 在 Unity action **之前**没有「准备 licence」步骤"
                "（run 里要同时出现 `%s` 与 `%s`，env 里要从 `secrets.UNITY_LICENSE` "
                "取值）—— GameCI 的 CLI 会把 `$UNITY_LICENSE` 的内容**原样**写成 "
                "`UnityLicenseFile.ulf`；secret 里存 base64 时 Unity 只会报 "
                "`Cannot load ULF license: Data at the root level is invalid. "
                "Line 1, position 1.`"
                % (job_id, UNITY_CI_LICENCE_DECODE_MARK, UNITY_CI_XML_CHECK_MARK))
        else:
            report.ok()

        # --- 规则二：action 步骤不得再从 secret 直取 licence --------------------
        action_env = steps[action_idx].get("env") or {}
        if "UNITY_LICENSE" in action_env:
            report.fail(
                "C21", wf_rel,
                "作业 `%s` 的 Unity action 步骤的 `env` 里又写回了 `UNITY_LICENSE` —— "
                "步骤级 env 会**覆盖**「准备 licence」步骤解码后写进 GITHUB_ENV 的值 → "
                "那个 secret 又变回 base64 → 修复**静默失效**，而且没有任何报错会提示"
                % job_id)
        else:
            report.ok()


# ---------------------------------------------------------------------------
# C22：GITHUB_ENV 的 heredoc 结束分隔符必须**独占一行**
# ---------------------------------------------------------------------------
# 2026-10-30 第三次首跑（licence 已经解码对了）终于轮到**下一个**问题：
#
#     Run set -euo pipefail
#     Notice: licence 是 base64 —— 先解码（GameCI FAQ 的做法）
#     Error: Unable to process file command 'env' successfully.
#     Error: Invalid value. Matching delimiter not found 'RO_LIC_EOF'
#
# 根因：GITHUB_ENV 的多行值用 heredoc 写法，runner 读的时候要遇到一行
# **恰好**等于结束分隔符的行才算数。而 `.ulf` 原文**结尾没有换行符**
# （本机实测 2541 字节，以 `</root>` 收尾）→ `cat "$src"` 之后直接
# `echo "RO_LIC_EOF"` → 分隔符**粘在 `</root>` 后面** → runner 找不到。
#
# 为什么这个错特别贵：runner 是在步骤**结束之后**才解析环境文件的
# → 报错出现在这一步的**末尾**，而真正的原因是**几行之前**的一次 `cat`
# → 报错位置离原因很远（上一轮就是这么白查了一轮）。
#
# 这里守**三条**，少一条都会让修复**静默失效**：
#   ① 写 GITHUB_ENV 时，内容与结束分隔符之间必须有一个**补换行**的命令；
#   ② 必须有**自检**：结束分隔符在 GITHUB_ENV 里必须**恰好** 1 行
#      （0 行 = 没写进去；2 行 = licence 内容里混进同名行 → runner 提前截断
#        → 值被**截短** → Unity 加载不了）；
#   ③ 遮蔽 licence 的循环必须处理**最后一行没有结尾换行**的情况
#      （`.ulf` 正好就是这种文件 → 不处理的话最后一行不会登记成 mask）。
UNITY_CI_ENV_DELIMITER = "RO_LIC_EOF"
UNITY_CI_MASK_LASTLINE_MARK = '|| [ -n "$line" ]'


def _is_quoted_literal(line: str, want: str) -> bool:
    """这一行被引号包起来的字面量里，是否**恰好**有一个等于 `want`。"""
    for m in re.finditer(r"'([^']*)'|\"([^\"]*)\"", line):
        got = m.group(1) if m.group(1) is not None else m.group(2)
        if got == want:
            return True
    return False


def _is_newline_emitter(line: str) -> bool:
    """这一行是不是「输出一个换行符」的命令。"""
    s = line.strip()
    if not s or s.startswith("#"):
        return False
    if s in ("echo", 'echo ""', "echo ''"):
        return True
    if s.startswith("printf"):
        return "\\n" in s
    return False


def _code_lines(run: str):
    """只返回**代码行**（去掉 bash 注释行）。

    ⚠️ 必须去掉注释 —— 否则「注释里提到了某个标记」会被当成「代码里有那个标记」，
    守卫就永远绿着。变异自检里真的踩到了：workflow 的注释写着
    `|| [ -n "$line" ]`，于是把**代码里**那一行删掉，守卫照样绿
    （自检报 MISSED —— 「检查器没有抓住这个缺陷」）。
    """
    return [ln for ln in run.splitlines() if not ln.strip().startswith("#")]


def _heredoc_delimiter_isolated(lines) -> bool:
    """内容与**结束**分隔符之间是否有一个补换行的命令。

    找**结束**分隔符的写出行（引号里的字面量恰好等于分隔符）；
    注意 `NAME<<DELIM` 那行**不是**结束分隔符（它引号里的字面量是
    `NAME<<DELIM`，不等于 `DELIM`）—— 这两个搞混就会判错。

    然后从它往前**跳过空行与注释行**，看**最近**的那一行是不是补换行的命令。
    """
    delim_idx = None
    for i, ln in enumerate(lines):
        s = ln.strip()
        if s.startswith("#"):
            continue
        if not (s.startswith("echo") or s.startswith("printf")):
            continue
        if _is_quoted_literal(s, UNITY_CI_ENV_DELIMITER):
            delim_idx = i
    if delim_idx is None:
        return False
    for i in range(delim_idx - 1, -1, -1):
        s = lines[i].strip()
        if not s or s.startswith("#"):
            continue
        return _is_newline_emitter(s)
    return False


def check_c22_unity_ci_env_heredoc(root: str, report: Report) -> None:
    """GITHUB_ENV 的结束分隔符必须独占一行；licence 最后一行也要被遮蔽。"""
    wf_path = os.path.normpath(os.path.join(root, REL_UNITY_CI_WORKFLOW))
    wf_rel = os.path.relpath(wf_path, root).replace(os.sep, "/")
    if not os.path.isfile(wf_path):
        report.fail("C22", wf_rel, "找不到 Unity CI 的 workflow —— C22 无从判定")
        return
    report.ok()

    text = read_text(wf_path)
    steps_by_job = _parse_unity_ci_steps(text)

    for job_id in UNITY_CI_LICENCE_JOBS:
        steps = steps_by_job.get(job_id) or []
        if not steps:
            report.fail("C22", wf_rel, "作业 `%s` 里一个步骤都没有 —— C22 无从判定" % job_id)
            continue

        prep = None
        for st in steps:
            run = st.get("run") or ""
            if (UNITY_CI_LICENCE_DECODE_MARK in run
                    and UNITY_CI_XML_CHECK_MARK in run):
                prep = st
                break
        if prep is None:
            report.fail("C22", wf_rel,
                        "作业 `%s` 里没有「准备 licence」步骤 —— C22 无从判定" % job_id)
            continue

        run = prep.get("run") or ""
        lines = run.splitlines()

        # --- 规则一：内容与结束分隔符之间必须补一个换行 ----------------------
        if _heredoc_delimiter_isolated(lines):
            report.ok()
        else:
            report.fail(
                "C22", wf_rel,
                "作业 `%s` 的「准备 licence」步骤里，写 GITHUB_ENV 时内容与结束分隔符 "
                "`%s` 之间**没有补换行的命令** —— `.ulf` 原文结尾没有换行符 → "
                "分隔符会粘在 `</root>` 后面 → runner 报 "
                "`Invalid value. Matching delimiter not found '%s'`"
                % (job_id, UNITY_CI_ENV_DELIMITER, UNITY_CI_ENV_DELIMITER))

        # --- 规则二：必须有自检（分隔符必须恰好独占一行）---------------------
        code = "\n".join(_code_lines(run))
        if re.search(r"grep[^\n]*" + re.escape(UNITY_CI_ENV_DELIMITER)
                     + r"[^\n]*GITHUB_ENV", code):
            report.ok()
        else:
            report.fail(
                "C22", wf_rel,
                "作业 `%s` 的「准备 licence」步骤里**没有自检** GITHUB_ENV 里的结束分隔符 "
                "`%s` 是否独占一行（要用 `grep -c` 数行数，且必须是**恰好 1**）—— "
                "没有自检的话这类错只会在 runner 解析环境文件时才炸，报错位置离原因很远"
                % (job_id, UNITY_CI_ENV_DELIMITER))

        # --- 规则三：遮蔽循环必须处理「最后一行没有结尾换行」 ------------------
        if any(UNITY_CI_MASK_LASTLINE_MARK in ln for ln in _code_lines(run)):
            report.ok()
        else:
            report.fail(
                "C22", wf_rel,
                "作业 `%s` 的「准备 licence」步骤里，遮蔽 licence 的循环**没有处理最后一行**"
                "（`.ulf` 原文结尾没有换行符 → `read` 返回非 0 → 最后一行不会被登记成 mask）"
                % job_id)


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------


def check_c23_unity_ci_matrix_coverage(root: str, report: Report) -> None:
    """版本矩阵必须**覆盖 package.json 声明的最低支持版本**，且两个 licence 作业一致。

    **为什么要有这一项**（2026-10-31 把矩阵放开成三个版本时想到的）：

    `package.json` 的 `"unity": "2021.3"` 是一句**对外的承诺** ——
    「本包支持 Unity 2021.3 及以上」。而矩阵里跑哪些版本，决定这句话**是不是真的**。
    矩阵缩回一个版本时，这句承诺就**没有一行 CI 在证明它** ——
    它不会报错，只是悄悄变成了假话。而「假话」的失败形态是最安静的那种：
    客户拿 2021.3 导入，包能装上、代码能跑，只是我们**从没在那上面试过**。

    同样地，**两个 licence 作业的版本表必须逐项一致**：
    EditMode 跑 A 版、IL2CPP 跑 B 版 → 「三个版本 × 两个后端全绿」这条
    T3.1 验收标准在纸面上成立、在实现上落空。

    ⚠️ 这两条都**不是**「版本越多越好」的口味问题 ——
    它们各自对应一句**已经对外声明过的话**（最低支持版本 / 三个版本 × 两个后端）。
    """
    wf_path = os.path.normpath(os.path.join(root, REL_UNITY_CI_WORKFLOW))
    wf_rel = os.path.relpath(wf_path, root).replace(os.sep, "/")
    pkg_path = os.path.join(root, REL_PACKAGE_JSON)

    if not os.path.isfile(wf_path):
        report.fail("C23", wf_rel, "找不到 Unity CI 的 workflow")
        return
    if not os.path.isfile(pkg_path):
        report.fail("C23", REL_PACKAGE_JSON, "文件缺失")
        return

    try:
        pkg = json.loads(read_text(pkg_path))
    except ValueError as exc:
        report.fail("C23", REL_PACKAGE_JSON, "JSON 非法: %s" % exc)
        return

    declared = str(pkg.get("unity", "")).strip()
    if not declared:
        report.fail("C23", REL_PACKAGE_JSON,
                    "package.json 没有 `unity` 字段 —— 最低支持版本无从谈起")
        return

    jobs = _parse_unity_ci_workflow(read_text(wf_path))
    tables: dict = {}
    for job_id in UNITY_CI_LICENCE_JOBS:
        job = jobs.get(job_id)
        tables[job_id] = list(job["versions"]) if job else []

    # --- 规则一：两个 licence 作业的版本表必须逐项一致 ----------------------
    first, second = UNITY_CI_LICENCE_JOBS[0], UNITY_CI_LICENCE_JOBS[1]
    if tables[first] == tables[second]:
        report.ok()
    else:
        report.fail(
            "C23", wf_rel,
            "两个 licence 作业的**版本表不一致**：%s = %s，%s = %s —— "
            "「三个版本 × 两个后端全绿」是 T3.1 的验收标准，"
            "两个后端跑不同的版本 → 那条标准在纸面上成立、在实现上落空"
            % (first, tables[first], second, tables[second]),
        )

    # --- 规则二：**每个**作业的矩阵都必须覆盖 package.json 声明的最低支持版本 ---
    #
    # ⚠️ 判**并集**是不够的：并集判会让「删掉 unity-editmode 的 2021.3」
    # 照样通过 —— 因为 unity-il2cpp 的矩阵里还有它。
    # 语义要的是「**两个后端都在**最低支持版本上跑过」。
    major_minor = ".".join(declared.split(".")[:2])
    for job_id in UNITY_CI_LICENCE_JOBS:
        covered = [v for v in tables[job_id]
                   if ".".join(v.split(".")[:2]) == major_minor]
        if covered:
            report.ok()
        else:
            report.fail(
                "C23", wf_rel,
                "作业 `%s` 的版本矩阵**没有覆盖 package.json 声明的最低支持版本** `%s`"
                "（它的矩阵里只有 %s）—— 那句「支持 %s 及以上」就**没有一行 CI 在证明**，"
                "它不会报错，只是悄悄变成了假话"
                % (job_id, declared,
                   "、".join(tables[job_id]) or "（空）", declared),
            )


def check_c24_standalone_compile_paths(root: str, report: Report) -> None:
    """独立测试工程（`Tests/Standalone`）的编译路径必须 **真的能匹配到文件**。

    **为什么要有这一项**（2026-11-05 修 `dotnet test` 时发现）：

    `RoUnity.Standalone.Tests.csproj` 里原本写着 `<Compile Include="../../Core/**/*.cs" />`，
    而真实位置是 `Runtime/Core/` —— **那个目录根本不存在**。

    MSBuild 对「glob 匹配到 0 个文件」**不报错**（它只是没东西可编）→
    工程照样「还原成功、编译成功」→ 但 **一个用例都没跑** →
    CI 上看到的是一片绿，而 **C# 代码从来没有被任何编译器编译过**。

    这是本仓最安静的一种假绿：它不产生任何一处红灯，只是让红灯消失。

    所以这里 **不能只比对字符串** —— 必须按 glob 规则真的展开一次，
    断言每条 `Compile Include` 至少匹配到 **1 个** 文件。
    """
    proj_dir = os.path.join(root, REL_STANDALONE_DIR)
    proj = os.path.join(proj_dir, REL_STANDALONE_PROJ)
    if not os.path.isfile(proj):
        report.fail("C24", REL_STANDALONE_PROJ, "文件缺失")
        return

    text = read_text(proj)
    includes = re.findall(r'<Compile\s+Include="([^"]+)"', text)
    if not includes:
        report.fail("C24", REL_STANDALONE_PROJ, "没有任何 `<Compile Include>` —— 工程不会编译任何文件")
        return

    for pattern in includes:
        # 路径相对 **工程文件所在目录**（MSBuild 的语义）。
        abs_pattern = os.path.normpath(os.path.join(proj_dir, pattern.replace("/", os.sep)))
        matched = glob.glob(abs_pattern, recursive=True)
        matched = [m for m in matched if os.path.isfile(m)]
        if not matched:
            report.fail(
                "C24", REL_STANDALONE_PROJ,
                "编译路径 `%s` **匹配不到任何文件** —— MSBuild 不会报错，"
                "工程会「编译成功」但一个用例都不跑（静默假绿）" % pattern)
        else:
            report.ok()


def check_c25_msbuild_property_names(root: str, report: Report) -> None:
    """MSBuild 的属性名 **不能含 `.`** —— 含了会在解析阶段直接报错（MSB5016）。

    **为什么要有这一项**（2026-11-05 修 `dotnet test` 时发现）：

    `RoUnity.Standalone.Tests.csproj` 里原本写着
    `<NUnit.NumberOfTestWorkers>1</NUnit.NumberOfTestWorkers>`。
    MSBuild 的属性名只允许 `[A-Za-z_][A-Za-z0-9_]*` → 解析阶段直接 **MSB5016**
    → 整个工程编不过。

    正确写法是 `NUnitNumberOfTestWorkers`（NUnit3TestAdapter 的 MSBuild 属性，无点号）。

    这条检查让「属性名写错」在 **提交前** 就红，而不是等谁去跑一次 `dotnet test`
    才发现 —— 那正是它此前的下场：那份工程 **一次都没被在本机跑过**。
    """
    proj = os.path.join(root, REL_STANDALONE_DIR, REL_STANDALONE_PROJ)
    if not os.path.isfile(proj):
        report.fail("C25", REL_STANDALONE_PROJ, "文件缺失")
        return

    for match in re.finditer(r"<([A-Za-z_][^<>/\s]*)>", read_text(proj)):
        name = match.group(1)
        if "." in name:
            report.fail(
                "C25", REL_STANDALONE_PROJ,
                "MSBuild 属性名 `%s` 含 `.` —— 解析阶段直接报 MSB5016，整个工程编不过" % name)
        else:
            report.ok()


def check_c26_kotlin_object_instance_access(root: str, report: Report) -> None:
    """Java 桥调 Kotlin `object` 的成员时，**必须**走 `INSTANCE.`。

    **为什么要有这一项**（2026-11-05 修 T2.3 时实测发现）：

    Kotlin 的 `object RoUnityTelemetry` 编译成 Java 后是
    「一个 `INSTANCE` 静态字段 + 一堆 **实例** 方法」（`javap` 实测：
    `public final boolean install(...)` —— **没有** `static`）。

    → 所以 Java 侧只能写 `RoUnityTelemetry.INSTANCE.install(...)`。
    而当时这个文件里有 **11 处** 写成了 `RoUnityTelemetry.install(...)`
    （当静态方法调）→ **javac 直接编译不过** → Unity 的 Android 构建必挂。

    ## 为什么这个缺陷能潜伏这么久

    - **CI 从不编译这个文件**：CI 里唯一的 `javac` 编的是 `core/android-native`
      自己的门面，不是 Unity 这个桥；
    - **Unity 的 EditMode 测试在编辑器里跑**：Android 的 Java 桥根本不参与编译；
    - 文件头自称「真机上才炸」——于是它就 **只** 在真机上炸。

    ## 判定方式

    对 Java 桥里每一个「Kotlin 类名.方法名(」的调用点：
    若该 Kotlin 类型是 `object`（且没有 `@JvmStatic`），则必须写成 `X.INSTANCE.method(`。

    ⚠️ **不靠字符串猜**：Kotlin 源码在 **另一个仓的目录**（`core/kotlin`）里，
    本脚本按包名 + 类名去读它，判它是不是 `object`。
    读不到（Kotlin 源码不在）→ **放行并说明**（不因缺输入而假红）。
    """
    java_path = os.path.join(root, REL_JAVA)
    if not os.path.isfile(java_path):
        report.fail("C26", REL_JAVA, "文件缺失")
        return

    code = strip_comments(read_text(java_path))

    # ① Java 桥引用了哪些 Kotlin 类（`import com.ro.core...X;`）。
    imported = set()
    for match in re.finditer(r"^import\s+(com\.ro\.core\.[\w.]+);", code, re.M):
        imported.add(match.group(1))

    if not imported:
        report.fail("C26", REL_JAVA, "没有 import 任何 Kotlin 类 —— 判据无从下手")
        return

    # ② 逐个 Kotlin 类：是不是 `object`？有没有 `@JvmStatic`？
    kotlin_root = os.path.abspath(os.path.join(root, "..", "..", "kotlin", "src", "main", "kotlin"))
    kotlin_objects = {}
    for fqcn in sorted(imported):
        rel = fqcn.replace(".", os.sep) + ".kt"
        path = os.path.join(kotlin_root, rel)
        if not os.path.isfile(path):
            continue
        text = read_text(path)
        simple = fqcn.rsplit(".", 1)[-1]
        is_object = re.search(r"^object\s+%s\b" % re.escape(simple), text, re.M) is not None
        has_jvm_static = "@JvmStatic" in text
        kotlin_objects[fqcn] = (is_object, has_jvm_static)

    # ③ Java 侧的调用点：`<Kotlin短名>.<method>(` —— 排除 `INSTANCE.`。
    #
    # ⚠️ Java 代码里用的是 **短名**（`RoUnityTelemetry.xxx`），不是全限定名 ——
    #    全限定名只出现在 `import` 行里。
    found_any = False
    for fqcn, (is_object, has_jvm_static) in sorted(kotlin_objects.items()):
        if not is_object or has_jvm_static:
            # 不是 `object`，或整个类都标了 `@JvmStatic` → 静态调用是合法的。
            continue

        simple = fqcn.rsplit(".", 1)[-1]
        pattern = re.compile(r"\b%s\.(?!INSTANCE\b)([A-Za-z_][A-Za-z0-9_]*)\s*\(" % re.escape(simple))
        for match in pattern.finditer(code):
            found_any = True
            report.fail(
                "C26", REL_JAVA,
                "`%s.%s(...)` 是把 Kotlin `object` 的 **实例** 方法当静态方法调 —— "
                "javac 会报「无法从静态上下文引用非静态方法」，Android 构建必挂；"
                "必须写 `%s.INSTANCE.%s(...)`"
                % (simple, match.group(1), simple, match.group(1)))

    if not found_any and kotlin_objects:
        # 没有违规调用点 → 通过。
        report.ok()


CHECKS = (
    ("C1  Android 名字表 ↔ Java 方法", check_c1_android_names),
    ("C2  iOS 名字表 ↔ extern C ↔ DllImport", check_c2_ios_names),
    ("C3  iOS 原生桥不依赖 Swift 薄壳", check_c3_no_swift_shell),
    ("C4  CallStatic ↔ Java 方法与实参", check_c4_android_calls),
    ("C5  RuntimeInitializeOnLoadMethod 入口", check_c5_bootstrap),
    ("C6  纯逻辑程序集不依赖 UnityEngine", check_c6_pure_core),
    ("C7  工作线程不调用 UnityEngine", check_c7_worker_threads),
    ("C8  原生边界不逃逸托管异常", check_c8_no_exception_escape),
    ("C9  无 TODO / 占位实现", check_c9_no_todo),
    ("C10 asmdef 合法与可解析", check_c10_asmdefs),
    ("C11 package.json 合法", check_c11_package_json),
    ("C12 文件被 asmdef 覆盖且有文件头", check_c12_file_cover),
    ("C13 C# 括号配平", check_c13_braces_balanced),
    ("C14 C# 侧不用规范事件的探测方法名", check_c14_no_spec_event_producer),
    ("C15 转发出口实现对齐接口", check_c15_forwarder_alignment),
    ("C16 转发实现无后台线程", check_c16_no_telemetry_threads),
    ("C17 CI 测试工程在包外且 file: 引用正确", check_c17_test_harness_layout),
    ("C18 Unity CI workflow 在 workflows/ 下且 licence 串行三道闸齐全",
     check_c18_unity_ci_workflow),
    ("C19 Unity CI 拉镜像前腾磁盘 + 失败时打印 daemon 日志",
     check_c19_unity_ci_disk_headroom),
    ("C20 Unity CI 的 permissions 必须给 checks: write",
     check_c20_unity_ci_check_permission),
    ("C21 Unity CI 的 licence 必须先解码成 .ulf 原文并校验",
     check_c21_unity_ci_licence_payload),
    ("C22 Unity CI 写 GITHUB_ENV 时结束分隔符必须独占一行",
     check_c22_unity_ci_env_heredoc),
    ("C23 Unity CI 的版本矩阵覆盖最低支持版本且两个作业一致",
     check_c23_unity_ci_matrix_coverage),
    ("C24 独立测试工程的编译路径必须真的匹配到文件",
     check_c24_standalone_compile_paths),
    ("C25 MSBuild 属性名不含点号", check_c25_msbuild_property_names),
    ("C26 Java 桥调 Kotlin object 必须走 INSTANCE", check_c26_kotlin_object_instance_access),
)


def resolve_root(explicit: str) -> str:
    if explicit:
        return os.path.abspath(explicit)
    here = os.path.abspath(os.path.dirname(__file__))
    return os.path.abspath(os.path.join(here, ".."))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="RO Unity 绑定的静态一致性检查")
    parser.add_argument("--root", default=None, help="Unity 包根目录（默认是本脚本的上级目录）")
    parser.add_argument("--verbose", action="store_true", help="打印明细")
    args = parser.parse_args(argv)

    root = resolve_root(args.root)
    if not os.path.isdir(root):
        sys.stderr.write("Unity 包根目录不存在: %s\n" % root)
        return 2

    report = Report()
    for title, func in CHECKS:
        before = len(report.findings)
        func(root, report)
        status = "OK" if len(report.findings) == before else "FAIL"
        if args.verbose:
            print("CHECK\t%s\t%s" % (status, title))

    for finding in report.findings:
        print("HIT\t%s" % finding)

    # ⚠️ **编号范围是算出来的，不是写死的**。
    #    这里以前写死过一个区间，而检查器后来加到了 C16 —— 门禁照样全绿，
    #    但**输出点名了错误的范围**：报红时让人去查错的那几项。
    #    → 人加一项检查，这里自动跟着变。
    ids = []
    for title, _ in CHECKS:
        token = title.split()[0]
        if token.startswith("C") and token[1:].isdigit():
            ids.append(int(token[1:]))
    id_range = "C%d-C%d" % (min(ids), max(ids)) if ids else "C?-C?"
    print(
        "SUMMARY\tchecks=%d\tpassed=%d\tviolations=%d\trange=%s"
        % (len(CHECKS), report.passes, len(report.findings), id_range)
    )
    return 1 if report.findings else 0


if __name__ == "__main__":
    sys.exit(main())
