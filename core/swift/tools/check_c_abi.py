#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""C ABI **四方对账**（Swift 导出 ↔ C 头 ↔ Unity 头 ↔ Unity 转发层）。

为什么需要它
------------
本机的开发环境是 Windows —— **没有 `swiftc`**（见 `core/swift/README.md` §6）。
也就是说：Swift 侧的 `@_cdecl` 导出 **编译期** 与 C 头 **逐字一致** 这件事，
本地根本无法验证；而它一旦不一致，后果是 **静默** 的：

* 少一个符号 → 链接期才发现（还算好）；
* 参数类型不一致（`int32_t` 写成 `int64_t`）→ **链接期完全发现不了**，
  真机上读到的是 **错位的参数**（掩码错、句柄错），
  表现为「动作莫名全部被跳过」这种 **极难定位** 的行为。

所以本脚本用 **文本解析** 把四方 **交叉核对** 一遍：

1. **Swift 侧**：`Sources/RoCoreC/*.swift` 里的 `@_cdecl("符号名")` 导出集合 + 签名；
2. **C 头**：`core/swift/include/ro_core.h` 的声明集合 + 签名（**唯一声明真源**）；
3. **Unity 头**：`core/bindings/unity/Plugins/iOS/ro_core.h` 必须与 (2) **逐字节相同**；
4. **Unity 转发层**：`RoUnityBridge.mm` 里 `ro_unity_*` → `ro_core_*` 的映射：
   每个 `ro_core_*` 都得被用到，且 `.mm` 里调用的 `ro_core_*` 必须真实存在。

比对规则（**写死，不放水**）
------------------------
* 符号名集合 **双向** 相等；
* 每个符号的 **参数个数** 相同；
* 每个参数的 **类别** 相同：`const T*` / `T*` / `T`（基本类型）；
* 每个参数的 **基本类型** 相同
  （`int32_t`↔`Int32`、`int64_t`↔`Int64`、
  `uint8_t*`↔`UnsafePointer<UInt8>` / `UnsafeMutablePointer<UInt8>`、
  `int32_t*`↔`UnsafeMutablePointer<Int32>`）；
* **返回类型** 相同；
* **两个版本号各自闭合**（**不是**把它们绑在一起）：
  - C ABI 版本（`RO_CORE_ABI_VERSION`）：C 头 == Swift `roCoreAbiVersion()` == `spec/c-abi.md`；
  - plan 逻辑契约版本（`core_abi_version`）：`spec/core-abi.md` ==
    `spec/plan-layout.md` == Kotlin == Swift == C# == Rust。

解析失败（找不到文件 / 解析不出符号 / 出现未知类型）→ **报错退出**，
**不许静默跳过** —— 跳过一次，ABI 就烂一次。

用法
----
    python core/swift/tools/check_c_abi.py [--root <仓库根>]

退出码：0 = 四方一致；1 = 有不一致；2 = 用法 / IO 错误。
"""

from __future__ import annotations

import argparse
import io
import os
import re
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except AttributeError:  # pragma: no cover - Python < 3.7
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
PACKAGE_ROOT = os.path.dirname(HERE)            # core/swift
REPO_ROOT = os.path.dirname(os.path.dirname(PACKAGE_ROOT))   # 仓库根

# ---------------------------------------------------------------------------
# 路径
# ---------------------------------------------------------------------------

REL_SWIFT_DIR = "core/swift/Sources/RoCoreC"
REL_HEADER = "core/swift/include/ro_core.h"
REL_UNITY_HEADER = "core/bindings/unity/Plugins/iOS/ro_core.h"
REL_UNITY_BRIDGE = "core/bindings/unity/Plugins/iOS/RoUnityBridge.mm"
REL_SPEC = "spec/core-abi.md"
REL_C_ABI_SPEC = "spec/c-abi.md"

# plan 逻辑契约版本（`core_abi_version`）的 **实现落点**。
#
# ⚠️ 为什么需要这张表：2026-11-04 之前，门禁把 **C ABI 版本** 与
# **plan 契约版本** 强制相等 —— 两个**互不相干**的东西被绑在一起。
# 后果：给 C ABI 加一个只读 getter（只读、不改任何调度语义）→
# 也被迫升 plan 契约版本 → plan.bin 的头变了 → 全部冻结向量 + 三端全部作废。
#
# 拆开之后，plan 契约版本 **自己** 的闭合就没人管了 ——
# 所以这里把它的落点逐个列出来，一个都不许漂。
# （真源是 `spec/core-abi.md` 的 `core_abi_version`；其余都是实现。）
PLAN_VERSION_IMPLS = [
    ("spec/plan-layout.md",
     r"core_abi_version[ \t]*\|[ \t]*u16[ \t]*=[ \t]*\*\*(\d+)\*\*"),
    ("core/kotlin/src/main/kotlin/com/ro/core/host/PlanLoader.kt",
     r"CORE_ABI_VERSION[ \t]*=[ \t]*(\d+)"),
    ("core/swift/Sources/RoCoreHost/PlanLoader.swift",
     r"supportedCoreAbiVersion[ \t]*:[ \t]*UInt16[ \t]*=[ \t]*(\d+)"),
    ("core/bindings/unity/Runtime/Core/RoAbi.cs",
     r"CoreAbiVersion[ \t]*=[ \t]*(\d+)"),
    ("crates/ro-plan-format/src/layout.rs",
     r"CORE_ABI_VERSION[ \t]*:[ \t]*u16[ \t]*=[ \t]*(\d+)"),
]


class CheckError(Exception):
    """解析失败 / IO 错误 —— 一律 **报错退出**，不静默跳过。"""


# ---------------------------------------------------------------------------
# 注释 / 字符串剥离
# ---------------------------------------------------------------------------


def strip_swift_comments(text: str) -> str:
    """去掉 Swift 的行注释与块注释，**保留字符串字面量**。

    保留字符串是必须的：`@_cdecl("ro_core_xxx")` 的符号名就在字符串里。
    """
    out = []
    i = 0
    n = len(text)
    in_line = False
    in_block = False
    in_string = False
    while i < n:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if in_line:
            if ch == "\n":
                in_line = False
                out.append(ch)
            else:
                out.append(" ")
            i += 1
            continue
        if in_block:
            if ch == "*" and nxt == "/":
                in_block = False
                out.append("  ")
                i += 2
                continue
            out.append("\n" if ch == "\n" else " ")
            i += 1
            continue
        if in_string:
            out.append(ch)
            i += 1
            if ch == "\\" and i < n:
                out.append(text[i])
                i += 1
            elif ch == '"':
                in_string = False
            continue
        if ch == "/" and nxt == "/":
            in_line = True
            out.append("  ")
            i += 2
            continue
        if ch == "/" and nxt == "*":
            in_block = True
            out.append("  ")
            i += 2
            continue
        if ch == '"':
            in_string = True
            out.append(ch)
            i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def strip_c_comments(text: str) -> str:
    """去掉 C 系语言的注释，**保留字符串字面量**（行数保持不变）。"""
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
        # block
        if ch == "*" and nxt == "/":
            out.append("  ")
            i += 2
            state = "code"
            continue
        out.append("\n" if ch == "\n" else " ")
        i += 1
    return "".join(out)


def strip_c_pragmas(text: str) -> str:
    """去掉 `#pragma` 行（**保留行数**）。

    为什么需要它：`#pragma` 是 **预处理指令**，不是注释 ——
    `strip_c_comments` 只认 `//` 与 `/* */`，于是 pragma 里的文字会被
    当成 **代码** 扫。

    而这在 `.mm` 里是真的会发生：文件里有一行
    `#pragma mark - 转发到 C ABI 的 ro_core_telemetry_*`，
    旧的扫描器会从中读出一个 **不存在的** 符号 `ro_core_telemetry_`。

    更危险的方向是 **假绿**：若有人写
    `#pragma mark ro_core_session_destroy` 而 `.mm` 里 **并没有** 那个转发函数，
    扫描器会以为「该导出已被用到」→ 门禁放行 → **真缺陷逃逸**。

    所以这里把 `#pragma` 整行去掉（只去 `#pragma`，**不去 `#define`** ——
    `RO_CORE_ABI_VERSION` 就住在 `#define` 里，版本号断言要读它）。
    """
    out = []
    for line in text.split("\n"):
        if line.lstrip().startswith("#pragma"):
            out.append("")
            continue
        out.append(line)
    return "\n".join(out)


def strip_c_strings(text: str) -> str:
    """去掉 C 系语言的字符串字面量（保留行数）。"""
    out = []
    i = 0
    n = len(text)
    state = "code"
    while i < n:
        ch = text[i]
        if state == "code":
            if ch == '"':
                out.append('"')
                i += 1
                state = "string"
                continue
            out.append(ch)
            i += 1
            continue
        # string
        if ch == "\\" and i + 1 < n:
            out.append("  ")
            i += 2
            continue
        if ch == '"':
            out.append('"')
            i += 1
            state = "code"
            continue
        out.append("\n" if ch == "\n" else " ")
        i += 1
    return "".join(out)


# ---------------------------------------------------------------------------
# 通用小工具
# ---------------------------------------------------------------------------


def split_top_level(text: str) -> list:
    """按 **顶层** 逗号切分（忽略 `( ) [ ] { } < >` 内的逗号）。"""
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
    tail = "".join(current).strip()
    if tail:
        parts.append(tail)
    return parts


def read_text(path: str) -> str:
    try:
        with io.open(path, "r", encoding="utf-8") as handle:
            return handle.read()
    except OSError as error:
        raise CheckError("读不了文件：%s（%s）" % (path, error))


def read_bytes(path: str) -> bytes:
    try:
        with io.open(path, "rb") as handle:
            return handle.read()
    except OSError as error:
        raise CheckError("读不了文件：%s（%s）" % (path, error))


# ---------------------------------------------------------------------------
# 类型归一化
#
# 一个签名被拆成 **类别** 与 **基本类型** 两部分：
#   类别：value（基本类型）/ const-ptr（const T*）/ ptr（T*）/ void
#   基本类型：int32_t / int64_t / uint8_t / …
# ---------------------------------------------------------------------------

SWIFT_VALUE_TYPES = {
    "Int32": "int32_t",
    "Int64": "int64_t",
    "UInt8": "uint8_t",
    "UInt32": "uint32_t",
    "Int": "int",
}

SWIFT_POINTER_TYPES = {
    "UnsafePointer<UInt8>?": ("const-ptr", "uint8_t"),
    "UnsafePointer<Int32>?": ("const-ptr", "int32_t"),
    "UnsafeMutablePointer<UInt8>?": ("ptr", "uint8_t"),
    "UnsafeMutablePointer<Int32>?": ("ptr", "int32_t"),
    "UnsafeMutablePointer<Int64>?": ("ptr", "int64_t"),
}

C_VALUE_TYPES = {
    "int32_t": "int32_t",
    "int64_t": "int64_t",
    "uint8_t": "uint8_t",
    "uint32_t": "uint32_t",
    "int": "int",
}


def normalize_swift_type(text: str, where: str) -> tuple:
    """Swift 类型 → (类别, 基本类型)。未知类型 → **报错**（不放水）。"""
    text = text.strip()
    if text in SWIFT_VALUE_TYPES:
        return ("value", SWIFT_VALUE_TYPES[text])
    if text in SWIFT_POINTER_TYPES:
        return SWIFT_POINTER_TYPES[text]
    raise CheckError("%s：出现未知的 Swift 类型 `%s`（不在允许清单里）" % (where, text))


def normalize_c_type(text: str, where: str) -> tuple:
    """C 类型文本 → (类别, 基本类型)。未知类型 → **报错**（不放水）。"""
    text = text.strip()
    is_const = text.startswith("const")
    if is_const:
        text = text[len("const"):].strip()
    is_pointer = text.endswith("*")
    if is_pointer:
        text = text[:-1].strip()
    if text not in C_VALUE_TYPES:
        raise CheckError("%s：出现未知的 C 类型 `%s`（不在允许清单里）" % (where, text))
    base = C_VALUE_TYPES[text]
    if is_pointer:
        return ("const-ptr" if is_const else "ptr", base)
    if is_const:
        raise CheckError("%s：基本类型不该带 const（`%s`）" % (where, text))
    return ("value", base)


# ---------------------------------------------------------------------------
# Swift 侧解析
# ---------------------------------------------------------------------------

SWIFT_EXPORT_RE = re.compile(
    r'@_cdecl\(\s*"([A-Za-z_][A-Za-z0-9_]*)"\s*\)'
    r"(?:\s*@[A-Za-z_][A-Za-z0-9_]*(?:\([^)]*\))?)*"
    r"\s*public\s+func\s+([A-Za-z_][A-Za-z0-9_]*)"
    r"\s*\(([^()]*)\)"
    r"(?:\s*->\s*([A-Za-z_][A-Za-z0-9_]*))?",
    re.S,
)

# Swift 的形参有两种写法：`name: Type` 与 `_ label: Type`（后者是「无名 + 标签」）。
SWIFT_PARAM_RE = re.compile(
    r"^(?:[A-Za-z_][A-Za-z0-9_]*[ \t]+)?([A-Za-z_][A-Za-z0-9_]*)[ \t]*:[ \t]*(.+)$",
    re.S,
)


def extract_swift_body(text: str, start: int) -> str:
    """取 `start` 之后第一个 `{` 开始的函数体（按花括号配平）。"""
    open_index = text.find("{", start)
    if open_index < 0:
        raise CheckError("Swift 导出函数后面找不到函数体（花括号不配平？）")
    depth = 0
    i = open_index
    n = len(text)
    while i < n:
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                return text[open_index:i + 1]
        i += 1
    raise CheckError("Swift 导出函数的函数体没有闭合")


def parse_swift_exports(directory: str, root: str) -> dict:
    """扫 `Sources/RoCoreC/*.swift`：{C 符号名: 签名}。"""
    if not os.path.isdir(directory):
        raise CheckError("找不到 Swift 源目录：%s" % directory)

    files = sorted(
        os.path.join(directory, name)
        for name in os.listdir(directory)
        if name.endswith(".swift")
    )
    if not files:
        raise CheckError("Swift 源目录里没有 .swift 文件：%s" % directory)

    exports = {}
    for path in files:
        code = strip_swift_comments(read_text(path))
        # ⚠️ **必须以 `root` 为基准**，不能省掉第二个参数 ——
        # `os.path.relpath(path)` 的默认基准是 **当前工作目录**，
        # 而当前工作目录与被检查的仓 **未必同一个盘**（Windows 上更明显：
        # 临时树在 `C:`、仓在 `D:`）→ 直接抛 `ValueError` 崩掉，
        # 报错长得跟「文件不在」一模一样，却根本没跑到任何断言。
        # 这条路径只有 **真跑** 才发现得了（2026-11-04 变异自检第一次运行时）。
        rel = os.path.relpath(path, root).replace("\\", "/")
        found = 0
        for match in SWIFT_EXPORT_RE.finditer(code):
            found += 1
            c_name = match.group(1)
            swift_name = match.group(2)
            raw_params = match.group(3).strip()
            return_type = match.group(4)

            params = []
            for raw in split_top_level(raw_params):
                if not raw:
                    continue
                param_match = SWIFT_PARAM_RE.match(raw.strip())
                if not param_match:
                    raise CheckError("%s：`%s` 的参数 `%s` 解析不了" % (rel, c_name, raw))
                params.append(normalize_swift_type(param_match.group(2),
                                                  "%s：`%s` 的参数 `%s`" % (rel, c_name, param_match.group(1))))

            if return_type is None:
                ret = ("void", "void")
            else:
                ret = normalize_swift_type(return_type, "%s：`%s` 的返回类型" % (rel, c_name))

            if c_name in exports:
                raise CheckError("符号 `%s` 被导出了两次（%s 与 %s）"
                                 % (c_name, exports[c_name]["file"], rel))

            body = extract_swift_body(code, match.end())
            exports[c_name] = {
                "file": rel,
                "swift_name": swift_name,
                "params": params,
                "ret": ret,
                "body": body,
            }
        if found == 0 and os.path.basename(path).count("RoCoreC") >= 0:
            # 不是错误：文件里可能只有辅助类型。
            pass

    if not exports:
        raise CheckError("在 %s 里解析不出任何 `@_cdecl` 导出" % directory)
    return exports


# ---------------------------------------------------------------------------
# C 头解析
# ---------------------------------------------------------------------------

C_DECL_RE = re.compile(
    r"^[ \t]*((?:const[ \t]+)?[A-Za-z_][A-Za-z0-9_]*[ \t]*\**[ \t]*)"
    r"(ro_core_[A-Za-z0-9_]*)[ \t]*\(([^;]*?)\)[ \t]*;",
    re.S | re.M,
)

C_PARAM_RE = re.compile(
    r"^(const[ \t]+)?([A-Za-z_][A-Za-z0-9_]*)[ \t]*(\*?)[ \t]*([A-Za-z_][A-Za-z0-9_]*)?$"
)


def parse_c_header(path: str) -> dict:
    """解析 C 头：{符号名: 签名}。"""
    code = strip_c_pragmas(strip_c_comments(read_text(path)))
    decls = {}
    for match in C_DECL_RE.finditer(code):
        name = match.group(2)
        raw_return = match.group(1)
        raw_params = match.group(3).strip()

        if raw_return.strip() == "void":
            ret = ("void", "void")
        else:
            ret = normalize_c_type(raw_return, "C 头 `%s` 的返回类型" % name)

        params = []
        if raw_params and raw_params != "void":
            for raw in split_top_level(raw_params):
                if not raw:
                    continue
                param_match = C_PARAM_RE.match(raw.strip())
                if not param_match:
                    raise CheckError("C 头 `%s` 的参数 `%s` 解析不了" % (name, raw))
                is_const = param_match.group(1) is not None
                base_type = param_match.group(2)
                is_pointer = param_match.group(3) == "*"
                if base_type not in C_VALUE_TYPES:
                    raise CheckError("C 头 `%s` 出现未知的 C 类型 `%s`" % (name, base_type))
                base = C_VALUE_TYPES[base_type]
                if is_pointer:
                    params.append(("const-ptr" if is_const else "ptr", base))
                else:
                    if is_const:
                        raise CheckError("C 头 `%s` 的基本类型不该带 const（`%s`）" % (name, raw))
                    params.append(("value", base))

        if name in decls:
            raise CheckError("C 头里 `%s` 声明了两次" % name)
        decls[name] = {"params": params, "ret": ret}
    if not decls:
        raise CheckError("C 头里解析不出任何 `ro_core_*` 声明：%s" % path)
    return decls


# ---------------------------------------------------------------------------
# Unity 转发层解析
# ---------------------------------------------------------------------------

C_SYMBOL_RE = re.compile(r"\bro_core_[A-Za-z0-9_]*\b")


def parse_unity_bridge(path: str) -> dict:
    """解析 `.mm`：它引用了哪些 `ro_core_*`，以及有没有 include C 头。"""
    code = strip_c_pragmas(strip_c_comments(read_text(path)))
    symbols = sorted(set(C_SYMBOL_RE.findall(strip_c_strings(code))))
    includes_header = re.search(r'#include[ \t]*"ro_core\.h"', code) is not None
    return {"symbols": symbols, "includes_header": includes_header}


# ---------------------------------------------------------------------------
# 版本号
# ---------------------------------------------------------------------------

HEADER_VERSION_RE = re.compile(r"#[ \t]*define[ \t]+RO_CORE_ABI_VERSION[ \t]+(\d+)")
# Swift 的 `return` **不必**带分号。
SWIFT_VERSION_RE = re.compile(r"return[ \t]+(\d+)[ \t]*;?")
SPEC_VERSION_RE = re.compile(r"core_abi_version[ \t]*=[ \t]*(\d+)")
# `spec/c-abi.md` 里 C ABI 版本号的写法：既允许 `RO_CORE_ABI_VERSION = 4`，
# 也允许 `#define RO_CORE_ABI_VERSION 4`（§8 的代码块）。
C_ABI_SPEC_VERSION_RE = re.compile(
    r"RO_CORE_ABI_VERSION[ \t]*(?:=[ \t]*)?(?:\*\*)?(\d+)")


def _strip_backticks(text: str) -> str:
    """去掉反引号。

    规范里写的是 `` `core_abi_version = 3` `` —— 反引号是 **标记**，
    不是名字的一部分；留着它，正则就匹配不到「名字 + 运算符 + 数字」。
    """
    return text.replace("`", "")


def read_version_from(path: str, pattern: str, what: str) -> int:
    """从文件里读一个版本号：必须命中 **恰好一个** 不同的取值。

    ⚠️ **零命中 = 失败**（不是「跳过」）：版本号读不出来，
    意味着这条断言已经 **静默失效** 了 —— 那比读到错的值更危险。
    ⚠️ **多个不同的取值 = 失败**：同一份文件里写着两个版本号，
    说明有人只改了一半。
    """
    if not os.path.isfile(path):
        raise CheckError("%s：找不到文件（%s）" % (what, path))
    code = strip_c_comments(read_text(path))
    code = _strip_backticks(code)
    versions = sorted({int(m) for m in re.findall(pattern, code)})
    if not versions:
        raise CheckError("%s：文件里读不出版本号（模式 %s）" % (what, pattern))
    if len(versions) > 1:
        raise CheckError("%s：文件里出现了多个不同的版本号：%s" % (what, versions))
    return versions[0]


def read_header_version(path: str) -> int:
    code = strip_c_comments(read_text(path))
    match = HEADER_VERSION_RE.search(code)
    if not match:
        raise CheckError("C 头里找不到 `#define RO_CORE_ABI_VERSION <n>`：%s" % path)
    return int(match.group(1))


def read_swift_version(exports: dict) -> int:
    entry = exports.get("ro_core_abi_version")
    if entry is None:
        raise CheckError("Swift 侧没有导出 `ro_core_abi_version`")
    match = SWIFT_VERSION_RE.search(entry["body"])
    if not match:
        raise CheckError("Swift 侧 `roCoreAbiVersion()` 的函数体里找不到 `return <常量>`")
    return int(match.group(1))


def read_spec_version(path: str) -> int:
    """plan **逻辑契约**版本（`core_abi_version`）—— 真源是 `spec/core-abi.md`。"""
    return read_version_from(path, SPEC_VERSION_RE.pattern,
                             "plan 契约版本（spec/core-abi.md）")


def read_c_abi_spec_version(path: str) -> int:
    """C ABI 版本号（`RO_CORE_ABI_VERSION`）—— 真源是 `spec/c-abi.md`。"""
    return read_version_from(path, C_ABI_SPEC_VERSION_RE.pattern,
                             "C ABI 版本（spec/c-abi.md）")


# ---------------------------------------------------------------------------
# 对账
# ---------------------------------------------------------------------------


class Report:
    def __init__(self) -> None:
        self.passes = 0
        self.failures = []

    def ok(self, message: str) -> None:
        self.passes += 1
        print("[PASS] %s" % message)

    def fail(self, message: str) -> None:
        self.failures.append(message)
        print("[FAIL] %s" % message)


def describe(param: tuple) -> str:
    category, base = param
    if category == "value":
        return base
    if category == "const-ptr":
        return "const %s*" % base
    if category == "ptr":
        return "%s*" % base
    return category


def compare_signatures(report: Report, swift_exports: dict, c_decls: dict) -> None:
    """逐个符号比对签名（参数个数 / 类别 / 基本类型 / 返回类型）。"""
    swift_names = set(swift_exports)
    c_names = set(c_decls)

    only_swift = sorted(swift_names - c_names)
    only_c = sorted(c_names - swift_names)
    if only_swift or only_c:
        report.fail("符号集合不一致：只在 Swift 侧的有 %s；只在 C 头侧的有 %s"
                    % (only_swift or "无", only_c or "无"))
    else:
        report.ok("符号集合双向相等（%d 个符号）" % len(swift_names))

    for name in sorted(swift_names & c_names):
        swift_entry = swift_exports[name]
        c_entry = c_decls[name]
        where = "%s（Swift: %s / C 头）" % (name, swift_entry["file"])

        swift_params = swift_entry["params"]
        c_params = c_entry["params"]
        if len(swift_params) != len(c_params):
            report.fail("%s：参数个数不一致：Swift %d 个，C 头 %d 个"
                        % (where, len(swift_params), len(c_params)))
            continue

        mismatch = None
        for index, (swift_param, c_param) in enumerate(zip(swift_params, c_params)):
            if swift_param != c_param:
                mismatch = ("%s：第 %d 个参数不一致：Swift 是 %s，C 头是 %s"
                            % (where, index + 1, describe(swift_param), describe(c_param)))
                break
        if mismatch is not None:
            report.fail(mismatch)
            continue

        if swift_entry["ret"] != c_entry["ret"]:
            report.fail("%s：返回类型不一致：Swift 是 %s，C 头是 %s"
                        % (where, describe(swift_entry["ret"]), describe(c_entry["ret"])))
            continue

        report.ok("%s：签名一致（%d 个参数，返回 %s）"
                  % (name, len(swift_params), describe(swift_entry["ret"])))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="RO C ABI 四方对账")
    parser.add_argument("--root", default=None, help="仓库根目录（默认由本脚本位置推导）")
    args = parser.parse_args(argv)

    root = os.path.abspath(args.root) if args.root else REPO_ROOT
    if not os.path.isdir(root):
        sys.stderr.write("仓库根目录不存在：%s\n" % root)
        return 2

    swift_dir = os.path.join(root, REL_SWIFT_DIR)
    header_path = os.path.join(root, REL_HEADER)
    unity_header_path = os.path.join(root, REL_UNITY_HEADER)
    unity_bridge_path = os.path.join(root, REL_UNITY_BRIDGE)
    spec_path = os.path.join(root, REL_SPEC)
    c_abi_spec_path = os.path.join(root, REL_C_ABI_SPEC)

    print("仓库根：%s" % root)
    print("")

    report = Report()

    # -- 解析（任何一步失败都 **报错退出**）----------------------------------
    try:
        swift_exports = parse_swift_exports(swift_dir, root)
        c_decls = parse_c_header(header_path)
        unity_bridge = parse_unity_bridge(unity_bridge_path)
        header_version = read_header_version(header_path)
        swift_version = read_swift_version(swift_exports)
        c_abi_spec_version = read_c_abi_spec_version(c_abi_spec_path)
        spec_version = read_spec_version(spec_path)
    except CheckError as error:
        sys.stderr.write("[FAIL] %s\n" % error)
        return 2

    # -- 1) 两份 C 头必须 **逐字节相同** -------------------------------------
    header_bytes = read_bytes(header_path)
    unity_header_bytes = read_bytes(unity_header_path)
    if header_bytes == unity_header_bytes:
        report.ok("两份 C 头逐字节相同（%d 字节）" % len(header_bytes))
    else:
        report.fail("两份 C 头 **不是** 逐字节相同：%s（%d 字节） vs %s（%d 字节）"
                    % (REL_HEADER, len(header_bytes),
                       REL_UNITY_HEADER, len(unity_header_bytes)))

    # -- 2) Swift 导出 ↔ C 头 -------------------------------------------------
    compare_signatures(report, swift_exports, c_decls)

    # -- 3) Unity 转发层 ↔ C ABI ----------------------------------------------
    if not unity_bridge["includes_header"]:
        report.fail("%s 没有 `#include \"ro_core.h\"`" % REL_UNITY_BRIDGE)
    else:
        report.ok("%s 包含了 `ro_core.h`" % REL_UNITY_BRIDGE)

    exported = set(swift_exports)
    referenced = set(unity_bridge["symbols"])
    not_used = sorted(exported - referenced)
    unknown = sorted(referenced - exported)
    if not_used:
        report.fail("%s 没有用到这些 C ABI 导出：%s" % (REL_UNITY_BRIDGE, not_used))
    else:
        report.ok("%s 用到了全部 %d 个 C ABI 导出" % (REL_UNITY_BRIDGE, len(exported)))
    if unknown:
        report.fail("%s 调用了 **不存在** 的 C ABI 符号：%s" % (REL_UNITY_BRIDGE, unknown))
    else:
        report.ok("%s 没有调用不存在的 C ABI 符号" % REL_UNITY_BRIDGE)

    # -- 4) C ABI 版本号：三方一致 -------------------------------------------
    #
    # ⚠️ 2026-11-04：这一条以前是「C 头 == Swift == spec/core-abi.md 的
    # `core_abi_version`」—— 把两个 **互不相干** 的版本号绑在了一起。
    # 后果：给 C ABI 加一个只读 getter（只读、不改任何调度语义）→
    # 也被迫升 plan 契约版本 → plan.bin 的头变了 → 全部冻结向量 + 三端全废。
    # 现在 **拆成两条独立断言**：本条只管 C ABI 版本，plan 契约版本见第 5 条。
    if header_version == swift_version == c_abi_spec_version:
        report.ok("C ABI 版本号三方一致：C 头 %d / Swift %d / spec/c-abi.md %d"
                  % (header_version, swift_version, c_abi_spec_version))
    else:
        report.fail("C ABI 版本号不一致：C 头 %d / Swift %d / spec/c-abi.md %d"
                    % (header_version, swift_version, c_abi_spec_version))

    # -- 5) plan 逻辑契约版本：真源 + 各实现，**逐个** 对账 -------------------
    #
    # 这条断言 **本来是被第 4 条顺带钉住的**（两个版本被强制相等）。
    # 拆开之后就没人管它了 —— 所以必须 **补回** 这条独立钉子，
    # 而且要比原来更强：原来只有「规范 ↔ C 头」两方，现在是 **六方**。
    report.ok("plan 契约版本真源（spec/core-abi.md）= %d" % spec_version)
    for rel, pattern in PLAN_VERSION_IMPLS:
        path = os.path.join(root, rel)
        try:
            value = read_version_from(path, pattern, "plan 契约版本（%s）" % rel)
        except CheckError as error:
            report.fail(str(error))
            continue
        if value == spec_version:
            report.ok("plan 契约版本一致：%s = %d" % (rel, value))
        else:
            report.fail("plan 契约版本漂移：%s 是 %d，而真源 spec/core-abi.md 是 %d"
                        % (rel, value, spec_version))

    print("")
    print("C ABI 导出符号（%d 个）：%s"
          % (len(swift_exports), ", ".join(sorted(swift_exports))))
    print("SUMMARY\tchecks_passed=%d\tviolations=%d" % (report.passes, len(report.failures)))

    if report.failures:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
