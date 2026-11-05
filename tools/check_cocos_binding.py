#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""`@ro/cocos` 绑定包的门禁检查器（T7.3）。

它判四件事
----------

1. `wiring`    —— **CI 接线**：`ci.yml` 里**恰好一处**调用了这道门禁。
2. `vectors`   —— **跨端对账**：各端 runner 解出来的结果，逐条对上
   `golden/plan/vectors.json` 里的 `expect`（**Python 参考编码器**写下的契约）；
   `--report` 可给**多份** → 各端之间再**互相对账**（只比「报告 vs 期望」
   抓不到「两端一致地错」）。
   → 这是本仓最要紧的一类检查：各端各写各的解码器、各自测试全绿，
   却可能**解出不同的计划**。
3. `constants` —— **plan 布局常量四方对账**：Python 参考实现 ↔ Kotlin ↔ Swift ↔ TypeScript。
4. `package`   —— **包契约**：`package.json` 的形状 + `src/` 的「零原生桥」。

为什么分成四轮
--------------
每一轮的**失败形态完全不同**，所以诊断必须分开：

| 轮 | 失败意味着 |
|---|---|
| `wiring` | 这道门禁**根本没接进流水线** —— 门禁的价值有一半在 CI |
| `vectors` | TS 解码器与契约**对不上**（或契约本身坏了） |
| `constants` | 某一端的布局常量**漂了** |
| `package` | 包的**形状**变了（多了依赖 / 碰了原生 / 依赖 `cc`） |

⚠️ **每一轮都必须有「负向对照」** ——
   守卫「会红」不等于「该红的红、不该红的不红」。
   `tools/selftest_cocos_binding.py` 负责这件事。

输出契约
--------
退出码 0 = 通过；1 = 失败（问题写 stderr，逐条点名）。
"""

from __future__ import annotations

import argparse
import io
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

# 拒绝分支的**全集**从生成器 import —— **单一真源**，不许在这里复述一份。
sys.path.insert(0, HERE)
try:
    import gen_plan_vectors as gpv
    import tsscan
except ImportError as exc:  # pragma: no cover
    print("[FAIL] 导入 tools/gen_plan_vectors.py / tools/tsscan.py 失败：%s" % exc, file=sys.stderr)
    raise

# ---------------------------------------------------------------------------
# 各端的路径
# ---------------------------------------------------------------------------

PKG = "core/bindings/cocos"
VECTORS = "golden/plan/vectors.json"

KOTLIN_PLAN_LOADER = "core/kotlin/src/main/kotlin/com/ro/core/host/PlanLoader.kt"
#: Kotlin 的**冻结枚举**在**另一个文件**里（`PlanLoader.kt` 只有解码器）：
#: `RoTrigger` / `RoConsentMode` / `RoConditionTimeout` 的 `COUNT` 全在 `RoEnums.kt`。
#:
#: ⚠️ **不新增这条路径常量 → 那三个上界永远抽不到 → 永远没人对账**
#:    （= 门禁看起来在管这件事，其实没有 —— 本仓反复踩的形状：
#:    「补齐了但没有守卫 → 补齐是隐形的」）。
KOTLIN_RO_ENUMS = "core/kotlin/src/main/kotlin/com/ro/core/RoEnums.kt"
SWIFT_PLAN_LOADER = "core/swift/Sources/RoCoreHost/PlanLoader.swift"
TS_PLAN = PKG + "/src/plan.ts"
PY_GENERATOR = "tools/gen_plan_vectors.py"

#: Rust 端的**取值域常量**住在格式 crate 的 layout 模块里
#: （`ro-build` 与 `ro-plan-format` 共用同一份定义 → **Rust 内部没有第二份**）。
#:
#: ⚠️ **为什么 Rust 也要进这张表** ——
#:    它是**构建端 + 解码端 + 服务端**共同用的上界。
#:    它漂了 → 构建端写出设备端会拒的 plan.bin，
#:    而 Rust 自己的测试**照样全绿**（构建端和解码端用的是同一份常量，
#:    一起漂 = 一起错）→ 只有对着**规范**比才能抓到。
RUST_LAYOUT = "crates/ro-plan-format/src/layout.rs"

#: 常量的**机器可读真源**（A4 · 2026-11-05）。
#:
#: ⚠️ **为什么需要它** —— constants 轮原本只做「各端互比」：
#:    **四端同时漂成同一个错值，它抓不到**（互比的基准是「其他端」，
#:    而其他端也可能一起错）→ **没有第三方锚点**。
#:    这份文件就是那个第三方锚点：每条常量要么指向一份**机器可读**的规范字段，
#:    要么明确声明「它由冻结向量锚住」。
PLAN_CONSTANTS = "spec/plan-constants.json"

CI_WORKFLOW = ".github/workflows/ci.yml"

#: 各端 plan runner 的**单端**校验脚本（`scripts/check-plan-vectors.sh --only <端>`）。
#:
#: ⚠️ **为什么它们不能只在 `check-cocos-binding.sh` 里跑**：
#:    那道门禁在 CI 的 **typescript core** 作业里跑 —— 那个作业
#:    **既没有 JDK、也没有 Swift 工具链** → Kotlin / Swift 那两半在 CI 上永远是 SKIP。
#:    → 每一端要在**它自己的** CI 作业里跑一次自己的 runner
#:    （那两个作业正好各自有各自的工具链）。
PLAN_VECTORS_SCRIPT = "scripts/check-plan-vectors.sh"

#: 必须在 `ci.yml` 里**各恰好一处**接线的端。
PLAN_VECTORS_PHASES = ["kotlin", "swift"]


def read_text(root: str, relative: str) -> str:
    with io.open(os.path.join(root, relative), "r", encoding="utf-8") as fh:
        return fh.read()


def read_json(root: str, relative: str):
    with io.open(os.path.join(root, relative), "r", encoding="utf-8") as fh:
        return json.load(fh)


# ---------------------------------------------------------------------------
# 轮 1：CI 接线
# ---------------------------------------------------------------------------

def check_wiring(root: str) -> list[str]:
    """断言 CI 里**恰好一处**调用了 `check-cocos-binding.sh`。

    为什么是「恰好一处」而不是「至少一处」：
    · **零处** = 这道门禁**根本没接进流水线** —— 它的价值有一半在 CI；
    · **两处以上** = 同一道门禁跑两遍，白烧额度（而且两处可能跑在不同配置上）。
    """
    problems: list[str] = []
    path = os.path.join(root, CI_WORKFLOW)
    if not os.path.isfile(path):
        return ["找不到 CI 工作流文件：%s" % CI_WORKFLOW]

    text = read_text(root, CI_WORKFLOW)
    hits = [
        (i + 1, line)
        for i, line in enumerate(text.split("\n"))
        # ⚠️ **注释行不算接线** —— 否则「在注释里解释这道门禁干什么」就会被判成
        #    「接了两次」。这正是本仓踩过的形状：断言太粗 → 正常的说明文字被误报
        #    → **会误报的门禁比没有门禁更坏**。
        if "check-cocos-binding.sh" in line and not line.strip().startswith("#")
    ]
    if len(hits) == 0:
        problems.append(
            "CI 里**没有**调用 check-cocos-binding.sh —— 这道门禁没接进流水线，"
            "它的价值有一半在 CI（本地绿了也没用）"
        )
    elif len(hits) > 1:
        problems.append(
            "CI 里调用了 check-cocos-binding.sh **%d 处**（行 %s）—— "
            "应当**恰好一处**（两处 = 白烧额度，且两处可能跑在不同配置上）"
            % (len(hits), ", ".join(str(h[0]) for h in hits))
        )

    # ---- 各端 plan runner 的单端校验：每端**各恰好一处**接线 -----------------
    #
    # ⚠️ **为什么这条断言住在这里，而不是住在那两个 CI 作业里**：
    #    断言「自己被接进了 CI」的那道门禁，如果就写在**被接线的那一步里** →
    #    接线断了 → 那一步压根不跑 → 断言也不跑 → **没人发现**。
    #    → 它必须住在**另一条已经接线**的路径上（就是这里）。
    #    （这正是本仓反复踩的形状：「接线断了没人会注意到」。）
    for phase in PLAN_VECTORS_PHASES:
        needle = "%s --only %s" % (PLAN_VECTORS_SCRIPT, phase)
        phase_hits = [
            (i + 1, line)
            for i, line in enumerate(text.split("\n"))
            # ⚠️ 注释行不算接线（同上）。
            if needle in line and not line.strip().startswith("#")
        ]
        if len(phase_hits) == 0:
            problems.append(
                "CI 里**没有**调用 `%s` —— %s 端的 plan runner 在 CI 上永远不跑，"
                "「本机跑过了」在 CI 上并不成立"
                % (needle, phase)
            )
        elif len(phase_hits) > 1:
            problems.append(
                "CI 里调用了 `%s` **%d 处**（行 %s）—— 应当**恰好一处**"
                % (needle, len(phase_hits),
                   ", ".join(str(h[0]) for h in phase_hits))
            )
    return problems


# ---------------------------------------------------------------------------
# 轮 2：跨端对账（TS 解码器 ↔ 冻结契约）
# ---------------------------------------------------------------------------

def _diff_plan(expected: dict, actual: dict) -> list[str]:
    """逐字段比两份逻辑计划。"""
    problems: list[str] = []
    for key in (
        "entry_count",
        "consent_mode",
        "consent_timeout_ms",
        "on_timeout_deny",
        "init_budget_ms",
    ):
        if expected.get(key) != actual.get(key):
            problems.append(
                "plan.%s: 期望 %r，实际 %r" % (key, expected.get(key), actual.get(key))
            )
    exp_entries = expected.get("entries") or []
    act_entries = actual.get("entries") or []
    if len(exp_entries) != len(act_entries):
        problems.append(
            "plan.entries 条数: 期望 %d，实际 %d" % (len(exp_entries), len(act_entries))
        )
        return problems
    for i, (e, a) in enumerate(zip(exp_entries, act_entries)):
        for key in (
            "sdk_id",
            "adapter_id",
            "priority",
            "trigger",
            "requires_consent",
            "requires_login",
            "on_main_thread",
            "timeout_ms",
            "condition_timeout_ms",
            "on_condition_timeout",
            "deps_mask",
            "enabled",
        ):
            if e.get(key) != a.get(key):
                problems.append(
                    "plan.entries[%d].%s: 期望 %r，实际 %r"
                    % (i, key, e.get(key), a.get(key))
                )
    return problems


def check_vectors(root: str, report_paths: list[str]) -> list[str]:
    """把各端 runner 的输出与冻结 `expect` 逐条对账，并让**各端之间**互相对账。

    ⚠️ **空集合必须判红**：一份向量都没有、或 runner 一条都没产出，
    都与「全部通过」在结果上长得一模一样。

    ⚠️ **多份报告时的语义**（`--report` 可给多个）：
    1. **每份报告各自**与冻结 `expect` 对账 —— 这条语义**不变**；
    2. **各份报告之间**再逐条互比（`_cross_check_reports`）——
       「各端各写各的解码器、各自测试全绿，却解出不同的计划」正是本仓
       反复踩的形状，只比「报告 vs 期望」抓不到「两端一致地错」。
    """
    problems: list[str] = []
    doc = read_json(root, VECTORS)
    vectors = doc.get("vectors") or []
    if not vectors:
        return ["%s 里一条向量都没有（空集合必须判红）" % VECTORS]

    if not report_paths:
        return ["vectors 轮需要至少一份 runner 报告（--report <输出文件>）"]

    reports: dict[str, dict] = {}
    for report_path in report_paths:
        reported, line_count, report_problems = _read_report(report_path)
        reports[report_path] = reported
        problems.extend("%s：%s" % (report_path, p) for p in report_problems)
        if line_count is not None and line_count != len(vectors):
            problems.append(
                "%s：runner 产出了 %d 条，向量文件里有 %d 条（数量对不上 —— "
                "要么漏了向量，要么多产了行）" % (report_path, line_count, len(vectors))
            )

    # ---- 每份报告各自与冻结 expect 对账（既有语义不变）--------------------
    for report_path, reported in reports.items():
        compare_problems, covered_branches = _compare_with_expect(vectors, reported)
        problems.extend("%s：%s" % (report_path, p) for p in compare_problems)

        # ---- 拒绝分支覆盖：22 条**每一条**都要被覆盖过 --------------------
        for branch in gpv.REJECTION_BRANCHES:
            if branch not in covered_branches:
                problems.append(
                    "%s：拒绝分支「%s」没有向量覆盖（这一族根本没被验证过 —— "
                    "「没被跑过的代码路径」是盲区）" % (report_path, branch)
                )

    # ---- 各端之间互相对账 ------------------------------------------------
    problems.extend(_cross_check_reports(reports))
    return problems


def _read_report(report_path: str):
    """读一份 runner 报告。

    @return (按向量 id 索引的 result, 产出的行数, 问题清单)
    """
    problems: list[str] = []
    reported: dict = {}
    if not os.path.isfile(report_path):
        return reported, None, [
            "找不到 runner 的输出文件：%s（runner 没跑起来 / 没产出）" % report_path
        ]

    with io.open(report_path, "r", encoding="utf-8") as fh:
        raw_lines = [line for line in fh.read().split("\n") if line.strip()]
    if not raw_lines:
        return reported, 0, [
            "runner 的输出是空的（空集合必须判红 —— 「产出 0 条」和「全部通过」长得一样）"
        ]

    for lineno, line in enumerate(raw_lines, 1):
        try:
            obj = json.loads(line)
        except ValueError as exc:
            problems.append("runner 输出的第 %d 行不是合法 JSON：%s" % (lineno, exc))
            continue
        vid = obj.get("id")
        if not isinstance(vid, str):
            problems.append("runner 输出的第 %d 行没有 id" % lineno)
            continue
        if vid in reported:
            problems.append("runner 输出了重复的向量 id：%s" % vid)
        reported[vid] = obj.get("result")
    return reported, len(raw_lines), problems


def _compare_with_expect(vectors: list, reported: dict):
    """把一份报告逐条对上冻结 `expect`。

    @return (问题清单, 该报告覆盖到的拒绝分支集合)
    """
    problems: list[str] = []
    covered_branches = set()
    for vector in vectors:
        vid = vector.get("id")
        expect = vector.get("expect") or {}
        if vid not in reported:
            problems.append("runner 没有产出向量 %s" % vid)
            continue
        result = reported[vid]
        if not isinstance(result, dict):
            problems.append("%s：runner 产出的 result 不是对象" % vid)
            continue

        kind = expect.get("kind")
        if result.get("kind") != kind:
            extra = ""
            if result.get("kind") == "rejected":
                extra = "（理由：%s）" % result.get("reason")
            problems.append(
                "%s：期望 kind=%s，实际 kind=%s%s" % (vid, kind, result.get("kind"), extra)
            )
            continue

        if kind == "rejected":
            branch = expect.get("branch")
            if branch:
                covered_branches.add(branch)
            keyword = expect.get("reason_contains") or ""
            reason = result.get("reason") or ""
            if keyword not in reason:
                problems.append(
                    "%s：拒绝理由不含关键词「%s」——实际理由：%s" % (vid, keyword, reason)
                )
            continue

        problems.extend(
            "%s：%s" % (vid, p) for p in _diff_plan(expect.get("plan") or {},
                                                    result.get("plan") or {})
        )
        if expect.get("adapter_ids") != result.get("adapter_ids"):
            problems.append(
                "%s：adapter_ids 期望 %r，实际 %r"
                % (vid, expect.get("adapter_ids"), result.get("adapter_ids"))
            )
        if expect.get("plan_id") != result.get("plan_id"):
            problems.append(
                "%s：plan_id 期望 %r，实际 %r"
                % (vid, expect.get("plan_id"), result.get("plan_id"))
            )
        if expect.get("static_hash") != result.get("static_hash"):
            problems.append(
                "%s：static_hash 期望 %r，实际 %r"
                % (vid, expect.get("static_hash"), result.get("static_hash"))
            )
    return problems, covered_branches


def _cross_check_reports(reports: dict) -> list[str]:
    """**各端 runner 的报告之间**逐条互比。

    ⚠️ **为什么不能只比「报告 vs 期望」**：
    各端各写各的解码器、各自测试全绿，却可能**解出不同的计划** ——
    而只要两端解出的东西**一致**，它们就都过不了「对期望」这一关。
    → 「两端一致地错」只有靠**端与端互比**才抓得到。

    ⚠️ **`reason` 的全文不比**：契约 §4 写明「`reason` 的全文不是契约 ——
    各端自己的措辞不同」→ 这里只断言它**非空**。
    """
    problems: list[str] = []
    paths = list(reports.keys())
    if len(paths) < 2:
        return problems
    for i in range(len(paths)):
        for j in range(i + 1, len(paths)):
            a_path, b_path = paths[i], paths[j]
            a, b = reports[a_path], reports[b_path]
            if not a or not b:
                # 一侧报告整个读不出来 → 「与期望对账」那一轮已经报过问题，
                # 这里不再刷屏（否则每一条向量都会重复报一遍）。
                continue
            for vid in sorted(set(a) | set(b)):
                if vid not in a:
                    problems.append(
                        "%s 与 %s：向量 %s 只在后者产出（前者少了一条）" % (a_path, b_path, vid)
                    )
                    continue
                if vid not in b:
                    problems.append(
                        "%s 与 %s：向量 %s 只在前者产出（后者少了一条）" % (a_path, b_path, vid)
                    )
                    continue
                ra, rb = a[vid], b[vid]
                if not isinstance(ra, dict) or not isinstance(rb, dict):
                    continue
                ka, kb = ra.get("kind"), rb.get("kind")
                if ka != kb:
                    problems.append(
                        "%s 与 %s：向量 %s 的 kind 不一致（%s=%s，%s=%s）"
                        % (a_path, b_path, vid, a_path, ka, b_path, kb)
                    )
                    continue
                if ka != "loaded":
                    # ⚠️ reason 的**措辞**各端不同（契约 §4）→ 只断言它非空。
                    for path, result in ((a_path, ra), (b_path, rb)):
                        if not (result.get("reason") or ""):
                            problems.append(
                                "%s 与 %s：向量 %s 在 %s 侧的拒绝理由是空的"
                                % (a_path, b_path, vid, path)
                            )
                    continue
                for key in ("adapter_ids", "plan_id", "static_hash"):
                    va, vb = ra.get(key), rb.get(key)
                    if va != vb:
                        problems.append(
                            "%s 与 %s：向量 %s 的 %s 不一致（%r vs %r）"
                            % (a_path, b_path, vid, key, va, vb)
                        )
                diff = _diff_plan(ra.get("plan") or {}, rb.get("plan") or {})
                problems.extend(
                    "%s 与 %s：向量 %s 的 %s" % (a_path, b_path, vid, p) for p in diff
                )
    return problems


# ---------------------------------------------------------------------------
# 轮 3：plan 布局常量四方对账
# ---------------------------------------------------------------------------
#
# ⚠️ **「四端都有这个常量」不是假设，是被断言的事实** ——
#    某一端把常量改名 / 改成内联推导 / 删了 → 这里当场报红并点名哪一端缺了。
#
# ⚠️ Swift 端有两条常量**没有单独声明**（`staticHeaderSize` / `entrySize` /
#    `overrideSize` 是**内联推导**的）→ 那一格写 `None`，
#    表示「该端不单独声明这个常量」。**不许**假装它有。

_NUM = r"(0[xX][0-9a-fA-F]+|\d+|0[bB][01]+)"

#: Kotlin 源码里「可以整体跳过的一段」：**注释**或普通代码。
#:
#: ⚠️ 只在「从 `object X {` 扫到它自己的 `const val COUNT`」这条路上用 ——
#:    目的只有一个：**注释里的 `}` 不许截断扫描**（否则会误报「抽不到」）。
_KT_TOKEN = r"(?://[^\n]*|/\*[\s\S]*?\*/|[^{}]|\{[^}]*\})"


def _kt_const(name: str) -> str:
    """Kotlin 的 `const val <name> = N`（`private` 可选）—— **行首锚定**。

    ⚠️ **行首锚定**是为了「被注释掉的声明」不算声明：
       `// const val MAX_SDK_ID = 31` 这种行**不许**被当成真声明
       （否则「加一段无害注释」就会让门禁误报 —— 会误报的门禁比没有门禁更坏）。
    """
    return r"^[ \t]*(?:private\s+)?const\s+val\s+%s\s*=\s*(%s)\s*$" % (name, _NUM)


def _ts_const(name: str, exported: bool = True) -> str:
    """TypeScript 的 `const <name> = N;`（`export` 可选）—— **行首锚定**。

    ⚠️ 同 `_kt_const`：行首锚定 → 被注释掉的声明不算声明。
    """
    prefix = r"^export\s+" if exported else r"^"
    return prefix + r"const\s+%s\s*=\s*(%s)\s*;" % (name, _NUM)


def _swift_const(name: str, typed: bool = False) -> str:
    """Swift 的 `public static let <name> = N`（或 `public static let <name>: UInt32 = N`）。

    ⚠️ **行首锚定**（同 `_kt_const` / `_ts_const`）：被注释掉的声明不算声明。
    ⚠️ **类型标注是可选的**（`typed=True` 时要求 `: UInt32`）——
       Swift 端有的常量带类型、有的不带（`staticHeaderSize = 40` 不带，
       `maxSdkId: UInt32 = 31` 带）→ 两种都要能抽到。
    """
    suffix = r":\s*UInt32" if typed else r""
    return r"^[ \t]*public\s+static\s+let\s+%s%s\s*=\s*(%s)\s*$" % (name, suffix, _NUM)


def _rust_const(name: str) -> str:
    """Rust 的 `pub const <name>: u32 = N;` —— **行首锚定**。

    ⚠️ 与 `_kt_const` / `_ts_const` 同理：行首锚定 → 被注释掉的声明不算声明。
    ⚠️ 数字允许带下划线（Rust 的惯例：`2_147_483_647`）→
       抽出来的原文带下划线，由 `_parse_int` 统一剥掉再比。
    """
    return r"^[ \t]*pub\s+const\s+%s\s*:\s*u32\s*=\s*([0-9_]+)\s*;" % (name)


def _kt_enum_count(object_name: str) -> str:
    """Kotlin 里 `object <object_name> { … const val COUNT = N }` 的那个 `N`。

    ⚠️ **必须限定在那个 `object` 里面** ——
       `RoEnums.kt` 里**好几个** `object` 各自有一个 `const val COUNT`
       （`RoReason`=12 / `RoTrigger`=4 / `RoConsentMode`=3 / `RoConditionTimeout`=2 …）
       → 不限定就是**静默地抽错那个**（抽到的还是个数 → 比对照样「绿」）。
    ⚠️ **扫描时按注释整体跳过** ——
       注释里若出现 `}`，不跳过就会**截断扫描** → 抽不到 → **误报**。
    """
    return (
        r"^[ \t]*object\s+%s\s*\{(?:%s)*?const\s+val\s+COUNT\s*=\s*(%s)"
        % (object_name, _KT_TOKEN, _NUM)
    )


CONSTANT_SPECS = [
    {
        "name": "format_version",
        "ends": {
            "python": (PY_GENERATOR, r"^FORMAT_VERSION\s*=\s*(%s)\s*$" % _NUM),
            "kotlin": (KOTLIN_PLAN_LOADER, r"const val FORMAT_VERSION\s*=\s*(%s)\s*$" % _NUM),
            "swift": (SWIFT_PLAN_LOADER, r"supportedFormatVersion:\s*UInt16\s*=\s*(%s)\s*$" % _NUM),
            "typescript": (TS_PLAN, r"^export const PLAN_FORMAT_VERSION\s*=\s*(%s)\s*;" % _NUM),
        },
    },
    {
        "name": "core_abi_version",
        "ends": {
            "python": (PY_GENERATOR, r"^CORE_ABI_VERSION\s*=\s*(%s)\s*$" % _NUM),
            "kotlin": (KOTLIN_PLAN_LOADER, r"const val CORE_ABI_VERSION\s*=\s*(%s)\s*$" % _NUM),
            "swift": (SWIFT_PLAN_LOADER, r"supportedCoreAbiVersion:\s*UInt16\s*=\s*(%s)\s*$" % _NUM),
            "typescript": (TS_PLAN, r"^export const PLAN_CORE_ABI_VERSION\s*=\s*(%s)\s*;" % _NUM),
        },
    },
    {
        "name": "header_size",
        "ends": {
            "python": (PY_GENERATOR, r"^HEADER_SIZE\s*=\s*(%s)\s*$" % _NUM),
            "kotlin": (KOTLIN_PLAN_LOADER, r"const val HEADER_SIZE\s*=\s*(%s)\s*$" % _NUM),
            "swift": (SWIFT_PLAN_LOADER, r"public static let headerSize\s*=\s*(%s)\s*$" % _NUM),
            "typescript": (TS_PLAN, r"^export const PLAN_HEADER_SIZE\s*=\s*(%s)\s*;" % _NUM),
        },
    },
    {
        "name": "static_header_size",
        "ends": {
            "python": (PY_GENERATOR, r"^STATIC_HEADER_SIZE\s*=\s*(%s)\s*$" % _NUM),
            "kotlin": (KOTLIN_PLAN_LOADER, r"const val STATIC_HEADER_SIZE\s*=\s*(%s)\s*$" % _NUM),
            "swift": (SWIFT_PLAN_LOADER, _swift_const("staticHeaderSize")),
            "typescript": (TS_PLAN, r"^export const PLAN_STATIC_HEADER_SIZE\s*=\s*(%s)\s*;" % _NUM),
        },
    },
    {
        "name": "entry_size",
        "ends": {
            "python": (PY_GENERATOR, r"^ENTRY_SIZE\s*=\s*(%s)\s*$" % _NUM),
            "kotlin": (KOTLIN_PLAN_LOADER, r"const val ENTRY_SIZE\s*=\s*(%s)\s*$" % _NUM),
            "swift": (SWIFT_PLAN_LOADER, _swift_const("entrySize")),
            "typescript": (TS_PLAN, r"^export const PLAN_ENTRY_SIZE\s*=\s*(%s)\s*;" % _NUM),
        },
    },
    {
        "name": "override_size",
        "ends": {
            "python": (PY_GENERATOR, r"^OVERRIDE_SIZE\s*=\s*(%s)\s*$" % _NUM),
            "kotlin": (KOTLIN_PLAN_LOADER, r"const val OVERRIDE_SIZE\s*=\s*(%s)\s*$" % _NUM),
            "swift": (SWIFT_PLAN_LOADER, _swift_const("overrideSize")),
            "typescript": (TS_PLAN, r"^export const PLAN_OVERRIDE_SIZE\s*=\s*(%s)\s*;" % _NUM),
        },
    },
    {
        "name": "max_entries",
        "ends": {
            "python": (PY_GENERATOR, r"^MAX_ENTRIES\s*=\s*(%s)\s*$" % _NUM),
            "kotlin": (KOTLIN_PLAN_LOADER, r"const val MAX_ENTRIES\s*=\s*(%s)\s*$" % _NUM),
            "swift": (SWIFT_PLAN_LOADER, r"public static let maxEntries\s*=\s*(%s)\s*$" % _NUM),
            "typescript": (TS_PLAN, r"^export const PLAN_MAX_ENTRIES\s*=\s*(%s)\s*;" % _NUM),
        },
    },
    # ---- 取值域上界与合法位（决定「放行还是拒绝」的那批）--------------------
    #
    # ⚠️ **为什么这些也必须对账** ——
    #    `spec/plan-layout.md` §3.2 里的**取值域**（`sdk_id ∈ [0,31]`、
    #    `adapter_id ∈ [0,31]`、`trigger ∈ {0..3}`、`consent_mode ∈ {0..2}`、
    #    `on_condition_timeout ∈ {0..1}`、`requires_mask` / `field_mask` 的合法位）
    #    就是**解码器放行 / 拒绝的分界线**。
    #    一端把上界从 31 改成 30 → 同一份 plan.bin **一端放行、一端拒绝**，
    #    而「各端各写各的解码器、各自测试全绿」**根本发现不了**。
    #    → 每一条取值域都必须在本表里，否则它就是**隐形**的。
    #
    # ⚠️ **某端不声明这个常量 → 那一格写 `None`**（语义：「该端不单独声明」）
    #    → **不许**假装它有（假装 = 门禁在检查一个不存在的东西 = 假绿）。
    #
    # ⚠️ **Swift 那几格原先是 `None`，2026-11-04 补上了** ——
    #    Swift 的 `PlanLoader` 已按 Kotlin 口径补齐 6 项取值域校验
    #    （`sdk_id` / `adapter_id` / `trigger` / `consent_mode` /
    #    `on_condition_timeout` / `requires_mask` 未知位）→
    #    它**必须**有一份显式常量：那些校验的边界若是**内联数字**，
    #    改了没人知道、门禁也管不着（而它们就是「放行还是拒绝」的分界线）。
    #    · `magic`：Swift 端写成**字节数组** `[0x52, 0x4F, 0x50, 0x4C]`
    #      → 正则**抽不出字符串** → 仍是 `None`（**不许**为了它去改 Swift 源码）。
    #    · 三个枚举上界与 `requires_mask` 合法位：**Python 端仍不声明**
    #      （它是**编码器**，不做这些校验）→ 那一格仍是 `None`。
    {
        "name": "max_sdk_id",
        "ends": {
            "python": (PY_GENERATOR, r"^MAX_SDK_ID\s*=\s*(%s)\s*$" % _NUM),
            "kotlin": (KOTLIN_PLAN_LOADER, _kt_const("MAX_SDK_ID")),
            "swift": (SWIFT_PLAN_LOADER, _swift_const("maxSdkId", typed=True)),
            "typescript": (TS_PLAN, _ts_const("PLAN_MAX_SDK_ID")),
        },
    },
    {
        "name": "max_adapter_id",
        "ends": {
            "python": (PY_GENERATOR, r"^MAX_ADAPTER_ID\s*=\s*(%s)\s*$" % _NUM),
            "kotlin": (KOTLIN_PLAN_LOADER, _kt_const("MAX_ADAPTER_ID")),
            "swift": (SWIFT_PLAN_LOADER, _swift_const("maxAdapterId", typed=True)),
            "typescript": (TS_PLAN, _ts_const("PLAN_MAX_ADAPTER_ID")),
        },
    },
    {
        "name": "requires_mask_allowed",
        "ends": {
            "python": None,
            "kotlin": (KOTLIN_PLAN_LOADER, _kt_const("REQUIRES_MASK_ALLOWED")),
            "swift": (SWIFT_PLAN_LOADER, _swift_const("requiresMaskAllowed", typed=True)),
            "typescript": (TS_PLAN, _ts_const("REQUIRES_MASK_ALLOWED", exported=False)),
        },
    },
    {
        "name": "field_mask_allowed",
        "ends": {
            "python": (PY_GENERATOR, r"^FIELD_MASK_ALLOWED\s*=\s*(%s)\s*$" % _NUM),
            "kotlin": (KOTLIN_PLAN_LOADER, _kt_const("FIELD_MASK_ALLOWED")),
            "swift": (SWIFT_PLAN_LOADER,
                      r"^[ \t]*public\s+static\s+let\s+dynamicAllowedFieldMask:\s*UInt32\s*=\s*(%s)\s*$"
                      % _NUM),
            "typescript": (TS_PLAN, _ts_const("FIELD_MASK_ALLOWED", exported=False)),
        },
    },
    {
        "name": "trigger_count",
        "ends": {
            "python": None,
            "kotlin": (KOTLIN_RO_ENUMS, _kt_enum_count("RoTrigger")),
            "swift": (SWIFT_PLAN_LOADER, _swift_const("triggerCount", typed=True)),
            "typescript": (TS_PLAN, _ts_const("TRIGGER_COUNT", exported=False)),
        },
    },
    {
        "name": "consent_mode_count",
        "ends": {
            "python": None,
            "kotlin": (KOTLIN_RO_ENUMS, _kt_enum_count("RoConsentMode")),
            "swift": (SWIFT_PLAN_LOADER, _swift_const("consentModeCount", typed=True)),
            "typescript": (TS_PLAN, _ts_const("CONSENT_MODE_COUNT", exported=False)),
        },
    },
    {
        "name": "on_condition_timeout_count",
        "ends": {
            "python": None,
            "kotlin": (KOTLIN_RO_ENUMS, _kt_enum_count("RoConditionTimeout")),
            "swift": (SWIFT_PLAN_LOADER, _swift_const("conditionTimeoutCount", typed=True)),
            "typescript": (TS_PLAN, _ts_const("CONDITION_TIMEOUT_COUNT", exported=False)),
        },
    },
    {
        # ⚠️ `magic` 是**字符串**常量（不是整数）→ 用 `kind="str"` 走字符串比对。
        #    Python 侧写成 `b"ROPL"`（字节串字面量），Kotlin / TS 侧是 `"ROPL"`。
        "name": "magic",
        "kind": "str",
        "ends": {
            "python": (PY_GENERATOR, r"^MAGIC\s*=\s*b?[\"']([^\"']*)[\"']\s*$"),
            "kotlin": (KOTLIN_PLAN_LOADER,
                       r"^[ \t]*(?:private\s+)?const\s+val\s+MAGIC\s*=\s*\"([^\"]*)\"\s*$"),
            "swift": None,
            "typescript": (TS_PLAN, r"^export\s+const\s+PLAN_MAGIC\s*=\s*\"([^\"]*)\"\s*;"),
        },
    },
    # ---- 2026-11-05 新增：取值域上界的两个具名常量 --------------------------
    #
    # ⚠️ **为什么这两个必须进表** ——
    #    它们是「**放行还是拒绝**」的分界线（`priority` 0–999、毫秒字段 2^31−1）。
    #    一端把上界写成别的数 → 同一份 plan.bin **一端放行、一端拒绝**，
    #    而「各端各写各的、各自测试全绿」**根本发现不了**。
    #
    # ⚠️ **它们是本仓第一批「有第三方锚点」的常量** ——
    #    `spec/plan-constants.json` 里登记了它们的真源
    #    （`orchestrator.schema.json` 的 `priority.maximum` 与那 4 处 ms 的 `maximum`）
    #    → **四端一起漂成同一个错值也会被抓到**（以前抓不到）。
    {
        "name": "priority_max",
        "ends": {
            "python": (PY_GENERATOR, r"^PRIORITY_MAX\s*=\s*(%s)\s*$" % _NUM),
            "kotlin": (KOTLIN_PLAN_LOADER, _kt_const("PRIORITY_MAX")),
            "swift": (SWIFT_PLAN_LOADER, _swift_const("priorityMax", typed=True)),
            "typescript": (TS_PLAN, _ts_const("PLAN_PRIORITY_MAX")),
            "rust": (RUST_LAYOUT, _rust_const("PRIORITY_MAX")),
        },
    },
    {
        "name": "ms_max",
        "ends": {
            "python": (PY_GENERATOR, r"^MS_MAX\s*=\s*(%s)\s*$" % _NUM),
            "kotlin": (KOTLIN_PLAN_LOADER, _kt_const("MS_MAX")),
            "swift": (SWIFT_PLAN_LOADER, _swift_const("msMax", typed=True)),
            "typescript": (TS_PLAN, _ts_const("PLAN_MS_MAX")),
            "rust": (RUST_LAYOUT, _rust_const("MS_MAX")),
        },
    },
    # ---- 2026-11-05 新增：`deps_mask` 的上界 --------------------------------
    #
    # ⚠️ **为什么它必须进表** ——
    #    它和毫秒类字段是**同一个病**（Kotlin 用**有符号 `Int`** 承载
    #    `deps_mask` → bit31 置位时读成负数、另两端读成正数），
    #    而且它落在 **Core 的依赖判定**上 → 符号扩展 → 依赖永远不满足
    #    → **那个 SDK 永远不初始化**。
    #    → 上界 2^31−1 ⇒ **bit31 必须为 0**（真源：spec/plan-layout.md §3.3.6）。
    #
    # ⚠️ **它没有「机器可读的规范位置」** ——
    #    配置里是 `dependsOn` 数组，不是位掩码 → 真源表里用 `anchored_by`
    #    （冻结向量 p042 / p043）锚住，而不是 `sources`（JSON 指针）。
    {
        "name": "deps_mask_max",
        "ends": {
            "python": (PY_GENERATOR, r"^DEPS_MASK_MAX\s*=\s*(%s)\s*$" % _NUM),
            "kotlin": (KOTLIN_PLAN_LOADER, _kt_const("DEPS_MASK_MAX")),
            "swift": (SWIFT_PLAN_LOADER, _swift_const("depsMaskMax", typed=True)),
            "typescript": (TS_PLAN, _ts_const("PLAN_DEPS_MASK_MAX")),
            "rust": (RUST_LAYOUT, _rust_const("DEPS_MASK_MAX")),
        },
    },
]


def _parse_int(raw: str) -> int:
    # ⚠️ **先剥下划线** —— Rust 的数字惯例是 `2_147_483_647`，
    #    而 `int("2_147_483_647", 0)` 会直接抛 ValueError
    #    （带 base 的解析不接受下划线）→ 门禁会**自己崩掉**而不是报红。
    return int(raw.replace("_", ""), 0)


def _parse_value(raw: str, kind: str):
    """把抽到的原始文本转成**可比较**的值。

    ⚠️ `kind` 决定怎么比 —— `magic` 是**字符串**（`"ROPL"`），其余是**整数**。
       拿 `int()` 去比字符串会当场炸 → 所以这里分流，
       而不是「统一当成整数」（统一不了：那一格是字符串）。
    """
    if kind == "str":
        return raw
    return _parse_int(raw)


def _extract(root: str, relative: str, pattern: str):
    text = read_text(root, relative)
    m = re.search(pattern, text, re.MULTILINE)
    if m is None:
        return None
    return m.group(1)


def _resolve_ref(doc, node):
    """把 `{"$ref": "#/..."}` 解析成它指向的值（**只支持本地引用**）。

    ⚠️ **为什么必须解析 `$ref`**：`orchestrator.schema.json` 里
    `sdks.items` 是 `$ref` 到 `$defs/sdkEntry` → 不解析就取不到
    `priority.maximum` 那个字段 → 那一轮会**静默地什么都验不到**。
    """
    depth = 0
    while isinstance(node, dict) and "$ref" in node:
        ref = node["$ref"]
        if not isinstance(ref, str) or not ref.startswith("#/"):
            raise ValueError("只支持本地 $ref，实际是 %r" % (ref,))
        cur = doc
        for raw in ref[2:].split("/"):
            part = raw.replace("~1", "/").replace("~0", "~")
            if not isinstance(cur, dict) or part not in cur:
                raise KeyError(ref)
            cur = cur[part]
        node = cur
        depth += 1
        if depth > 10:
            raise ValueError("$ref 嵌套过深：%r" % ref)
    return node


def _resolve_pointer(doc, pointer: str):
    """按 JSON Pointer（RFC 6901）取值，途中解析本地 `$ref`。"""
    if not pointer.startswith("/"):
        raise ValueError("JSON Pointer 必须以 '/' 开头：%r" % pointer)
    cur = doc
    for raw in pointer.split("/")[1:]:
        part = raw.replace("~1", "/").replace("~0", "~")
        cur = _resolve_ref(doc, cur)
        if not isinstance(cur, dict) or part not in cur:
            raise KeyError(pointer)
        cur = cur[part]
    return _resolve_ref(doc, cur)


def load_constant_registry(root: str):
    """读 `spec/plan-constants.json`（常量的机器可读真源）。"""
    path = os.path.join(root, PLAN_CONSTANTS)
    if not os.path.isfile(path):
        raise FileNotFoundError(path)
    with io.open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def check_constant_sources(root: str) -> list[str]:
    """常量的**机器可读真源**对账（A4）。

    ⚠️ **为什么需要这一轮** ——
    constants 轮原本只做「各端互比」：**四端同时漂成同一个错值，它抓不到**
    （互比的基准是「其他端」，而其他端也可能一起错 → 没有第三方锚点）。
    这一轮补上那个锚点：

    - `sources` → 指向一份**机器可读**的规范字段，**每一个**都必须解析出
      与登记值相同的值（多列几处 = 这几处必须相等，例如毫秒字段的四处 `maximum`）；
    - `anchored_by` → 指向一份**会因值漂移而报红**的冻结产物（改了它 → 向量轮报红）。

    **二者必居其一**：两头都不占 = **死条目**（门禁扫不到它 → 永远不会红）。
    """
    problems: list[str] = []
    try:
        registry = load_constant_registry(root)
    except FileNotFoundError:
        return ["找不到常量的机器可读真源：%s" % PLAN_CONSTANTS]
    except ValueError as exc:
        return ["%s 不是合法 JSON：%s" % (PLAN_CONSTANTS, exc)]

    entries = registry.get("constants")
    if not entries:
        # 空集合必须判红 —— 一条都没有 = 那一轮**什么都没检查**。
        return ["%s 里一条常量都没有（空集合必须判红）" % PLAN_CONSTANTS]

    by_name = {}
    for entry in entries:
        name = entry.get("name")
        if not name:
            problems.append("%s 里有条目没有 name" % PLAN_CONSTANTS)
            continue
        if name in by_name:
            problems.append("%s 里常量 %r 出现了两次" % (PLAN_CONSTANTS, name))
            continue
        by_name[name] = entry

    # ---- 注册表与 constants 表必须**集合相等** ------------------------------
    spec_names = set(spec["name"] for spec in CONSTANT_SPECS)
    reg_names = set(by_name)
    for name in sorted(spec_names - reg_names):
        problems.append("常量 %r 在 constants 表里，但**没有**登记进 %s"
                        % (name, PLAN_CONSTANTS))
    for name in sorted(reg_names - spec_names):
        problems.append("常量 %r 登记在 %s 里，但 constants 表里**没有**它"
                        % (name, PLAN_CONSTANTS))

    # ---- 每条：sources 与 anchored_by **必居其一** --------------------------
    for name in sorted(reg_names):
        entry = by_name[name]
        sources = entry.get("sources")
        anchored = entry.get("anchored_by")
        if sources and anchored:
            problems.append("常量 %r 同时有 sources 与 anchored_by —— 口径歧义" % name)
            continue
        if not sources and not anchored:
            problems.append("常量 %r 既没有 sources 也没有 anchored_by —— "
                            "**死条目**（门禁扫不到它 = 永远不会红）" % name)
            continue
        if anchored:
            if not os.path.isfile(os.path.join(root, anchored)):
                problems.append("常量 %r 的 anchored_by 指向的文件不存在：%s"
                                % (name, anchored))
            continue
        value = entry.get("value")
        for src in sources:
            rel = src.get("file")
            pointer = src.get("pointer")
            if not rel or not pointer:
                problems.append("常量 %r 的 source 缺 file 或 pointer：%r" % (name, src))
                continue
            path = os.path.join(root, rel)
            if not os.path.isfile(path):
                problems.append("常量 %r 的 source 文件不存在：%s" % (name, rel))
                continue
            try:
                with io.open(path, "r", encoding="utf-8") as fh:
                    doc = json.load(fh)
                got = _resolve_pointer(doc, pointer)
            except (KeyError, ValueError) as exc:
                problems.append("常量 %r 的 source 解析失败：%s%s —— %s"
                                % (name, rel, pointer, exc))
                continue
            if src.get("count"):
                if not isinstance(got, list):
                    problems.append("常量 %r 的 source 标了 count，但取到的不是数组：%s%s"
                                    % (name, rel, pointer))
                    continue
                got = len(got)
            if isinstance(got, bool):
                got = int(got)
            if isinstance(got, (int, float)) and "add" in src:
                got = got + int(src["add"])
            if got != value:
                problems.append("常量 %r 的真源对不上：%s%s 解析出 %r，登记的是 %r"
                                % (name, rel, pointer, got, value))
    return problems


def check_constants(root: str) -> list[str]:
    """plan 布局常量四方对账（**布局常量 + 取值域上界**）+ **对机器可读真源对账**。

    ⚠️ 某端**不声明**这个常量（那一格是 `None`）→ 该端**不参与**比对，
       但**不许**把它算成「抽不到」（「不声明」与「改名了」是两回事）。

    ⚠️ **比的是「真源表的值」，不是「其他端的值」** ——
       原来的写法是「各端彼此相等即可」→ **四端同时漂成同一个错值时它抓不到**
       （互比的基准是「其他端」，而其他端也可能一起错）。
       现在每一端都必须等于 `spec/plan-constants.json` 登记的值，
       而那份登记**自己**又要对得上它指向的机器可读规范字段
       （`check_constant_sources` 那一轮）→ **这才有第三方锚点**。
    """
    problems: list[str] = []
    problems.extend(check_constant_sources(root))
    try:
        registry = load_constant_registry(root)
    except (FileNotFoundError, ValueError):
        registry = {"constants": []}
    truth = {}
    for entry in registry.get("constants") or []:
        name = entry.get("name")
        if name and "value" in entry:
            truth[name] = entry

    for spec in CONSTANT_SPECS:
        name = spec["name"]
        kind = spec.get("kind", "int")
        values = {}
        for end, spec_end in spec["ends"].items():
            if spec_end is None:
                continue
            relative, pattern = spec_end
            path = os.path.join(root, relative)
            if not os.path.isfile(path):
                problems.append("%s：找不到 %s 端的文件 %s" % (name, end, relative))
                continue
            raw = _extract(root, relative, pattern)
            if raw is None:
                problems.append(
                    "%s：在 %s 里**找不到**这个常量（%s）—— "
                    "要么它被改名了，要么被内联推导了（后者 = 该端不再显式声明它）"
                    % (name, end, relative)
                )
                continue
            values[end] = _parse_value(raw, kind)

        expected = truth.get(name)
        if expected is None:
            problems.append("常量 %s 没有登记进真源表（%s）—— "
                            "没有真源 = 这一条只是在「各端之间比谁都一样」"
                            % (name, PLAN_CONSTANTS))
            continue
        if expected.get("kind", "int") != kind:
            problems.append("常量 %s 的 kind 在 constants 表是 %r、真源表是 %r"
                            % (name, kind, expected.get("kind", "int")))
        want = expected.get("value")

        # ---- 各端彼此一致（保留原有的诊断信息）-----------------------------
        if len(values) >= 2:
            distinct = set(values.values())
            if len(distinct) > 1:
                detail = "，".join("%s=%s" % (k, v) for k, v in sorted(values.items()))
                problems.append(
                    "常量 %s 各端不一致：%s —— "
                    "plan.bin 的布局是**一份**契约（spec/plan-layout.md），"
                    "某一端漂了就解出不同的计划" % (name, detail)
                )

        # ---- 每一端都必须等于**真源表**的值（这才是第三方锚点）-------------
        for end, val in sorted(values.items()):
            if val != want:
                problems.append(
                    "常量 %s 在 %s 端是 %r，真源是 %r —— "
                    "各端互比**抓不到**这种情况（大家一起错就是绿的），"
                    "所以这里必须对着真源比" % (name, end, val, want)
                )
    return problems


# ---------------------------------------------------------------------------
# 轮 4：包契约 + 零原生桥
# ---------------------------------------------------------------------------

def _strip_ts_comments(text: str) -> str:
    """剥掉 TS 的行注释与块注释（保留字符串字面量里的内容）。

    ⚠️ **实现搬到了 `tools/tsscan.py`** —— 「怎么把 TS 源码变成可扫描的文本」
    这类判定**必须只定义一次**（定义两次 = 两份真源 = 迟早漂，
    而漂的方向通常是「以为都守住了，其实有一条没扫到」）。
    这里保留一个薄壳，只为不改动下面所有调用点。
    """
    return tsscan.strip_ts_comments(text)


#: `src/` 里**绝对不许**出现的东西（全部是「H5 场景零原生桥」的破口）。
FORBIDDEN_IN_SRC = [
    (re.compile(r"""from\s+["']node:"""), "import 了 Node 内置模块 `node:*`"),
    (re.compile(r"""import\s+["']node:"""), "import 了 Node 内置模块 `node:*`"),
    (re.compile(r"\brequire\s*\("), "用了 CommonJS 的 `require(`（ESM 里没有它）"),
    (re.compile(r"""from\s+["']cc["']"""), "import 了 Cocos 的 `cc` 模块"),
    (re.compile(r"""import\s+["']cc["']"""), "import 了 Cocos 的 `cc` 模块"),
    (re.compile(r"\bprocess\."), "用了 `process.*`（Node 全局，浏览器里没有）"),
    (re.compile(r"\b__dirname\b|\b__filename\b"), "用了 `__dirname` / `__filename`（Node 全局）"),
]


def check_package(root: str) -> list[str]:
    """包契约 + 「零原生桥」静态扫描。"""
    problems: list[str] = []

    pkg_path = os.path.join(root, PKG, "package.json")
    if not os.path.isfile(pkg_path):
        return ["找不到包清单：%s/package.json" % PKG]
    pkg = read_json(root, PKG + "/package.json")

    if pkg.get("name") != "@ro/cocos":
        problems.append("包名是 %r，应当是 '@ro/cocos'" % pkg.get("name"))
    if pkg.get("private") is not True:
        problems.append("包必须是 private: true（本轮是**仓内**消费，不是发到 npm 上的）")
    if pkg.get("type") != "module":
        problems.append("包必须是 ESM（type: module），实际是 %r" % pkg.get("type"))

    exports = pkg.get("exports")
    if not isinstance(exports, dict) or exports.get(".") != "./src/index.ts":
        problems.append(
            "exports['.'] 必须是 './src/index.ts'（直接发 TS 源码，没有构建步骤），实际是 %r"
            % (exports.get(".") if isinstance(exports, dict) else exports)
        )
    for key in ("main", "types"):
        if pkg.get(key) != "./src/index.ts":
            problems.append("%s 必须是 './src/index.ts'，实际是 %r" % (key, pkg.get(key)))

    deps = pkg.get("dependencies") or {}
    if deps:
        problems.append(
            "运行时依赖必须是**零**（H5 场景零原生桥 + 不拖第三方进包），实际有：%s"
            % ", ".join(sorted(deps))
        )
    scripts = pkg.get("scripts") or {}
    if scripts.get("test") != 'node --test "test/*.test.ts"':
        problems.append("scripts.test 必须是 'node --test \"test/*.test.ts\"'，实际是 %r"
                        % scripts.get("test"))

    # ---- `src/` 的零原生桥扫描 --------------------------------------------
    src_dir = os.path.join(root, PKG, "src")
    if not os.path.isdir(src_dir):
        return problems + ["找不到包源码目录：%s/src" % PKG]

    ts_files = []
    for dirpath, _dirnames, filenames in os.walk(src_dir):
        for name in sorted(filenames):
            if name.endswith(".ts"):
                ts_files.append(os.path.join(dirpath, name))
    if not ts_files:
        return problems + ["%s/src 里一个 .ts 文件都没有（空集合必须判红）" % PKG]

    for path in sorted(ts_files):
        relative = os.path.relpath(path, root).replace("\\", "/")
        with io.open(path, "r", encoding="utf-8") as fh:
            code = _strip_ts_comments(fh.read())
        for pattern, why in FORBIDDEN_IN_SRC:
            m = pattern.search(code)
            if m is not None:
                problems.append("%s：%s（%r）" % (relative, why, m.group(0)[:60]))

    # ---- 跨包 import 的目标必须钉死 ---------------------------------------
    # 本包通过**仓库内相对路径**引用 `@ro/core` 的 ABI 常量与 Core 函数。
    # 这条路径一旦漂了，**编译期就会红** —— 但「漂到另一个仍然存在的文件」
    # 就不会红（例如改成 `core.ts` 的相对路径）→ 所以这里钉死。
    expected_import = "../../../typescript/src/abi.ts"
    index_path = os.path.join(root, PKG, "src", "index.ts")
    with io.open(index_path, "r", encoding="utf-8") as fh:
        index_code = _strip_ts_comments(fh.read())
    if expected_import not in index_code:
        problems.append(
            "src/index.ts 里对 ABI 常量的引用必须是 %r（跨包相对路径）—— "
            "改路径就改了「引用的是哪一份契约」" % expected_import
        )

    return problems


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------

def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="@ro/cocos 绑定包门禁检查器")
    ap.add_argument("round", choices=["wiring", "vectors", "constants", "package"])
    ap.add_argument("--root", default=ROOT, help="仓库根目录")
    ap.add_argument(
        "--report",
        action="extend",
        nargs="+",
        default=[],
        help="vectors 轮：runner 的输出文件（可重复 / 可给多个；多份时端与端互相对账）",
    )
    args = ap.parse_args(argv)

    if args.round == "wiring":
        problems = check_wiring(args.root)
    elif args.round == "vectors":
        if not args.report:
            print("[FAIL] vectors 轮需要 --report <runner 输出文件>（可给多个）", file=sys.stderr)
            return 1
        problems = check_vectors(args.root, list(args.report))
    elif args.round == "constants":
        problems = check_constants(args.root)
    else:
        problems = check_package(args.root)

    if problems:
        for p in problems:
            print("[FAIL] %s" % p, file=sys.stderr)
        print("[FAIL] @ro/cocos 门禁（%s 轮）未通过 —— %d 项问题"
              % (args.round, len(problems)), file=sys.stderr)
        return 1
    print("[PASS] @ro/cocos 门禁（%s 轮）通过" % args.round)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
