"""Reference implementation of the RO Core scheduling algorithm.

This is the executable twin of `ro/spec/core-abi.md` §5.1. It exists so the
golden vectors can be **generated and checked mechanically** instead of being
hand-written and hoped for.

The script:
  1. re-checks every shipped case against the reference (if the reference
     disagrees with them, the reference is wrong, not the vectors),
  2. runs the **contract check** (case count, the action/reason closure the
     Core is allowed to produce, and the four edge categories T7.2 requires),
  3. generates the extended case set and writes `golden/core/vectors.json`.

`--check` stops after step 2 — that is the mode the gate runs, so the
reference implementation and the frozen contract cannot drift apart
**silently** (before this was wired into a gate, nothing ever compared them).

Run:  python tools/gen_core_vectors.py [--check]
"""

import io
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
VECTORS = os.path.join(ROOT, "golden", "core", "vectors.json")

# ---------------------------------------------------------------- enumerations
ACTION_NONE, ACTION_INIT, ACTION_SKIP, ACTION_REPORT = 0, 1, 2, 3
TRIGGER_REASON_BASE = 8  # consent=8, firstFrame=9, idle=10, manual=11


# ------------------------------------------------------------------- the core
def on_event(plan, event, now_ms, state):
    """The scheduling algorithm. Returns a list of (action, sdk_id, reason)."""
    entries = plan.get("entries") or []
    entry_count = plan.get("entry_count", 0)

    # Illegal input -> no actions, no crash. Never a partial read.
    if entry_count > 32 or len(entries) > 32:
        return []

    executed = state.get("executed_mask", 0)
    skipped = state.get("skipped_mask", 0)
    triggered = state.get("triggered_mask", 0)
    consent_state = state.get("consent_state", 0)
    login_state = state.get("login_state", 0)

    local_exec = executed
    local_skip = skipped
    actions = []

    for e in entries:
        sdk_id = e["sdk_id"]
        bit = 1 << sdk_id

        # (a) disabled -> nothing at all, not even a skip
        if not e.get("enabled", 1):
            continue

        # (b) idempotence: already initialised, or already skipped
        if (local_exec | executed) & bit:
            continue
        if (local_skip | skipped) & bit:
            continue

        # (c) state conditions - compliance first, trigger check is skipped
        if e.get("requires_consent", 0) and consent_state != 1:
            reason = 1 if consent_state == 2 else 2
            actions.append((ACTION_SKIP, sdk_id, reason))
            local_skip |= bit
            continue

        if e.get("requires_login", 0) and login_state != 1:
            # pending, unless the host signalled "this will not happen" by
            # reporting logged_out and the policy is init_anyway.
            if login_state == 2 and e.get("on_condition_timeout", 0) == 1:
                actions.append((ACTION_INIT, sdk_id, TRIGGER_REASON_BASE + e["trigger"]))
                local_exec |= bit
                continue
            continue  # pending

        # (d) order dependencies
        deps = e.get("deps_mask", 0)
        if deps:
            exec_mask = local_exec | executed
            skip_mask = local_skip | skipped
            if exec_mask & deps != deps:
                if skip_mask & deps != 0:
                    actions.append((ACTION_SKIP, sdk_id, 7))  # depend_blocked
                    local_skip |= bit
                    continue
                continue  # pending: the dependency has not run yet

        # (e) trigger latch
        if not (triggered & (1 << e["trigger"])):
            continue

        # (f) init
        actions.append((ACTION_INIT, sdk_id, TRIGGER_REASON_BASE + e["trigger"]))
        local_exec |= bit

    return actions


# ------------------------------------------------------------------- helpers
def entry(sdk_id, trigger=1, priority=100, requires_consent=0, requires_login=0,
          on_main_thread=0, timeout_ms=200, condition_timeout_ms=0,
          on_condition_timeout=0, deps_mask=0, enabled=1):
    return {
        "sdk_id": sdk_id, "priority": priority, "trigger": trigger,
        "requires_consent": requires_consent, "requires_login": requires_login,
        "on_main_thread": on_main_thread, "timeout_ms": timeout_ms,
        "condition_timeout_ms": condition_timeout_ms,
        "on_condition_timeout": on_condition_timeout, "deps_mask": deps_mask,
        "enabled": enabled,
    }


def plan(entries, consent_mode=0, consent_timeout_ms=800, on_timeout_deny=1,
         init_budget_ms=350, entry_count=None):
    return {
        "entries": entries,
        "entry_count": len(entries) if entry_count is None else entry_count,
        "consent_mode": consent_mode,
        "consent_timeout_ms": consent_timeout_ms,
        "on_timeout_deny": on_timeout_deny,
        "init_budget_ms": init_budget_ms,
    }


def state(consent=1, login=0, executed=0, skipped=0, triggered=0):
    return {
        "consent_state": consent, "login_state": login,
        "executed_mask": executed, "skipped_mask": skipped,
        "triggered_mask": triggered,
    }


def case(name, pl, st, event, now_ms=0):
    expected = [{"action": a, "sdk_id": s, "reason": r} for (a, s, r) in on_event(pl, event, now_ms, st)]
    return {"name": name, "state": st, "event": event, "now_ms": now_ms, "expect": expected}


def vector(vid, description, pl, cases):
    return {"id": vid, "description": description, "plan": pl, "cases": cases}


# ------------------------------------------------------- check the shipped set
def check_shipped(data):
    """Every case must reproduce exactly, **using the vector's own plan**."""
    total = 0
    failures = []
    for v in data:
        for c in v["cases"]:
            total += 1
            got = on_event(v["plan"], c["event"], c["now_ms"], c["state"])
            want = [(e["action"], e["sdk_id"], e["reason"]) for e in c["expect"]]
            if got != want:
                failures.append((v["id"], c["name"], want, got))
    return total, failures


# ---------------------------------------------------------------------------
# 契约自检（T7.2 的验收标准 —— 每一条都必须机械可查）
# ---------------------------------------------------------------------------

# **Core 能产出的** action / reason 闭集（core-abi.md §4 的 reason 归属表 + §5.4）。
#
# ⚠️ 这不是「随便挑几个」：
#   · Core **只产出 init 与 skip**（§5.4：「Core 的输出只有两种」）；
#   · reason 里 3 / 4 / 5 / 6 **归宿主**（登录态 / 预算 / 熔断 / 禁用）——
#     Core **永远不产出**它们（§5.4 逐条点名）。
# → 把 `budget(4)` 写进 Core 的 expect = **把规范说不存在的行为冻进契约**。
#   这条闭集就是拦住那种错误的闸门。
CORE_ACTIONS = frozenset((ACTION_INIT, ACTION_SKIP))
CORE_REASONS = frozenset((1, 2, 7, 8, 9, 10, 11))

# T7.2 的验收目标：四类边界各自必须有用例。
#
# ⚠️ 类别名由**向量自己声明**（`covers` 字段），而不是靠 id 里含某个子串 ——
#    改 id 不该让检查悄悄失效；而「漏声明」会当场报红（缺哪一类会点名）。
REQUIRED_COVERAGE = ("empty_plan", "illegal_plan", "dependency_cycle",
                     "budget_exhausted")

# T7.2 的用例数目标（「用例从 60 → 100 条」）。
MIN_CASES = 100


def check_contract(data):
    """契约自检。返回 (问题清单, 用例总数)；问题清单为空 = 全部成立。"""
    problems = []
    total = sum(len(v.get("cases") or []) for v in data)

    if total < MIN_CASES:
        problems.append("用例总数 %d 条，少于目标 %d 条" % (total, MIN_CASES))

    covered = set()
    for v in data:
        for c in v.get("covers") or []:
            covered.add(c)
        for c in v.get("cases") or []:
            for a in c.get("expect") or []:
                if a["action"] not in CORE_ACTIONS:
                    problems.append(
                        "%s / %s：Core 不该产出 action=%d（闭集 %s）"
                        % (v["id"], c["name"], a["action"], sorted(CORE_ACTIONS)))
                if a["reason"] not in CORE_REASONS:
                    problems.append(
                        "%s / %s：Core 不该产出 reason=%d（闭集 %s；"
                        "3/4/5/6 归宿主，core-abi.md §4）"
                        % (v["id"], c["name"], a["reason"], sorted(CORE_REASONS)))

    missing = [c for c in REQUIRED_COVERAGE if c not in covered]
    if missing:
        problems.append("这几类边界没有用例（向量必须用 `covers` 声明）：%s"
                        % ", ".join(missing))
    return problems, total


# ---------------------------------------------------------------------------
# 「事实」—— 从冻结向量本身算出来的、可被引用的数字
# ---------------------------------------------------------------------------
#
# 这些数字**不是谁手写的**，而是**从 `golden/core/vectors.json` 算出来的** ——
# 它们的真源就是那份文件本身。
#
# ⚠️ 为什么要单独把它们列出来：
#   · 三端测试**不再写死**任何计数（写了就会随向量扩容而漂）；
#   · 文档里出现的计数**必须**与这里一致，否则判红；
#   · 「闩锁冲突条数」这种**从不出现在冻结向量里**的派生量，
#     如果各端各算各的，就等于又造了 N 份真源 —— 所以口径写在这里，
#     三端照着算，算出来的值必须与这里一致。

# 「闩锁冲突」的口径：runner 的 `--latch-event` 会把 `bit(event)` OR 进
# `state.triggered_mask`。**结果因此改变的用例**就是冲突用例。
#
# ⚠️ 这与三端 runner 的实现同口径（Kotlin `1 shl event`、
#    Swift `RoCore.triggerBit(event)`、TS `1 << event`）。
def count_latch_conflicts(data):
    """置位口径与冻结 `expect` 冲突的用例数（口径见上方注释）。"""
    n = 0
    for v in data:
        for c in v.get("cases") or []:
            st = c.get("state") or {}
            plain = on_event(v["plan"], c["event"], c.get("now_ms", 0), st)
            latched = dict(st)
            latched["triggered_mask"] = st.get("triggered_mask", 0) | (1 << c["event"])
            if plain != on_event(v["plan"], c["event"], c.get("now_ms", 0), latched):
                n += 1
    return n


def compute_facts(data):
    """从冻结向量算出全部「事实」。返回 {kind: value}。"""
    return {
        "vectors": len(data),
        "cases": sum(len(v.get("cases") or []) for v in data),
        # `deliberately_illegal` 是向量**自己**的声明 → 集合与条数都由文件说了算。
        "illegal_vectors": sum(1 for v in data if v.get("deliberately_illegal")),
        "latch_conflicts": count_latch_conflicts(data),
    }


# **真源块**的规范写法 —— `golden/core/README.md` 里那三行必须长这样。
#
# ⚠️ 这是**文档里唯一允许出现当前规模的地方**：
#    其它文档要讲规模 → 引用这一块，不要自己复述数字
#    （复述 = 多一份真源 = 迟早漂）。
#
# 「闩锁冲突」与「故意非法向量」必须带**标签** ——
# 光看「N 条用例」分不清它是「用例总数」还是「闩锁冲突条数」。
def canonical_block(facts):
    """返回真源块的三行（供打印 / 对账用）。"""
    return [
        "> **当前规模**：%d 个向量 / %d 条用例" % (facts["vectors"], facts["cases"]),
        "> **闩锁冲突**：%d 条用例" % facts["latch_conflicts"],
        "> **故意非法向量**：%d 个向量" % facts["illegal_vectors"],
    ]


# ---------------------------------------------------------------------------
# 文档里的计数漂移探测器
# ---------------------------------------------------------------------------
#
# 「26 向量 / 64 用例」这类计数在文档里出现过很多处 —— 本仓已经吃过它的亏：
# 改完向量忘了改文档，文档就成了一句谎话，而**没有任何检查会发现**。
#
# 两条路可选：① 把数字都删掉（文档不再有数字，但也就没有信息了）；
# ② **让数字可核对** —— 凡文档里出现计数，就必须与真源一致，否则判红。
# 这里选 ②：数字留着（它是状态信息），但**不许漂**。
#
# ⚠️ 判定范围（哪几个文件、哪几种写法）**只在这里定义一次** ——
#    规则散落在多处 → 迟早漂 → 漂的方向是「以为都守住了，其实有一条没扫到」。
DOC_FILES = (
    "README.md",
    "docs/plan/phase-1-task-matrix.md",
    "golden/core/README.md",
    "core/kotlin/README.md",
    "core/kotlin/src/main/kotlin/com/ro/golden/GoldenRunner.kt",
    "core/swift/README.md",
    "core/swift/PARITY.md",
    "core/swift/Sources/RoGoldenRunner/main.swift",
    "core/swift/Sources/RoGoldenSupport/GoldenRunner.swift",
    "core/swift/docs/round2-components.md",
    "core/typescript/README.md",
    "scripts/check-golden.sh",
    "scripts/GOLDEN-RUNNER-CONTRACT.md",
    # ⚠️ **测试文件也在扫描范围内** ——
    #    「全部 64 条 golden 用例」这种写法最早就是出现在**测试名**里的，
    #    而测试里的写死计数正是本轮要消灭的东西。
    "core/kotlin/src/test/kotlin/com/ro/test/CoreGoldenVectorTest.kt",
    "core/kotlin/src/test/kotlin/com/ro/test/GoldenCoverageTest.kt",
    "core/swift/Tests/RoCoreTests/GoldenVectorsTests.swift",
    "core/typescript/test/golden.test.ts",
)

# **历史增量**的标记：含这些词的陈述讲的是「从多少变到多少」，
# 不是「当前规模」→ 不参与校验（否则每次扩容都要改历史记录）。
#
# ⚠️ 判定范围是**匹配点之前的一小段窗口**（`HISTORY_LOOKBACK` 个字符），
#    **不是整行** ——
#    一行里可能同时有「当前规模」和「历史增量」（例如任务矩阵的 T1.4 那一行：
#    既有 `41 向量 / 101 用例`，又有「本轮新增 15 个向量」）。
#    按整行豁免会把**当前规模**也一起放过 —— 那等于给漂移开了后门。
HISTORY_MARKERS = ("新增", "此前", "历史", "旧", "扩到", "增至", "增加到")
HISTORY_LOOKBACK = 24

# (正则, ((捕获组下标, 事实种类), ...))
#
# ⚠️⚠️ **捕获组下标必须显式写出来**，不能靠「第 1 组 / 第 2 组」的隐式位置 ——
#
#    上一版就是在这里翻的车：两个**只有一个捕获组**的模式
#    （`全部 N 条用例` 与 `all N cases`）被映射到「第二个槽位」，
#    而取值时 `groups[1]` 越界 → 变成 None → **被 `got is None` 跳过**
#    → **这两个模式一个数字都没检查**，而门禁全程报绿。
#    这就是「死模式」：断言看着在，数字一个没查。
#
# → 现在每条模式都**显式**声明「第几组 = 哪种事实」；
# → 再加上 `check_doc_claims` 末尾的「每种事实至少扫到一处」，
#   **死模式在结构上不可能再藏**：模式一旦不再命中，探测器当场报红。
#
# ⚠️ **组号是 1-based**（Python 的 `m.group(1)` 是第一个捕获组，
#    `m.group(0)` 是**整个匹配**）—— 写 0 会把「41 个向量 / 101 条用例」
#    整段当成数字去 `int()`，当场抛 `ValueError`。
#    （好消息：它**响亮地崩了**，而不是静默查错数字 —— 但仍然别写错。）
#
# 两种写法：
#   · **带标签**（LABELLED_CLAIMS）：事实种类由**标签**决定 → 无歧义。
#     标签是必需的：光看「N 条用例」分不清它是「用例总数」还是「闩锁冲突数」。
#   · **带限定词**（BARE_CLAIMS）：短语本身就点名了是哪一族。
#
# ⚠️⚠️ **不要用泛化写法**（「N 条用例」「N 个向量」这种光秃秃的）——
#    本仓里同一句话可以指三样不同的东西：
#      · `tools/selftest_byte_hygiene.py` 的「12 条用例」（字节卫生自检）
#      · `golden/telemetry` 的 event_id 冻结向量（17 条）
#      · `golden/core` 的 Core 冻结向量（101 条）
#    一旦泛化，探测器就会把**不相干**的数字判成漂移 —— 而假阳性的门禁
#    会让人开始忽略它，最后连真漂移也一起放过。
#    → 所以限定词必须**指名到 Core 冻结向量**：冻结用例 / 冻结向量 / golden。
LABELLED_CLAIMS = (
    (re.compile(r"当前规模[：:]\s*(\d+)\s*个向量\s*/\s*(\d+)\s*条用例"),
     ((1, "vectors"), (2, "cases"))),
    (re.compile(r"闩锁冲突[：:]\s*(\d+)\s*条用例"), ((1, "latch_conflicts"),)),
    (re.compile(r"故意非法向量[：:]\s*(\d+)\s*个向量"), ((1, "illegal_vectors"),)),
)

BARE_CLAIMS = (
    # 「N 个向量 / M 条用例」与「N 向量 / M 用例」两种复合写法。
    (re.compile(r"(\d+)\s*个向量\s*/\s*(\d+)\s*条用例"), ((1, "vectors"), (2, "cases"))),
    (re.compile(r"(\d+)\s*向量\s*/\s*(\d+)\s*用例"), ((1, "vectors"), (2, "cases"))),
    # 「N 条冻结用例」「N 个冻结向量」「N 条 golden 用例」「N 个 golden 向量」。
    (re.compile(r"(\d+)\s*条冻结用例"), ((1, "cases"),)),
    (re.compile(r"(\d+)\s*个冻结向量"), ((1, "vectors"),)),
    (re.compile(r"(\d+)\s*条\s*golden\s*用例"), ((1, "cases"),)),
    (re.compile(r"(\d+)\s*个\s*golden\s*向量"), ((1, "vectors"),)),
    # 「N/M 条冻结用例」—— 分子分母都得等于用例数。
    (re.compile(r"(\d+)\s*/\s*(\d+)\s*条冻结用例"), ((1, "cases"), (2, "cases"))),
)

# 每一种事实都**必须**在文档里至少出现一次 —— 否则这一族的检查是死的，
# 而「死检查」比「没有检查」更坏：它让人以为守住了。
FACT_KINDS = ("vectors", "cases", "latch_conflicts", "illegal_vectors")

# 事实种类 → 中文标签（报错信息用）。
FACT_LABELS = {
    "vectors": "向量数",
    "cases": "用例数",
    "latch_conflicts": "闩锁冲突条数",
    "illegal_vectors": "故意非法向量数",
}


def _line_index(text):
    """返回 (行起始偏移列表, 行文本列表)，用来把偏移换算成行号。"""
    starts = [0]
    for i, ch in enumerate(text):
        if ch == "\n":
            starts.append(i + 1)
    return starts, text.split("\n")


def check_claim_table():
    """模式表自身的自检：每个捕获组都必须被声明，且下标必须在范围内。

    ⚠️ 这条自检堵的就是上一版那个洞：
    「模式只有一个捕获组，却被映射到第 2 个槽位」→ 那一个数字**一个都没查**，
    而门禁全程报绿 —— **死模式比没有模式更坏**。
    """
    problems = []
    for label, table in (("LABELLED_CLAIMS", LABELLED_CLAIMS),
                         ("BARE_CLAIMS", BARE_CLAIMS)):
        for pattern, groups in table:
            ngroups = pattern.groups
            declared = set(gi for gi, _kind in groups)
            for gi in sorted(declared):
                if gi < 1 or gi > ngroups:
                    problems.append(
                        "%s：模式 %r 声明了第 %d 组，但它只有 %d 个捕获组"
                        % (label, pattern.pattern, gi, ngroups))
            for gi in range(1, ngroups + 1):
                if gi not in declared:
                    problems.append(
                        "%s：模式 %r 的第 %d 组**没有被声明** → "
                        "那一个数字一个都不会被检查（死模式）"
                        % (label, pattern.pattern, gi))
    return problems


def check_doc_claims(facts, root):
    """文档里出现的计数必须与真源一致。返回 (问题清单, 每种事实各扫到几处)。"""
    problems = list(check_claim_table())
    checked = dict((kind, 0) for kind in FACT_KINDS)

    for rel in DOC_FILES:
        path = os.path.join(root, rel)
        if not os.path.isfile(path):
            problems.append("清单里的文件不存在：%s（清单本身漂了）" % rel)
            continue
        with io.open(path, "r", encoding="utf-8") as fh:
            text = fh.read()

        # 归一化：剥掉 markdown 强调（`**64** 条` → `64 条`）与反引号。
        # ⚠️ 不做这一步，「带粗体的写法」根本匹配不上 →
        #    **又是一种静默失效**（门禁照绿，文档照漂）。
        norm = text.replace("*", "").replace("`", "")
        starts, lines = _line_index(norm)

        def line_of(pos):
            lo, hi = 0, len(starts) - 1
            while lo < hi:
                mid = (lo + hi + 1) // 2
                if starts[mid] <= pos:
                    lo = mid
                else:
                    hi = mid - 1
            return lo

        # ① 带标签的声明：它们的区间要**抑制**裸写法的重复检查
        #    （否则「闩锁冲突：3 条用例」里的「3 条用例」会被当成用例总数）。
        labelled_spans = []
        claims = []
        for pattern, groups in LABELLED_CLAIMS:
            for m in pattern.finditer(norm):
                labelled_spans.append((m.start(), m.end()))
                ln = line_of(m.start())
                for gi, kind in groups:
                    claims.append((m.start(), m.end(), kind, int(m.group(gi)), ln))

        # ② 裸写法：种类由量词 + 名词决定。
        for pattern, groups in BARE_CLAIMS:
            for m in pattern.finditer(norm):
                overlap = False
                for s, e in labelled_spans:
                    if not (m.end() <= s or m.start() >= e):
                        overlap = True
                        break
                if overlap:
                    continue
                ln = line_of(m.start())
                for gi, kind in groups:
                    claims.append((m.start(), m.end(), kind, int(m.group(gi)), ln))

        # ③ 逐条核对。
        for start, end, kind, got, ln in claims:
            # 历史增量豁免：**只看匹配点之前的一小段**，
            # 不看整行（整行豁免会把同一行里的「当前规模」也放过）。
            line_start = starts[ln] if ln < len(starts) else 0
            window = norm[line_start:start][-HISTORY_LOOKBACK:]
            if any(marker in window for marker in HISTORY_MARKERS):
                continue  # 历史增量，不是当前规模
            want = facts.get(kind)
            if want is None:
                problems.append("%s:%d：未知的事实种类「%s」" % (rel, ln + 1, kind))
                continue
            checked[kind] += 1
            if got != want:
                problems.append(
                    "%s:%d：%s写了「%d」但真源是「%d」"
                    % (rel, ln + 1, FACT_LABELS.get(kind, kind), got, want))

    # ⚠️ **每一种事实都至少要扫到一处** —— 扫不到 = 这一族的检查是死的。
    for kind in FACT_KINDS:
        if checked.get(kind, 0) == 0:
            problems.append(
                "事实「%s」一个数字都没扫到（这一族的检查是死的 —— "
                "要么文档里不再写它了，要么模式失效了）"
                % FACT_LABELS.get(kind, kind))
    return problems, checked


# ------------------------------------------------------------- the new vectors
def build_new():
    out = []

    # v009 - the four triggers, one SDK each.
    pl = plan([
        entry(0, trigger=0),
        entry(1, trigger=1),
        entry(2, trigger=2),
        entry(3, trigger=3),
    ])
    v9 = []
    for trig, sdk, reason in ((0, 0, 8), (1, 1, 9), (2, 2, 10), (3, 3, 11)):
        v9.append(case(
            "only trigger %d latched -> sdk_id %d inits (reason %d)" % (trig, sdk, reason),
            pl, state(triggered=1 << trig), trig))
    out.append(vector(
        "v009_trigger_matrix",
        "4 种 trigger 各自命中时的产出：init 动作的 reason 分别是 8/9/10/11。"
        "同一次调用里只有被闩锁的那个 trigger 对应的 SDK 会初始化。",
        pl, v9))

    # v010 - the consent gate, four business states.
    pl = plan([entry(0, trigger=0, requires_consent=1)])
    v10 = [
        case("consent granted -> init", pl, state(consent=1, triggered=1), 0),
        case("consent denied -> skip (reason 1)", pl, state(consent=2, triggered=1), 0),
        case("consent unknown -> skip (reason 2, safe default)", pl, state(consent=0, triggered=1), 0),
        case("consent revoked (host reports denied) -> skip (reason 1)",
             pl, state(consent=2, triggered=1), 0),
    ]
    out.append(vector(
        "v010_consent_states",
        "同意门闩的四种业务状态。注意：RoState 只区分 unknown/granted/denied 三值，"
        "revoked 在 Core 侧与 denied 同义（两者的区别体现在遥测的 state 字段上）。",
        pl, v10))

    # v011 - condition timeout downgrade.
    pl = plan([entry(1, trigger=1, requires_login=1, condition_timeout_ms=30000,
                     on_condition_timeout=1)])
    v11 = [
        case("login unknown -> pending", pl, state(triggered=2), 1),
        case("login granted -> init", pl, state(login=1, triggered=2), 4),
        case("host signalled timeout (logged_out) + init_anyway -> init, trigger check skipped",
             pl, state(login=2, triggered=0), 4),
        case("timeout downgrade with the trigger never latched -> still inits (init_anyway skips the trigger check)",
             pl, state(login=2, triggered=0), 1),
    ]
    out.append(vector(
        "v011_condition_timeout_downgrade",
        "条件超时降级：只有 requires:[login] 且策略为 init_anyway 才允许超时后仍然初始化；"
        "超时的信号由宿主给出（login_state=logged_out），Core 自己不读时钟。",
        pl, v11))

    # v012 - login pending never inits by accident.
    pl = plan([entry(1, trigger=1, requires_login=1)])
    v12 = [
        case("login unknown -> pending", pl, state(triggered=2), 1),
        case("logged out -> pending (a logout must not skip it either: the user may log in later)",
             pl, state(login=2, triggered=2), 4),
        case("logged in -> init", pl, state(login=1, triggered=2), 4),
    ]
    out.append(vector(
        "v012_login_pending",
        "登出不等于永久跳过：登出后仍保持 pending，用户再次登录时依然可以初始化。",
        pl, v12))

    # v013 - a three level dependency chain.
    pl = plan([
        entry(0, trigger=0, requires_consent=1),
        entry(1, trigger=1, deps_mask=1),
        entry(2, trigger=1, deps_mask=2),
    ])
    v13 = [
        case("chain fully satisfied in one pass -> three inits in topological order",
             pl, state(triggered=3), 1),
        case("only the first trigger latched -> the chain stays pending",
             pl, state(triggered=1), 0),
    ]
    out.append(vector(
        "v013_dependency_chain",
        "三级依赖链：同一次调用内被依赖方 init 即视为满足，依赖方紧随其后 init。",
        pl, v13))

    # v014 - skip cascade through a chain.
    pl = plan([
        entry(0, trigger=0, requires_consent=1),
        entry(1, trigger=1, deps_mask=1),
        entry(2, trigger=1, deps_mask=2),
    ])
    v14 = [
        case("consent denied -> the whole chain is skipped, reason 1 then 7 then 7",
             pl, state(consent=2, triggered=3), 0),
        case("already skipped -> nothing is re-reported",
             pl, state(consent=2, skipped=0b111, triggered=3), 0),
    ]
    out.append(vector(
        "v014_skip_cascade_chain",
        "跳过传染沿依赖链传递：被依赖方被跳过 -> 依赖方 reason=depend_blocked(7) -> 再下一级同样。",
        pl, v14))

    # v015 - idempotence in every combination.
    pl = plan([entry(0, trigger=1)])
    v15 = [
        case("executed -> no action", pl, state(executed=1, triggered=2), 1),
        case("skipped -> no action", pl, state(skipped=1, triggered=2), 1),
        case("neither -> init", pl, state(triggered=2), 1),
        case("executed and skipped -> no action", pl, state(executed=1, skipped=1, triggered=2), 1),
    ]
    out.append(vector(
        "v015_idempotence",
        "幂等：同一个 SDK 不会因为被多个 trigger 命中而重复产出 init；"
        "已执行 / 已跳过都只产出一次。",
        pl, v15))

    # v016 / v017 / v018 - empty and illegal plans.
    # A vector carries exactly one plan, so each of these needs its own vector.
    empty = plan([])
    _v = vector(
        "v016_empty_plan",
        "空 plan：不产出任何动作，也不崩溃。",
        empty,
        [case("empty plan -> no action", empty, state(triggered=0b1111), 1)])
    _v["covers"] = ["empty_plan"]
    out.append(_v)

    illegal_count = plan([entry(0)], entry_count=99)
    _v = vector(
        "v017_illegal_entry_count",
        "非法 plan：header 里的 entry_count 与实际条目数不符且超过上限，"
        "Core 必须拒绝整份计划（不部分加载），返回空动作集。",
        illegal_count,
        [case("entry_count exceeds 32 -> no action, no crash",
              illegal_count, state(triggered=0b1111), 1)])
    _v["deliberately_illegal"] = True
    _v["covers"] = ["illegal_plan"]
    out.append(_v)

    too_many = plan([entry(i) for i in range(33)])
    _v = vector(
        "v018_too_many_entries",
        "非法 plan：条目数超过 32（sdk_id 位掩码的上限），Core 必须返回空动作集。",
        too_many,
        [case("more than 32 entries -> no action, no crash",
              too_many, state(triggered=0b1111), 1)])
    _v["deliberately_illegal"] = True
    _v["covers"] = ["illegal_plan"]
    out.append(_v)

    # v019 - the trigger latch is persistent.
    pl = plan([entry(0, trigger=1)])
    v17 = [
        case("before the first frame -> pending", pl, state(triggered=0), 1),
        case("after the first frame -> init", pl, state(triggered=2), 2),
        case("a later event -> no action (already executed)", pl, state(executed=1, triggered=2), 2),
    ]
    out.append(vector(
        "v019_trigger_latch",
        "trigger 是闩锁条件：到达后永久成立。首帧之后的任何事件都会重新评估。",
        pl, v17))

    # v020 - consent beats login.
    pl = plan([entry(1, trigger=1, requires_consent=1, requires_login=1)])
    v18 = [
        case("consent denied + login granted -> skip (consent wins)",
             pl, state(consent=2, login=1, triggered=2), 4),
        case("consent unknown + login unknown -> skip (consent is checked first)",
             pl, state(consent=0, login=0, triggered=2), 1),
        case("consent granted + login pending -> pending (not a skip)",
             pl, state(consent=1, login=0, triggered=2), 1),
        case("consent granted + login granted -> init",
             pl, state(consent=1, login=1, triggered=2), 4),
    ]
    out.append(vector(
        "v020_consent_beats_login",
        "两个状态条件同时存在时，同意优先：合规不满足直接 skip，不再检查 trigger；"
        "而登录未满足只是 pending，不是 skip。",
        pl, v18))

    # v021 - a disabled SDK that others depend on.
    pl = plan([
        entry(0, trigger=1, enabled=0),
        entry(1, trigger=1, deps_mask=1),
    ])
    v19 = [
        case("the dependency is disabled -> the dependent stays pending (never inits)",
             pl, state(triggered=2), 1),
    ]
    out.append(vector(
        "v021_disabled_dependency",
        "被依赖方被禁用（enabled=false）时，依赖方连带跳过（reason=7）——"
        "禁用不是 pending，它是一个确定的结论。",
        pl, v19))

    # v022 - output order follows the entries array (topological order).
    pl = plan([
        entry(2, trigger=1, priority=5),
        entry(0, trigger=1, priority=10),
        entry(1, trigger=1, priority=30),
    ])
    v20 = [
        case("output order == entries order, never re-sorted by priority",
             pl, state(triggered=2), 1),
    ]
    out.append(vector(
        "v022_output_order",
        "输出顺序严格等于 entries 数组顺序（即构建期固化的拓扑序），Core 不再重排。"
        "优先级只决定构建期的排序，不决定运行期的输出顺序。",
        pl, v20))

    # v023 - a mixed real world plan, told as a progressive story.
    pl = plan([
        entry(0, trigger=0, requires_consent=1, priority=10),
        entry(1, trigger=2, priority=20),
        entry(2, trigger=1, priority=30),
        entry(3, trigger=1, priority=40, deps_mask=1 << 2),
    ])
    v21 = [
        case("first frame -> sdk 2 inits and its dependent sdk 3 follows in the same pass; "
             "the consent gated and the idle ones stay pending",
             pl, state(triggered=2), 1),
        case("consent granted later -> sdk 0 joins in; the idle one still waits",
             pl, state(triggered=3, executed=0b1100), 0),
        case("idle -> the last one initialises",
             pl, state(triggered=7, executed=0b1101), 2),
    ]
    out.append(vector(
        "v023_mixed_plan",
        "一个贴近真实的混合计划：同意触发 + 首帧触发 + 空闲触发 + 一条顺序依赖，"
        "三个 case 串成一条时间线（executed_mask 体现前一步的进展）。",
        pl, v21))

    # v024 - the dynamic segment does not change the static behaviour.
    pl = plan([
        entry(0, trigger=1, priority=100),
        entry(1, trigger=2, priority=100),
    ])
    v22 = [
        case("idle alone -> only the idle-triggered sdk inits",
             pl, state(triggered=4), 2),
        case("idle + first frame -> both inits, entries order preserved",
             pl, state(triggered=6), 2),
    ]
    out.append(vector(
        "v024_multiple_triggers",
        "多个 trigger 同时闩锁时，每个 SDK 只产出一次 init；"
        "trigger 命中与否只决定“这个 SDK 现在能不能初始化”，不影响输出顺序。",
        pl, v22))

    # v025 - the gate applies per SDK, not per plan.
    pl = plan([
        entry(0, trigger=1, requires_consent=1, priority=10),
        entry(1, trigger=1, priority=20),
    ])
    v23 = [
        case("consent granted -> both inits",
             pl, state(consent=1, triggered=2), 1),
        case("consent denied -> only the consent gated one is skipped, the other still inits",
             pl, state(consent=2, triggered=2), 1),
        case("consent unknown -> the gated one is skipped with reason 2, the other inits",
             pl, state(consent=0, triggered=2), 1),
    ]
    out.append(vector(
        "v025_gate_is_per_sdk",
        "门闩是逐 SDK 生效的：没有声明 requires:[consent] 的 SDK 不受同意状态影响，"
        "同一份计划里两者可以一个跳过、一个照常初始化。",
        pl, v23))

    # v026 - all three dimensions at once.
    pl = plan([
        entry(0, trigger=0, requires_consent=1, priority=10),
        entry(1, trigger=1, requires_login=1, priority=20),
        entry(2, trigger=1, priority=30, deps_mask=1 << 1),
    ])
    v24 = [
        case("nothing satisfied -> sdk 0 is skipped (consent unknown), sdk 1 waits for login, sdk 2 waits for its dependency",
             pl, state(consent=0, login=0, triggered=0), 1),
        case("consent granted only -> sdk 0 inits, sdk 1 waits for login, sdk 2 waits for its dependency",
             pl, state(consent=1, login=0, triggered=3), 1),
        case("consent granted and logged in -> all three init in topological order",
             pl, state(consent=1, login=1, triggered=3), 4),
    ]
    out.append(vector(
        "v026_three_dimensions",
        "三个正交维度同时登场：同意（状态）、登录（状态）、依赖（顺序）。"
        "最终输出顺序永远是 entries 数组顺序（拓扑序）。",
        pl, v24))

    return out


# ---------------------------------------------------------------------------
# T7.2 —— 边界用例（把冻结向量从 64 条补到 100 条，并覆盖四类边界）
# ---------------------------------------------------------------------------
#
# 为什么这些用例值得冻结（每一条都钉住一个**当前未被钉住**的性质）：
#
# · **空 plan 的变体**：空 plan 不是「一条用例」就够 —— 状态不同（同意被拒 /
#   已执行位非空 / 后续事件）时，Core 依然必须**不产出任何动作**。
# · **非法 plan 的边界**：`entry_count > 32` / 条目数 > 32 即非法
#   （core-abi.md §3），**恰好越界 1**（33）也要钉住 —— 边界最容易写错。
#   ⚠️ 这两类向量必须标 `deliberately_illegal`：`scripts/check-spec-consistency.sh`
#   会**豁免**它们的结构规则（`entry_count` 必须等于 `entries.length`、
#   `sdk_id` 必须在 `spec/sdk-enum.json` 里），并反过来断言
#   「非法 plan 只能产出空动作集」。
# · **sdk_id 只能在枚举表里**（`spec/sdk-enum.json` 登记了 9 个：sdk_id 0..8）——
#   `max_sdk_id = 31` 只是**掩码宽度**，不是「SDK 存在」；
#   用未登记的 sdk_id 写向量 = 写了一个不存在的 SDK 的计划。
# · **环依赖**：构建期（`ro-build` 的 E006）就会拒掉环，正常产出的计划里
#   不可能有环；但 **Core 收到畸形计划时的行为**必须被钉住 ——
#   不崩溃、不产出动作、互相等待的 SDK 都保持 pending。
# · **预算溢出**：**预算判定在宿主，不在 Core**（core-abi.md §4 的 reason
#   归属表：`budget(4)` 归 T4.1 预算执行器，Core 永远不产出这个 reason）。
#   → Core 侧能冻结的是它的**真实可观测形态**：宿主耗尽预算后把该 SDK
#   标记进 `skipped_mask`，Core 于是幂等不重复上报，而**依赖它的 SDK
#   连带跳过**（reason = depend_blocked(7)）。
#   ⚠️ 把 `budget(4)` 直接写成 Core 的 expect = **把规范说不存在的行为
#     冻进契约** —— 本文件刻意不做这件事。
#
# 期望值一律由上面的参考实现算出（`case()` 内部调用 `on_event`），
# 所以「手写期望值」这种最容易出错的地方根本不存在。
def build_edge_cases():
    out = []

    # ---- 空 plan 的各种状态 ------------------------------------------------
    empty = plan([])
    _v = vector(
        "v027_empty_plan_variants",
        "空 plan 的各种状态：无论同意被拒、已有执行位、还是后续事件，"
        "空 plan 都不产出任何动作（连 skip 都没有 —— 没有条目可跳）。",
        empty,
        [
            case("empty plan + every trigger latched -> no action",
                 empty, state(triggered=0b1111), 1),
            case("empty plan + consent denied -> no action (there is no entry to skip)",
                 empty, state(consent=2, triggered=0b1111), 1),
            case("empty plan + consent unknown -> no action",
                 empty, state(consent=0, triggered=0b1111), 1),
            case("empty plan + already executed bits -> no action",
                 empty, state(executed=0b101, triggered=0b1111), 1),
            case("empty plan + a later event -> no action",
                 empty, state(triggered=0b1111), 4),
        ])
    _v["covers"] = ["empty_plan"]
    out.append(_v)

    # ---- 依赖扇出：两个 SDK 依赖同一个 ----------------------------------------
    fanout = plan([
        entry(0, trigger=1, requires_consent=1),
        entry(1, trigger=1, deps_mask=1),
        entry(2, trigger=1, deps_mask=1),
    ])
    _v = vector(
        "v028_dependency_fanout",
        "依赖扇出：两个 SDK 依赖**同一个**被依赖方 —— "
        "被依赖方 init 后，两个依赖方紧随其后 init；被依赖方被跳过时，"
        "两个依赖方**都**连带跳过（reason=7），顺序仍按 entries 数组。",
        fanout,
        [
            case("two sdks depend on the same one -> the dependency inits first, then both dependents",
                 fanout, state(triggered=2), 1),
            case("the shared dependency is skipped -> both dependents are skipped with depend_blocked(7)",
                 fanout, state(consent=2, triggered=2), 1),
        ])
    out.append(_v)

    # ---- 一个 SDK 依赖多个 ----------------------------------------------------
    multi = plan([
        entry(0, trigger=1),
        entry(1, trigger=1),
        entry(2, trigger=1, deps_mask=0b11),
    ])
    _v = vector(
        "v029_multiple_dependencies",
        "多个依赖：依赖方要求**全部**依赖都满足 —— "
        "只满足一个就保持 pending；被跳过的依赖会让依赖方连带跳过（reason=7）。",
        multi,
        [
            case("only one of the two dependencies is satisfied -> the dependent stays pending",
                 multi, state(executed=1, triggered=2), 1),
            case("both dependencies are satisfied in the same pass -> the dependent inits",
                 multi, state(triggered=2), 1),
            case("one dependency was skipped -> the dependent is skipped with depend_blocked(7)",
                 multi, state(skipped=1, triggered=2), 1),
        ])
    out.append(_v)

    # ---- 非法 plan 的边界（恰好越界 1） --------------------------------------
    count33 = plan([entry(0, trigger=1)], entry_count=33)
    _v = vector(
        "v030_illegal_entry_count_33",
        "非法 plan：header 计数恰好越界 1（33 > 32）→ **整份计划拒绝**，"
        "空动作集，绝不部分加载（core-abi.md §3）。",
        count33,
        [
            case("entry_count = 33 (one over the limit) -> the whole plan is rejected",
                 count33, state(triggered=0), 1),
            case("entry_count = 33 + every trigger latched -> still rejected",
                 count33, state(triggered=0b1111), 1),
        ])
    _v["deliberately_illegal"] = True
    _v["covers"] = ["illegal_plan"]
    out.append(_v)

    many = plan([entry(i) for i in range(33)], entry_count=0)
    _v = vector(
        "v031_illegal_entries_33",
        "非法 plan：实际条目数越界（33 条）而 header 计数是 0 → "
        "**条目数本身超限**同样整份拒绝（两道闸门是「或」的关系）。",
        many,
        [
            case("33 entries with a header count of 0 -> rejected (the entries themselves are over the limit)",
                 many, state(triggered=0b1111), 1),
        ])
    _v["deliberately_illegal"] = True
    _v["covers"] = ["illegal_plan"]
    out.append(_v)

    # ---- 计划中间有条目被禁用 ------------------------------------------------
    mid = plan([
        entry(0, trigger=1),
        entry(1, trigger=1, enabled=0),
        entry(2, trigger=1),
    ])
    _v = vector(
        "v032_disabled_mid_plan",
        "计划中间有条目被禁用：它**不产出任何动作**（连 skip 都没有），"
        "但**不影响前后条目**，输出顺序仍严格等于 entries 数组顺序。",
        mid,
        [
            case("the disabled entry in the middle produces nothing; the ones around it init in order",
                 mid, state(triggered=2), 1),
            case("the disabled entry produces nothing even when consent is denied",
                 mid, state(consent=2, triggered=2), 1),
        ])
    out.append(_v)

    # ---- 环依赖（两节点）-----------------------------------------------------
    cycle2 = plan([
        entry(0, trigger=1, deps_mask=1 << 1),
        entry(1, trigger=1, deps_mask=1 << 0),
    ])
    _v = vector(
        "v033_dependency_cycle_pair",
        "环依赖（两节点）：构建期会拒（E006），但 Core 收到畸形计划时必须"
        "**不崩溃、不产出动作** —— 互相等待的两个 SDK 都保持 pending。"
        "Core **不检测环**，它只读宿主给的掩码。",
        cycle2,
        [
            case("a two node cycle, nothing latched -> no action",
                 cycle2, state(triggered=0), 1),
            case("a two node cycle, trigger latched -> still nobody inits",
                 cycle2, state(triggered=2), 1),
            case("the host already executed one side -> the other side can now init",
                 cycle2, state(executed=1, triggered=2), 1),
        ])
    _v["covers"] = ["dependency_cycle"]
    out.append(_v)

    # ---- 环依赖（三节点）-----------------------------------------------------
    cycle3 = plan([
        entry(0, trigger=1, deps_mask=1 << 1),
        entry(1, trigger=1, deps_mask=1 << 2),
        entry(2, trigger=1, deps_mask=1 << 0),
    ])
    _v = vector(
        "v034_dependency_cycle_triangle",
        "环依赖（三节点）：环更长也一样 —— 谁也不初始化，"
        "Core 不会因为「等太久」而自行放弃或跳过。",
        cycle3,
        [
            case("a three node cycle, nothing latched -> no action",
                 cycle3, state(triggered=0), 1),
            case("a three node cycle, trigger latched -> still nobody inits",
                 cycle3, state(triggered=2), 1),
        ])
    _v["covers"] = ["dependency_cycle"]
    out.append(_v)

    # ---- 预算溢出（宿主判的，Core 只看得到 skipped_mask）----------------------
    budget = plan([
        entry(0, trigger=1),
        entry(1, trigger=1, deps_mask=1),
    ])
    _v = vector(
        "v035_budget_exhausted_by_host",
        "预算溢出：**预算判定在宿主**（core-abi.md §4：budget(4) 归 T4.1 预算执行器，"
        "Core 不产出这个 reason）。Core 侧能冻结的是它的可观测形态 —— "
        "宿主耗尽预算后把该 SDK 标记进 skipped_mask：Core 幂等不重复上报，"
        "而依赖它的 SDK 连带跳过（reason = depend_blocked(7)）。",
        budget,
        [
            case("the host exhausted the budget and marked sdk 0 as skipped -> "
                 "sdk 0 produces nothing and its dependent sdk 1 is skipped with depend_blocked(7)",
                 budget, state(skipped=1, triggered=2), 1),
            case("the same plan, budget not exhausted -> both init in order",
                 budget, state(triggered=2), 1),
            case("the host already executed sdk 0 (not skipped) -> sdk 1 still inits",
                 budget, state(executed=1, triggered=2), 1),
        ])
    _v["covers"] = ["budget_exhausted"]
    out.append(_v)

    # ---- 依赖指向计划里不存在的 SDK ------------------------------------------
    missing = plan([entry(0, trigger=1, deps_mask=1 << 7)])
    out.append(vector(
        "v036_dependency_on_missing_sdk",
        "依赖指向计划里**不存在**的 sdk_id：依赖永远不可能被满足 → "
        "一直 pending（不 init，也不 skip）；除非宿主自己把那个位标成已执行。",
        missing,
        [
            case("the dependency points at an sdk that is not in the plan -> pending forever",
                 missing, state(triggered=2), 1),
            case("the host marks the missing sdk as executed -> the dependency is satisfied -> it inits",
                 missing, state(executed=1 << 7, triggered=2), 1),
        ]))

    # ---- consent trigger 的闩锁语义 -------------------------------------------
    latch = plan([entry(0, trigger=0, requires_consent=1)])
    _v = vector(
        "v037_consent_trigger_latch",
        "trigger 是**闩锁条件**，不是状态：同意已经 granted 但 trigger 尚未闩锁时，"
        "Core **不初始化**（它只读 state.triggered_mask，不自己判断同意状态）；"
        "闩锁之后才 init（reason = trigger_consent(8)）。",
        latch,
        [
            case("consent is granted but the trigger never latched -> no action",
                 latch, state(consent=1, triggered=0), 0),
            case("consent granted and the trigger latched -> init (reason 8)",
                 latch, state(consent=1, triggered=1), 0),
        ])
    out.append(_v)

    # ---- 同意回升：Core 只读宿主给的掩码 --------------------------------------
    recovery = plan([entry(0, trigger=0, requires_consent=1)])
    out.append(vector(
        "v038_consent_recovery_clears_skip",
        "同意回升后的重新评估：宿主必须清空整个 skipped_mask（core-abi.md §5.3），"
        "Core **只读它拿到的掩码** —— 清了就能再初始化，没清就仍然什么都不产出。",
        recovery,
        [
            case("consent denied -> skipped with reason 1",
                 recovery, state(consent=2, triggered=1), 0),
            case("consent granted later and the host cleared skipped_mask -> it can init again",
                 recovery, state(consent=1, triggered=1), 0),
            case("consent granted but the host did NOT clear skipped_mask -> still nothing",
                 recovery, state(consent=1, skipped=1, triggered=1), 0),
        ]))

    # ---- 被禁用与合规拒绝的先后 ----------------------------------------------
    disabled = plan([
        entry(0, trigger=0, requires_consent=1, enabled=0),
        entry(1, trigger=1),
    ])
    out.append(vector(
        "v039_disabled_mix",
        "被禁用与合规拒绝并存：被禁用的条目**连 skip 都不产出**（第 a 步），"
        "因此同意被拒时它也不会留下 skipped_mask 的位。",
        disabled,
        [
            case("a disabled sdk produces nothing even when consent is denied; the other one inits",
                 disabled, state(consent=2, triggered=0b11), 1),
            case("the same plan with consent granted -> still only the enabled sdk inits",
                 disabled, state(consent=1, triggered=0b11), 1),
        ]))

    # ---- event 不参与判定 ----------------------------------------------------
    ev = plan([entry(0, trigger=1, requires_consent=1)])
    out.append(vector(
        "v040_event_is_ignored",
        "`event` **不参与判定**（core-abi.md §5.0：trigger 是闩锁条件，"
        "Core 只读 state.triggered_mask）：同一个状态下换不同事件，输出必须完全一样。",
        ev,
        [
            case("event 0 -> init", ev, state(consent=1, triggered=2), 0),
            case("event 1 -> the same output", ev, state(consent=1, triggered=2), 1),
            case("event 4 -> the same output", ev, state(consent=1, triggered=2), 4),
        ]))

    # ---- Core 不读时钟 --------------------------------------------------------
    clock = plan([entry(0, trigger=1, requires_login=1, timeout_ms=0,
                        condition_timeout_ms=0)])
    out.append(vector(
        "v041_timeout_fields_ignored",
        "Core **不读时钟**（core-abi.md §5.3：超时由宿主计时后用 login_state 表达）："
        "`timeout_ms = 0` / `condition_timeout_ms = 0` 不改变任何判定 —— "
        "条件不满足时是 **pending**（不是 skip）。",
        clock,
        [
            case("condition_timeout_ms = 0 (no waiting) + login unknown -> pending, not a skip",
                 clock, state(triggered=2), 1),
            case("the same plan + login granted -> init",
                 clock, state(login=1, triggered=2), 1),
        ]))

    return out


def main():
    check_only = "--check" in sys.argv

    with io.open(VECTORS, encoding="utf-8") as f:
        data = json.load(f)

    total, failures = check_shipped(data)
    if failures:
        print("REFERENCE DISAGREES WITH THE SHIPPED VECTORS:")
        for vid, name, want, got in failures:
            print("  %s / %s\n    want %s\n    got  %s" % (vid, name, want, got))
        return 1
    print("reference agrees with all %d shipped cases" % total)

    if check_only:
        # ⚠️ **门禁跑的就是这一段**：参考实现与冻结向量的一致性此前
        #    **从来没有被任何 CI 检查过**。
        #    → 契约自检（用例数 / action-reason 闭集 / 四类边界覆盖）
        #      与「参考实现 ↔ 冻结向量」必须**同时**成立。
        problems, ctotal = check_contract(data)
        if problems:
            print("CONTRACT CHECK FAILED:")
            for p in problems:
                print("  - %s" % p)
            return 1
        print("contract check passed: %d cases, all four edge categories covered"
              % ctotal)
        # 文档里的计数漂移探测（文档写了「26 向量 / 64 用例」但真源已是别的数
        # → 文档成了一句谎话，而没有任何检查会发现）。
        facts = compute_facts(data)
        doc_problems, checked = check_doc_claims(facts, ROOT)
        if doc_problems:
            print("DOC COUNT DRIFT:")
            for p in doc_problems:
                print("  - %s" % p)
            print("")
            print("真源块应该写成（`golden/core/README.md`）：")
            for line in canonical_block(facts):
                print("  %s" % line)
            return 1
        print("doc counts agree with the source of truth (%s)"
              % ", ".join("%s=%d" % (k, checked[k]) for k in FACT_KINDS))
        return 0

    new = build_new() + build_edge_cases()
    new_ids = {v["id"] for v in new}
    if len(new_ids) != len(new):
        print("the generated set contains duplicate ids")
        return 1
    # Idempotent: a vector this script generates is *replaced*, not duplicated.
    data = [v for v in data if v["id"] not in new_ids]
    data.extend(new)

    # Ids must be **positional**: v001..vNNN, strictly increasing, in array order.
    #
    # Why this is a hard check and not a convention: a duplicated prefix
    # (two vectors both called `v017_...`) is invisible in the JSON but makes
    # every cross-end reference ambiguous - "v017" then means two different
    # things in the Kotlin runner, the Swift mirror and the PARITY table.
    # It already happened once; this check turns it into a build failure.
    for i, v in enumerate(data):
        want = "v%03d" % (i + 1)
        got = v["id"].split("_", 1)[0]
        if got != want:
            print(
                "vector id is not positional: #%d is %s but must be %s_..."
                % (i + 1, v["id"], want)
            )
            return 1
    seen = set()
    for v in data:
        if v["id"] in seen:
            print("duplicate vector id: %s" % v["id"])
            return 1
        seen.add(v["id"])

    # Everything must still agree with the reference.
    total, failures = check_shipped(data)
    if failures:
        print("SELF-CHECK FAILED:")
        for vid, name, want, got in failures:
            print("  %s / %s\n    want %s\n    got  %s" % (vid, name, want, got))
        return 1

    # 契约自检同样要过 —— 不然就等于「生成了一份不合契约的向量集」。
    problems, ctotal = check_contract(data)
    if problems:
        print("CONTRACT CHECK FAILED:")
        for p in problems:
            print("  - %s" % p)
        return 1

    with io.open(VECTORS, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write("\n")

    print("wrote %s: %d vectors, %d cases" % (VECTORS, len(data), total))

    # 文档里的计数现在多半已经漂了（向量数变了）。
    # ⚠️ 这里**只警告不失败**：写入是作者明确要求的动作；
    #    「门禁会不会红」由 `--check` 决定（`scripts/check-golden.sh` ⓪ 层跑它）。
    #    但警告必须**说清楚**——否则作者会以为「跑成功了就没事了」。
    facts = compute_facts(data)
    doc_problems, _checked = check_doc_claims(facts, ROOT)
    if doc_problems:
        print("")
        print("⚠️  文档里的计数已经漂了（`--check` 会判红）：")
        for p in doc_problems:
            print("  - %s" % p)
        print("")
        print("真源块应该写成（`golden/core/README.md`）：")
        for line in canonical_block(facts):
            print("  %s" % line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
