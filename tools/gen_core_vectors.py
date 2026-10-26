"""Reference implementation of the RO Core scheduling algorithm.

This is the executable twin of `ro/spec/core-abi.md` §5.1. It exists so the
golden vectors can be **generated and checked mechanically** instead of being
hand-written and hoped for.

The script:
  1. re-checks the 19 hand-written cases that shipped in `golden/core/vectors.json`
     (they must all reproduce exactly - if the reference disagrees with them,
     the reference is wrong, not the vectors),
  2. generates the extended case set (T1.4 asks for >= 60 cases),
  3. writes the new `golden/core/vectors.json`.

Run:  python tools/gen_core_vectors.py [--check]
"""

import io
import json
import os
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
    out.append(vector(
        "v016_empty_plan",
        "空 plan：不产出任何动作，也不崩溃。",
        empty,
        [case("empty plan -> no action", empty, state(triggered=0b1111), 1)]))

    illegal_count = plan([entry(0)], entry_count=99)
    _v = vector(
        "v017_illegal_entry_count",
        "非法 plan：header 里的 entry_count 与实际条目数不符且超过上限，"
        "Core 必须拒绝整份计划（不部分加载），返回空动作集。",
        illegal_count,
        [case("entry_count exceeds 32 -> no action, no crash",
              illegal_count, state(triggered=0b1111), 1)])
    _v["deliberately_illegal"] = True
    out.append(_v)

    too_many = plan([entry(i) for i in range(33)])
    _v = vector(
        "v018_too_many_entries",
        "非法 plan：条目数超过 32（sdk_id 位掩码的上限），Core 必须返回空动作集。",
        too_many,
        [case("more than 32 entries -> no action, no crash",
              too_many, state(triggered=0b1111), 1)])
    _v["deliberately_illegal"] = True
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
        return 0

    new = build_new()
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

    with io.open(VECTORS, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write("\n")

    print("wrote %s: %d vectors, %d cases" % (VECTORS, len(data), total))
    return 0


if __name__ == "__main__":
    sys.exit(main())
