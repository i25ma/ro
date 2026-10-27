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

本脚本做两轮对账
----------------
1. `wire`    —— **字段字典**（§3）的逐字段类型对账：
   规范 §3 → 每个字段的类型（uint / string / bool）；
   Kotlin `TelemetryPayload` → 属性类型；
   Swift `RoTelemetry.swift` → 每个 `payload.set(.字段, 值)` 的**实参形态**。
2. `catalog` —— **闭集**对账：
   **事件目录**（§2，8 个封闭事件）、**severity**、**传输分级**（§6.1 的 P0/P1/P2）、
   **reason 枚举**（§2.2），以及 reason 的 **数值 ↔ 名称恒等映射**（core-abi §4.3）。

`catalog` 存在的理由：事件目录是 **封闭集合**，服务端只认规范里的 8 个。
端上多一个 `ro.login.state`，服务端会 **整条拒收**、客户端 **看不到错误**，
而 `wire` 那轮（字段字典）**照样全绿** —— 因为字段集合确实没变。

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
    telemetry_wire.py wire    --root <ro 仓库根>
    telemetry_wire.py catalog --root <ro 仓库根>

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


# ---------------------------------------------------------------------------
# 4. 事件目录 / 枚举闭集（`catalog` 子命令）
# ---------------------------------------------------------------------------
#
# 为什么需要它
# ------------
# `wire` 子命令对账的是 **字段字典**（§3）的**类型**。
# 但「**事件目录**（§2）」与「**枚举取值**（§2.2 / §4.3）」此前 **没有任何人核对账**：
#
#   * 规范说事件目录是 **8 个封闭事件**，可 Kotlin / Swift 各自的枚举里
#     多一个 `ro.login.state` —— **没有任何门禁会报错**。
#     而服务端只认规范里的 8 个（私有仓 `KNOWN_EVENT_TYPES`），
#     多出来的事件会被 **整条拒收**，客户端还 **看不到任何错误**；
#   * `reason` 的 **恒等映射**（数值 1 ↔ `consent_denied` …… 数值 7 ↔ `depend_blocked`）
#     跨 **三处**写着（`core-abi.md` §4.3 / Kotlin / Swift），
#     任何一处漂移都会让「跳过的原因」对不上，而每份实现**各自自洽**。
#
# 这类缺陷的共同形状：**每份实现各自自洽，只有把三方放在一起看才暴露**。
#
# 检查项
# ------
#   C-1 事件目录：规范 §2 ↔ Kotlin `TelemetryEventType` ↔ Swift `RoTelemetryEventType`
#       ——集合 **双向** 相等，且**恰好 8 个**（封闭集合）。
#   C-2 severity：规范 §2 的 severity 列 ↔ Kotlin 枚举参数 ↔ Swift `severity` switch。
#   C-3 传输分级：规范 §6.1 的 P0/P1/P2 ↔ Kotlin `TelemetryPriority` ↔ Swift `tier` switch。
#   C-4 reason 线格式枚举：规范 §2.2 ↔ Kotlin `TelemetryNames.reason` ↔ Swift `RoTelemetryNames.reason`。
#   C-5 reason **数值 ↔ 名称恒等映射**：`core-abi.md` §4.3 ↔ Kotlin `RoReason` ↔ Swift `RoReason`
#       ——数值必须**恰好等于**闭集里的序号（1..7）。

SPEC_EVENT_COUNT = 8
"""规范 §2 的事件目录大小（封闭集合）。"""

REASON_WIRE_ORDER = [
    "consent_denied",
    "consent_unknown",
    "login_pending",
    "budget",
    "circuit_open",
    "disabled",
    "depend_blocked",
]
"""`reason` 闭集的**规范顺序**——数值 1..7 与之**恒等**（`core-abi.md` §4.3）。"""


def _unquote(s):
    """去掉反引号与首尾空白。"""
    return s.strip().strip("`").strip()


def _clean_token(s):
    """规范表格里的一个标识符：先去掉句末标点，再去掉反引号。

    顺序不能反 —— `depend_blocked`。 的结尾是「反引号 + 句号」，
    先 strip 反引号会把句号留在里面、再也去不掉。
    """
    return s.strip().rstrip("。、；;,").strip().strip("`").strip()


def _spec_section(doc, heading):
    """截取规范里的一节（从 heading 到下一个 `\n## ` 之前）。"""
    start = doc.find(heading)
    if start < 0:
        return None
    rest = doc[start + len(heading):]
    end = rest.find("\n## ")
    return rest[:end] if end > 0 else rest


def _table_rows(section):
    """解析 Markdown 表格，返回所有非表头、非分隔行的单元格列表。"""
    rows = []
    for line in section.splitlines():
        line = line.strip()
        if not line.startswith("|"):
            continue
        if "---" in line:
            continue
        cells = [c.strip() for c in line.split("|")[1:-1]]
        if cells:
            rows.append(cells)
    return rows


def _camel_to_snake(name):
    out = []
    for ch in name:
        if ch.isupper():
            out.append("_")
            out.append(ch.lower())
        else:
            out.append(ch)
    return "".join(out)


def parse_spec_catalog(path):
    """解析规范 §2 的事件目录、§2.2 的 reason 枚举、§6.1 的传输分级。"""
    text = io.open(path, encoding="utf-8").read()

    events = {}
    section = _spec_section(text, "## 2.")
    if section is None:
        raise OSError("遥测规范里找不到 §2 事件目录")
    for cells in _table_rows(section):
        if len(cells) < 3:
            continue
        name = _unquote(cells[0])
        # 只认 `ro.<domain>.<name>` 形态的**第一列**——
        # §2.2 / §2.3 里的表第一列是 reason 名或自然语言，不会命中。
        if not re.match(r"^ro\.[a-z0-9_]+(\.[a-z0-9_]+)+$", name):
            continue
        events[name] = {"severity": cells[1].strip().lower()}

    reasons = []
    sec22 = _spec_section(text, "### 2.2")
    if sec22 is None:
        raise OSError("遥测规范里找不到 §2.2")
    lines = sec22.splitlines()
    for i, line in enumerate(lines):
        if "- `reason` 只出现在" in line:
            if i + 1 < len(lines):
                raw = lines[i + 1].replace(" / ", ",")
                reasons = [_clean_token(t) for t in raw.split(",")]
                reasons = [t for t in reasons if t]
            break

    tiers = {}
    sec61 = _spec_section(text, "### 6.1")
    if sec61 is None:
        raise OSError("遥测规范里找不到 §6.1")
    for cells in _table_rows(sec61):
        if len(cells) < 2:
            continue
        tier = cells[0].strip().strip("*").lower()
        if tier not in ("p0", "p1", "p2"):
            continue
        for token in cells[1].split("/"):
            ev = _unquote(token)
            if not ev:
                continue
            if ev.endswith(".*"):
                tiers["PREFIX:" + ev[:-2]] = tier
            else:
                tiers[ev] = tier
    return events, reasons, tiers


KOTLIN_EVENT_RE = re.compile(
    r'^\s*([A-Z][A-Z0-9_]*)\(\s*"(ro\.[a-z0-9_.]+)"\s*,'
    r"\s*TelemetrySeverity\.([A-Z]+)\s*,\s*TelemetryPriority\.(P[0-9])\s*\)"
)


def parse_kotlin_catalog(path):
    """解析 Kotlin `TelemetryEventType` 枚举（事件名 + severity + tier）。"""
    text = io.open(path, encoding="utf-8", errors="replace").read()
    events = {}
    for line in text.splitlines():
        m = KOTLIN_EVENT_RE.match(line)
        if not m:
            continue
        events[m.group(2)] = {
            "severity": m.group(3).lower(),
            "tier": m.group(4).lower(),
        }
    return events


SWIFT_EVENT_RE = re.compile(r'case\s+([A-Za-z0-9_]+)\s*=\s*"(ro\.[a-z0-9_.]+)"')


def parse_swift_event_types(path):
    """解析 Swift `RoTelemetryEventType` 枚举 → {事件名: case 名}。"""
    text = io.open(path, encoding="utf-8", errors="replace").read()
    out = {}
    for m in SWIFT_EVENT_RE.finditer(text):
        out[m.group(2)] = m.group(1)
    return out


def parse_swift_switch_property(path, prop):
    """解析 `public var <prop>` 的 switch-case → 返回值映射（case 名 → 返回值）。"""
    text = io.open(path, encoding="utf-8", errors="replace").read()
    idx = text.find("public var %s" % prop)
    if idx < 0:
        return None
    end = text.find("\n    }", idx)
    block = text[idx:end if end > 0 else len(text)]
    out = {}
    lines = block.splitlines()
    i = 0
    while i < len(lines):
        m = re.match(r"^case\s+(.+):$", lines[i].strip())
        if m:
            names = [n.strip().lstrip(".") for n in m.group(1).split(",")]
            j = i + 1
            while j < len(lines) and not lines[j].strip():
                j += 1
            if j < len(lines):
                rm = re.match(r"^return\s+\.(\w+)", lines[j].strip())
                if rm:
                    for n in names:
                        out[n] = rm.group(1).lower()
                i = j
        i += 1
    return out


KOTLIN_REASON_RE = re.compile(r'RoReason\.([A-Z_]+)\s*->\s*"([a-z_]+)"')
SWIFT_REASON_RE = re.compile(r'case\s+\.some\(\.(\w+)\):\s*return\s+"([a-z_]+)"')


def parse_kotlin_reason_names(path):
    """解析 Kotlin `TelemetryNames.reason` 的 when 分支 → {常量名: 线格式名}。"""
    text = io.open(path, encoding="utf-8", errors="replace").read()
    start = text.find("fun reason(reason: Int)")
    if start < 0:
        raise OSError("Kotlin 遥测里找不到 TelemetryNames.reason")
    end = text.find("\n    }", start)
    block = text[start:end if end > 0 else len(text)]
    out = {}
    for m in KOTLIN_REASON_RE.finditer(block):
        out[m.group(1)] = m.group(2)
    return out


def parse_swift_reason_names(path):
    """解析 Swift `RoTelemetryNames.reason` 的 switch 分支 → {case 名: 线格式名}。"""
    text = io.open(path, encoding="utf-8", errors="replace").read()
    start = text.find("public static func reason(")
    if start < 0:
        raise OSError("Swift 遥测里找不到 RoTelemetryNames.reason")
    end = text.find("\n    }", start)
    block = text[start:end if end > 0 else len(text)]
    out = {}
    for m in SWIFT_REASON_RE.finditer(block):
        out[m.group(1)] = m.group(2)
    return out


def parse_kotlin_core_reasons(path):
    """解析 Kotlin `object RoReason` 的常量 → {常量名: 数值}。"""
    text = io.open(path, encoding="utf-8", errors="replace").read()
    start = text.find("object RoReason")
    if start < 0:
        raise OSError("Kotlin 里找不到 object RoReason")
    end = text.find("\n}", start)
    block = text[start:end if end > 0 else len(text)]
    out = {}
    for m in re.finditer(r"const val ([A-Z_]+)\s*=\s*(\d+)", block):
        out[m.group(1)] = int(m.group(2))
    return out


def parse_swift_core_reasons(path):
    """解析 Swift `enum RoReason` → {case 名: 数值}。"""
    text = io.open(path, encoding="utf-8", errors="replace").read()
    start = text.find("enum RoReason")
    if start < 0:
        raise OSError("Swift 里找不到 enum RoReason")
    end = text.find("\n}", start)
    block = text[start:end if end > 0 else len(text)]
    out = {}
    for m in re.finditer(r"case\s+([a-zA-Z0-9_]+)\s*=\s*(\d+)", block):
        out[m.group(1)] = int(m.group(2))
    return out


def parse_core_abi_reasons(path):
    """解析 `core-abi.md` §4.3 的 reason 码表 → {常量名: 数值}。"""
    text = io.open(path, encoding="utf-8").read()
    section = _spec_section(text, "### 4.3")
    if section is None:
        raise OSError("core-abi.md 里找不到 §4.3")
    out = {}
    for cells in _table_rows(section):
        if len(cells) < 3:
            continue
        name = _unquote(cells[1])
        if not name.startswith("REASON_"):
            continue
        try:
            out[name] = int(cells[0].strip())
        except ValueError:
            continue
    return out


def _compare_sets(label, spec_set, other_sets):
    """集合双向比对，返回问题列表。"""
    problems = []
    for name, values in other_sets:
        missing = sorted(spec_set - values)
        extra = sorted(values - spec_set)
        for m in missing:
            problems.append("%s：%s 缺少 %s" % (label, name, m))
        for e in extra:
            problems.append("%s：%s 多出 %s（规范里没有）" % (label, name, e))
    return problems


def cmd_catalog(args) -> int:
    root = args.root
    spec_path = os.path.join(root, "spec", "telemetry-spec.md")
    abi_path = os.path.join(root, "spec", "core-abi.md")
    kotlin_types = os.path.join(
        root, "core", "kotlin", "src", "main", "kotlin", "com", "ro", "core",
        "telemetry", "TelemetryEvent.kt",
    )
    swift_types = os.path.join(
        root, "core", "swift", "Sources", "RoTelemetry", "TelemetryTypes.swift"
    )
    swift_names = os.path.join(
        root, "core", "swift", "Sources", "RoTelemetry", "TelemetryNames.swift"
    )
    kotlin_enums = os.path.join(
        root, "core", "kotlin", "src", "main", "kotlin", "com", "ro", "core", "RoEnums.kt"
    )
    swift_enums = os.path.join(
        root, "core", "swift", "Sources", "RoCore", "RoEnums.swift"
    )

    spec_events, spec_reasons, spec_tiers = parse_spec_catalog(spec_path)
    kotlin_events = parse_kotlin_catalog(kotlin_types)
    swift_case_of = parse_swift_event_types(swift_types)

    problems = []

    # ── C-1 事件目录（封闭集合）──────────────────────────────────────────
    problems += _compare_sets(
        "C-1 事件目录",
        set(spec_events.keys()),
        [
            ("Kotlin", set(kotlin_events.keys())),
            ("Swift", set(swift_case_of.keys())),
        ],
    )
    if len(spec_events) != SPEC_EVENT_COUNT:
        problems.append(
            "C-1 事件目录：规范声明了 %d 个事件，封闭集合必须是 %d 个"
            % (len(spec_events), SPEC_EVENT_COUNT)
        )

    # ── C-2 severity ─────────────────────────────────────────────────────
    for event in sorted(spec_events):
        want = spec_events[event]["severity"]
        got_k = kotlin_events.get(event, {}).get("severity")
        if got_k is None:
            problems.append("C-2 severity：Kotlin 没有事件 %s" % event)
        elif got_k != want:
            problems.append(
                "C-2 severity：%s 的 severity 是 %s，规范要求 %s" % (event, got_k, want)
            )

    swift_sev = parse_swift_switch_property(swift_types, "severity")
    if swift_sev is None:
        problems.append("C-2 severity：Swift 里找不到 `public var severity`")
    else:
        for event in sorted(spec_events):
            want = spec_events[event]["severity"]
            case = swift_case_of.get(event)
            got_s = swift_sev.get(case) if case else None
            if got_s is None:
                problems.append("C-2 severity：Swift 没有事件 %s 的 severity" % event)
            elif got_s != want:
                problems.append(
                    "C-2 severity：%s 的 severity 是 %s，规范要求 %s" % (event, got_s, want)
                )

    # ── C-3 传输分级（P0/P1/P2）──────────────────────────────────────────
    expanded = {}
    for key, tier in spec_tiers.items():
        if key.startswith("PREFIX:"):
            prefix = key[len("PREFIX:"):]
            for event in spec_events:
                if event.startswith(prefix):
                    expanded[event] = tier
        else:
            expanded[key] = tier
    for event in sorted(spec_events):
        want = expanded.get(event)
        if want is None:
            problems.append("C-3 传输分级：规范 §6.1 没有给 %s 定级别" % event)
            continue
        got_k = kotlin_events.get(event, {}).get("tier")
        if got_k != want:
            problems.append(
                "C-3 传输分级：%s 在 Kotlin 是 %s，规范 §6.1 要求 %s"
                % (event, got_k, want)
            )
    swift_tier = parse_swift_switch_property(swift_types, "tier")
    if swift_tier is None:
        problems.append("C-3 传输分级：Swift 里找不到 `public var tier`")
    else:
        for event in sorted(spec_events):
            want = expanded.get(event)
            case = swift_case_of.get(event)
            got_s = swift_tier.get(case) if case else None
            if got_s != want:
                problems.append(
                    "C-3 传输分级：%s 在 Swift 是 %s，规范 §6.1 要求 %s"
                    % (event, got_s, want)
                )

    # ── C-4 reason 线格式枚举 ────────────────────────────────────────────
    kotlin_reason = parse_kotlin_reason_names(kotlin_types)
    swift_reason = parse_swift_reason_names(swift_names)
    spec_reason_set = set(spec_reasons)
    if spec_reason_set != set(REASON_WIRE_ORDER):
        problems.append(
            "C-4 reason：规范 §2.2 的枚举是 %s，应为 %s"
            % (sorted(spec_reason_set), sorted(REASON_WIRE_ORDER))
        )
    problems += _compare_sets(
        "C-4 reason",
        spec_reason_set,
        [
            ("Kotlin", set(kotlin_reason.values())),
            ("Swift", set(swift_reason.values())),
        ],
    )

    # ── C-5 reason 数值 ↔ 名称 的恒等映射 ────────────────────────────────
    abi_reasons = parse_core_abi_reasons(abi_path)
    kotlin_core = parse_kotlin_core_reasons(kotlin_enums)
    swift_core = parse_swift_core_reasons(swift_enums)
    for index, wire in enumerate(REASON_WIRE_ORDER):
        expect_value = index + 1
        # Swift case 名是小驼峰：consent_denied → consentDenied
        parts = wire.split("_")
        swift_case = parts[0] + "".join(p.capitalize() for p in parts[1:])
        # core-abi §4.3 用 `REASON_*` 全名；Kotlin 的 `object RoReason` 用短名。
        for label, table, key in (
            ("core-abi §4.3", abi_reasons, "REASON_" + wire.upper()),
            ("Kotlin RoReason", kotlin_core, wire.upper()),
            ("Swift RoReason", swift_core, swift_case),
        ):
            if key not in table:
                problems.append("C-5 reason 恒等映射：%s 里没有 %s" % (label, key))
            elif table[key] != expect_value:
                problems.append(
                    "C-5 reason 恒等映射：%s 的 %s 是 %d，应为 %d"
                    % (label, key, table[key], expect_value)
                )
        # 线格式名 ↔ 常量名 的对应关系（两端都要能查到）
        if wire not in kotlin_reason.values():
            problems.append("C-5 reason 恒等映射：Kotlin 的 TelemetryNames.reason 没有 %s" % wire)
        if wire not in swift_reason.values():
            problems.append("C-5 reason 恒等映射：Swift 的 RoTelemetryNames.reason 没有 %s" % wire)

    print("SPEC\tevents=%d reasons=%d tiers=%d" % (len(spec_events), len(spec_reasons), len(expanded)))
    print("KOTLIN\tevents=%d reasons=%d" % (len(kotlin_events), len(kotlin_reason)))
    print("SWIFT\tevents=%d reasons=%d" % (len(swift_case_of), len(swift_reason)))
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
    p = sub.add_parser("catalog")
    p.add_argument("--root", required=True, help="ro 仓库根目录")
    p.set_defaults(func=cmd_catalog)
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except OSError as exc:
        sys.stderr.write("IO 错误: %s\n" % exc)
        return 2


if __name__ == "__main__":
    sys.exit(main())
