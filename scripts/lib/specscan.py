#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""规范一致性 / 硬编码判断扫描 —— 开源边界断言 ② 与 `check-spec-consistency.sh` 的核心实现。

子命令
------
  forbidden-keys  递归检查 `spec/*.json`，拒绝「经验判断」类字段名（断言 ② 的 a 部分）
  source-decisions 扫描 `core/` 与 `adapters/` 的源码，禁止硬编码的「按 SDK 排期决策表」（断言 ② 的 b 部分）
  enums           校验错误码冻结表、sdk-enum / adapter-enum 的编号唯一性与取值范围
  vectors         校验 `golden/core/vectors.json` 的自洽性（entry_count / sdk_id / deps_mask / 枚举值域）

依据主计划 §2.7.2：
  * 「`spec/` 只放结构事实 + 枚举 + 协议，不放经验判断」；
  * 「端上产物中无硬编码的判断（策略 / Score / 评级 / 建议 trigger）」。

约束：仅使用 Python 3 标准库。

退出码：0 = 通过；1 = 有违规；2 = 用法/IO 错误。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys

# 统一以 UTF-8 输出（Windows 默认走本地代码页，中文会乱码）。
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except AttributeError:  # pragma: no cover - Python < 3.7
    pass

# ---------------------------------------------------------------------------
# ① 禁止出现在 spec/ 里的「经验判断」字段名
# ---------------------------------------------------------------------------

FORBIDDEN_KEY_EXACT = (
    "init_cost",
    "suggested_trigger",
    "regional_risk",
    "maturity_score",
    "priority_hint",
)

# 前缀形式：maturity_* / suggested_* / regional_* / init_cost* / recommend*
FORBIDDEN_KEY_PREFIX = (
    "init_cost",
    "suggested_",
    "regional_",
    "maturity_",
    "priority_hint",
    "recommend",
    "judgement_",
    "judgment_",
)

SOURCE_EXTS = (
    ".kt", ".kts", ".java", ".swift", ".m", ".mm", ".h", ".hpp",
    ".ts", ".tsx", ".js", ".jsx", ".cs", ".rs", ".py", ".dart",
)

# 排期决策表常见的调度关键词（命中其一 + 多个 SDK 名 → 疑似硬编码决策表）。
SCHEDULING_KEYWORDS = (
    "priority", "trigger", "tier", "rank", "order", "weight", "score",
    "phase", "earliest", "latest", "delay", "budget", "init_cost",
    "schedule", "defer",
)

WINDOW = 25  # 行窗口大小

# 规则 B3 的「按 sdkId 分派」头部与分支臂：
#   Kotlin  `when (sdkId) { 0 -> ... }`
#   Swift   `switch sdkId { case 0: ... }`
#   C#      `switch (sdkId) { case 0: ... }`
# ⚠️ 括号必须是可选的：Swift 的 `switch sdkId {` 不带括号，旧正则强制 `\(`
#    会把整类 Swift 分派漏掉（变异自检 S-B3-SWIFT 会盯住它）。
DISPATCH_HEAD_RE = re.compile(r"(?i)\b(when|switch)\s*\(?\s*sdk[_-]?id\b")
DISPATCH_ARM_RE = re.compile(r"\s*(?:case\s+)?(\d+)\s*(?:->|=>|:)")

# 字符串字面量（用于把「字符串里的 sdk_id 比较」从代码上下文里剔出去）。
STRING_LITERAL_RE = re.compile(r'"(?:[^"\\]|\\.)*"|\'(?:[^\'\\]|\\.)*\'')


def strip_string_literals(line: str) -> str:
    """把字符串字面量的内容替换成等长空格（保留列位置，便于对齐与调试）。"""
    return STRING_LITERAL_RE.sub(lambda m: " " * len(m.group()), line)

# 错误码冻结表：E001..E012（crates/ro-build/src/error.rs）。
FROZEN_ERROR_CODES = tuple("E%03d" % i for i in range(1, 13))
ERROR_CODE_RE = re.compile(r"\bE\d{3}\b")

# Core 枚举取值域（见 spec/core-abi.md §4）。
RANGE_TRIGGER = (0, 3)
RANGE_ACTION = (0, 3)
RANGE_REASON = (0, 11)
RANGE_EVENT = (0, 4)
MAX_SDK_ID = 31
MAX_ADAPTER_ID = 31


# ---------------------------------------------------------------------------
# ① forbidden-keys
# ---------------------------------------------------------------------------

def is_forbidden_key(key: str) -> bool:
    low = key.lower()
    if low in FORBIDDEN_KEY_EXACT:
        return True
    return any(low.startswith(p) for p in FORBIDDEN_KEY_PREFIX)


def cmd_forbidden_keys(args) -> int:
    hits = 0
    checked = 0
    for name in sorted(os.listdir(args.root)):
        if not name.endswith(".json"):
            continue
        path = os.path.join(args.root, name)
        if not os.path.isfile(path):
            continue
        checked += 1
        try:
            with open(path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError) as exc:
            print("HIT\t%s\t-\tjson-parse-error\t%s" % (name, exc))
            hits += 1
            continue
        for key, where in walk_keys(data, "$"):
            if is_forbidden_key(key):
                print("HIT\t%s\t%s\tforbidden-key\t%s" % (name, where, key))
                hits += 1
    print("SCAN\tfiles=%d\thits=%d" % (checked, hits))
    return 1 if hits else 0


def walk_keys(node, path: str):
    """递归产出 (key, json_path)。"""
    if isinstance(node, dict):
        for k, v in node.items():
            here = "%s.%s" % (path, k)
            yield k, here
            yield from walk_keys(v, here)
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from walk_keys(v, "%s[%d]" % (path, i))


# ---------------------------------------------------------------------------
# ② source-decisions
# ---------------------------------------------------------------------------

def load_sdk_names(path: str):
    """返回 (名字集合, 数字 id 集合)。"""
    names, ids = set(), set()
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return names, ids
    for sdk in data.get("sdks", []) or []:
        if isinstance(sdk, dict):
            if isinstance(sdk.get("id"), str):
                names.add(sdk["id"].lower())
            if isinstance(sdk.get("sdk_id"), int):
                ids.add(sdk["sdk_id"])
    return names, ids


def iter_source_files(roots):
    for root in roots:
        if not root or not os.path.isdir(root):
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = sorted(d for d in dirnames if d not in (".git", "build", "target", ".gradle", ".build"))
            for name in sorted(filenames):
                if name.lower().endswith(SOURCE_EXTS):
                    yield os.path.join(dirpath, name)


def cmd_source_decisions(args) -> int:
    names, ids = load_sdk_names(args.sdk_enum)
    if not names or not ids:
        # ⚠️ 枚举表读不出「名字 + 数字 id」时**必须报红**：
        #    以前这里打印 `sdk-enum-unavailable hits=0` 并返回 0 ——
        #    一张合法但 `sdks: []` 的枚举表会让 ②-B 静默地永远判绿。
        #    没有名单就没有识别能力 = 空转，空集合不算通过。
        print(
            "HIT\tsdk-enum.json\t-\tsdk-enum-unavailable\t"
            "spec/sdk-enum.json 读不出可用的 SDK 标识（names=%d ids=%d）"
            % (len(names), len(ids))
        )
        print("SCAN\tfiles=0\thits=1")
        return 1
    hits = 0
    files = 0
    for path in iter_source_files([args.core, args.adapters]):
        files += 1
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as fh:
                lines = fh.read().splitlines()
        except OSError:
            continue
        rel = path.replace(os.sep, "/")
        for i, line in enumerate(lines):
            # 规则 B2：按具体 SDK 做控制流分支。
            code_line = strip_string_literals(line)
            for kind, pat in build_branch_patterns(names, ids):
                target = line if kind == "name" else code_line
                m = pat.search(target)
                if m:
                    print("HIT\t%s\t%d\tper-sdk-branch\t%s" % (rel, i + 1, line.strip()[:160]))
                    hits += 1
                    break
        # 规则 B3：Kotlin / Swift / C# 的按 sdkId 分派形式
        #（`when (sdkId) { 0 -> ... }` / `switch sdkId { case 0: ... }`）。
        for i, line in enumerate(lines):
            if not DISPATCH_HEAD_RE.search(line):
                continue
            for j in range(i + 1, min(i + 20, len(lines))):
                m = DISPATCH_ARM_RE.match(lines[j])
                if m and int(m.group(1)) in ids:
                    print("HIT\t%s\t%d\tper-sdk-branch\t%s" % (rel, j + 1, lines[j].strip()[:160]))
                    hits += 1
                    break
        # 规则 B1：一张「SDK 名 → 排期参数」的硬编码表。
        for i in range(len(lines)):
            window = lines[i:i + WINDOW]
            distinct = set()
            for name in names:
                if any(('"%s"' % name) in w or ("'%s'" % name) in w for w in window):
                    distinct.add(name)
            if len(distinct) < 2:
                continue
            low_window = "\n".join(window).lower()
            if any(k in low_window for k in SCHEDULING_KEYWORDS):
                print(
                    "HIT\t%s\t%d\thardcoded-table\tsdk=%s" %
                    (rel, i + 1, ",".join(sorted(distinct)))
                )
                hits += 1
                break  # 每个文件只报一次，避免噪声
    if files == 0:
        # ⚠️ 目录存在却一个源码文件都没扫到 → 空转，必须报红（空集合不算通过）。
        print(
            "HIT\t-\t-\tempty-scan\t"
            "core/ 与 adapters/ 下没有任何可扫描的源码（空集合不算通过）"
        )
        hits += 1
    print("SCAN\tfiles=%d\thits=%d" % (files, hits))
    return 1 if hits else 0


def build_branch_patterns(names, ids):
    """构造「按具体 SDK 分支」的检测正则。

    返回 [(类别, 正则)]：
      name    —— 名字型分支（`when ("appsflyer")` 之类），字符串本身有意义，
                 因此在**原始行**上匹配；
      numeric —— 数字型分支（`sdkId == 0` 之类），必须在**去掉字符串字面量**的行上匹配，
                 否则测试名里的字符串（例如断言自身 sdk_id 的用例名）会造成误报。
    """
    pats = []
    escaped = sorted((re.escape(n) for n in names), key=len, reverse=True)
    if escaped:
        alt = "|".join(escaped)
        pats.append(("name", re.compile(r"\bwhen\s*\(\s*[\"'](" + alt + r")[\"']", re.I)))
        pats.append(("name", re.compile(r"\bcase\s+[\"'](" + alt + r")[\"']\s*:?", re.I)))
        pats.append(("name", re.compile(r"==\s*[\"'](" + alt + r")[\"']", re.I)))
        # Kotlin `when (name) { "appsflyer" -> ... }` 的分支臂：
        # 字面量在分支臂上而不是 `when (...)` 括号里，前三条都命中不了。
        pats.append(("name", re.compile(r"[\"'](" + alt + r")[\"']\s*->", re.I)))
    if ids:
        nums = "|".join(str(i) for i in sorted(ids))
        pats.append(("numeric", re.compile(r"(?i)sdk[_-]?id\s*==\s*(" + nums + r")\b")))
        pats.append(("numeric", re.compile(r"(?i)sdkid\s*==\s*(" + nums + r")\b")))
    return pats


# ---------------------------------------------------------------------------
# ③ enums（错误码 + sdk-enum + adapter-enum）
# ---------------------------------------------------------------------------

def read_text(path: str):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError:
        return None


def cmd_enums(args) -> int:
    hits = 0
    root = args.root

    # --- 3.1 错误码冻结表 -------------------------------------------------
    err_path = os.path.join(root, "crates", "ro-build", "src", "error.rs")
    err_text = read_text(err_path)
    if err_text is None:
        print("HIT\terror.rs\t-\tmissing\tcrates/ro-build/src/error.rs")
        hits += 1
        frozen = set()
    else:
        frozen = set(ERROR_CODE_RE.findall(err_text))
        if frozen != set(FROZEN_ERROR_CODES):
            print(
                "HIT\terror.rs\t-\terror-code-set\tfrozen=%s expected=%s" %
                (",".join(sorted(frozen)), ",".join(FROZEN_ERROR_CODES))
            )
            hits += 1
        else:
            print("PASS\terror.rs\t-\terror-code-set\tE001..E012 完整且连续")

    # --- 3.2 规范文档引用的错误码 -----------------------------------------
    referenced = set()
    ref_files = []
    schema_path = os.path.join(root, "spec", "orchestrator.schema.json")
    if os.path.isfile(schema_path):
        ref_files.append(schema_path)
    plan_fmt = os.path.join(root, "spec", "plan-format.md")
    if os.path.isfile(plan_fmt):
        ref_files.append(plan_fmt)
    for path in ref_files:
        text = read_text(path) or ""
        referenced |= set(ERROR_CODE_RE.findall(text))
    if not ref_files:
        print("NOTE\terror-codes\t-\tspec-ref-missing\t未找到 spec/orchestrator.schema.json")
    if not referenced:
        print("NOTE\terror-codes\t-\tspec-ref-empty\t规范文档未内嵌错误码引用，跳过集合比对")
    elif referenced != frozen:
        print(
            "HIT\terror-codes\t-\tspec-ref-mismatch\treferenced=%s frozen=%s" %
            (",".join(sorted(referenced)), ",".join(sorted(frozen)))
        )
        hits += 1
    else:
        print("PASS\terror-codes\t-\tspec-ref-match\t%s" % ",".join(sorted(referenced)))

    # --- 3.3 sdk-enum ------------------------------------------------------
    sdk_path = os.path.join(root, "spec", "sdk-enum.json")
    sdk_ids = set()
    try:
        with open(sdk_path, "r", encoding="utf-8") as fh:
            sdk_data = json.load(fh)
    except (OSError, ValueError) as exc:
        print("HIT\tsdk-enum.json\t-\tload-error\t%s" % exc)
        sdk_data = {}
        hits += 1
    if sdk_data:
        max_sdk_id = sdk_data.get("max_sdk_id")
        if not isinstance(max_sdk_id, int) or max_sdk_id > MAX_SDK_ID:
            print("HIT\tsdk-enum.json\t-\tmax_sdk_id\t%s（必须 ≤ %d）" % (max_sdk_id, MAX_SDK_ID))
            hits += 1
        seen = set()
        for sdk in sdk_data.get("sdks", []) or []:
            sid = sdk.get("sdk_id")
            if not isinstance(sid, int):
                print("HIT\tsdk-enum.json\t-\tsdk_id-type\t%s" % sid)
                hits += 1
                continue
            if sid in seen:
                print("HIT\tsdk-enum.json\t-\tduplicate-sdk_id\t%d" % sid)
                hits += 1
            seen.add(sid)
            sdk_ids.add(sid)
            if sid < 0 or (isinstance(max_sdk_id, int) and sid > max_sdk_id):
                print("HIT\tsdk-enum.json\t-\tsdk_id-range\t%d" % sid)
                hits += 1
        if not hits:
            print("PASS\tsdk-enum.json\t-\tsdk-id-unique-and-in-range\t%d 个枚举，max_sdk_id=%s" % (len(sdk_ids), max_sdk_id))

    # --- 3.4 adapter-enum --------------------------------------------------
    ad_path = os.path.join(root, "spec", "adapter-enum.json")
    try:
        with open(ad_path, "r", encoding="utf-8") as fh:
            ad_data = json.load(fh)
    except (OSError, ValueError) as exc:
        print("HIT\tadapter-enum.json\t-\tload-error\t%s" % exc)
        ad_data = {}
        hits += 1
    if ad_data:
        max_ad_id = ad_data.get("max_adapter_id")
        if not isinstance(max_ad_id, int) or max_ad_id > MAX_ADAPTER_ID:
            print("HIT\tadapter-enum.json\t-\tmax_adapter_id\t%s（必须 ≤ %d）" % (max_ad_id, MAX_ADAPTER_ID))
            hits += 1
        seen = set()
        for ad in ad_data.get("adapters", []) or []:
            aid = ad.get("adapter_id")
            if not isinstance(aid, int):
                print("HIT\tadapter-enum.json\t-\tadapter_id-type\t%s" % aid)
                hits += 1
                continue
            if aid in seen:
                print("HIT\tadapter-enum.json\t-\tduplicate-adapter_id\t%d" % aid)
                hits += 1
            seen.add(aid)
            if aid < 0 or (isinstance(max_ad_id, int) and aid > max_ad_id):
                print("HIT\tadapter-enum.json\t-\tadapter_id-range\t%d" % aid)
                hits += 1
            sid = ad.get("sdk_id")
            if sdk_ids and isinstance(sid, int) and sid not in sdk_ids:
                print("HIT\tadapter-enum.json\t-\tunknown-sdk_id\tadapter %d -> sdk %d" % (aid, sid))
                hits += 1
        print("PASS\tadapter-enum.json\t-\tadapter-id-unique-and-in-range\t%d 个 adapter" % len(seen))

    print("SCAN\thits=%d" % hits)
    return 1 if hits else 0


# ---------------------------------------------------------------------------
# ④ vectors（golden/core/vectors.json 自洽性）
# ---------------------------------------------------------------------------

def cmd_vectors(args) -> int:
    hits = 0
    names, ids = load_sdk_names(args.sdk_enum)
    try:
        with open(args.vectors, "r", encoding="utf-8") as fh:
            vectors = json.load(fh)
    except (OSError, ValueError) as exc:
        print("HIT\tvectors.json\t-\tload-error\t%s" % exc)
        return 1
    if not isinstance(vectors, list):
        print("HIT\tvectors.json\t-\tnot-a-list\t顶层必须是数组")
        return 1
    for vec in vectors:
        vid = vec.get("id", "<no-id>") if isinstance(vec, dict) else "<no-id>"
        # A vector may be *deliberately* illegal - that is how the Core's
        # "never crash on invalid input" behaviour gets locked down. Such a
        # vector declares the illegality explicitly, and the checker then
        # verifies the opposite of a legal one: it must have cases, and every
        # case must expect NO actions.
        illegal = bool(isinstance(vec, dict) and vec.get("deliberately_illegal"))
        plan = vec.get("plan") or {}
        entries = plan.get("entries") or []
        count = plan.get("entry_count")
        if illegal:
            cases = vec.get("cases") or []
            if not cases:
                print("HIT\t%s\t-\tillegal-without-cases\t标记为故意非法，却没有用例" % vid)
                hits += 1
            for cidx, case in enumerate(cases):
                if case.get("expect"):
                    print("HIT\t%s\tcases[%d]\tillegal-expects-actions\t非法 plan 必须产出空动作集"
                          % (vid, cidx))
                    hits += 1
        elif count != len(entries):
            print("HIT\t%s\t-\tentry_count\t声明 %s，实际 %d" % (vid, count, len(entries)))
            hits += 1
        for idx, entry in enumerate(entries):
            sid = entry.get("sdk_id")
            if ids and sid not in ids and not illegal:
                print("HIT\t%s\tentries[%d]\tunknown-sdk_id\t%s" % (vid, idx, sid))
                hits += 1
            trig = entry.get("trigger")
            if not isinstance(trig, int) or not (RANGE_TRIGGER[0] <= trig <= RANGE_TRIGGER[1]):
                print("HIT\t%s\tentries[%d]\ttrigger-range\t%s" % (vid, idx, trig))
                hits += 1
            deps = entry.get("deps_mask", 0)
            if isinstance(deps, int) and deps > 0:
                for bit in range(32):
                    if deps & (1 << bit):
                        if ids and bit not in ids and not illegal:
                            print("HIT\t%s\tentries[%d]\tdeps_mask-bit\tbit %d 指向未知 sdk_id" % (vid, idx, bit))
                            hits += 1
        for cidx, case in enumerate(vec.get("cases") or []):
            ev = case.get("event")
            if not isinstance(ev, int) or not (RANGE_EVENT[0] <= ev <= RANGE_EVENT[1]):
                print("HIT\t%s\tcases[%d]\tevent-range\t%s" % (vid, cidx, ev))
                hits += 1
            for aidx, action in enumerate(case.get("expect") or []):
                av = action.get("action")
                if not isinstance(av, int) or not (RANGE_ACTION[0] <= av <= RANGE_ACTION[1]):
                    print("HIT\t%s\tcases[%d].expect[%d]\taction-range\t%s" % (vid, cidx, aidx, av))
                    hits += 1
                rv = action.get("reason")
                if not isinstance(rv, int) or not (RANGE_REASON[0] <= rv <= RANGE_REASON[1]):
                    print("HIT\t%s\tcases[%d].expect[%d]\treason-range\t%s" % (vid, cidx, aidx, rv))
                    hits += 1
                asid = action.get("sdk_id")
                if ids and asid not in ids and not illegal:
                    print("HIT\t%s\tcases[%d].expect[%d]\tunknown-sdk_id\t%s" % (vid, cidx, aidx, asid))
                    hits += 1
    total_cases = sum(len(v.get("cases") or []) for v in vectors if isinstance(v, dict))
    print("SCAN\tvectors=%d\tcases=%d\thits=%d" % (len(vectors), total_cases, hits))
    return 1 if hits else 0


# ---------------------------------------------------------------------------
# ⑤ judgement：产物二进制里的「经验判断」残留（供断言 ④ 复扫已发布产物用）
# ---------------------------------------------------------------------------

# 端上产物里绝对不该出现的「经验判断」字段名。
JUDGEMENT_TOKENS = (
    "init_cost",
    "suggested_trigger",
    "regional_risk",
    "maturity_score",
    "maturity_level",
    "priority_hint",
    "recommend_trigger",
    "recommended_trigger",
)


def cmd_judgement(args) -> int:
    """扫描二进制/文本产物里的经验判断残留与按 SDK 排期表。"""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    try:
        import magic  # 同目录的标准库辅助模块
    except Exception as exc:  # pragma: no cover
        sys.stderr.write("无法加载 magic.py: %s\n" % exc)
        return 2
    try:
        with open(args.file, "rb") as fh:
            data = fh.read()
    except OSError as exc:
        sys.stderr.write("读取失败 %s: %s\n" % (args.file, exc))
        return 2
    strings = magic.extract_strings(data)
    hits = 0
    for token in JUDGEMENT_TOKENS:
        if any(token in s for s in strings):
            print("HIT\t%s\t-\tjudgement-token\t%s" % (args.file, token))
            hits += 1
    names, _ = load_sdk_names(args.sdk_enum) if args.sdk_enum else (set(), set())
    if names:
        for s in sorted(strings):
            low = s.lower()
            present = [n for n in names if n in low]
            if len(present) >= 2 and ("priority" in low or "trigger" in low):
                print("HIT\t%s\t-\tper-sdk-table\t%s" % (args.file, s[:120]))
                hits += 1
                break
    print("SCAN\tfile=%s\tstrings=%d\thits=%d" % (args.file, len(strings), hits))
    return 1 if hits else 0


# ---------------------------------------------------------------------------
# ④ thresholds（熔断阈值：规范 ↔ Kotlin ↔ Swift）
# ---------------------------------------------------------------------------
#
# 为什么需要它
# ------------
# `core-abi.md` §5.6 把两个熔断阈值 **写死**（T-1 连续失败 = 3、T-2 永久熔断 = 3）。
# 规范写了数字、两端实现各写一个常量 —— **三处各写各的**，
# 而「都是 3」这件事**没有任何检查**保证过。
#
# 这类缺陷的形状与 `event_id` 那次一模一样：**每份实现各自自洽**，
# 只有把规范与两端放在一起才暴露。阈值漂移的后果是
# 「规范说 3 次熔断，端上 2 次就熔断」——客户按规范验证必然失败。
#
# 判定：规范 §5.6 的 T-1 / T-2 数值，必须与
#   Kotlin `HealthGuard.DEFAULT_FAILURE_THRESHOLD` / `CrashCircuitBreaker.DEFAULT_PERMANENT_THRESHOLD`
#   Swift   `HealthGuard.defaultFailureThreshold`   / `CrashCircuitBreaker.defaultPermanentThreshold`
# **四处全等**。

THRESHOLD_SPEC_ROW_RE = re.compile(r"^\|\s*(T-\d)\s*\|")

KOTLIN_CONST_RE = re.compile(r"const\s+val\s+([A-Z0-9_]+)\s*=\s*(\d+)")
SWIFT_LET_RE = re.compile(r"(?:static\s+)?let\s+([a-zA-Z0-9_]+)\s*(?::[^=]+)?=\s*(\d+)")


def _read(path: str):
    return read_text(path)


def _spec_threshold_table(path: str):
    """解析 `core-abi.md` §5.6 的阈值表 → {T-1: 值, T-2: 值}。

    行的第一列是 `T-1` / `T-2`，阈值写在**第二列**里，形如
    `**连续失败阈值 = 3**` —— 取其中的数字。
    """
    text = _read(path)
    if text is None:
        return None
    out = {}
    for line in text.splitlines():
        m = THRESHOLD_SPEC_ROW_RE.match(line.strip())
        if not m:
            continue
        cells = [c.strip() for c in line.strip().split("|")[1:-1]]
        if len(cells) < 2:
            continue
        num = re.search(r"(\d+)", cells[1])
        if num:
            out[m.group(1)] = int(num.group(1))
    return out


def _kotlin_const(path: str, name: str):
    text = _read(path)
    if text is None:
        return None
    for m in KOTLIN_CONST_RE.finditer(text):
        if m.group(1) == name:
            return int(m.group(2))
    return None


def _swift_let(path: str, name: str):
    text = _read(path)
    if text is None:
        return None
    for m in SWIFT_LET_RE.finditer(text):
        if m.group(1) == name:
            return int(m.group(2))
    return None


def cmd_thresholds(args) -> int:
    hits = 0
    root = args.root

    abi_path = os.path.join(root, "spec", "core-abi.md")
    spec = _spec_threshold_table(abi_path)
    if not spec:
        print("HIT\tcore-abi.md\t-\tmissing-thresholds\t§5.6 的 T-1 / T-2 阈值表解析不到")
        return 1

    sources = [
        ("T-1", "Kotlin HealthGuard", "DEFAULT_FAILURE_THRESHOLD",
         _kotlin_const(os.path.join(
             root, "core", "kotlin", "src", "main", "kotlin", "com", "ro", "core",
             "host", "HealthGuard.kt"), "DEFAULT_FAILURE_THRESHOLD")),
        ("T-1", "Swift HealthGuard", "defaultFailureThreshold",
         _swift_let(os.path.join(
             root, "core", "swift", "Sources", "RoCoreHost", "HealthGuard.swift"),
             "defaultFailureThreshold")),
        ("T-2", "Kotlin CrashCircuitBreaker", "DEFAULT_PERMANENT_THRESHOLD",
         _kotlin_const(os.path.join(
             root, "core", "kotlin", "src", "main", "kotlin", "com", "ro", "core",
             "govern", "CrashCircuitBreaker.kt"), "DEFAULT_PERMANENT_THRESHOLD")),
        ("T-2", "Swift CrashCircuitBreaker", "defaultPermanentThreshold",
         _swift_let(os.path.join(
             root, "core", "swift", "Sources", "RoGovern", "CrashCircuitBreaker.swift"),
             "defaultPermanentThreshold")),
    ]

    for key, label, const, value in sources:
        want = spec.get(key)
        if value is None:
            print("HIT\t%s\t%s\tmissing\t%s 里找不到 %s" % (label, key, const))
            hits += 1
        elif value != want:
            print("HIT\t%s\t%s\tmismatch\t%s = %d，规范 §5.6 要求 %d"
                  % (label, key, const, value, want))
            hits += 1
        else:
            print("PASS\t%s\t%s\tmatch\t%s = %d" % (label, key, const, value))

    print("SCAN\tspec=%s\thits=%d"
          % (",".join("%s=%d" % kv for kv in sorted(spec.items())), hits))
    return 1 if hits else 0


# ---------------------------------------------------------------------------

def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="RO 规范一致性 / 硬编码判断扫描")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("forbidden-keys")
    p.add_argument("--root", required=True)
    p.set_defaults(func=cmd_forbidden_keys)

    p = sub.add_parser("source-decisions")
    p.add_argument("--core", default="")
    p.add_argument("--adapters", default="")
    p.add_argument("--sdk-enum", required=True)
    p.set_defaults(func=cmd_source_decisions)

    p = sub.add_parser("enums")
    p.add_argument("--root", required=True)
    p.set_defaults(func=cmd_enums)

    p = sub.add_parser("vectors")
    p.add_argument("--vectors", required=True)
    p.add_argument("--sdk-enum", required=True)
    p.set_defaults(func=cmd_vectors)

    p = sub.add_parser("judgement")
    p.add_argument("--file", required=True)
    p.add_argument("--sdk-enum", default="")
    p.set_defaults(func=cmd_judgement)

    p = sub.add_parser("thresholds")
    p.add_argument("--root", required=True)
    p.set_defaults(func=cmd_thresholds)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except OSError as exc:
        sys.stderr.write("IO 错误: %s\n" % exc)
        return 2


if __name__ == "__main__":
    sys.exit(main())
