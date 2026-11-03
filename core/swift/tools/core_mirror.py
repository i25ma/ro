#!/usr/bin/env python3
"""RO Swift Core 的 **逐行镜像**（验证用，不是发布产物）。

为什么有这个文件
----------------
本机 **没有 Swift 工具链**（`swiftc` 不存在），所以 Swift 代码 **无法在本地编译**。
为了让「算法是否正确」这件事 **可被机械验证**，这里用 Python 复刻
`Sources/RoCoreKit/RoCore.swift` 的算法本体与
`Sources/RoGoldenRunner/main.swift` 的输出格式，然后拿 **冻结向量** 跑一遍。

它能证明什么、不能证明什么
--------------------------
* ✅ 能证明：**调度算法**（core-abi.md §5.1 的每一步）与 **runner 输出格式**
  与参考实现（`tools/gen_core_vectors.py`）一致。
* ❌ 不能证明：Swift 代码 **能编译**、类型正确、无语法错误。
  那一环只能由 CI（macOS runner 上的 `swift build` / `swift test`）闭合。

镜像的维护规则
--------------
**Swift 侧改了算法，这里必须同步改**。两边的分支结构、比较顺序、位运算
都是一一对应的；`PARITY.md` 里的对照表就是按这两份代码写的。

用法::

    python tools/core_mirror.py --vectors ../../golden/core/vectors.json --out mirror.out
"""

import argparse
import io
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PACKAGE_ROOT = os.path.dirname(HERE)

# ---------------------------------------------------------------------------
# 枚举（与 Sources/RoCoreKit/RoEnums.swift 一一对应）
# ---------------------------------------------------------------------------
ACTION_NONE, ACTION_INIT, ACTION_SKIP, ACTION_REPORT = 0, 1, 2, 3
TRIGGER_BASE = 8
CONSENT_UNKNOWN, CONSENT_GRANTED, CONSENT_DENIED = 0, 1, 2
LOGIN_UNKNOWN, LOGIN_LOGGED_IN, LOGIN_LOGGED_OUT = 0, 1, 2
CONSENT_DENIED_REASON, CONSENT_UNKNOWN_REASON, DEPEND_BLOCKED_REASON = 1, 2, 7
MAX_ENTRIES = 32


def trigger_reason(trigger):
    """RoReason.triggerReason —— 用 &+ 语义（不 trap），合法输入下与 8+trigger 相同。"""
    return (TRIGGER_BASE + trigger) & 0xFFFFFFFF


def mask_bit(sdk_id):
    """RoCore.maskBit —— sdk_id >= 32 时返回 0（越界不 trap）。"""
    if sdk_id >= 32:
        return 0
    return 1 << sdk_id


def trigger_bit(trigger):
    """RoCore.triggerBit —— trigger >= 32 时返回 0（越界不 trap）。"""
    if trigger >= 32:
        return 0
    return 1 << trigger


# ---------------------------------------------------------------------------
# 核心算法（与 Sources/RoCoreKit/RoCore.swift 的 evaluate() 逐步骤对应）
# ---------------------------------------------------------------------------
def is_legal(plan):
    """RoCore.isLegal —— entry_count 与 entries.count **都** 要看。"""
    entry_count = plan.get("entry_count", 0)
    entries = plan.get("entries") or []
    return entry_count <= MAX_ENTRIES and len(entries) <= MAX_ENTRIES


def on_event(plan, event, now_ms, state):
    """RoCore.onEvent —— 返回 (action, sdk_id, reason) 列表；非法输入返回 []。"""
    out = []
    if plan is None:
        return out
    if not is_legal(plan):
        return out

    # §5.1 首行：local_exec / local_skip 由 state 的两个掩码初始化。
    # 掩码按 32 位处理（core-abi §5.5「实现必须忽略高位」）。
    executed = state.get("executed_mask", 0) & 0xFFFFFFFF
    skipped = state.get("skipped_mask", 0) & 0xFFFFFFFF
    triggered = state.get("triggered_mask", 0) & 0xFFFFFFFF
    local_exec = executed
    local_skip = skipped

    for entry in plan.get("entries") or []:
        sdk_id = entry["sdk_id"]
        bit = mask_bit(sdk_id)

        # (a) 被禁用 → 不产出动作（既不 init 也不 skip）
        if entry.get("enabled", 1) == 0:
            continue

        # (b) 幂等：已执行 → 不产出动作
        if (local_exec | executed) & bit != 0:
            continue

        # (b2) 幂等：已跳过 → 不产出动作
        if (local_skip | skipped) & bit != 0:
            continue

        # (c) 状态条件 —— 合规优先，不再检查 trigger
        if entry.get("requires_consent", 0) != 0 and state.get("consent_state", 0) != CONSENT_GRANTED:
            reason = CONSENT_DENIED_REASON if state.get("consent_state", 0) == CONSENT_DENIED else CONSENT_UNKNOWN_REASON
            out.append((ACTION_SKIP, sdk_id, reason))
            local_skip |= bit
            continue

        if entry.get("requires_login", 0) != 0 and state.get("login_state", 0) != LOGIN_LOGGED_IN:
            # 宿主用 login_state = logged_out 表示「等不到了」。
            if state.get("login_state", 0) == LOGIN_LOGGED_OUT and entry.get("on_condition_timeout", 0) == 1:
                out.append((ACTION_INIT, sdk_id, trigger_reason(entry["trigger"])))
                local_exec |= bit
            continue

        # (d) 顺序依赖
        deps = entry.get("deps_mask", 0)
        if deps != 0:
            if (local_exec | executed) & deps != deps:
                if (local_skip | skipped) & deps != 0:
                    out.append((ACTION_SKIP, sdk_id, DEPEND_BLOCKED_REASON))
                    local_skip |= bit
                continue

        # (e) trigger 闩锁
        if triggered & trigger_bit(entry.get("trigger", 1)) == 0:
            continue

        # (f) 初始化
        out.append((ACTION_INIT, sdk_id, trigger_reason(entry["trigger"])))
        local_exec |= bit

    return out


# ---------------------------------------------------------------------------
# runner 的输出格式（与 Sources/RoGoldenRunner/main.swift 一一对应）
# ---------------------------------------------------------------------------
def format_line(vector_id, case_name, actions):
    line = vector_id + "/" + case_name + ":"
    if actions:
        line += " "
        line += " | ".join("%d,%d,%d" % (a, s, r) for (a, s, r) in actions)
    return line


def run(vectors, latch_event=False):
    """跑全部向量，返回 (输出文本, 不一致数, 第一处不一致)。"""
    chunks = []
    mismatch_count = 0
    first_mismatch = None
    for vector in vectors:
        for case in vector["cases"]:
            state = dict(case["state"])
            if latch_event:
                state["triggered_mask"] = state.get("triggered_mask", 0) | (1 << case["event"])
            actual = on_event(vector["plan"], case["event"], case.get("now_ms", 0), state)
            chunks.append(format_line(vector["id"], case["name"], actual))
            expected = [(e["action"], e["sdk_id"], e["reason"]) for e in case.get("expect", [])]
            if actual != expected:
                mismatch_count += 1
                if first_mismatch is None:
                    first_mismatch = "golden mismatch: %s/%s\n  expected: %s\n  actual  : %s" % (
                        vector["id"], case["name"], expected, actual)
    return "\n".join(chunks) + "\n", mismatch_count, first_mismatch


def main():
    parser = argparse.ArgumentParser(description="RO Swift Core 的 Python 镜像（验证用）")
    parser.add_argument("--vectors", default=os.path.join(PACKAGE_ROOT, "..", "..", "golden", "core", "vectors.json"))
    parser.add_argument("--out", default=None)
    parser.add_argument("--latch-event", action="store_true")
    args = parser.parse_args()

    with io.open(args.vectors, encoding="utf-8") as handle:
        vectors = json.load(handle)

    output, mismatch_count, first_mismatch = run(vectors, latch_event=args.latch_event)

    if args.out:
        with io.open(args.out, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(output)
    else:
        sys.stdout.write(output)

    total = sum(len(v["cases"]) for v in vectors)
    if mismatch_count:
        sys.stderr.write((first_mismatch or "golden mismatch") + "\n")
        sys.stderr.write("共有 %d 个用例与 expect 不一致\n" % mismatch_count)
        return 1
    sys.stderr.write("mirror agrees with all %d cases (%d vectors)\n" % (total, len(vectors)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
