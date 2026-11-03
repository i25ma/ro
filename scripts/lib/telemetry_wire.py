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
    swift_path = os.path.join(root, "core", "swift", "Sources", "RoTelemetryKit", "RoTelemetry.swift")
    swift_types_path = os.path.join(
        root, "core", "swift", "Sources", "RoTelemetryKit", "TelemetryTypes.swift"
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
    """去掉反引号、**markdown 强调标记**与首尾空白。

    ⚠️ **为什么要剥强调标记**：规范表格里的标识符单元格（如 §6.1 的事件名列表）
    有时会被写成 `` **`ro.session.start`** ``。标识符里**不可能**有 `*`，
    而检查器若不剥它，就会把 `**ro.session.start**` 当成一个**假 key**，
    于是「规范没给它定级别」→ 反过来要求两端实现也提供一个不存在的级别。
    —— **文档里的加粗会静默地变成一条假分歧。**

    ⚠️ **只剥「成对」的强调，不剥通配符**：§6.1 里 `ro.sdk.init.*` 的
    结尾 `*` 是**前缀通配符**，不是 markdown —— 剥掉它会让
    「`ro.sdk.init.*` 这一族都归 P1」这条规则**整个失效**，
    于是 `ro.sdk.init.begin` / `end` / `skipped` 三条全部「没定级别」。
    判据：只有**首尾都**是 `*`、且**不是** `.*` 结尾的，才当成强调剥掉。

    ⚠️ **不要剥 `_`**：`depend_blocked`（reason 名）里有下划线。
    """
    t = s.strip()
    while len(t) >= 2 and t.startswith("*") and t.endswith("*") and not t.endswith(".*"):
        t = t[1:-1].strip()
    return t.strip().strip("`").strip()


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


def _table_blocks(section):
    """把一节里的 Markdown 表格切成 [(表头单元格, 数据行)]。

    **为什么需要按表头筛**：规范 §2 里除了事件目录表，还有 §2.4 的
    「会话上下文携带者」表——它的第一列也是 `ro.session.start` 这种事件名。
    只按「第一列长得像事件名」来收，会把说明表里的事件名也当成目录条目
    （然后 severity 取到的是「**P2**」，于是闭集对账报出一堆假分歧）。
    """
    blocks = []
    header = None
    rows: list[list[str]] = []
    for line in section.splitlines():
        stripped = line.strip()
        if not stripped.startswith("|"):
            if header is not None and rows:
                blocks.append((header, rows))
            header = None
            rows = []
            continue
        cells = [c.strip() for c in stripped.split("|")[1:-1]]
        if not cells:
            continue
        if "---" in stripped:
            continue
        if header is None:
            header = cells
            continue
        rows.append(cells)
    if header is not None and rows:
        blocks.append((header, rows))
    return blocks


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
    # 只认 **表头第一列是 `event_type`** 的那张表——§2 里还有 §2.4 的说明表，
    # 它的第一列也是事件名，按「长得像」收会把说明表当目录。
    catalog = None
    for header, rows in _table_blocks(section):
        if header and header[0] == "event_type":
            catalog = rows
            break
    if catalog is None:
        raise OSError("遥测规范 §2 里找不到表头「| event_type | ... |」")
    for cells in catalog:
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
        root, "core", "swift", "Sources", "RoTelemetryKit", "TelemetryTypes.swift"
    )
    swift_names = os.path.join(
        root, "core", "swift", "Sources", "RoTelemetryKit", "TelemetryNames.swift"
    )
    kotlin_enums = os.path.join(
        root, "core", "kotlin", "src", "main", "kotlin", "com", "ro", "core", "RoEnums.kt"
    )
    swift_enums = os.path.join(
        root, "core", "swift", "Sources", "RoCoreKit", "RoEnums.swift"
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


# ---------------------------------------------------------------------------
# 5. 逐事件「携带者」对账（`carriers` 子命令）
# ---------------------------------------------------------------------------
#
# 为什么需要它
# ------------
# `wire` 对账的是 **字段字典**（§3）的**类型**，`catalog` 对账的是 **事件目录**（§2）的
# **封闭性**。但规范 §2 还有第三维信息，此前 **没有人核对过**：
#
#   **每个事件到底能带哪些字段**（必填列 + 可选列）。
#
# 它的形状是「**同一批字段出现在哪些事件上**」。而这一维恰好是最容易悄悄分叉的：
#
#   * 规范说 `variant_id` 只在 4 个事件上可选，Kotlin 却在 **所有**事件上无条件写；
#   * 规范说 `platform` 只有 `ro.session.start` 携带，于是 init 事件到服务端时
#     **一条会话上下文都不带**（而 `ro.session.start` 是 P2，还 **没有生产调用点**）；
#   * 字段字典 33 个、事件目录 8 个，两份实现 **各自自洽**——
#     但「事件 × 字段」的这张 **矩阵**没人对过账。
#
# 本子命令做七轮对账
# ------------------
#   C-1 规范 §2 的「必填字段」列 ↔ Kotlin `TelemetryEventType.requiredFields`
#   C-2 规范 §2 的「可选字段」列 ↔ Kotlin `TelemetryEventType.optionalFields`
#   C-3 规范 §2 的「必填字段」列 ↔ Swift  `RoTelemetryEventType.requiredFields`
#   C-4 规范 §2 的「可选字段」列 ↔ Swift  `RoTelemetryEventType.optionalFields`
#   C-5 两端 **实际写入点** ⊆ 规范允许该事件携带的字段集（**不得**越界写）
#   C-6 两端 **必填字段** 必须真的被写入（不得只在纸面上声明）
#   C-7 两端 **通用写入点** 的字段必须被逐事件门控，且门控判定 **来自声明**
#
# 「通用写入点」= 不随事件变化的那部分（`emit()` 里写的公共字段）。
# 这里的规则是：**无条件写的字段，必须每个事件都允许**；
# **条件写的字段**（写在 `if` 块里 / 值是可空参数）必须 **逐事件门控**，
# 且门控的判定必须 **从声明派生**（`optionalFields`）——
# 否则又是一份会与规范悄悄分叉的副本。

COMMON_FIELDS = ("session_id", "seq", "t_mono", "t_wall")
"""每个事件都必带的公共字段（规范 §2 必填列的前 4 项）。"""

VARIANT_FIELD = "variant_id"
"""唯一「不是每个事件都能带」的常用字段（规范 §2 的可选列里只有 4 个事件列了它）。"""


def _split_field_cell(cell):
    """把规范表格里的「必填字段 / 可选字段」单元格拆成字段名列表。"""
    out = []
    for token in cell.split(","):
        name = _clean_token(token)
        if name:
            out.append(name)
    return out


def parse_spec_event_fields(path):
    """解析规范 §2 的事件目录 → {事件名: {"required": [...], "optional": [...]}}。"""
    text = io.open(path, encoding="utf-8").read()
    section = _spec_section(text, "## 2.")
    if section is None:
        raise OSError("遥测规范里找不到 §2 事件目录")
    out = {}
    for header, rows in _table_blocks(section):
        if not header or header[0] != "event_type":
            continue
        for cells in rows:
            if len(cells) < 5:
                continue
            name = _unquote(cells[0])
            if not re.match(r"^ro\.[a-z0-9_]+(\.[a-z0-9_]+)+$", name):
                continue
            out[name] = {
                "required": _split_field_cell(cells[3]),
                "optional": _split_field_cell(cells[4]),
            }
    return out


# ---------------------------------------------------------------------------
# 5.1 声明（Kotlin / Swift 各自的「这份事件能带哪些字段」名单）
# ---------------------------------------------------------------------------
KOTLIN_DECL_FUN_RE = re.compile(
    r"fun\s+(requiredFields|optionalFields)\s*\(\s*type\s*:\s*TelemetryEventType\s*\)"
)
KOTLIN_LISTOF_RE = re.compile(r"([A-Z][A-Z0-9_]*)\s*->\s*listOf\((.*?)\)", re.S)
KOTLIN_EVENT_CONST_RE = re.compile(r'([A-Z][A-Z0-9_]*)\("((?:ro\.)[a-z0-9_.]+)"')


def parse_kotlin_declared_fields(path):
    """解析 Kotlin `TelemetryEventType.requiredFields / optionalFields` → {事件名: 字段集}。"""
    text = io.open(path, encoding="utf-8", errors="replace").read()
    const_to_event = {}
    for m in KOTLIN_EVENT_CONST_RE.finditer(text):
        const_to_event[m.group(1)] = m.group(2)
    out = {"required": {}, "optional": {}}
    for kind, prop in (("required", "requiredFields"), ("optional", "optionalFields")):
        idx = text.find("fun %s(" % prop)
        if idx < 0:
            raise OSError("Kotlin 遥测里找不到 `fun %s(` 声明" % prop)
        when_at = text.find("when (type)", idx)
        if when_at < 0:
            raise OSError("Kotlin 的 `%s` 声明不是 when 分支" % prop)
        # 用括号配平切 when 块——按缩进找 `}` 会一路吃到 companion 对象的收尾，
        # 把 optionalFields 的分支也吞进来（两份声明互相污染）。
        brace = text.find("{", when_at)
        end = _match_brace(text, brace) if brace >= 0 else -1
        block = text[when_at:end + 1] if end > 0 else text[when_at:]
        for branch in KOTLIN_LISTOF_RE.finditer(block):
            const = branch.group(1)
            event = const_to_event.get(const)
            if not event:
                continue
            fields = re.findall(r'"([a-z0-9_]+)"', branch.group(2))
            out[kind][event] = fields
    return out


def parse_swift_declared_fields(path):
    """解析 Swift `RoTelemetryEventType.requiredFields / optionalFields` → {事件名: 字段集}。"""
    text = io.open(path, encoding="utf-8", errors="replace").read()
    raw_map = parse_swift_field_raw_values(path)
    # `parse_swift_event_types` 给的是 {事件名: case 名}；这里要反过来。
    event_of_case = {v: k for k, v in parse_swift_event_types(path).items()}
    out = {"required": {}, "optional": {}}
    for kind, prop in (("required", "requiredFields"), ("optional", "optionalFields")):
        idx = text.find("public var %s: [RoTelemetryField]" % prop)
        if idx < 0:
            raise OSError("Swift 里找不到 `public var %s`" % prop)
        brace = text.find("{", idx)
        end = _match_brace(text, brace) if brace >= 0 else -1
        block = text[idx:end + 1] if end > 0 else text[idx:]
        for m in re.finditer(r"case\s+\.(\w+)\s*:\s*return\s*\[([^\]]*)\]", block, re.S):
            event = event_of_case.get(m.group(1))
            if not event:
                continue
            fields = []
            for token in re.findall(r"\.(\w+)", m.group(2)):
                wire = raw_map.get(token)
                if wire:
                    fields.append(wire)
            out[kind][event] = fields
    return out


# ---------------------------------------------------------------------------
# 5.2 函数体提取（括号配平；字符串与行注释不算括号）
# ---------------------------------------------------------------------------
def _strip_code_noise(text):
    """去掉行注释与字符串字面量（避免注释里的括号/字段名干扰解析）。"""
    out = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "/" and i + 1 < n and text[i + 1] == "/":
            while i < n and text[i] != "\n":
                i += 1
            continue
        if ch == '"':
            i += 1
            while i < n:
                if text[i] == "\\":
                    i += 2
                    continue
                if text[i] == '"':
                    i += 1
                    break
                i += 1
            out.append('""')
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _match_brace(text, open_at):
    """返回与 `text[open_at]`（必须是 `{`）配平的 `}` 的下标；找不到返回 -1。"""
    depth = 0
    for i in range(open_at, len(text)):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                return i
    return -1


def _match_paren(text, open_at):
    """返回与 `text[open_at]`（必须是 `(`）配平的 `)` 的下标；找不到返回 -1。"""
    depth = 0
    for i in range(open_at, len(text)):
        if text[i] == "(":
            depth += 1
        elif text[i] == ")":
            depth -= 1
            if depth == 0:
                return i
    return -1


KOTLIN_FUN_RE = re.compile(
    r"(?m)^(?P<head>[ \t]*"
    r"(?:(?:private|internal|public|protected|override|suspend|inline|operator|final)[ \t]+)*)"
    r"fun[ \t]+(?P<name>[A-Za-z0-9_.]+)[ \t]*\("
)
SWIFT_FUN_RE = re.compile(
    r"(?m)^[ \t]*"
    r"(?:(?:@[A-Za-z]+[ \t]*)*"
    r"(?:public|private|internal|fileprivate|open|static|final|override|mutating)[ \t]+)*"
    r"func[ \t]+(?P<name>[A-Za-z0-9_]+)[ \t]*\("
)


def extract_kotlin_functions(path):
    """按 `fun` 头 + 括号配平切出 Kotlin 函数体 → (函数表, 扩展函数名集合)。

    函数体从 **`fun` 关键字**起算（不是从 `{` 起算）——
    Kotlin 的表达式体函数（`fun f(): T = emit(...) { ... }`）把 `emit(...)` 写在
    `{` **之前**，只取 `{` 之后会漏掉「这个函数发的是哪个事件」。

    扩展函数名集合用于调用图归集：`it.copy(...).withHostSessionContext()` 里
    `withHostSessionContext` 是本文件的扩展函数，可以顺着它归集写入点；
    而 `TelemetryNames.consentState(...)` 是**别的对象**的方法，
    **不能**顺着它归集（否则 `ro.sdk.init.skipped` 会被算上 `state` / `source`）。
    """
    text = _strip_code_noise(io.open(path, encoding="utf-8", errors="replace").read())
    out = {}
    extensions = set()
    for m in KOTLIN_FUN_RE.finditer(text):
        raw_name = m.group("name")
        name = raw_name.split(".")[-1]
        if "." in raw_name:
            extensions.add(name)
        fun_start = m.start("head") + len(m.group("head"))
        paren = text.index("(", m.end() - 1)
        close = _match_paren(text, paren)
        if close < 0:
            continue
        brace = text.find("{", close)
        if brace < 0:
            continue
        end = _match_brace(text, brace)
        body = text[fun_start:end + 1] if end > 0 else text[fun_start:]
        out.setdefault(name, []).append(body)
    return out, extensions


def extract_swift_functions(path):
    """按 `func` 头 + 括号配平切出 Swift 函数体 → {函数名: [函数体文本, ...]}。"""
    text = _strip_code_noise(io.open(path, encoding="utf-8", errors="replace").read())
    out = {}
    for m in SWIFT_FUN_RE.finditer(text):
        name = m.group("name")
        paren = text.index("(", m.end() - 1)
        close = _match_paren(text, paren)
        if close < 0:
            continue
        brace = text.find("{", close)
        if brace < 0:
            continue
        end = _match_brace(text, brace)
        body = text[brace:end + 1] if end > 0 else text[brace:]
        out.setdefault(name, []).append(body)
    return out


# ---------------------------------------------------------------------------
# 5.3 写入点
# ---------------------------------------------------------------------------
KOTLIN_NAMED_ARG_RE = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*=(?!=)([^,]*)")
SWIFT_SET_RE2 = re.compile(r"\.set\(\s*\.([A-Za-z0-9_]+)\s*,")
KOTLIN_EMIT_RE = re.compile(r"\bemit\(\s*TelemetryEventType\.([A-Z][A-Z0-9_]*)\s*,")
SWIFT_EMIT_RE = re.compile(r"\bemit\(\s*\.(\w+)\s*,")
KOTLIN_PARAM_RE = re.compile(r"([A-Za-z0-9_]+)\s*:\s*([A-Za-z0-9_<>?]+)")
SWIFT_CALL_RE = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*\(")


def _kotlin_named_args(call_text):
    """从一个 `copy(...)` / `TelemetryPayload(...)` 的实参文本里取出 `名 = 值` 对。"""
    return [(m.group(1), m.group(2).strip()) for m in KOTLIN_NAMED_ARG_RE.finditer(call_text)]


def _kotlin_call_args(body, call_name):
    """取出函数体里所有 `call_name(` 的实参文本（括号配平）。"""
    out = []
    for m in re.finditer(r"\b%s\s*\(" % re.escape(call_name), body):
        open_at = body.index("(", m.end() - 1)
        close = _match_paren(body, open_at)
        if close < 0:
            continue
        out.append((open_at, close, body[open_at + 1:close]))
    return out


def _entry_functions(funcs, emit_re, name_to_event):
    """每个事件的 **发射入口函数** 是谁 → {事件名: 函数名}。

    入口函数的判据：函数体里有 `emit(...)` 且参数指向该事件。
    一个文件里可能有多个函数发同一个事件（例如 `emitSessionEnd` 与 `endSession`），
    这里取 **第一个** 作为入口——写入点归集是并集，取谁不影响结论。
    """
    out = {}
    for name, bodies in funcs.items():
        for body in bodies:
            m = emit_re.search(body)
            if not m:
                continue
            event = name_to_event.get(m.group(1))
            if event and event not in out:
                out[event] = name
    return out


def _emit_sdk_argument(funcs, emit_re, name_to_event):
    """Kotlin：`emit(TYPE, sdkId)` 的第二个实参 → {事件名: 实参文本}。"""
    out = {}
    for name, bodies in funcs.items():
        for body in bodies:
            m = emit_re.search(body)
            if not m:
                continue
            event = name_to_event.get(m.group(1))
            if not event:
                continue
            em = re.search(
                r"\bemit\(\s*TelemetryEventType\.%s\s*,\s*([^)]*)\)" % re.escape(m.group(1)),
                body,
            )
            if em:
                out[event] = em.group(1).strip()
    return out


def resolve_calls(body, funcs, generic_names, extensions):
    """函数体里调用了哪些 **本文件内定义** 的函数（用于跨辅助函数归集写入点）。

    两条规则：
    - **限定调用**（`X.foo(...)`）只在 `foo` 是本文件的 **扩展函数** 时才顺着它走——
      否则 `TelemetryNames.consentState(...)` 会被误算成调用了本文件的 `consentState(...)`，
      把 `ro.consent.state` 的字段算到别的头上。
    - **非限定调用**（`foo(...)`）照常顺着走。
    """
    known = set(funcs.keys())
    out = set()
    for m in re.finditer(r"(?<![.\w])([A-Za-z_][A-Za-z0-9_]*)\s*\(", body):
        name = m.group(1)
        if name in known and name not in generic_names:
            out.add(name)
    for m in re.finditer(r"\.([A-Za-z_][A-Za-z0-9_]*)\s*\(", body):
        name = m.group(1)
        if name in extensions and name in known and name not in generic_names:
            out.add(name)
    return out


def transitive_writes(entry, funcs, generic_names, wire_map, extensions):
    """从入口函数出发，跨辅助函数归集写入点（**不展开**通用写入函数）。"""
    seen = set()
    stack = [entry]
    fields = set()
    while stack:
        name = stack.pop()
        if name in seen or name in generic_names:
            continue
        seen.add(name)
        for body in funcs.get(name, []):
            for m in SWIFT_SET_RE2.finditer(body):
                fields.add(wire_map.get(m.group(1), m.group(1)))
            for _, _, args in _kotlin_call_args(body, "copy"):
                for fname, _ in _kotlin_named_args(args):
                    fields.add(camel_to_snake(fname))
            stack.extend(resolve_calls(body, funcs, generic_names, extensions))
    return fields


def generic_writes(funcs, generic_names, wire_map):
    """通用写入函数写了哪些字段（公共字段 + 条件字段）。"""
    fields = set()
    for name in generic_names:
        for body in funcs.get(name, []):
            for m in SWIFT_SET_RE2.finditer(body):
                fields.add(wire_map.get(m.group(1), m.group(1)))
            for call_name in ("copy", "TelemetryPayload"):
                for _, _, args in _kotlin_call_args(body, call_name):
                    for fname, _ in _kotlin_named_args(args):
                        fields.add(camel_to_snake(fname))
    return fields


def _kotlin_nullable_locals(body):
    """函数体里哪些局部 `val` 是 **可空** 的。

    判据：从该 `val` 的声明行到 **下一个同缩进的 `val` 声明**之间出现过 `null`。
    （只看声明那一行不够——`val x = if (...) { ... } else { null }` 的 null 在下面几行。）
    """
    lines = body.splitlines()
    starts = []
    for i, line in enumerate(lines):
        m = re.match(r"^([ \t]*)val\s+([A-Za-z_][A-Za-z0-9_]*)\s*=", line)
        if m:
            starts.append((i, len(m.group(1)), m.group(2)))
    out = {}
    for idx, (i, indent, name) in enumerate(starts):
        end = len(lines)
        for j, indent2, _ in starts[idx + 1:]:
            if indent2 == indent:
                end = j
                break
        out[name] = "null" in "\n".join(lines[i:end])
    return out


def _kotlin_nullable_params(body):
    """函数体（连同签名）里哪些参数是 **可空** 的（类型带 `?`）。"""
    out = {}
    head = body[: body.find(")") + 1] if ")" in body else body
    for m in KOTLIN_PARAM_RE.finditer(head):
        out[m.group(1)] = m.group(2).endswith("?")
    return out


def kotlin_conditional_generic_fields(funcs, generic_names):
    """Kotlin 通用写入点里，哪些字段是 **条件写**（值可能为 null）。"""
    conditional = set()
    for name in generic_names:
        for body in funcs.get(name, []):
            nullables = _kotlin_nullable_params(body)
            locals_ = _kotlin_nullable_locals(body)
            for call_name in ("copy", "TelemetryPayload"):
                for _, _, args in _kotlin_call_args(body, call_name):
                    for fname, value in _kotlin_named_args(args):
                        if nullables.get(value) is True:
                            conditional.add(camel_to_snake(fname))
                        elif value in locals_ and locals_[value]:
                            conditional.add(camel_to_snake(fname))
    return conditional


def _depth_at(text, pos):
    """`pos` 之前未配平的 `{` 的个数（函数体自己的 `{` 记作 1）。"""
    depth = 0
    for i in range(pos):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
    return depth


def swift_conditional_generic_fields(funcs, generic_names, wire_map):
    """Swift 通用写入点里，哪些字段是 **条件写**（写在 `if` 块里）。

    判据用 **相对深度**：函数体自身的 `{` 是深度 1，写在某个 `if` 块里就是深度 ≥ 2。
    （用「往前找最近的 `{`」不行——函数体自己的 `{` 会把顶层写入也判成条件写。）
    """
    conditional = set()
    for name in generic_names:
        for body in funcs.get(name, []):
            for m in SWIFT_SET_RE2.finditer(body):
                if _depth_at(body, m.start()) >= 2:
                    conditional.add(wire_map.get(m.group(1), m.group(1)))
    return conditional


def cmd_carriers(args) -> int:
    root = args.root
    spec_path = os.path.join(root, "spec", "telemetry-spec.md")
    kotlin_types = os.path.join(
        root, "core", "kotlin", "src", "main", "kotlin", "com", "ro", "core",
        "telemetry", "TelemetryEvent.kt",
    )
    kotlin_client = os.path.join(
        root, "core", "kotlin", "src", "main", "kotlin", "com", "ro", "core",
        "telemetry", "TelemetryClient.kt",
    )
    swift_types = os.path.join(
        root, "core", "swift", "Sources", "RoTelemetryKit", "TelemetryTypes.swift"
    )
    swift_client = os.path.join(
        root, "core", "swift", "Sources", "RoTelemetryKit", "RoTelemetry.swift",
    )

    spec = parse_spec_event_fields(spec_path)
    kotlin_decl = parse_kotlin_declared_fields(kotlin_types)
    swift_decl = parse_swift_declared_fields(swift_types)

    problems = []

    # ── C-1 / C-2 规范 ↔ Kotlin 声明 ─────────────────────────────────────
    for kind, label in (("required", "C-1 必填"), ("optional", "C-2 可选")):
        spec_map = {e: set(v[kind]) for e, v in spec.items()}
        for event in sorted(spec_map):
            got = set(kotlin_decl[kind].get(event, []))
            want = spec_map[event]
            for miss in sorted(want - got):
                problems.append("%s %s：Kotlin 声明缺少 %s" % (label, event, miss))
            for extra in sorted(got - want):
                problems.append("%s %s：Kotlin 声明多出 %s（规范里没有）" % (label, event, extra))

    # ── C-3 / C-4 规范 ↔ Swift 声明 ──────────────────────────────────────
    for kind, label in (("required", "C-3 必填"), ("optional", "C-4 可选")):
        spec_map = {e: set(v[kind]) for e, v in spec.items()}
        for event in sorted(spec_map):
            got = set(swift_decl[kind].get(event, []))
            want = spec_map[event]
            for miss in sorted(want - got):
                problems.append("%s %s：Swift 声明缺少 %s" % (label, event, miss))
            for extra in sorted(got - want):
                problems.append("%s %s：Swift 声明多出 %s（规范里没有）" % (label, event, extra))

    # ── 写入点 ───────────────────────────────────────────────────────────
    kotlin_text = io.open(kotlin_types, encoding="utf-8", errors="replace").read()
    kotlin_const_to_event = {}
    for m in KOTLIN_EVENT_CONST_RE.finditer(kotlin_text):
        kotlin_const_to_event[m.group(1)] = m.group(2)
    swift_case_to_event = {
        v: k for k, v in parse_swift_event_types(swift_types).items()
    }

    kfuncs, k_extensions = extract_kotlin_functions(kotlin_client)
    sfuncs = extract_swift_functions(swift_client)
    swift_wire = parse_swift_field_raw_values(swift_types)

    k_generic = ("emit",)
    s_generic = ("emit", "basePayload")

    k_entry = _entry_functions(kfuncs, KOTLIN_EMIT_RE, kotlin_const_to_event)
    s_entry = _entry_functions(sfuncs, SWIFT_EMIT_RE, swift_case_to_event)
    k_sdk_arg = _emit_sdk_argument(kfuncs, KOTLIN_EMIT_RE, kotlin_const_to_event)

    k_trans = {}
    for event, entry in k_entry.items():
        k_trans[event] = transitive_writes(entry, kfuncs, k_generic, {}, k_extensions)
    s_trans = {}
    for event, entry in s_entry.items():
        s_trans[event] = transitive_writes(entry, sfuncs, s_generic, swift_wire, set())

    # ── C-5 越界写 ───────────────────────────────────────────────────────
    for event in sorted(spec):
        allowed = set(spec[event]["required"]) | set(spec[event]["optional"])
        for label, trans in (("Kotlin", k_trans), ("Swift", s_trans)):
            got = trans.get(event)
            if got is None:
                problems.append("C-5 越界写：%s 侧找不到 %s 的发射入口" % (label, event))
                continue
            for extra in sorted(got - allowed):
                problems.append(
                    "C-5 越界写：%s 的 %s 写了规范没允许的字段 %s" % (label, event, extra)
                )

    # ── 通用写入点的字段集合（先算，C-6 与 C-7 都要用）──────────────────
    k_gen_fields = generic_writes(kfuncs, k_generic, {})
    s_gen_fields = generic_writes(sfuncs, s_generic, swift_wire)
    k_cond = kotlin_conditional_generic_fields(kfuncs, k_generic)
    s_cond = swift_conditional_generic_fields(sfuncs, s_generic, swift_wire)

    # ── C-6 该带的字段必须 **真有写入点** ───────────────────────────────
    #
    # 「可写集合」= 事件自己的函数写的 ∪ 通用写入点无条件写的
    #            ∪ 通用写入点条件写且本事件允许的。
    #
    # > **为什么不能只看「写了什么」**：`⊆ 允许集` 只能抓 **越界写**，
    # > 抓不到 **漏写**——把 `platform` 的写入整段删掉，剩下的依然「没越界」，
    # > 门禁照样全绿。而规范说这个事件 **能带** `platform`，
    # > 就意味着实现里 **必须有一个写它的地方**。
    for event in sorted(spec):
        allowed = set(spec[event]["required"]) | set(spec[event]["optional"])
        for label, trans, decl in (
            ("Kotlin", k_trans, kotlin_decl),
            ("Swift", s_trans, swift_decl),
        ):
            impl_allowed = set(decl["required"].get(event, [])) | set(
                decl["optional"].get(event, [])
            )
            gen_uncond, gen_cond = (
                (k_gen_fields - k_cond, k_cond)
                if label == "Kotlin"
                else (s_gen_fields - s_cond, s_cond)
            )
            writable = (trans.get(event) or set()) | gen_uncond | (gen_cond & impl_allowed)
            for want in sorted(allowed - writable):
                problems.append(
                    "C-6 缺写入点：%s 的 %s 没有 %s 的写入点"
                    "（规范说它可以携带该字段）" % (label, event, want)
                )

    # ── C-7 通用写入点必须被逐事件门控 ───────────────────────────────────
    for label, gen, cond in (
        ("Kotlin", k_gen_fields, k_cond),
        ("Swift", s_gen_fields, s_cond),
    ):
        unconditional = gen - cond
        for event in sorted(spec):
            allowed = set(spec[event]["required"]) | set(spec[event]["optional"])
            for field in sorted(unconditional - allowed):
                problems.append(
                    "C-7 通用写入：%s 的通用写入点无条件写 %s，"
                    "但规范不允许 %s 携带它" % (label, field, event)
                )

    # ── C-8 Kotlin 的 sdk_id 口径 ────────────────────────────────────────
    for event in sorted(spec):
        allowed = set(spec[event]["required"]) | set(spec[event]["optional"])
        arg = k_sdk_arg.get(event)
        if arg is None:
            problems.append("C-8 sdk_id：Kotlin 的 %s 找不到 emit 调用" % event)
            continue
        wants = "sdk_id" in allowed
        passes = arg.strip() != "null"
        if wants and not passes:
            problems.append(
                "C-8 sdk_id：规范允许 %s 携带 sdk_id，Kotlin 却传了 null" % event
            )
        if not wants and passes:
            problems.append(
                "C-8 sdk_id：规范不允许 %s 携带 sdk_id，Kotlin 却传了 %s" % (event, arg)
            )

    # ── C-9 variant_id 的门控必须来自声明 ────────────────────────────────
    kotlin_supports = _extract_kotlin_supports_variant_id(kotlin_types)
    swift_supports = _extract_swift_supports_variant_id(swift_types)
    if kotlin_supports is None:
        problems.append("C-9 variant_id：Kotlin 里找不到 `supportsVariantId`")
    elif "optionalFields(" not in kotlin_supports:
        problems.append(
            "C-9 variant_id：Kotlin 的 supportsVariantId 必须从 `optionalFields(` 派生"
        )
    elif VARIANT_FIELD not in kotlin_supports:
        problems.append(
            "C-9 variant_id：Kotlin 的 supportsVariantId 必须以 \"%s\" 为判据" % VARIANT_FIELD
        )
    if swift_supports is None:
        problems.append("C-9 variant_id：Swift 里找不到 `supportsVariantId`")
    elif "optionalFields" not in swift_supports:
        problems.append(
            "C-9 variant_id：Swift 的 supportsVariantId 必须从 `optionalFields` 派生"
        )
    elif ".variantId" not in swift_supports:
        problems.append(
            "C-9 variant_id：Swift 的 supportsVariantId 必须以 `.variantId` 为判据"
        )

    # ── C-10 variant_id 的写入点必须被门控 ───────────────────────────────
    for label, funcs, generic in (
        ("Kotlin", kfuncs, k_generic),
        ("Swift", sfuncs, s_generic),
    ):
        bodies = []
        for name in generic:
            bodies.extend(funcs.get(name, []))
        joined = "\n".join(bodies)
        written_generic = set()
        for m in SWIFT_SET_RE2.finditer(joined):
            written_generic.add(camel_to_snake(m.group(1)))
        for m in KOTLIN_NAMED_ARG_RE.finditer(joined):
            written_generic.add(camel_to_snake(m.group(1)))
        if VARIANT_FIELD not in written_generic:
            problems.append(
                "C-10 variant_id：%s 的通用写入点里找不到 variant_id 的写入" % label
            )
        if "supportsVariantId" not in joined:
            problems.append(
                "C-10 variant_id：%s 的 variant_id 写入点必须被 `supportsVariantId` 门控" % label
            )

    # ── C-11 每个事件都必须有发射入口 ────────────────────────────────────
    for label, trans in (("Kotlin", k_trans), ("Swift", s_trans)):
        for event in sorted(spec):
            if event not in trans:
                problems.append("C-11 发射入口：%s 侧没有 %s 的发射函数" % (label, event))

    print("SPEC\tevents=%d" % len(spec))
    print("KOTLIN\tdeclared=%d written=%d" % (len(kotlin_decl["required"]), len(k_trans)))
    print("SWIFT\tdeclared=%d written=%d" % (len(swift_decl["required"]), len(s_trans)))
    for p in problems:
        print("HIT\t%s" % p)
    print("SCAN\thits=%d" % len(problems))
    return 1 if problems else 0


def _extract_kotlin_supports_variant_id(path):
    """取出 Kotlin `supportsVariantId` 的实现文本。

    它的函数体可能是 **表达式体**（`fun f(): T = expr`），
    所以按「**同缩进的下一条语句**」切，而不是找花括号。
    """
    text = io.open(path, encoding="utf-8", errors="replace").read()
    lines = text.splitlines()
    for i, line in enumerate(lines):
        m = re.match(r"^([ \t]*)(?:private |internal |public |protected )?fun\s+supportsVariantId\s*\(", line)
        if not m:
            continue
        indent = len(m.group(1))
        chunk = [line]
        for nxt in lines[i + 1:]:
            if not nxt.strip():
                chunk.append(nxt)
                continue
            cur = len(nxt) - len(nxt.lstrip())
            if cur <= indent:
                break
            chunk.append(nxt)
        return "\n".join(chunk)
    return None


def _extract_swift_supports_variant_id(path):
    """取出 Swift `supportsVariantId` 的属性体文本。"""
    text = _strip_code_noise(io.open(path, encoding="utf-8", errors="replace").read())
    idx = text.find("public var supportsVariantId")
    if idx < 0:
        return None
    brace = text.find("{", idx)
    if brace < 0:
        return None
    end = _match_brace(text, brace)
    return text[brace:end + 1] if end > 0 else text[brace:]


# ---------------------------------------------------------------------------
# 第四轮：线格式（wire format）—— **形状**对账
#
# 前三轮（wire / catalog / carriers）对账的都是**字段名集合**。
# 但跨端协议至少有三个维度：**键集合** / **嵌套层级** / **请求体外层形态**。
# 前三轮一个都没查「键在哪一层」——
# 于是两端各自产出的嵌套形态（Android 的 `payload`、iOS 的 `fields`）
# 与服务端要的**平铺**形态对不上，门禁全绿而服务端一条都收不了。
#
# 这一轮查的就是**形状**：
#   * 顶层键集合（两端 + 与「可接受键集合」）；
#   * 顶层**不得**出现嵌套信封键；
#   * 公共必填字段必须在**顶层**（不在嵌套里）；
#   * `spec_version` 必须在顶层，且端上常量 == 规范版本号；
#   * `severity` **不得**上线（它是 §2 的目录元数据，不在 33 字段闭集里）。
#
# ⚠️ 这一轮是**静态**的：它抓的是「结构性回归」（便宜、全时段有效）。
#    「跨端字节级一致」由 `golden/telemetry/wire_format_vectors.txt` 的
#    三端端到端断言负责（Kotlin / Swift / 服务端读同一份向量）。
# ---------------------------------------------------------------------------

WIREFORMAT_COMMON_FIELDS = ("session_id", "seq", "t_mono", "t_wall")
"""每个事件都必须带的公共字段（规范 §2 必填列的前 4 项）。"""

WIREFORMAT_NESTED_KEYS = ("payload", "fields", "data", "body")
"""**不得**出现在顶层的嵌套信封键 —— 它们会把字段藏进服务端读不到的地方。"""

WIREFORMAT_TRANSPORT_FIELDS = ("event_id", "spec_version", "event_type")
"""传输层字段（与 `spec_version` 一起构成「非 33 字段」的那部分键）。"""

KOTLIN_WIRE_PUT_RE = re.compile(r'put\(\s*"([a-z0-9_]+)"\s*,')
KOTLIN_WIRE_LITERAL_RE = re.compile(r'"\\"([a-z0-9_]+)\\":')
SWIFT_WIRE_SUBSCRIPT_RE = re.compile(r'\bevent\[\s*"([a-z0-9_]+)"\s*\]\s*=')
SWIFT_WIRE_DYNAMIC_RE = re.compile(r'\bevent\[\s*key\s*\]\s*=')
KOTLIN_SPEC_VERSION_RE = re.compile(r'TELEMETRY_SPEC_VERSION\s*=\s*"([^"]+)"')
SWIFT_SPEC_VERSION_RE = re.compile(r'static\s+let\s+version\s*=\s*"([^"]+)"')
SEVERITY_LITERAL_RE = re.compile(r'\\?"severity\\?"')


def _read_text(path):
    with io.open(path, encoding="utf-8") as handle:
        return handle.read()


def _kotlin_spec_version(path):
    """Kotlin 端 `TELEMETRY_SPEC_VERSION` 常量的值。"""
    match = KOTLIN_SPEC_VERSION_RE.search(_read_text(path))
    return match.group(1) if match else None


def _swift_spec_version(path):
    """Swift 端 `RoTelemetrySpec.version` 常量的值。"""
    match = SWIFT_SPEC_VERSION_RE.search(_read_text(path))
    return match.group(1) if match else None


def _kotlin_top_level_keys(path):
    """Kotlin 事件编码写出的**顶层**键集合。

    - `put("x", …)` —— 平铺追加的负载字段（`appendFields` 里）；
    - `"\\"x\\":"` —— 字面量键（`toJson` 里直接写死的传输层字段）。

    ⚠️ `put(` 与字面量键在 Kotlin 侧**只出现在编码路径上**，
    所以全文扫描等价于「只看编码函数」。
    """
    text = _read_text(path)
    keys = set(KOTLIN_WIRE_PUT_RE.findall(text))
    keys |= set(KOTLIN_WIRE_LITERAL_RE.findall(text))
    return keys


def _swift_top_level_keys(paths, payload_fields):
    """Swift 事件编码写出的**顶层**键集合。

    - `event["x"] = …` —— 写死的键；
    - `event[key] = …` —— **动态**下标 = 把 payload 的字段**平铺**到顶层
      （此时顶层包含 payload 的全部字段）。

    ⚠️ **扫多个文件取并集**：编码可能住在 `RoWireFormat`（纯函数）里，
    也可能住在 `TelemetryTransport`（传输层）里 —— 只扫其中一个，
    另一个挪了位置门禁就会**一直红着**（而基线红着的时候，
    变异验证会把「一直红」误判成「抓中了」）。
    """
    keys = set()
    for path in paths:
        if not os.path.isfile(path):
            continue
        text = _read_text(path)
        keys |= set(SWIFT_WIRE_SUBSCRIPT_RE.findall(text))
        if SWIFT_WIRE_DYNAMIC_RE.search(text):
            keys |= set(payload_fields)
    return keys


def cmd_wireformat(args) -> int:
    root = args.root
    spec_path = os.path.join(root, "spec", "telemetry-spec.md")
    kotlin_path = os.path.join(
        root, "core", "kotlin", "src", "main", "kotlin", "com", "ro", "core", "telemetry",
        "TelemetryEvent.kt",
    )
    kotlin_spec_path = os.path.join(
        root, "core", "kotlin", "src", "main", "kotlin", "com", "ro", "core", "telemetry",
        "TelemetrySpec.kt",
    )
    swift_path = os.path.join(
        root, "core", "swift", "Sources", "RoTelemetryKit", "TelemetryTransport.swift"
    )
    swift_wire_path = os.path.join(
        root, "core", "swift", "Sources", "RoTelemetryKit", "RoWireFormat.swift"
    )
    swift_types_path = os.path.join(
        root, "core", "swift", "Sources", "RoTelemetryKit", "TelemetryTypes.swift"
    )
    swift_spec_path = os.path.join(
        root, "core", "swift", "Sources", "RoTelemetryKit", "RoTelemetrySpec.swift"
    )

    for path in (
        spec_path, kotlin_path, kotlin_spec_path, swift_path, swift_types_path, swift_spec_path
    ):
        if not os.path.isfile(path):
            raise OSError("找不到文件：%s" % path)

    spec_text = _read_text(spec_path)
    problems = []

    # ── W-1：规范 §6.5 的线格式条款必须齐全 ───────────────────────────────
    import wire_format

    problems += wire_format.check_spec_anchors(spec_text)

    # ── W-2：规范版本号 == Kotlin 常量 == Swift 常量（三处必须一致）────────
    version = wire_format.spec_version(spec_text)
    kotlin_version = _kotlin_spec_version(kotlin_spec_path)
    swift_version = _swift_spec_version(swift_spec_path)
    if kotlin_version != version:
        problems.append(
            "W-2 Kotlin 的 TELEMETRY_SPEC_VERSION=%s 与规范版本号 %s 不一致"
            % (kotlin_version, version)
        )
    if swift_version != version:
        problems.append(
            "W-2 Swift 的 RoTelemetrySpec.version=%s 与规范版本号 %s 不一致"
            % (swift_version, version)
        )

    # ── 顶层键集合 ────────────────────────────────────────────────────────
    spec_fields = parse_spec(spec_path)
    accepted = set(spec_fields) | set(WIREFORMAT_TRANSPORT_FIELDS)
    # ⚠️ `parse_swift_field_raw_values` 返回的是 {case 名: 线格式名} 的**映射** ——
    #    这里要的是**线格式名**（`app_version`），不是 case 名（`appVersion`）。
    payload_fields = set(parse_swift_field_raw_values(swift_types_path).values())
    kotlin_keys = _kotlin_top_level_keys(kotlin_path)
    swift_keys = _swift_top_level_keys([swift_path, swift_wire_path], payload_fields)

    # ── W-3 / W-4：顶层键必须在「可接受键集合」里 ──────────────────────────
    for label, keys in (("Kotlin", kotlin_keys), ("Swift", swift_keys)):
        for key in sorted(keys - accepted):
            problems.append(
                "W-%s %s 的顶层键不在可接受集合里（33 规范字段 + 3 传输层字段）：%s"
                % ("3" if label == "Kotlin" else "4", label, key)
            )

    # ── W-5：两端的顶层键集合必须**完全相同** ──────────────────────────────
    if kotlin_keys != swift_keys:
        only_kotlin = sorted(kotlin_keys - swift_keys)
        only_swift = sorted(swift_keys - kotlin_keys)
        if only_kotlin:
            problems.append("W-5 只有 Kotlin 写出的顶层键：%s" % ", ".join(only_kotlin))
        if only_swift:
            problems.append("W-5 只有 Swift 写出的顶层键：%s" % ", ".join(only_swift))

    # ── W-6：公共必填字段必须在**顶层**（不在嵌套里）───────────────────────
    for label, keys in (("Kotlin", kotlin_keys), ("Swift", swift_keys)):
        missing = [f for f in WIREFORMAT_COMMON_FIELDS if f not in keys]
        if missing:
            problems.append(
                "W-6 %s 的顶层缺少公共必填字段：%s" % (label, ", ".join(missing))
            )

    # ── W-7：三个传输层字段必须在顶层 ──────────────────────────────────────
    for label, keys in (("Kotlin", kotlin_keys), ("Swift", swift_keys)):
        missing = [f for f in WIREFORMAT_TRANSPORT_FIELDS if f not in keys]
        if missing:
            problems.append("W-7 %s 的顶层缺少传输层字段：%s" % (label, ", ".join(missing)))

    # ── W-8：顶层**不得**出现嵌套信封键 ───────────────────────────────────
    for label, keys in (("Kotlin", kotlin_keys), ("Swift", swift_keys)):
        found = sorted(keys & set(WIREFORMAT_NESTED_KEYS))
        if found:
            problems.append(
                "W-8 %s 的顶层出现了嵌套信封键（服务端读不到里面的字段）：%s"
                % (label, ", ".join(found))
            )

    # ── W-9：`severity` 不得上线（它是 §2 的目录元数据，不在 33 字段闭集里）──
    for label, path in (("Kotlin", kotlin_path), ("Swift", swift_path)):
        if SEVERITY_LITERAL_RE.search(_read_text(path)):
            problems.append(
                "W-9 %s 的编码里出现了 severity —— 它不在 33 字段闭集里，服务端会丢弃并点名"
                % label
            )

    if problems:
        for problem in problems:
            print("[FAIL] %s" % problem)
        print("[FAIL] 线格式对账失败：%d 个问题" % len(problems))
        return 1

    print(
        "wireformat: 通过（顶层键 %d 个 · 可接受键集合 %d 个 · spec_version=%s · 两端一致）"
        % (len(kotlin_keys), len(accepted), version)
    )
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="遥测线格式三方对账")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("wire")
    p.add_argument("--root", required=True, help="ro 仓库根目录")
    p.set_defaults(func=cmd_wire)
    p = sub.add_parser("catalog")
    p.add_argument("--root", required=True, help="ro 仓库根目录")
    p.set_defaults(func=cmd_catalog)
    p = sub.add_parser("carriers")
    p.add_argument("--root", required=True, help="ro 仓库根目录")
    p.set_defaults(func=cmd_carriers)
    p = sub.add_parser("wireformat")
    p.add_argument("--root", required=True, help="ro 仓库根目录")
    p.set_defaults(func=cmd_wireformat)
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except OSError as exc:
        sys.stderr.write("IO 错误: %s\n" % exc)
        return 2


if __name__ == "__main__":
    sys.exit(main())
