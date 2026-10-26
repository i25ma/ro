#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""遥测线格式一致性 —— 规范 / Kotlin / Swift 三方对账。

为什么需要它
------------
`spec/telemetry-spec.md` §3 的字段字典是 **合同**：它规定了每个字段的 **类型**。
两端客户端按它写，服务端按它收——三方对不上，后果不是「看起来不一样」：

* 服务端把 `trigger` / `reason` 解进 **Go 的 string 字段**；
* Go 的 `encoding/json` **不会**把 JSON 数字解进 string 字段，它会报
  `cannot unmarshal number into Go struct field ... of type string`；
* 于是 **整条事件（乃至整批）被拒收**——iOS 的遥测在服务端一条都进不去，
  而客户端**看不到任何错误**（它以为发出去了）。

这类缺陷靠人 review 抓不住：Android 一直是对的，iOS 一直是对的（各自自洽），
只有「把两端的载荷放到一起对着规范看」才会暴露。

本脚本做三件事
--------------
1. 解析 **规范** §3 的字段字典 → 每个字段的类型（uint / string / bool）；
2. 解析 **Kotlin** `TelemetryPayload` 的属性类型；
3. 解析 **Swift** `RoTelemetry.swift` 里每个 `payload.set(.字段, 值)` 的 **实参形态**。

三方逐字段比对，任何一方与规范不符 → 失败。

服务端那一侧（Go）由私有仓的 `spec_consistency_test.go` 对同一份公开规范校验，
于是形成完整链条：**规范 ↔ Kotlin ↔ 规范 ↔ Go** 与 **规范 ↔ Swift**。

未知形态不放过
--------------
Swift 侧的实参形态如果出现本脚本没见过的写法（例如新增了一种包装函数），
**一律判失败**并提示「请教会检查器」——**绝不静默放过**。
一个会静默放过新写法的检查器，和没有检查器一样危险。

约束：仅使用 Python 3 标准库。

用法
----
  cloudscan 风格：
    telemetry_wire.py wire --root <ro 仓库根>

退出码：0 = 三方一致；1 = 有分歧；2 = 用法/IO 错误。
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
except AttributeError:  # pragma: no cover
    pass


# ---------------------------------------------------------------------------
# 规范类型 → 线格式类别
# ---------------------------------------------------------------------------
# enum 与 string 在 JSON 里都是字符串；bool 与 uint 同理可区分。
KIND_UINT = "uint"
KIND_STRING = "string"
KIND_BOOL = "bool"


def spec_type_to_kind(spec_type: str):
    """把规范里的类型写法映射到线格式类别。"""
    t = spec_type.strip().lower()
    if t.startswith("uint") or t.startswith("int"):
        return KIND_UINT
    if t == "bool":
        return KIND_BOOL
    if t.startswith("enum") or t.startswith("string"):
        return KIND_STRING
    return None


# ---------------------------------------------------------------------------
# 1. 规范
# ---------------------------------------------------------------------------
SPEC_ROW_RE = re.compile(r"^\|\s*`([a-z0-9_]+)`\s*\|\s*([a-z0-9()]+)\s*\|")


def parse_spec(path: str):
    """解析 `spec/telemetry-spec.md` §3 的字段字典。"""
    if not os.path.isfile(path):
        raise OSError("找不到遥测规范：%s" % path)
    text = io.open(path, encoding="utf-8").read()
    start = text.find("## 3. 字段字典")
    if start < 0:
        raise OSError("遥测规范里找不到 §3 字段字典")
    end = text.find("\n## ", start + 10)
    section = text[start:end if end > 0 else len(text)]

    fields = {}
    for line in section.splitlines():
        m = SPEC_ROW_RE.match(line.strip())
        if not m:
            continue
        name, raw_type = m.group(1), m.group(2)
        kind = spec_type_to_kind(raw_type)
        if kind is None:
            continue
        fields[name] = kind
    return fields


# ---------------------------------------------------------------------------
# 2. Kotlin
# ---------------------------------------------------------------------------
KOTLIN_PROP_RE = re.compile(
    r"^\s*val\s+([a-zA-Z0-9_]+)\s*:\s*([A-Za-z0-9_]+)\??\s*(?:=[^,]*)?,?\s*$"
)
KOTLIN_KIND = {
    "String": KIND_STRING,
    "Boolean": KIND_BOOL,
    "Int": KIND_UINT,
    "Long": KIND_UINT,
    "Short": KIND_UINT,
    "UInt": KIND_UINT,
    "ULong": KIND_UINT,
}


def camel_to_snake(name: str) -> str:
    out = []
    for ch in name:
        if ch.isupper():
            out.append("_")
            out.append(ch.lower())
        else:
            out.append(ch)
    return "".join(out)


def parse_kotlin(path: str):
    """解析 Kotlin `TelemetryPayload` 的属性类型。"""
    if not os.path.isfile(path):
        raise OSError("找不到 Kotlin 遥测载荷定义：%s" % path)
    text = io.open(path, encoding="utf-8").read()
    start = text.find("data class TelemetryPayload(")
    if start < 0:
        raise OSError("Kotlin 遥测载荷定义里找不到 data class TelemetryPayload")
    end = text.find("\n)", start)
    body = text[start:end if end > 0 else len(text)]

    fields = {}
    for line in body.splitlines():
        m = KOTLIN_PROP_RE.match(line)
        if not m:
            continue
        prop, ktype = m.group(1), m.group(2)
        kind = KOTLIN_KIND.get(ktype)
        if kind is None:
            continue
        fields[camel_to_snake(prop)] = kind
    return fields


# ---------------------------------------------------------------------------
# 3. Swift
# ---------------------------------------------------------------------------
SWIFT_SET_RE = re.compile(r"\.set\(\s*\.([A-Za-z0-9_]+)\s*,\s*([^)]*?)\s*\)")
SWIFT_FUNC_RE = re.compile(r"^\s*(?:public |private |internal |fileprivate |open )*func\s+([A-Za-z0-9_]+)\s*\(")
SWIFT_PARAM_RE = re.compile(r"([A-Za-z0-9_]+)\s*:\s*([A-Za-z0-9_]+)\??")
SWIFT_BINDING_RE = re.compile(
    r"^\s*(?:public |private |internal |fileprivate |open )*(?:let|var)\s+([A-Za-z0-9_]+)\s*:\s*(.+)$"
)
SWIFT_KIND = {
    "String": KIND_STRING,
    "Bool": KIND_BOOL,
    "Int": KIND_UINT,
    "Int32": KIND_UINT,
    "Int64": KIND_UINT,
    "UInt": KIND_UINT,
    "UInt32": KIND_UINT,
    "UInt64": KIND_UINT,
}


def swift_type_to_kind(raw: str):
    """把 Swift 类型写法映射到线格式类别。

    处理闭包类型：`() -> String?` 取返回值类型。
    """
    t = raw.strip().rstrip(",").strip()
    if "->" in t:
        t = t.split("->", 1)[1].strip()
    t = t.strip().rstrip("?").strip()
    return SWIFT_KIND.get(t)

# 已知的实参形态。键是实参表达式的精确写法。
SWIFT_ARG_SHAPES = {
    "session.sessionId": KIND_STRING,
    "clock.monotonicMs": KIND_UINT,
    "clock.wallMs": KIND_UINT,
}


def parse_swift(path: str):
    """解析 Swift 遥测层里每个 `payload.set(.字段, 值)` 的值类别。

    返回 (字段 → 类别集合, 未知形态列表)。
    """
    if not os.path.isfile(path):
        raise OSError("找不到 Swift 遥测实现：%s" % path)
    text = io.open(path, encoding="utf-8").read()

    # 按函数切块：每一块里既能拿到参数类型，也能拿到 set 调用。
    lines = text.splitlines()
    chunks = []
    current = None
    for line in lines:
        if SWIFT_FUNC_RE.match(line):
            if current is not None:
                chunks.append(current)
            current = {"sig": line, "body": []}
            continue
        if current is None:
            continue
        current["body"].append(line)
    if current is not None:
        chunks.append(current)

    fields = {}
    unknown = []

    # 类级属性（`private let variantProvider: (() -> String?)?`）——在整个文件里扫。
    file_bindings = {}
    for line in text.splitlines():
        m = SWIFT_BINDING_RE.match(line)
        if not m:
            continue
        kind = swift_type_to_kind(m.group(2))
        if kind:
            file_bindings[m.group(1)] = kind

    for chunk in chunks:
        # 参数表：函数签名可能跨行，收集到出现 '{' 为止。
        sig_lines = [chunk["sig"]]
        sig_index = 0
        while "{" not in sig_lines[-1] and sig_index < len(chunk["body"]):
            sig_lines.append(chunk["body"][sig_index])
            sig_index += 1
        signature = " ".join(sig_lines)
        param_kinds = {}
        for name, ptype in SWIFT_PARAM_RE.findall(signature):
            kind = SWIFT_KIND.get(ptype)
            if kind:
                param_kinds[name] = kind

        body_text = "\n".join(chunk["body"])
        for field, arg in SWIFT_SET_RE.findall(body_text):
            arg = arg.strip()
            kind = None
            if arg.startswith("UInt64("):
                kind = KIND_UINT
            elif arg.startswith("RoTelemetryNames."):
                kind = KIND_STRING
            elif arg in SWIFT_ARG_SHAPES:
                kind = SWIFT_ARG_SHAPES[arg]
            elif arg in param_kinds:
                kind = param_kinds[arg]
            elif arg in file_bindings:
                kind = file_bindings[arg]
            else:
                # 局部绑定（`if let x: T = ...`）——类型标注是必需的，
                # 否则静态判定不了，检查器宁可判失败也不猜。
                local = re.search(
                    r"\b(?:let|var)\s+%s\s*:\s*([A-Za-z0-9_]+)" % re.escape(arg), body_text
                )
                if local:
                    kind = SWIFT_KIND.get(local.group(1))
            if kind is None:
                unknown.append("%s: .set(.%s, %s)" % (chunk["sig"].strip(), field, arg))
                continue
            fields.setdefault(field, set()).add(kind)

    # Swift 的字段常量名是 camelCase，线上字段名是 snake_case。
    # RoTelemetryField 的 rawValue 就是线上字段名——用 rawValue 反查。
    raw_map = parse_swift_field_raw_values(path)
    normalised = {}
    for const, kinds in fields.items():
        wire = raw_map.get(const, const)
        normalised.setdefault(wire, set()).update(kinds)
    return normalised, unknown


def parse_swift_field_raw_values(path: str):
    """从 `RoTelemetryField` 枚举里取 `case x = "wire_name"` 的映射。"""
    text = io.open(path, encoding="utf-8", errors="replace").read()
    out = {}
    for m in re.finditer(r'case\s+([A-Za-z0-9_]+)\s*=\s*"([a-z0-9_]+)"', text):
        out[m.group(1)] = m.group(2)
    return out


# ---------------------------------------------------------------------------
# 对账
# ---------------------------------------------------------------------------
def compare(spec, kotlin, swift, unknown):
    problems = []
    for name in sorted(spec):
        want = spec[name]
        got_k = kotlin.get(name)
        got_s = swift.get(name)
        if got_k is None:
            problems.append("Kotlin 缺少字段 %s（规范要求 %s）" % (name, want))
        elif got_k != want:
            problems.append("Kotlin 字段 %s 类型是 %s，规范要求 %s" % (name, got_k, want))
        if got_s is None:
            problems.append("Swift 未写入字段 %s（规范里有 %s）" % (name, want))
        else:
            if len(got_s) > 1:
                problems.append(
                    "Swift 字段 %s 在不同调用点用了不同类型：%s" % (name, sorted(got_s))
                )
            elif got_s != {want}:
                problems.append(
                    "Swift 字段 %s 类型是 %s，规范要求 %s"
                    % (name, sorted(got_s)[0], want)
                )
    for name in sorted(set(kotlin) - set(spec)):
        problems.append("Kotlin 写了规范里没有的字段 %s" % name)
    for name in sorted(set(swift) - set(spec)):
        problems.append("Swift 写了规范里没有的字段 %s" % name)
    for item in unknown:
        problems.append("无法判定 Swift 实参形态（请教会检查器）：%s" % item)
    return problems


def cmd_wire(args) -> int:
    root = args.root
    spec_path = os.path.join(root, "spec", "telemetry-spec.md")
    kotlin_path = os.path.join(
        root, "core", "kotlin", "src", "main", "kotlin", "com", "ro", "core",
        "telemetry", "TelemetryEvent.kt",
    )
    swift_path = os.path.join(root, "core", "swift", "Sources", "RoTelemetry", "RoTelemetry.swift")
    swift_types_path = os.path.join(
        root, "core", "swift", "Sources", "RoTelemetry", "TelemetryTypes.swift"
    )

    spec = parse_spec(spec_path)
    kotlin = parse_kotlin(kotlin_path)
    swift, unknown = parse_swift(swift_path)

    # 字段常量 → 线上字段名的映射在 TelemetryTypes.swift 里。
    raw_map = parse_swift_field_raw_values(swift_types_path)
    swift_norm = {}
    for const, kinds in swift.items():
        wire = raw_map.get(const, const)
        swift_norm.setdefault(wire, set()).update(kinds)

    problems = compare(spec, kotlin, swift_norm, unknown)

    print("SPEC\tfields=%d" % len(spec))
    print("KOTLIN\tfields=%d" % len(kotlin))
    print("SWIFT\tfields=%d" % len(swift_norm))
    for p in problems:
        print("HIT\t%s" % p)
    print("SCAN\thits=%d" % len(problems))
    return 1 if problems else 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="遥测线格式三方对账")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("wire")
    p.add_argument("--root", required=True, help="ro 仓库根目录")
    p.set_defaults(func=cmd_wire)
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except OSError as exc:
        sys.stderr.write("IO 错误: %s\n" % exc)
        return 2


if __name__ == "__main__":
    sys.exit(main())
