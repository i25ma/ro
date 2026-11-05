#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""TypeScript 端 Core 的 **跨端一致性检查器**（RO 公开仓）。

为什么需要它
------------
RO 的端上 Core 有 **三份实现**：Kotlin（Android）/ Swift（iOS）/ TypeScript（Web 与
小游戏）。三端共享的唯一行为契约是 `golden/core/vectors.json`，
而 **数值型 ABI 契约**（事件号、动作号、原因码、触发器、同意模式……）在
`spec/core-abi.md` 里冻结。

这类缺陷的形状与本仓 `event_id` 那次一模一样：**每份实现各自自洽、各自测试全绿，
却从不产生相同的值**。端上没有对方的测试，所以「两端都是 3」这件事
**没有任何检查**保证过。

本检查器把三端的 ABI 数值面 **逐值对账**：

    Kotlin `object RoReason` ↔ Swift `enum RoReason` ↔ TypeScript `const RoReason`

子命令
------
  constants  八个 ABI 枚举容器 + Core 类级常量：三端逐值全等
  surface    Core 的公开成员：必需集合 + 端特有白名单
  exports    `index.ts` 必须把 `abi.ts` 的**全部**导出转出去
  manifest   `package.json` / `tsconfig.json` 的契约约束
  entry      仓里任何 TS 源文件都不许 `process.exit()`（Windows 上 Node 会在**退出期**崩溃）
  all        以上全部

设计纪律（都是本仓踩过的坑）
--------------------------
* **按作用域分层抽符号，不按行**：正则不知道作用域，只按行匹配会把
  **函数体里的局部变量**算成公开成员（本仓在跨端 API 对账上踩过）。
  → 先剥注释与字符串，再按花括号深度只取 **容器体第一层**。
* **零命中 = 失败**，不是跳过：抽不到成员说明抽取器坏了或文件挪了，
  静默跳过会让「什么都没检查」伪装成「通过」。
* **抽取结果必须打印出来**：本仓踩过「两端集合碰巧相等 → 判成一致」——
  两端**同时**缺成员也会「相等」。所以对账表要能被人一眼扫过。
* **新增公开成员必须显式登记**：端特有成员走白名单，不在白名单里就报红。

约束：仅使用 Python 3 标准库。

退出码：0 = 通过；1 = 有违规；2 = 用法 / IO 错误。
"""

from __future__ import annotations

import argparse
import io
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
# 「怎么把 TypeScript 源码变成可扫描的文本」这类判定**只定义一次**
# —— 定义两次 = 两份真源 = 迟早漂，而漂的方向通常是「以为都守住了，
# 其实有一条没扫到」。`tools/tsscan.py` 是那个真源（`check_cocos_binding.py`
# 也共用它）。
import tsscan  # noqa: E402

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except AttributeError:  # pragma: no cover - Python < 3.7
    pass


# ---------------------------------------------------------------------------
# 真源路径（相对仓库根）
# ---------------------------------------------------------------------------

KOTLIN_ENUMS = os.path.join(
    "core", "kotlin", "src", "main", "kotlin", "com", "ro", "core", "RoEnums.kt")
KOTLIN_CORE = os.path.join(
    "core", "kotlin", "src", "main", "kotlin", "com", "ro", "core", "RoCore.kt")
# ⚠️ Swift 侧的**目录名**是 `RoCoreKit`（模块名），而里面的**类型名**仍是 `RoCore`
#    （三端同名，见 `extract_core_surface` 里的 `enum RoCore` 正则）——
#    两者**不是一回事**，改目录时别把类型名一起改了。
SWIFT_ENUMS = os.path.join("core", "swift", "Sources", "RoCoreKit", "RoEnums.swift")
SWIFT_CORE = os.path.join("core", "swift", "Sources", "RoCoreKit", "RoCore.swift")
TS_DIR = os.path.join("core", "typescript")
TS_ABI = os.path.join(TS_DIR, "src", "abi.ts")
TS_CORE = os.path.join(TS_DIR, "src", "core.ts")
TS_INDEX = os.path.join(TS_DIR, "src", "index.ts")
TS_PACKAGE = os.path.join(TS_DIR, "package.json")
TS_TSCONFIG = os.path.join(TS_DIR, "tsconfig.json")

# ABI 枚举容器（八个）—— 数值即 ABI，见 spec/core-abi.md §4。
ENUM_CONTAINERS = (
    "RoEvent",
    "RoActionType",
    "RoReason",
    "RoTrigger",
    "RoConsentMode",
    "RoConditionTimeout",
    "RoConsentState",
    "RoLoginState",
)

# Core 的类级常量：三端必须**完全一致**（不多不少）。
REQUIRED_CORE_CONSTANTS = ("MAX_ENTRIES", "MAX_SDK_ID")

# 端特有成员白名单（枚举容器层）。
#
# 「三端成员集合必须完全相等」是**做不到**的 —— Swift 用 enum 的 case 集合
# 隐含表达「成员总数」，而 Kotlin / TS 把它写成了显式的 `COUNT` 常量。
# → 规则改成：**共同成员必须逐值全等**；
#   **只在部分端存在的成员，必须在持有它的那一端登记在白名单里**。
#
# ⚠️ 这张表是**显式的**：新增一个端特有成员而不登记 → 门禁报红。
#   反过来，白名单里登记了但实际不存在的成员 → 同样报红（防止白名单自己腐烂）。
COUNT_MEMBERS = {container: ("COUNT",) for container in ENUM_CONTAINERS}
END_SPECIFIC_ENUM_MEMBERS = {
    "kotlin": COUNT_MEMBERS,
    "swift": {},
    "typescript": COUNT_MEMBERS,
}

# Core 的公开函数：必需集合（三端都有）+ 端特有白名单。
#
# ⚠️ 白名单是**显式登记**：新增一个公开成员而不登记 → 门禁报红。
#    这不是「允许随便加」，而是「加东西必须留下痕迹」。
REQUIRED_CORE_FUNCTIONS = ("onEvent", "isLegal")
END_SPECIFIC_CORE_FUNCTIONS = {
    "kotlin": ("onEventInto",),          # 零分配缓冲变体
    "swift": ("maskBit", "triggerBit"),  # 位运算 helper
    "typescript": (),                    # TS 没有端特有扩展
}

# Node 的类型擦除（type stripping）从 22.18.0 起**默认开启**。
# 更早的版本要么不支持，要么要加 --experimental-strip-types 旗标。
# → `engines.node` 的下限不能低于这个值。
MIN_NODE_MAJOR_MINOR = (22, 18)

# `package.json` 允许的 devDependency（类型检查工具链）。
ALLOWED_DEV_DEPENDENCIES = frozenset({"typescript", "@types/node"})


# ---------------------------------------------------------------------------
# 文本工具：剥注释与字符串字面量（保留列位置）
# ---------------------------------------------------------------------------

def mask_noncode(text: str) -> str:
    """把注释与字符串字面量替换成 **等长空格**（保留列位置，便于对齐与调试）。

    剥掉之后，花括号计数才可信 —— 否则注释里一个 `` {`` 就能把深度数错，
    而「深度数错」会让抽取器把函数体里的局部变量当成公开成员。

    ⚠️ **实现搬到了 `tools/tsscan.py`** —— 「怎么把 TS 源码变成可扫描的文本」
    这类判定**必须只定义一次**（定义两次 = 两份真源 = 迟早漂，
    而漂的方向通常是「以为都守住了，其实有一条没扫到」）。
    这里保留一个薄壳，只为不改动下面所有调用点。
    """
    return tsscan.mask_ts(text)


def read_text(path: str):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return fh.read()
    except OSError:
        return None


def container_body(masked: str, header_re: re.Pattern):
    """抽出容器体的文本（不含最外层花括号）。

    找不到容器 → 返回 ``None``（**不是**空串）：「找不到」与「里面是空的」
    是两件不同的事，前者是缺陷，后者要交给成员数为零的断言去判红。

    ⚠️ 花括号要从 **``m.start()``** 开始找，不能从 ``m.end()`` 开始：
       若正则本身吃掉了 ``{``（例如 ``const RoEvent = {``），那么从 ``m.end()``
       找会找到**下一个**容器的花括号 —— 于是「抽 RoEvent」抽出来的是
       「RoActionType 的内容」。
       （本条是 2026-11 第一次真跑这个检查器时抓到的真缺陷。）
    """
    m = header_re.search(masked)
    if not m:
        return None
    open_idx = masked.find("{", m.start())
    if open_idx < 0:
        return None
    depth = 0
    for j in range(open_idx, len(masked)):
        c = masked[j]
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return masked[open_idx + 1:j]
    return None


def first_level_lines(body: str):
    """按花括号深度把容器体切成「第一层」的逻辑行。

    第一层 = 容器自身的成员；更深一层 = 成员内部的局部量（**不是** API）。
    """
    depth = 0
    buf = []
    for raw in body.splitlines():
        line = raw
        # 先记录这一行所处的深度，再更新深度。
        if depth == 0:
            buf.append(line)
        depth += line.count("{") - line.count("}")
        if depth < 0:
            depth = 0
    return buf


def normalize_name(name: str) -> str:
    """把成员名规范化成 SCREAMING_SNAKE_CASE。

    Kotlin / TypeScript 本来就是 SCREAMING_CASE（恒等变换）；
    Swift 是 camelCase（`consentDenied` → `CONSENT_DENIED`）。
    """
    s = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", name)
    s = re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])", "_", s)
    return s.upper()


# ---------------------------------------------------------------------------
# 各端的抽取器
# ---------------------------------------------------------------------------

KOTLIN_CONST_RE = re.compile(r"\bconst\s+val\s+([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(\d+)\b")
SWIFT_CASE_RE = re.compile(r"\bcase\s+([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(\d+)\b")
SWIFT_LET_RE = re.compile(r"\blet\s+([A-Za-z_][A-Za-z0-9_]*)\s*(?::[^=\n]+)?=\s*(\d+)\b")
TS_PROP_RE = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*:\s*(\d+)\s*,")

KOTLIN_FUN_RE = re.compile(
    r"\b(?P<mods>(?:(?:private|internal|public|protected|inline|suspend|open|override"
    r"|operator|infix|tailrec|external)\s+)*)fun\s+(?P<name>[A-Za-z_][A-Za-z0-9_]*)\s*\(")
SWIFT_FUN_RE = re.compile(
    r"\b(?P<mods>(?:(?:private|public|internal|fileprivate|open|final|static|mutating"
    r"|@inline\(__always\)|@discardableResult)\s+)*)func\s+(?P<name>[A-Za-z_][A-Za-z0-9_]*)\s*\(")
TS_EXPORT_FUN_RE = re.compile(
    r"^\s*export\s+(?:async\s+)?function\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(", re.M)


def _kotlin_enum_constants(masked: str, container: str):
    body = container_body(masked, re.compile(r"\bobject\s+%s\b" % re.escape(container)))
    if body is None:
        return None
    out = {}
    for line in first_level_lines(body):
        m = KOTLIN_CONST_RE.search(line)
        if m:
            out[m.group(1)] = int(m.group(2))
    return out


def _swift_enum_constants(masked: str, container: str):
    body = container_body(masked, re.compile(r"\benum\s+%s\b" % re.escape(container)))
    if body is None:
        return None
    out = {}
    for line in first_level_lines(body):
        m = SWIFT_CASE_RE.search(line)
        if m:
            out[normalize_name(m.group(1))] = int(m.group(2))
            continue
        m = SWIFT_LET_RE.search(line)
        if m:
            out[normalize_name(m.group(1))] = int(m.group(2))
    return out


def _ts_const_object(masked: str, container: str):
    body = container_body(masked, re.compile(r"\bconst\s+%s\s*=" % re.escape(container)))
    if body is None:
        return None
    out = {}
    for line in first_level_lines(body):
        m = TS_PROP_RE.match(line)
        if m:
            out[m.group(1)] = int(m.group(2))
    return out


def extract_enum_constants(lang: str, text: str, container: str):
    """抽一个 ABI 枚举容器的成员 → ``{名字: 数值}``（三端命名已规范化）。

    找不到容器 → 返回 ``None``（调用方必须判红，**不许**当成空集合放过）。
    """
    masked = mask_noncode(text)
    if lang == "kotlin":
        return _kotlin_enum_constants(masked, container)
    if lang == "swift":
        return _swift_enum_constants(masked, container)
    if lang == "typescript":
        return _ts_const_object(masked, container)
    raise ValueError("未知语言: %s" % lang)


def extract_core_surface(lang: str, enums_text: str, core_text: str):
    """抽 Core 的公开面。

    返回 ``{"constants": {...}, "functions": {名字}}``；找不到容器 → ``None``。
    """
    masked_enums = mask_noncode(enums_text)
    masked_core = mask_noncode(core_text)

    if lang == "kotlin":
        body = container_body(masked_core, re.compile(r"\bobject\s+RoCore\b"))
        if body is None:
            return None
        constants = {}
        functions = set()
        for line in first_level_lines(body):
            m = KOTLIN_CONST_RE.search(line)
            if m:
                constants[m.group(1)] = int(m.group(2))
                continue
            m = KOTLIN_FUN_RE.search(line)
            if m and "private" not in m.group("mods"):
                functions.add(m.group("name"))
        return {"constants": constants, "functions": functions}

    if lang == "swift":
        body = container_body(masked_core, re.compile(r"\benum\s+RoCore\b"))
        if body is None:
            return None
        constants = {}
        functions = set()
        for line in first_level_lines(body):
            m = SWIFT_LET_RE.search(line)
            if m:
                constants[normalize_name(m.group(1))] = int(m.group(2))
                continue
            m = SWIFT_FUN_RE.search(line)
            if m and "private" not in m.group("mods") and "fileprivate" not in m.group("mods"):
                functions.add(m.group("name"))
        return {"constants": constants, "functions": functions}

    if lang == "typescript":
        constants_obj = _ts_const_object(masked_enums, "RoCore")
        if constants_obj is None:
            return None
        functions = set(TS_EXPORT_FUN_RE.findall(masked_core))
        return {"constants": constants_obj, "functions": functions}

    raise ValueError("未知语言: %s" % lang)


# ---------------------------------------------------------------------------
# ① constants：八个枚举容器 + Core 类级常量，三端逐值全等
# ---------------------------------------------------------------------------

def cmd_constants(args) -> int:
    hits = 0
    root = args.root

    kotlin_enums = read_text(os.path.join(root, KOTLIN_ENUMS))
    swift_enums = read_text(os.path.join(root, SWIFT_ENUMS))
    ts_abi = read_text(os.path.join(root, TS_ABI))

    for path, text in ((KOTLIN_ENUMS, kotlin_enums),
                       (SWIFT_ENUMS, swift_enums),
                       (TS_ABI, ts_abi)):
        if text is None:
            print("HIT\t%s\t-\tmissing\t读不到文件" % path)
            hits += 1

    if hits:
        print("SCAN\thits=%d" % hits)
        return 1

    for container in ENUM_CONTAINERS:
        tables = {
            "kotlin": extract_enum_constants("kotlin", kotlin_enums, container),
            "swift": extract_enum_constants("swift", swift_enums, container),
            "typescript": extract_enum_constants("typescript", ts_abi, container),
        }
        # 零命中 = 失败（不是跳过）：抽不到成员说明抽取器坏了或文件挪了位置。
        for lang, table in tables.items():
            if table is None:
                print("HIT\t%s\t%s\tcontainer-not-found\t找不到容器" % (lang, container))
                hits += 1
        if hits:
            continue
        for lang, table in tables.items():
            if len(table) == 0:
                print("HIT\t%s\t%s\tempty\t容器里一个成员都没抽到" % (lang, container))
                hits += 1
        if hits:
            continue

        base = tables["kotlin"]
        union = set()
        for table in tables.values():
            union |= set(table)

        for name in sorted(union):
            present = [lang for lang in ("kotlin", "swift", "typescript")
                       if name in tables[lang]]
            if len(present) == 3:
                # 三端都有 → 数值必须全等。
                values = {tables[lang][name] for lang in present}
                if len(values) != 1:
                    detail = ", ".join("%s=%d" % (lang, tables[lang][name]) for lang in present)
                    print("HIT\t%s\t%s\tvalue-mismatch\t%s 三端不同：%s"
                          % (container, name, name, detail))
                    hits += 1
                continue
            # 只在部分端存在 → 持有它的那一端必须登记过。
            absent = [lang for lang in ("kotlin", "swift", "typescript")
                      if lang not in present]
            for lang in present:
                allowed = END_SPECIFIC_ENUM_MEMBERS[lang].get(container, ())
                if name not in allowed:
                    print("HIT\t%s\t%s\tundeclared-member\t%s 只在 %s 端存在"
                          "（%s 没有它），必须登记在端特有白名单里"
                          % (lang, container, name, "/".join(present),
                             "/".join(absent)))
                    hits += 1
        if hits:
            continue

        # 白名单自身不许腐烂：登记了却不存在 → 报红。
        for lang in ("kotlin", "swift", "typescript"):
            for name in END_SPECIFIC_ENUM_MEMBERS[lang].get(container, ()):
                if name not in tables[lang]:
                    print("HIT\t%s\t%s\tstale-whitelist\t白名单登记了 %s，但这一端没有它"
                          % (lang, container, name))
                    hits += 1
        if hits:
            continue

        print("PASS\t%s\t%d 个成员（共同成员三端逐值全等）"
              % (container, len(base)))

    # Core 的类级常量（MAX_ENTRIES / MAX_SDK_ID）
    kotlin_core = read_text(os.path.join(root, KOTLIN_CORE))
    swift_core = read_text(os.path.join(root, SWIFT_CORE))
    ts_core = read_text(os.path.join(root, TS_CORE))
    surfaces = {}
    for lang, (enums_text, core_text) in (
            ("kotlin", (kotlin_enums, kotlin_core)),
            ("swift", (swift_enums, swift_core)),
            ("typescript", (ts_abi, ts_core))):
        if enums_text is None or core_text is None:
            print("HIT\t%s\tRoCore\tmissing\t读不到文件" % lang)
            hits += 1
            continue
        surfaces[lang] = extract_core_surface(lang, enums_text, core_text)
    if hits:
        print("SCAN\thits=%d" % hits)
        return 1

    for lang, surface in surfaces.items():
        if surface is None:
            print("HIT\t%s\tRoCore\tcontainer-not-found\t找不到容器" % lang)
            hits += 1
    if hits:
        print("SCAN\thits=%d" % hits)
        return 1

    base = surfaces["kotlin"]["constants"]
    for lang in ("swift", "typescript"):
        other = surfaces[lang]["constants"]
        if base != other:
            print("HIT\t%s\tRoCore\tconstant-mismatch\tKotlin=%s，%s=%s"
                  % (lang, base, lang, other))
            hits += 1
    if not hits:
        print("PASS\tRoCore\t%d 个类级常量，三端逐值全等" % len(base))

    print("SCAN\tcontainers=%d\thits=%d" % (len(ENUM_CONTAINERS), hits))
    return 1 if hits else 0


# ---------------------------------------------------------------------------
# ② surface：Core 的公开成员（必需集合 + 端特有白名单）
# ---------------------------------------------------------------------------

def cmd_surface(args) -> int:
    hits = 0
    root = args.root

    kotlin_enums = read_text(os.path.join(root, KOTLIN_ENUMS))
    kotlin_core = read_text(os.path.join(root, KOTLIN_CORE))
    swift_enums = read_text(os.path.join(root, SWIFT_ENUMS))
    swift_core = read_text(os.path.join(root, SWIFT_CORE))
    ts_abi = read_text(os.path.join(root, TS_ABI))
    ts_core = read_text(os.path.join(root, TS_CORE))

    for path, text in ((KOTLIN_CORE, kotlin_core), (SWIFT_CORE, swift_core),
                       (TS_ABI, ts_abi), (TS_CORE, ts_core)):
        if text is None:
            print("HIT\t%s\t-\tmissing\t读不到文件" % path)
            hits += 1
    if hits:
        print("SCAN\thits=%d" % hits)
        return 1

    surfaces = {}
    for lang, (enums_text, core_text) in (
            ("kotlin", (kotlin_enums, kotlin_core)),
            ("swift", (swift_enums, swift_core)),
            ("typescript", (ts_abi, ts_core))):
        surfaces[lang] = extract_core_surface(lang, enums_text, core_text)

    for lang, surface in surfaces.items():
        if surface is None:
            print("HIT\t%s\tRoCore\tcontainer-not-found\t找不到容器" % lang)
            hits += 1
    if hits:
        print("SCAN\thits=%d" % hits)
        return 1

    required_constants = set(REQUIRED_CORE_CONSTANTS)
    required_functions = set(REQUIRED_CORE_FUNCTIONS)

    for lang in ("kotlin", "swift", "typescript"):
        constants = surfaces[lang]["constants"]
        functions = surfaces[lang]["functions"]

        if not constants:
            print("HIT\t%s\tRoCore\tempty-constants\t一个类级常量都没抽到" % lang)
            hits += 1
        if not functions:
            print("HIT\t%s\tRoCore\tempty-functions\t一个公开函数都没抽到" % lang)
            hits += 1

        missing_c = sorted(required_constants - set(constants))
        extra_c = sorted(set(constants) - required_constants)
        for name in missing_c:
            print("HIT\t%s\tRoCore\tmissing-constant\t缺 %s" % (lang, name))
            hits += 1
        for name in extra_c:
            print("HIT\t%s\tRoCore\tundeclared-constant\t多出 %s（不在必需集合里）"
                  % (lang, name))
            hits += 1

        missing_f = sorted(required_functions - functions)
        for name in missing_f:
            print("HIT\t%s\tRoCore\tmissing-function\t缺 %s" % (lang, name))
            hits += 1

        allowed_extra = set(END_SPECIFIC_CORE_FUNCTIONS[lang])
        for name in sorted(functions - required_functions - allowed_extra):
            print("HIT\t%s\tRoCore\tundeclared-function\t多出 %s（端特有成员必须登记在白名单里）"
                  % (lang, name))
            hits += 1

    if not hits:
        for lang in ("kotlin", "swift", "typescript"):
            functions = surfaces[lang]["functions"]
            print("PASS\t%s\t公开函数 %s；类级常量 %s"
                  % (lang, ",".join(sorted(functions)),
                     ",".join(sorted(surfaces[lang]["constants"]))))

    print("SCAN\thits=%d" % hits)
    return 1 if hits else 0


# ---------------------------------------------------------------------------
# ③ exports：index.ts 必须把 abi.ts 的全部导出转出去
# ---------------------------------------------------------------------------

ABI_EXPORT_RE = re.compile(r"^\s*export\s+(const|function|interface|type|class)\s+"
                           r"([A-Za-z_][A-Za-z0-9_]*)", re.M)
INDEX_EXPORT_BLOCK_RE = re.compile(r"\bexport\s+(?P<type>type\s+)?\{")
MODULE_SPEC_RE = re.compile(r"\s*from\s*[\"']([^\"']+)[\"']")


def _index_reexports(masked: str, raw: str, module: str):
    """抽出 ``index.ts`` 里 ``export { ... } from "<module>"`` 转出的名字。

    返回 ``(值导出集合, 类型导出集合)``。

    ⚠️ **模块名要从原文里读，不能从掩码文本里读** ——
       掩码会把字符串字面量换成空格，于是 ``from "./abi.ts"`` 变成
       ``from           ``，正则永远匹配不上。
       掩码文本只用来定位 ``export {`` 与配平花括号；模块名按**同一偏移量**
       从原文取（掩码保留长度，位置一一对应）。
    """
    values = set()
    types = set()
    for m in INDEX_EXPORT_BLOCK_RE.finditer(masked):
        open_idx = masked.find("{", m.start())
        if open_idx < 0:
            continue
        depth = 0
        close_idx = None
        for j in range(open_idx, len(masked)):
            if masked[j] == "{":
                depth += 1
            elif masked[j] == "}":
                depth -= 1
                if depth == 0:
                    close_idx = j
                    break
        if close_idx is None:
            continue
        spec = MODULE_SPEC_RE.match(raw[close_idx + 1:])
        if not spec or spec.group(1) != module:
            continue
        names = [n.strip() for n in masked[open_idx + 1:close_idx].split(",") if n.strip()]
        target = types if m.group("type") else values
        target.update(names)
    return values, types


def cmd_exports(args) -> int:
    hits = 0
    root = args.root

    abi = read_text(os.path.join(root, TS_ABI))
    index = read_text(os.path.join(root, TS_INDEX))
    if abi is None or index is None:
        print("HIT\tindex.ts\t-\tmissing\t读不到 abi.ts / index.ts")
        print("SCAN\thits=1")
        return 1

    abi_masked = mask_noncode(abi)
    abi_values = set()
    abi_types = set()
    for kind, name in ABI_EXPORT_RE.findall(abi_masked):
        if kind in ("const", "function", "class"):
            abi_values.add(name)
        else:
            abi_types.add(name)

    index_masked = mask_noncode(index)
    index_values, index_types = _index_reexports(index_masked, index, "./abi.ts")

    if not abi_values and not abi_types:
        print("HIT\tabi.ts\t-\textract-empty\t一个导出都没抽到（抽取器坏了？）")
        hits += 1
    if not index_values and not index_types:
        print("HIT\tindex.ts\t-\textract-empty\t一个转出都没抽到（抽取器坏了？）")
        hits += 1

    for name in sorted(abi_values - index_values):
        print("HIT\tindex.ts\t%s\tnot-reexported\t值导出没有转出去" % name)
        hits += 1
    for name in sorted(abi_types - index_types):
        print("HIT\tindex.ts\t%s\tnot-reexported\t类型导出没有转出去" % name)
        hits += 1
    for name in sorted(index_values - abi_values):
        print("HIT\tindex.ts\t%s\tunknown-export\t转出了 abi.ts 里没有的名字" % name)
        hits += 1
    for name in sorted(index_types - abi_types):
        print("HIT\tindex.ts\t%s\tunknown-export\t转出了 abi.ts 里没有的类型" % name)
        hits += 1

    if not hits:
        print("PASS\tindex.ts\t%d 个值导出 + %d 个类型导出，与 abi.ts 逐条对应"
              % (len(abi_values), len(abi_types)))

    print("SCAN\thits=%d" % hits)
    return 1 if hits else 0


# ---------------------------------------------------------------------------
# ④ manifest：package.json / tsconfig.json 的契约约束
# ---------------------------------------------------------------------------

def cmd_manifest(args) -> int:
    hits = 0
    root = args.root

    package_path = os.path.join(root, TS_PACKAGE)
    tsconfig_path = os.path.join(root, TS_TSCONFIG)

    try:
        with open(package_path, "r", encoding="utf-8") as fh:
            package = json.load(fh)
    except (OSError, ValueError) as exc:
        print("HIT\tpackage.json\t-\tload-error\t%s" % exc)
        print("SCAN\thits=1")
        return 1

    try:
        with open(tsconfig_path, "r", encoding="utf-8") as fh:
            tsconfig = json.load(fh)
    except (OSError, ValueError) as exc:
        print("HIT\ttsconfig.json\t-\tload-error\t%s" % exc)
        print("SCAN\thits=1")
        return 1

    # --- package.json -----------------------------------------------------
    deps = package.get("dependencies") or {}
    if deps:
        print("HIT\tpackage.json\tdependencies\tnot-zero\t运行时依赖必须为空（%s）"
              % ",".join(sorted(deps)))
        hits += 1

    dev_deps = package.get("devDependencies") or {}
    for name in sorted(set(dev_deps) - ALLOWED_DEV_DEPENDENCIES):
        print("HIT\tpackage.json\tdevDependencies.%s\tnot-allowed\t只允许类型检查工具链" % name)
        hits += 1

    if package.get("private") is not True:
        print("HIT\tpackage.json\tprivate\tmust-be-true\t本包不发布")
        hits += 1
    if package.get("type") != "module":
        print("HIT\tpackage.json\ttype\tmust-be-module\tESM 才能用 node 直接跑 .ts")
        hits += 1

    engines = package.get("engines") or {}
    node_range = engines.get("node")
    if not isinstance(node_range, str) or not node_range.strip():
        print("HIT\tpackage.json\tengines.node\tmissing\t必须声明 Node 下限")
        hits += 1
    else:
        m = re.search(r"(\d+)\.(\d+)", node_range)
        if not m:
            print("HIT\tpackage.json\tengines.node\tunparsable\t%s" % node_range)
            hits += 1
        elif (int(m.group(1)), int(m.group(2))) < MIN_NODE_MAJOR_MINOR:
            print("HIT\tpackage.json\tengines.node\ttoo-low\t%s —— 类型擦除需要 ≥ %d.%d"
                  % (node_range, MIN_NODE_MAJOR_MINOR[0], MIN_NODE_MAJOR_MINOR[1]))
            hits += 1

    scripts = package.get("scripts") or {}
    for name in ("test", "golden", "typecheck"):
        if not scripts.get(name):
            print("HIT\tpackage.json\tscripts.%s\tmissing\t缺少脚本" % name)
            hits += 1

    # --- tsconfig.json ----------------------------------------------------
    options = tsconfig.get("compilerOptions") or {}
    required_options = {
        "strict": True,
        "noEmit": True,
        "erasableSyntaxOnly": True,
        "verbatimModuleSyntax": True,
        "allowImportingTsExtensions": True,
    }
    for name, want in required_options.items():
        got = options.get(name)
        if got != want:
            print("HIT\ttsconfig.json\tcompilerOptions.%s\twant-%s\t实际 %s"
                  % (name, want, got))
            hits += 1

    include = tsconfig.get("include") or []
    if not any(str(item).startswith("src/") for item in include):
        print("HIT\ttsconfig.json\tinclude\tsrc-missing\t必须覆盖 src/")
        hits += 1
    if not any(str(item).startswith("test/") for item in include):
        print("HIT\ttsconfig.json\tinclude\ttest-missing\t必须覆盖 test/")
        hits += 1

    # --- node_modules 必须被忽略 ------------------------------------------
    untracked = _untracked_under(root, TS_DIR)
    leaked = sorted(p for p in untracked if "/node_modules/" in "/" + p.replace("\\", "/"))
    if leaked:
        print("HIT\tnode_modules\t-\tnot-ignored\t%d 个路径没被 .gitignore 排除" % len(leaked))
        hits += 1

    if not hits:
        print("PASS\tmanifest\t运行时依赖 0 个；devDependencies %s；Node 下限 %s；"
              "tsconfig 严格 + 可擦除语法"
              % (",".join(sorted(dev_deps)) or "（无）", node_range))

    print("SCAN\thits=%d" % hits)
    return 1 if hits else 0


def _untracked_under(root: str, rel_dir: str):
    """列出仓库根之下、某个目录里的 **未被忽略** 的未跟踪文件（相对仓库根，POSIX 分隔）。"""
    try:
        out = subprocess.run(
            ["git", "-C", root, "ls-files", "--others", "--exclude-standard", "--", rel_dir],
            capture_output=True, text=True, check=False)
    except (OSError, subprocess.SubprocessError):
        return []
    if out.returncode != 0:
        return []
    return [line.strip() for line in out.stdout.splitlines() if line.strip()]


# ---------------------------------------------------------------------------
# ⑤ wiring：CI 必须**恰好一处**调用这道门禁
# ---------------------------------------------------------------------------
#
# 这道门禁的价值有一半是「CI 也跑同样的断言」。
# 而「接线断了没人会注意到」—— 门禁照样全绿，只是从此不再有 CI 侧的对应。
# → 所以「接线还在」必须是一条**机械断言**，而不是一句约定。
#
# 两条规则各有代价：
#   · **注释行不算** —— 解释性注释里提到脚本名是常态；把注释算进去，
#     接线被删掉之后门禁仍然绿。
#   · **必须恰好一条** —— 「有 X」分不清「一个」和「两个」；接两处意味着
#     有一处可能没接在真正该跑的作业上。
WIRING_SCRIPT = "scripts/check-typescript.sh"


def cmd_wiring(args) -> int:
    ci_yml = os.path.join(args.root, ".github", "workflows", "ci.yml")
    if not os.path.isfile(ci_yml):
        print("HIT\tci.yml\t-\tmissing\t找不到 CI 工作流")
        print("SCAN\thits=1")
        return 1
    hits = []
    with open(ci_yml, "r", encoding="utf-8", errors="replace") as fh:
        for lineno, line in enumerate(fh, 1):
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            if WIRING_SCRIPT in line:
                hits.append((lineno, stripped))
    if not hits:
        print("HIT\tci.yml\t-\tnot-wired\tCI 里没有调用 %s —— 这道门禁没接进流水线，"
              "「CI 也跑同样的断言」这一半就没了" % WIRING_SCRIPT)
        print("SCAN\thits=1")
        return 1
    if len(hits) > 1:
        print("HIT\tci.yml\t-\twired-twice\t调用 %s 的地方有 %d 处（行 %s）—— 应当**恰好一处**，"
              "多处意味着有一处可能没接在真正该跑的作业上"
              % (WIRING_SCRIPT, len(hits), ", ".join(str(n) for n, _ in hits)))
        print("SCAN\thits=1")
        return 1
    print("PASS\tci.yml\t已接上 %s（第 %d 行）" % (WIRING_SCRIPT, hits[0][0]))
    print("SCAN\thits=0")
    return 0


# ---------------------------------------------------------------------------
# ⑥ entry：仓里任何 TS 源文件都不许 `process.exit()`（强退）
# ---------------------------------------------------------------------------
#
# 为什么这是**一条规则**而不是「某个文件的事」
# --------------------------------------------
# 触发它的不是哪个文件写错了，而是**上游 Node 的缺陷**：
# Windows 上 Node 在**退出期**会踩 libuv 断言
# `Assertion failed: !(handle->flags & UV_HANDLE_CLOSING), file src\win\async.c`
# （上游 nodejs/node#56645；Node ≤24.19 与 26.0–26.6 受影响，
# 24.20.0 与 26.7.0 修好）。触发条件正是「退出时还有 handle 在飞」——
# `process.exit()` **强杀运行时**就会撞上。
#
# 后果是**假红**：活已经干完（输出文件写好了），却在退出时 abort；
# 退出码 `0xC0000409` 被 Git Bash 显示成 **127**
# → 门禁报「执行失败（退出码 127）」，而真相是「Node 自己崩了」。
# 2026-11-05 本机全量门禁就撞到过一次（`scripts/check-golden.sh` 那一步）。
#
# 上游给的绕法是**改用 `process.exitCode`**（退出码完全相同，
# 但让 Node 自己把事件循环排空 → 不撞那个断言）。
# → 那就把「不许强退」写成一条**可判定**的规则，而不是「记得别这么写」。
#
# 范围是**全仓**：强退在哪一个入口都同样会崩
# → **不写死文件清单**（写死的清单必然漂），而是**能算就让它算**。

#: 扫 TS 源文件时要跳过的目录（**派生产物** —— 扫它们只会制造噪声）。
_SKIP_DIRS = {"node_modules", "build", "dist", ".git", "out", "coverage", ".next"}

#: 算「源码」的扩展名。⚠️ `.d.ts` 不算 —— 那是类型声明，没有运行期代码。
_TS_SUFFIXES = (".ts", ".js", ".mjs", ".cjs")


def _ts_sources_in_repo(root: str) -> list[str]:
    """全仓的 TS 源文件（绝对路径，排序）。

    ⚠️ **排除派生产物目录**（`node_modules` / `build` / `dist` …）——
    那些是**别人机器上的产物**，扫它们只会制造噪声。
    """
    out: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in _SKIP_DIRS)
        for name in sorted(filenames):
            if not name.endswith(_TS_SUFFIXES):
                continue
            if name.endswith(".d.ts"):
                continue
            out.append(os.path.join(dirpath, name))
    return out


def cmd_entry(args) -> int:
    hits = 0
    root = args.root
    files = _ts_sources_in_repo(root)

    # **空集合必须判红**：一个源文件都没扫到，说明「走错了目录」而不是「没有问题」。
    # 「扫了 0 个」与「全部通过」在结果上长得一模一样 —— 这条守的就是它。
    if not files:
        print("HIT\t-\tno-ts-files\t全仓一个 TS 源文件都没扫到 —— 这次检查是空的")
        print("SCAN\tfiles=0\thits=1")
        return 1

    for path in files:
        relative = os.path.relpath(path, root).replace(os.sep, "/")
        try:
            text = io.open(path, "r", encoding="utf-8", errors="replace").read()
        except OSError as exc:
            print("HIT\t%s\tread-error\t%s" % (relative, exc))
            hits += 1
            continue
        # 遮罩后再扫：注释里的一句「不要用 `process.exit()`」**不是**一次调用。
        masked = tsscan.mask_ts(text)
        for number in tsscan.forced_exit_calls(masked):
            print("HIT\t%s:%d\tforced-exit\t`process.exit()` —— Windows 上 Node 会在"
                  "**退出期**崩溃（上游 nodejs/node#56645）→ 门禁假红；改用 `process.exitCode`"
                  % (relative, number))
            hits += 1

    if hits:
        print("SCAN\tfiles=%d\thits=%d" % (len(files), hits))
        return 1
    print("PASS\tTS 源文件\t%d 个文件，无一强退" % len(files))
    print("SCAN\tfiles=%d\thits=0" % len(files))
    return 0


# ---------------------------------------------------------------------------
# ⑤ tap：解析 `node --test --test-reporter=tap` 的输出
# ---------------------------------------------------------------------------
#
# 为什么必须专门解析 TAP，而不能只看退出码
# ----------------------------------------
# `node --test` 的退出码 0 **不等于**它跑了测试 —— 更糟的是：
#
#   * 一个**空的**测试文件（一个用例都没有）会被 Node 记成
#     **一条通过的测试**：`ok 1 - empty.test.ts`（`type: 'test'`）。
#   * 所以「`# tests N` 里 N > 0」这个断言会被**空测试文件**架空：
#     两个空文件 → `# tests 2` → 「跑了 2 个测试」→ 绿。
#
# → 必须把「**文件级占位**」与「**真实用例**」分开数。
#   文件级占位的名字 **就是文件名**（`empty.test.ts`），
#   真实用例的名字是描述性文字 —— 于是可以精确区分：
#       真实用例数 = ok 行数 − 名字命中测试文件基名的行数
#
# 三条断言：
#   ① TAP 汇总行 `# tests N` == 逐条 `ok` 计数（**两条独立算法交叉对账**）
#   ② 真实用例数 > 0（**空转必须报红**）
#   ③ 文件级占位数为 0（**有测试文件一个用例都没有**本身就是缺陷）
TAP_OK_RE = re.compile(r"^ok\s+(\d+)\s+-\s+(.*)$")
TAP_SUMMARY_RE = re.compile(r"^#\s+(tests|pass|fail|skipped|todo|cancelled)\s+(\d+)\s*$")


def cmd_tap(args) -> int:
    hits = 0
    try:
        with io.open(args.file, "r", encoding="utf-8", errors="replace") as fh:
            lines = fh.read().splitlines()
    except OSError as exc:
        print("HIT\ttap\t-\tread-error\t%s" % exc)
        print("SCAN\thits=1")
        return 1

    # 测试文件的基名集合（用来识别「文件级占位」）。
    #
    # ⚠️ Node 给文件级占位起的名字是 **带相对路径前缀** 的：
    #     `ok 1 - test\core.test.ts`（Windows 上是反斜杠）。
    # → 必须取 **basename** 再比对，否则占位会被当成真实用例。
    file_names = set()
    if args.tests_dir and os.path.isdir(args.tests_dir):
        for name in os.listdir(args.tests_dir):
            if name.endswith(".test.ts"):
                file_names.add(name)

    summary = {}
    ok_names = []
    for line in lines:
        m = TAP_SUMMARY_RE.match(line)
        if m:
            summary[m.group(1)] = int(m.group(2))
            continue
        m = TAP_OK_RE.match(line)
        if m:
            ok_names.append(m.group(2).strip())

    total = summary.get("tests")
    if total is None:
        print("HIT\ttap\t-\tno-summary\t输出里找不到 `# tests N` 汇总行")
        print("SCAN\thits=1")
        return 1

    counted = len(ok_names)
    places = 0
    for name in ok_names:
        base = name.replace("\\", "/").rsplit("/", 1)[-1]
        if base in file_names:
            places += 1
    real = counted - places

    # ① 两条独立算法交叉对账
    if total != counted:
        print("HIT\ttap\tcount-mismatch\tTAP 汇总说 %d，逐条计数说 %d" % (total, counted))
        hits += 1
    # ② 空转
    if real <= 0:
        print("HIT\ttap\tempty-run\t真实用例数为 0（只有 %d 个文件级占位）—— 空转必须报红"
              % places)
        hits += 1
    # ③ 空测试文件
    if places > 0:
        print("HIT\ttap\tempty-file\t%d 个测试文件一个用例都没有" % places)
        hits += 1
    if summary.get("fail", 0) > 0:
        print("HIT\ttap\tfailures\tTAP 报告有 %d 条失败" % summary["fail"])
        hits += 1

    print("TOTAL=%d" % total)
    print("COUNTED=%d" % counted)
    print("REAL=%d" % real)
    print("PLACES=%d" % places)
    print("SCAN\thits=%d" % hits)
    return 1 if hits else 0


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------

def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="RO TypeScript 端跨端一致性检查器")
    sub = parser.add_subparsers(dest="cmd", required=True)

    for name, func, help_text in (
            ("constants", cmd_constants, "八个 ABI 枚举容器 + Core 类级常量：三端逐值全等"),
            ("surface", cmd_surface, "Core 公开成员：必需集合 + 端特有白名单"),
            ("exports", cmd_exports, "index.ts 必须转出 abi.ts 的全部导出"),
            ("manifest", cmd_manifest, "package.json / tsconfig.json 的契约约束"),
            ("wiring", cmd_wiring, "CI 里必须恰好一处调用这道门禁"),
            ("entry", cmd_entry, "仓里任何 TS 源文件都不许 process.exit()（Windows 退出期会崩）"),
    ):
        p = sub.add_parser(name, help=help_text)
        p.add_argument("--root", required=True)
        p.set_defaults(func=func)

    p = sub.add_parser("tap", help="解析 node --test 的 TAP 输出（空转必须报红）")
    p.add_argument("--file", required=True, help="TAP 输出文件")
    p.add_argument("--tests-dir", default="", help="测试文件所在目录（用于识别文件级占位）")
    p.set_defaults(func=cmd_tap)

    p = sub.add_parser("all", help="以上全部")
    p.add_argument("--root", required=True)
    p.set_defaults(func=None)

    args = parser.parse_args(argv)

    if args.cmd == "all":
        total = 0
        for func in (cmd_constants, cmd_surface, cmd_exports, cmd_manifest):
            print("--- %s ---" % func.__name__.replace("cmd_", ""))
            rc = func(args)
            total = total or rc
        return total

    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
