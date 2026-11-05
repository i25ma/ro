#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unity 遥测链路的 **分层对账** 检查（主计划 T1.5 · 欠账②）。

为什么要有这个脚本
------------------
Unity 的遥测链路是 **分层** 的，每一层都可能单独写错，而 **各层都可能编译不了 / 跑不起来**：

    C# 宿主层            Runtime/Core/IRoTelemetryForwarder.cs   （纯 C#，可单测）
      │  转发编排事实
    Java 桥 / JNI        Plugins/Android/RoUnityBridge.java      （真机上才炸）
      │  转发到门面
    Kotlin 门面          core/kotlin/.../host/RoUnityTelemetry.kt （产出规范格式事件）
      ┊
    Swift 门面           core/swift/Sources/RoCoreHost/RoUnityTelemetry.swift（对等物）

而 **iOS** 这一条链又多了两层（2026-11-05 接通）：

    C# 宿主层 → `.mm` 转发层 → C ABI（`ro_core_telemetry_*`） → Swift 门面

各层之间靠 **一套方法名词汇** 对齐。任何一层改了名字而另一层没改，
结果是 **静默失效**：调用点编译不过（Unity 侧）或运行时报「方法不存在」（JNI / P/Invoke 侧），
而 **遥测会安静地一条都不报** —— 这是最难在真机上发现的那类缺陷。

所以本脚本把各层 **逐个方法** 对账：

    T1  四层的遥测操作词汇 **完全一致**（每个操作都必须存在，且没有词汇外的残留）
    T2  Java 桥 ↔ C# 名字表 ↔ `CallStatic` 实参数，三者一致
    T3  Kotlin 门面 ↔ Swift 门面的 **参数个数** 逐个一致
    T4  门面 **默认关闭**：没装上时立刻返回（不产生事件、不分配）

**iOS 这一条链**（T5 族，2026-11-05 新增）：

    T5a  C ABI 头里的遥测符号集合 == 由词汇推导出的期望集合
    T5b  `.mm` 的 `ro_unity_telemetry_*` 符号集合 == 同一期望集合
    T5c  C# iOS 名字表里的遥测常量 == 同一期望集合
    T5d  C# 的 `DllImport` == 同一期望集合
    T5e  C# 转发器的每个遥测方法 **真的** 调到了原生符号（**不是空操作桩**）
    T5f  `.mm` 的每个转发函数 **真的** 调到了 `ro_core_telemetry_*`（不是只声明）
    T5g  `.mm` ↔ C# 的 **参数个数** 一致（错位 = 真机上读到错位的参数）

> ⚠️ **T5e 是这一族里最要紧的一条**：iOS 的转发器此前是 **显式不可用** 的桩
> （`IsAvailable` 恒 `false`、每个方法体是空的）。
> 那种桩 **编译得过、门禁也全绿**，但遥测 **一条都不报** ——
> 「遥测不工作」与「遥测工作正常」在运行时长得一模一样。
> 所以这里断言的是「方法体里 **真的** 出现了原生符号」，而不只是「方法存在」。

> ⚠️ **Swift 导出 ↔ C 头** 的对账 **不在** 本脚本里 ——
> 那是 `core/swift/tools/check_c_abi.py` 的职责（它已经有四方对账 + 变异自检）。
> 本脚本只管 iOS **特有** 的那几层，避免两处真源。

它 **不能** 替代编译器：C# 能否编译、Java 能否编过、Swift 能否编过，
仍然只有真机 / CI 能闭合。

用法
----
    python tools/check_unity_telemetry.py --repo-root <仓库根>
    python tools/check_unity_telemetry.py --repo-root <仓库根> --verbose

退出码：0 = 全部通过；1 = 有不一致；2 = 用法 / IO 错误。

约束：仅使用 Python 3 标准库（与 `ro/scripts/lib/*` 一致）。
"""

from __future__ import annotations

import argparse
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

REL_CSHARP_INTERFACE = "core/bindings/unity/Runtime/Core/IRoTelemetryForwarder.cs"
REL_CSHARP_NAMES = "core/bindings/unity/Runtime/Interop/RoNativeNames.Android.cs"
REL_CSHARP_BRIDGE = "core/bindings/unity/Runtime/Interop/RoNativeBridge.Android.cs"
REL_JAVA_BRIDGE = "core/bindings/unity/Plugins/Android/RoUnityBridge.java"
REL_KOTLIN_FACADE = "core/kotlin/src/main/kotlin/com/ro/core/host/RoUnityTelemetry.kt"
REL_SWIFT_FACADE = "core/swift/Sources/RoCoreHost/RoUnityTelemetry.swift"

# ---- iOS 这一条链（T5 族）------------------------------------------------
#
# ⚠️ **C ABI 头读的是 `core/swift/include/ro_core.h`**（声明真源），
# 不是 Unity 工程里那份副本 —— 后者由 `check_c_abi.py` 断言与真源 **逐字节相同**，
# 在这里再读一遍就是重复真源。
REL_C_ABI_HEADER = "core/swift/include/ro_core.h"
REL_CSHARP_NAMES_IOS = "core/bindings/unity/Runtime/Interop/RoNativeNames.iOS.cs"
REL_CSHARP_BRIDGE_IOS = "core/bindings/unity/Runtime/Interop/RoNativeBridge.iOS.cs"
REL_MM_BRIDGE = "core/bindings/unity/Plugins/iOS/RoUnityBridge.mm"

# iOS 遥测符号的两个前缀。
TELEMETRY_C_PREFIX = "ro_core_telemetry_"
TELEMETRY_UNITY_PREFIX = "ro_unity_telemetry_"


# ---------------------------------------------------------------------------
# 遥测操作词汇
# ---------------------------------------------------------------------------
#
# 「一个操作」= 宿主能观察到的一件事。四个名字是 **按各语言的习惯** 写的，
# 但 **指的是同一件事** —— 这就是四层要对账的东西。
#
# ⚠️ 改名 = 改 ABI：必须 **四层同时改**。
TELEMETRY_OPS = (
    ("install", "Install", "telemetryInstall", "install", "install"),
    ("uninstall", "Uninstall", "telemetryUninstall", "uninstall", "uninstall"),
    ("isInstalled", "IsInstalled", "telemetryInstalled", "isInstalled", "isInstalled"),
    ("sessionStart", "SessionStart", "telemetrySessionStart", "sessionStart", "sessionStart"),
    ("sdkInitBegin", "SdkInitBegin", "telemetrySdkInitBegin", "sdkInitBegin", "sdkInitBegin"),
    ("sdkInitEnd", "SdkInitEnd", "telemetrySdkInitEnd", "sdkInitEnd", "sdkInitEnd"),
    ("sdkInitSkipped", "SdkInitSkipped", "telemetrySdkInitSkipped", "sdkInitSkipped", "sdkInitSkipped"),
    ("consentState", "ConsentState", "telemetryConsentState", "consentState", "consentState"),
    ("budgetExceeded", "BudgetExceeded", "telemetryBudgetExceeded", "budgetExceeded", "budgetExceeded"),
    ("sessionEnd", "SessionEnd", "telemetrySessionEnd", "sessionEnd", "sessionEnd"),
    ("flush", "Flush", "telemetryFlush", "flush", "flush"),
)


# ---------------------------------------------------------------------------
# 通用小工具
# ---------------------------------------------------------------------------


def read_text(path: str) -> str:
    with open(path, "r", encoding="utf-8") as fh:
        return fh.read()


def strip_comments(text: str) -> str:
    """去掉 C 系语言的注释（**保留行数与列位置**）。"""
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

        # string
        out.append(ch)
        i += 1
        if ch == "\\" and i < n:
            out.append(text[i])
            i += 1
        elif ch == '"':
            state = "code"
        continue

    return "".join(out)


def split_top_level(text: str) -> list:
    """按 **顶层** 逗号切分（忽略括号 / 方括号 / 尖括号内的逗号）。"""
    parts = []
    depth = 0
    current = []
    for ch in text:
        if ch in "([{<":
            depth += 1
        elif ch in ")]}>":
            depth -= 1
        if ch == "," and depth == 0:
            parts.append("".join(current).strip())
            current = []
            continue
        current.append(ch)
    parts.append("".join(current).strip())
    if parts and not parts[-1]:
        parts.pop()
    return parts


def param_count(raw: str) -> int:
    """参数列表 → 个数（空列表 = 0）。"""
    text = raw.strip()
    if not text:
        return 0
    return len(split_top_level(text))


# ---------------------------------------------------------------------------
# 各层解析
# ---------------------------------------------------------------------------

CS_CONST_RE = re.compile(r"internal\s+const\s+string\s+(\w+)\s*=\s*\"([^\"]+)\"\s*;")

# C# 接口方法：`bool Install(RoTelemetryOptions options);`
CS_IFACE_METHOD_RE = re.compile(
    r"^\s*(?:bool|void|int|string)\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(([^)]*)\)\s*;",
    re.M,
)

# C# 接口属性：`bool IsInstalled { get; }`
CS_IFACE_PROPERTY_RE = re.compile(
    r"^\s*(?:bool|void|int|string)\s+([A-Za-z_][A-Za-z0-9_]*)\s*\{\s*get;\s*\}",
    re.M,
)

# Java 方法：`public static boolean telemetryInstall(String a, int b) {`
JAVA_METHOD_RE = re.compile(
    r"public\s+static\s+(?:final\s+)?([\w<>\[\].]+)\s+(\w+)\s*\(", re.M
)

# C# 调用点：`CallStatic<bool>(RoNativeNames.X, a, b)`
CS_CALL_RE = re.compile(
    r"\bCall(?:Static)?(?:<[^>]*>)?\s*\(\s*(\"[^\"]+\"|[\w]+(?:\.[\w]+)*)"
)

# Kotlin 函数：`fun name(params): T`
KOTLIN_FUN_RE = re.compile(
    r"^\s*(?:public\s+|internal\s+|private\s+)?fun\s+([A-Za-z_][A-Za-z0-9_]*)",
    re.M,
)

# Swift 函数：`static func name(params) -> T`
SWIFT_FUNC_RE = re.compile(
    r"^\s*(?:public\s+|internal\s+|private\s+|fileprivate\s+)?(?:static\s+)?"
    r"func\s+([A-Za-z_][A-Za-z0-9_]*)",
    re.M,
)

# Swift 静态属性：`static var isInstalled: Bool`
SWIFT_VAR_RE = re.compile(
    r"^\s*(?:public\s+|internal\s+|private\s+|fileprivate\s+)?static\s+"
    r"var\s+([A-Za-z_][A-Za-z0-9_]*)\s*:",
    re.M,
)


def parse_cs_interface(text: str) -> dict:
    """C# 接口：{方法名 / 属性名: 参数个数}。"""
    code = strip_comments(text)
    methods = {}
    for match in CS_IFACE_METHOD_RE.finditer(code):
        methods.setdefault(match.group(1), param_count(match.group(2)))
    for match in CS_IFACE_PROPERTY_RE.finditer(code):
        methods.setdefault(match.group(1), 0)
    return methods


def parse_cs_name_table(text: str) -> dict:
    """C# 名字表：{常量名: 原生方法名}。"""
    table = {}
    for match in CS_CONST_RE.finditer(strip_comments(text)):
        table[match.group(1)] = match.group(2)
    return table


def parse_java_methods(text: str) -> dict:
    """Java：{方法名: 参数个数}。"""
    code = strip_comments(text)
    methods = {}
    for match in JAVA_METHOD_RE.finditer(code):
        name = match.group(2)
        open_paren = code.index("(", match.end() - 1)
        methods.setdefault(name, count_call_args(code, open_paren))
    return methods


def count_call_args(text: str, open_paren_index: int) -> int:
    """从 `(` 处数出参数个数（按顶层逗号切分）。"""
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
                return param_count(text[body_start:i])
        i += 1
    return 0


def parse_cs_calls(text: str) -> list:
    """C# 的 `CallStatic(...)` 调用点：[(方法名记号, 实参数个数), ...]。"""
    code = strip_comments(text)
    results = []
    for match in CS_CALL_RE.finditer(code):
        open_paren = code.index("(", match.start())
        total = count_call_args(code, open_paren)
        # 第 1 个记号是方法名，其余才是真实实参。
        results.append((match.group(1), max(0, total - 1)))
    return results


def find_call_paren(code: str, name_end: int) -> int:
    """从名字末尾找 **紧跟** 的 `(`（只允许空白间隔）；找不到返回 -1。"""
    i = name_end
    n = len(code)
    while i < n and code[i] in " \t\r\n":
        i += 1
    if i < n and code[i] == "(":
        return i
    return -1


def parse_kotlin_facade(text: str) -> dict:
    """Kotlin 门面：{函数名: 参数个数}。"""
    code = strip_comments(text)
    methods = {}
    for match in KOTLIN_FUN_RE.finditer(code):
        open_paren = find_call_paren(code, match.end())
        if open_paren < 0:
            continue
        methods.setdefault(match.group(1), count_call_args(code, open_paren))
    return methods


def parse_swift_facade(text: str) -> dict:
    """Swift 门面：{函数名 / 静态属性名: 参数个数}。"""
    code = strip_comments(text)
    methods = {}
    for match in SWIFT_FUNC_RE.finditer(code):
        open_paren = find_call_paren(code, match.end())
        if open_paren < 0:
            continue
        methods.setdefault(match.group(1), count_call_args(code, open_paren))
    for match in SWIFT_VAR_RE.finditer(code):
        methods.setdefault(match.group(1), 0)
    return methods



# ---------------------------------------------------------------------------
# iOS 这一条链的解析器（T5 族）
# ---------------------------------------------------------------------------


def snake_case(name: str) -> str:
    """camelCase → snake_case（`IsInstalled` → `is_installed`）。

    ⚠️ **不写死任何符号清单**：期望集合一律从 `TELEMETRY_OPS` 推导 ——
    写死的清单迟早漂（加了新操作却忘了改清单，那道门禁就成了摆设）。
    """
    out = []
    for index, ch in enumerate(name):
        if ch.isupper() and index > 0:
            out.append("_")
        out.append(ch.lower())
    return "".join(out)


def expected_telemetry_symbols(prefix: str) -> set:
    """从 `TELEMETRY_OPS` 推导出遥测符号的期望集合。"""
    return set(prefix + snake_case(item[1]) for item in TELEMETRY_OPS)


def match_brace(text: str, open_index: int) -> int:
    """从 `{` 处找出配平的 `}`；找不到返回 -1。"""
    depth = 0
    index = open_index
    length = len(text)
    while index < length:
        if text[index] == "{":
            depth += 1
        elif text[index] == "}":
            depth -= 1
            if depth == 0:
                return index
        index += 1
    return -1


def parse_mm_telemetry_functions(text: str) -> dict:
    """`.mm` 的遥测转发函数：{符号名: (参数个数, 函数体)}。"""
    code = strip_comments(text)
    pattern = re.compile(
        r"(?:^|\n)[ \t]*(?:const[ \t]+)?[\w]+[ \t]+\*?[ \t]*"
        r"(ro_unity_telemetry_\w+)[ \t]*\(([^)]*)\)[ \t]*\{",
        re.M,
    )
    functions = {}
    for match in pattern.finditer(code):
        name = match.group(1)
        open_brace = code.index("{", match.end() - 1)
        close_brace = match_brace(code, open_brace)
        if close_brace < 0:
            continue
        # `void` 表示 **0 个** 参数（与 C ABI 头的解析口径一致）。
        raw_params = match.group(2).strip()
        count = 0 if raw_params == "void" else param_count(raw_params)
        functions[name] = (count, code[open_brace:close_brace + 1])
    return functions


CS_DLLIMPORT_RE = re.compile(
    r'\[DllImport\(\s*"__Internal"\s*,\s*EntryPoint\s*=\s*"([^"]+)"\s*\)\][ \t\r\n]*'
    r"(?:private|public|internal|protected)[ \t]+static[ \t]+extern[ \t]+"
    r"[\w\[\]]+[ \t]+(\w+)[ \t]*\(([^)]*)\)",
    re.S,
)


def parse_cs_dllimports(text: str) -> dict:
    """C# 的 `DllImport`：{EntryPoint: (C# 方法名, 参数个数)}。"""
    code = strip_comments(text)
    imports = {}
    for match in CS_DLLIMPORT_RE.finditer(code):
        imports[match.group(1)] = (match.group(2), param_count(match.group(3)))
    return imports


CS_MEMBER_RE = re.compile(
    r"(?:public|private|internal|protected)[ \t]+"
    r"(?:static[ \t]+)?(?:override[ \t]+|virtual[ \t]+|sealed[ \t]+)?"
    # ⚠️ 末尾的 `\s*`（不是 `[ \t]*`）：真实的 C# 把 `{` 放在 **下一行**，
    # 而 `[ \t]*` 不匹配换行 → 一个方法都定位不到（2026-11-05 实测踩到）。
    r"[A-Za-z_][\w<>,\[\] ]*?[ \t]+(\w+)[ \t]*\(([^)]*)\)\s*\{"
)
CS_PROPERTY_RE = re.compile(
    r"(?:public|private|internal|protected)[ \t]+"
    r"[A-Za-z_][\w<>,\[\]]*[ \t]+(\w+)\s*\{"
)


def extract_cs_member_body(code: str, name: str) -> str:
    """取 C# 里某个 **方法 / 属性** 的实现体；找不到返回空串。

    方法与属性都要处理：接口里 `IsInstalled` 是 **属性**，
    其余是 **方法** —— 只认方法会漏掉一个操作的「是否真的转发」。
    """
    for pattern in (CS_MEMBER_RE, CS_PROPERTY_RE):
        for match in pattern.finditer(code):
            if match.group(1) != name:
                continue
            open_brace = code.index("{", match.end() - 1)
            close_brace = match_brace(code, open_brace)
            if close_brace < 0:
                continue
            return code[open_brace:close_brace + 1]
    return ""


def extract_cs_class_body(code: str, class_name: str) -> str:
    """取某个 C# 类的实现体；找不到返回空串。"""
    pattern = re.compile(
        r"class[ \t]+" + re.escape(class_name) + r"[ \t]*:[^{]*\{")
    match = pattern.search(code)
    if not match:
        return ""
    open_brace = code.index("{", match.end() - 1)
    close_brace = match_brace(code, open_brace)
    if close_brace < 0:
        return ""
    return code[open_brace:close_brace + 1]


def check_t5_ios_chain(files: dict, report: Report) -> None:
    """T5：iOS 遥测链路逐层对账（C ABI 头 → `.mm` → C# 名表 → C# 转发器）。"""
    expected_core = expected_telemetry_symbols(TELEMETRY_C_PREFIX)
    expected_unity = expected_telemetry_symbols(TELEMETRY_UNITY_PREFIX)

    # ---- T5a：C ABI 头 ------------------------------------------------------
    header = strip_comments(files["c_abi_header"])
    header_symbols = set(re.findall(r"\bro_core_telemetry_\w+\b", header))
    if header_symbols != expected_core:
        report.fail("T5a", "C ABI 头",
                    "遥测符号集合不对：缺 %s；多 %s"
                    % (sorted(expected_core - header_symbols) or "无",
                       sorted(header_symbols - expected_core) or "无"))
    else:
        report.ok()

    # ---- T5b：`.mm` 的转发符号 ---------------------------------------------
    mm_functions = parse_mm_telemetry_functions(files["mm_bridge"])
    mm_symbols = set(mm_functions)
    if mm_symbols != expected_unity:
        report.fail("T5b", "Unity .mm",
                    "遥测转发符号集合不对：缺 %s；多 %s"
                    % (sorted(expected_unity - mm_symbols) or "无",
                       sorted(mm_symbols - expected_unity) or "无"))
    else:
        report.ok()

    # ---- T5c：C# iOS 名字表 -------------------------------------------------
    names = parse_cs_name_table(files["csharp_names_ios"])
    table_symbols = set(
        value for value in names.values()
        if value.startswith(TELEMETRY_UNITY_PREFIX))
    if table_symbols != expected_unity:
        report.fail("T5c", "C# 名字表",
                    "遥测常量集合不对：缺 %s；多 %s"
                    % (sorted(expected_unity - table_symbols) or "无",
                       sorted(table_symbols - expected_unity) or "无"))
    else:
        report.ok()

    # ---- T5d：C# 的 `DllImport` ---------------------------------------------
    imports = parse_cs_dllimports(files["csharp_bridge_ios"])
    import_symbols = set(
        name for name in imports if name.startswith(TELEMETRY_UNITY_PREFIX))
    if import_symbols != expected_unity:
        report.fail("T5d", "C# 桥接",
                    "遥测 `DllImport` 集合不对：缺 %s；多 %s"
                    % (sorted(expected_unity - import_symbols) or "无",
                       sorted(import_symbols - expected_unity) or "无"))
    else:
        report.ok()

    cs_code = strip_comments(files["csharp_bridge_ios"])

    # ---- T5e：C# 转发器 **真的** 转发了（不是空操作桩）----------------------
    class_body = extract_cs_class_body(cs_code, "IosTelemetryForwarder")
    if not class_body:
        report.fail("T5e", "C# 转发器", "找不到 `IosTelemetryForwarder` 类的实现体")
    else:
        for op, cs_name, _java, _kt, _sw in TELEMETRY_OPS:
            symbol = TELEMETRY_UNITY_PREFIX + snake_case(cs_name)
            entry = imports.get(symbol)
            if entry is None:
                # 缺失由 T5d 报，这里不重复。
                continue
            body = extract_cs_member_body(class_body, cs_name)
            if not body:
                report.fail("T5e", "C# 转发器",
                            "没有实现遥测操作 `%s`（对应原生符号 `%s`）" % (cs_name, symbol))
                continue
            if entry[0] not in body:
                report.fail("T5e", "C# 转发器",
                            "`%s` 的实现体里没有调用原生符号 `%s`（经 `%s`）—— "
                            "它是空操作，遥测会安静地一条都不报"
                            % (cs_name, symbol, entry[0]))
            else:
                report.ok()

    # ---- T5f：`.mm` 的转发函数 **真的** 调到了 C ABI ------------------------
    for op, cs_name, _java, _kt, _sw in TELEMETRY_OPS:
        symbol = TELEMETRY_UNITY_PREFIX + snake_case(cs_name)
        core_symbol = TELEMETRY_C_PREFIX + snake_case(cs_name)
        found = mm_functions.get(symbol)
        if found is None:
            continue
        if core_symbol not in found[1]:
            report.fail("T5f", "Unity .mm",
                        "`%s` 的函数体里没有调用 `%s` —— 它只声明不转发"
                        % (symbol, core_symbol))
        else:
            report.ok()

    # ---- T5g：`.mm` ↔ C# 的 **参数个数** 一致 ------------------------------
    for op, cs_name, _java, _kt, _sw in TELEMETRY_OPS:
        symbol = TELEMETRY_UNITY_PREFIX + snake_case(cs_name)
        found = mm_functions.get(symbol)
        entry = imports.get(symbol)
        if found is None or entry is None:
            continue
        if found[0] != entry[1]:
            report.fail("T5g", "C# ↔ .mm",
                        "`%s` 的参数个数不一致：.mm %d 个，C# %d 个"
                        % (symbol, found[0], entry[1]))
        else:
            report.ok()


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


def check_t1_vocabulary(files: dict, report: Report) -> None:
    """T1：四层的遥测操作词汇 **完全一致**。"""
    cs = parse_cs_interface(files["csharp_interface"])
    java = parse_java_methods(files["java_bridge"])
    kotlin = parse_kotlin_facade(files["kotlin_facade"])
    swift = parse_swift_facade(files["swift_facade"])

    for op, cs_name, java_name, kt_name, sw_name in TELEMETRY_OPS:
        for layer, table, name in (
            ("C#", cs, cs_name),
            ("Java", java, java_name),
            ("Kotlin", kotlin, kt_name),
            ("Swift", swift, sw_name),
        ):
            if name not in table:
                report.fail("T1", layer, "缺少遥测操作 `%s`（对应的事件操作 `%s`）" % (name, op))
            else:
                report.ok()

    # Java 侧不得有词汇之外的 `telemetry*` 残留（改了名忘了删旧方法）。
    expected_java = set(item[2] for item in TELEMETRY_OPS)
    stale = sorted(name for name in java if name.startswith("telemetry") and name not in expected_java)
    if stale:
        report.fail("T1", "Java", "有词汇之外的遥测方法残留：%s" % ", ".join(stale))
    else:
        report.ok()


def check_t2_java_binding(files: dict, report: Report) -> None:
    """T2：Java 桥 ↔ C# 名字表 ↔ `CallStatic` 实参数，三者一致。"""
    java = parse_java_methods(files["java_bridge"])
    names = parse_cs_name_table(files["csharp_names"])
    calls = parse_cs_calls(files["csharp_bridge"])

    # 名字表里的遥测常量 ↔ Java 方法。
    for op, _cs, java_name, _kt, _sw in TELEMETRY_OPS:
        matched = [const for const, native in names.items() if native == java_name]
        if not matched:
            report.fail("T2", "C# 名字表", "没有指向 Java 方法 `%s` 的常量" % java_name)
            continue
        if java_name not in java:
            report.fail("T2", "Java", "名字表指向的 `%s` 在 Java 里不存在" % java_name)
            continue
        report.ok()

    # `CallStatic` 的实参数 ↔ Java 方法的参数个数。
    for raw, arg_count in calls:
        if raw.startswith('"'):
            name = raw[1:-1]
        else:
            constant = raw.split(".")[-1]
            name = names.get(constant)
            if name is None:
                continue
        if name not in java:
            continue
        if java[name] != arg_count:
            report.fail("T2", "C# 调用点",
                        "`%s` 传了 %d 个实参，Java 方法有 %d 个参数"
                        % (name, arg_count, java[name]))
        else:
            report.ok()


def check_t3_native_parity(files: dict, report: Report) -> None:
    """T3：Kotlin 门面 ↔ Swift 门面的参数个数逐个一致。"""
    kotlin = parse_kotlin_facade(files["kotlin_facade"])
    swift = parse_swift_facade(files["swift_facade"])

    for op, _cs, _java, kt_name, sw_name in TELEMETRY_OPS:
        if kt_name not in kotlin or sw_name not in swift:
            # 缺失由 T1 报；这里不重复。
            continue
        if kotlin[kt_name] != swift[sw_name]:
            report.fail("T3", "Kotlin ↔ Swift",
                        "`%s` 的参数个数不一致：Kotlin %d 个，Swift %d 个"
                        % (op, kotlin[kt_name], swift[sw_name]))
        else:
            report.ok()


def check_t4_off_by_default(files: dict, report: Report) -> None:
    """T4：门面 **默认关闭** —— 没装上时立刻返回。"""
    kotlin_code = strip_comments(files["kotlin_facade"])
    swift_code = strip_comments(files["swift_facade"])

    if re.search(r"client\s*==\s*null", kotlin_code) or re.search(r"client\s*\?:", kotlin_code):
        report.ok()
    else:
        report.fail("T4", "Kotlin 门面",
                    "没有「没装上就不做事」的守卫（`client == null`）——遥测必须默认关闭")

    if re.search(r"guard\s+let\s+\w+\s*=\s*client", swift_code):
        report.ok()
    else:
        report.fail("T4", "Swift 门面",
                    "没有「没装上就不做事」的守卫（`guard let ... = client`）——遥测必须默认关闭")


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------

CHECKS = (
    ("T1  四层遥测操作词汇一致", check_t1_vocabulary),
    ("T2  Java 桥 ↔ C# 名字表 ↔ 调用点", check_t2_java_binding),
    ("T3  Kotlin 门面 ↔ Swift 门面", check_t3_native_parity),
    ("T4  门面默认关闭", check_t4_off_by_default),
    ("T5  iOS 遥测链路逐层对账", check_t5_ios_chain),
)


def resolve_repo_root(explicit: str) -> str:
    if explicit:
        return os.path.abspath(explicit)
    here = os.path.abspath(os.path.dirname(__file__))
    # tools/ → core/bindings/unity/ → core/bindings/ → core/ → 仓库根
    return os.path.abspath(os.path.join(here, "..", "..", "..", ".."))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Unity 遥测链路的分层对账")
    parser.add_argument("--repo-root", default=None, help="公开仓根目录（默认由本脚本位置推导）")
    parser.add_argument("--verbose", action="store_true", help="打印明细")
    args = parser.parse_args(argv)

    root = resolve_repo_root(args.repo_root)
    if not os.path.isdir(root):
        sys.stderr.write("仓库根目录不存在: %s\n" % root)
        return 2

    paths = {
        "csharp_interface": os.path.join(root, REL_CSHARP_INTERFACE.replace("/", os.sep)),
        "csharp_names": os.path.join(root, REL_CSHARP_NAMES.replace("/", os.sep)),
        "csharp_bridge": os.path.join(root, REL_CSHARP_BRIDGE.replace("/", os.sep)),
        "java_bridge": os.path.join(root, REL_JAVA_BRIDGE.replace("/", os.sep)),
        "kotlin_facade": os.path.join(root, REL_KOTLIN_FACADE.replace("/", os.sep)),
        "swift_facade": os.path.join(root, REL_SWIFT_FACADE.replace("/", os.sep)),
        "c_abi_header": os.path.join(root, REL_C_ABI_HEADER.replace("/", os.sep)),
        "csharp_names_ios": os.path.join(root, REL_CSHARP_NAMES_IOS.replace("/", os.sep)),
        "csharp_bridge_ios": os.path.join(root, REL_CSHARP_BRIDGE_IOS.replace("/", os.sep)),
        "mm_bridge": os.path.join(root, REL_MM_BRIDGE.replace("/", os.sep)),
    }

    missing = sorted(key for key, path in paths.items() if not os.path.isfile(path))
    if missing:
        # **缺文件 = 输入不全** → 明确报出来，让调用方决定是 SKIP 还是 FAIL。
        sys.stderr.write("缺少被检查的文件：%s\n"
                         % ", ".join("%s=%s" % (key, paths[key]) for key in missing))
        return 2

    files = dict((key, read_text(path)) for key, path in paths.items())

    report = Report()
    for title, func in CHECKS:
        before = len(report.findings)
        func(files, report)
        status = "OK" if len(report.findings) == before else "FAIL"
        if args.verbose:
            print("CHECK\t%s\t%s" % (status, title))

    for finding in report.findings:
        print("HIT\t%s" % finding)

    print("SUMMARY\tchecks=%d\tpassed=%d\tviolations=%d"
          % (len(CHECKS), report.passes, len(report.findings)))
    return 1 if report.findings else 0


if __name__ == "__main__":
    sys.exit(main())
