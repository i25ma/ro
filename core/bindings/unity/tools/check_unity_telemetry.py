#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unity 遥测链路的 **四层对账** 检查（主计划 T1.5 · 欠账②）。

为什么要有这个脚本
------------------
Unity 的遥测链路是 **四层** 的，每一层都可能单独写错，而 **四层都编译不了 / 跑不起来**：

    C# 宿主层            Runtime/Core/IRoTelemetryForwarder.cs   （纯 C#，可单测）
      │  转发编排事实
    Java 桥 / JNI        Plugins/Android/RoUnityBridge.java      （真机上才炸）
      │  转发到门面
    Kotlin 门面          core/kotlin/.../host/RoUnityTelemetry.kt （产出规范格式事件）
      ┊
    Swift 门面           core/swift/Sources/RoCoreHost/RoUnityTelemetry.swift（对等物）

这四层之间靠 **一套方法名词汇** 对齐。任何一层改了名字而另一层没改，
结果是 **静默失效**：调用点编译不过（Unity 侧）或运行时报「方法不存在」（JNI 侧），
而 **遥测会安静地一条都不报** —— 这是最难在真机上发现的那类缺陷。

所以本脚本把四层 **逐个方法** 对账：

    T1  四层的遥测操作词汇 **完全一致**（每个操作都必须存在，且没有词汇外的残留）
    T2  Java 桥 ↔ C# 名字表 ↔ `CallStatic` 实参数，三者一致
    T3  Kotlin 门面 ↔ Swift 门面的 **参数个数** 逐个一致
    T4  门面 **默认关闭**：没装上时立刻返回（不产生事件、不分配）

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
)


def resolve_repo_root(explicit: str) -> str:
    if explicit:
        return os.path.abspath(explicit)
    here = os.path.abspath(os.path.dirname(__file__))
    # tools/ → core/bindings/unity/ → core/bindings/ → core/ → 仓库根
    return os.path.abspath(os.path.join(here, "..", "..", "..", ".."))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Unity 遥测链路的四层对账")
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
