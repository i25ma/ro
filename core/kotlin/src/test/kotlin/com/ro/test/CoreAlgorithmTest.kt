package com.ro.test

import com.ro.core.RoAction
import com.ro.core.RoActionBuffer
import com.ro.core.RoActionType
import com.ro.core.RoConditionTimeout
import com.ro.core.RoConsentState
import com.ro.core.RoCore
import com.ro.core.RoLoginState
import com.ro.core.RoPlan
import com.ro.core.RoReason
import com.ro.core.RoSdkEntry
import com.ro.core.RoState
import com.ro.core.RoTrigger
import com.ro.golden.GoldenVectors
import com.ro.testkit.Check
import com.ro.testkit.SourceScan
import com.ro.testkit.TestRegistry

private fun entry(
    sdkId: Int,
    trigger: Int = RoTrigger.FIRST_FRAME,
    requiresConsent: Int = 0,
    requiresLogin: Int = 0,
    onConditionTimeout: Int = RoConditionTimeout.SKIP,
    depsMask: Int = 0,
    enabled: Int = 1,
    priority: Int = 100,
) = RoSdkEntry(
    sdkId = sdkId,
    priority = priority,
    trigger = trigger,
    requiresConsent = requiresConsent,
    requiresLogin = requiresLogin,
    onConditionTimeout = onConditionTimeout,
    depsMask = depsMask,
    enabled = enabled,
)

private fun planOf(vararg entries: RoSdkEntry) = RoPlan(entries = Array(entries.size) { entries[it] })

private fun run(plan: RoPlan, event: Int, state: RoState): List<RoAction> {
    val out = ArrayList<RoAction>()
    RoCore.onEvent(plan, event, 0L, state, out)
    return out
}

/**
 * **Core 算法**的分支覆盖测试。
 *
 * 目标：core-abi.md §5.1 的 **每一步**都有对应的命名用例，
 * 便于在没有覆盖率插件的离线环境里也能核对「哪条分支没被测到」。
 */
fun coreAlgorithmSuite(r: TestRegistry) {
    r.suite("CoreAlgorithm") {

        test("非法输入：plan 为 null → 返回 false + 空动作集") {
            val out = ArrayList<RoAction>()
            val ok = RoCore.onEvent(null, 1, 0L, RoState(), out)
            Check.assertFalse(ok, "null plan 必须返回 false")
            Check.assertEquals(emptyList<RoAction>(), out.toList(), "null plan 必须产出空动作集")
        }

        test("非法输入：state 为 null → 返回 false + 空动作集") {
            val out = ArrayList<RoAction>()
            val ok = RoCore.onEvent(planOf(entry(0)), 1, 0L, null, out)
            Check.assertFalse(ok, "null state 必须返回 false")
            Check.assertEquals(emptyList<RoAction>(), out.toList(), "null state 必须产出空动作集")
        }

        test("非法输入：entry_count 超过 32 → 整份计划被拒绝（不部分加载）") {
            val plan = RoPlan(entries = Array(1) { entry(0) }, entryCount = 99)
            val out = ArrayList<RoAction>()
            val ok = RoCore.onEvent(plan, 1, 0L, RoState(triggeredMask = 0b1111), out)
            Check.assertFalse(ok, "entry_count 越界必须返回 false")
            Check.assertEquals(emptyList<RoAction>(), out.toList(), "必须产出空动作集")
        }

        test("非法输入：entries 超过 32 条 → 整份计划被拒绝") {
            val plan = RoPlan(entries = Array(33) { entry(it) })
            val out = ArrayList<RoAction>()
            val ok = RoCore.onEvent(plan, 1, 0L, RoState(triggeredMask = 0b1111), out)
            Check.assertFalse(ok, "条目数越界必须返回 false")
            Check.assertEquals(emptyList<RoAction>(), out.toList(), "必须产出空动作集")
        }

        test("幂等：已执行 / 已跳过的 SDK 不再产出动作") {
            val plan = planOf(entry(0))
            val executed = run(plan, 1, RoState(triggeredMask = 0b0010, executedMask = 0b1))
            Check.assertEquals(emptyList<RoAction>(), executed, "已执行过就不能再 init")
            val skipped = run(plan, 1, RoState(triggeredMask = 0b0010, skippedMask = 0b1))
            Check.assertEquals(emptyList<RoAction>(), skipped, "已跳过就不能再上报 skip")
        }

        test("禁用（enabled = 0）：连 skip 都不产出") {
            val plan = planOf(entry(0, requiresConsent = 1, enabled = 0))
            val actions = run(
                plan,
                0,
                RoState(consentState = RoConsentState.DENIED, triggeredMask = 0b0001),
            )
            Check.assertEquals(emptyList<RoAction>(), actions, "被禁用的 SDK 不产出任何动作")
        }

        test("同意优先于 trigger：同意被拒 → 直接 skip（不再检查 trigger）") {
            val plan = planOf(entry(0, trigger = RoTrigger.FIRST_FRAME, requiresConsent = 1))
            val actions = run(
                plan,
                1,
                RoState(consentState = RoConsentState.DENIED, triggeredMask = 0),
            )
            Check.assertEquals(1, actions.size, "必须产出 1 条 skip")
            Check.assertEquals(RoActionType.SKIP_SDK, actions[0].action, "必须是 skip")
            Check.assertEquals(RoReason.CONSENT_DENIED, actions[0].reason, "reason 必须是 consent_denied")
        }

        test("同意状态未知 → skip(reason = consent_unknown)（安全默认）") {
            val plan = planOf(entry(0, requiresConsent = 1))
            val actions = run(plan, 0, RoState(consentState = RoConsentState.UNKNOWN, triggeredMask = 0b0001))
            Check.assertEquals(1, actions.size, "必须产出 1 条 skip")
            Check.assertEquals(RoReason.CONSENT_UNKNOWN, actions[0].reason, "reason 必须是 consent_unknown")
        }

        test("登录未满足 → 保持 pending（不产出任何动作）") {
            val plan = planOf(entry(0, requiresLogin = 1))
            val actions = run(
                plan,
                1,
                RoState(loginState = RoLoginState.UNKNOWN, triggeredMask = 0b0010),
            )
            Check.assertEquals(emptyList<RoAction>(), actions, "等登录期间不产出动作")
        }

        test("登出 + skip 策略 → 仍然 pending（登出 ≠ 永久拒绝）") {
            val plan = planOf(entry(0, requiresLogin = 1, onConditionTimeout = RoConditionTimeout.SKIP))
            val actions = run(
                plan,
                1,
                RoState(loginState = RoLoginState.LOGGED_OUT, triggeredMask = 0b0010),
            )
            Check.assertEquals(emptyList<RoAction>(), actions, "登出后仍然 pending，不产出 skip")
        }

        test("登出 + init_anyway → 直接 init，且 **跳过 trigger 检查**") {
            val plan = planOf(entry(0, requiresLogin = 1, onConditionTimeout = RoConditionTimeout.INIT_ANYWAY))
            val actions = run(
                plan,
                1,
                RoState(loginState = RoLoginState.LOGGED_OUT, triggeredMask = 0),
            )
            Check.assertEquals(1, actions.size, "必须产出 1 条 init")
            Check.assertEquals(RoActionType.INIT_SDK, actions[0].action, "必须是 init")
            Check.assertEquals(RoReason.TRIGGER_FIRST_FRAME, actions[0].reason, "reason 取该 entry 自己的 trigger")
        }

        test("trigger 是闩锁：到达之后一直成立") {
            val plan = planOf(entry(0, trigger = RoTrigger.FIRST_FRAME))
            val before = run(plan, 1, RoState(triggeredMask = 0))
            Check.assertEquals(emptyList<RoAction>(), before, "首帧还没到 → pending")
            val after = run(plan, 2, RoState(triggeredMask = 0b0010))
            Check.assertEquals(1, after.size, "首帧到了之后，idle 事件也会重新评估并初始化")
        }

        test("依赖：同一次调用内被依赖方 init 即视为满足") {
            val plan = planOf(entry(0), entry(1, depsMask = 0b1))
            val actions = run(plan, 1, RoState(triggeredMask = 0b0010))
            Check.assertEquals(2, actions.size, "两个 SDK 应当在同一次调用里都 init")
            Check.assertEquals(0, actions[0].sdkId, "输出顺序 = entries 顺序")
            Check.assertEquals(1, actions[1].sdkId, "输出顺序 = entries 顺序")
        }

        test("依赖：被依赖方尚未执行 → 依赖方保持 pending") {
            val plan = planOf(entry(0), entry(1, depsMask = 0b1))
            val actions = run(plan, 1, RoState(triggeredMask = 0b0010, executedMask = 0))
            // entry0 与 entry1 的 trigger 相同，但 entry1 依赖 entry0 → 同一次调用内满足
            Check.assertEquals(2, actions.size, "同一次调用内应当满足依赖")

            val onlyDependent = planOf(entry(1, depsMask = 0b10))
            val pending = run(onlyDependent, 1, RoState(triggeredMask = 0b0010))
            Check.assertEquals(emptyList<RoAction>(), pending, "被依赖方不在计划里 → 一直 pending")
        }

        test("依赖：被依赖方被跳过 → 依赖方连带跳过（reason = depend_blocked）") {
            val plan = planOf(entry(0, requiresConsent = 1), entry(1, depsMask = 0b1))
            val actions = run(
                plan,
                0,
                RoState(consentState = RoConsentState.DENIED, triggeredMask = 0b0011),
            )
            Check.assertEquals(2, actions.size, "应当产出 2 条 skip")
            Check.assertEquals(RoReason.CONSENT_DENIED, actions[0].reason, "第一个是同意被拒")
            Check.assertEquals(RoReason.DEPEND_BLOCKED, actions[1].reason, "第二个是 depend_blocked")
        }

        test("输出顺序 = entries 数组顺序（不按 priority 重排）") {
            val plan = planOf(
                entry(2, priority = 5),
                entry(0, priority = 10),
                entry(1, priority = 30),
            )
            val actions = run(plan, 1, RoState(triggeredMask = 0b0010))
            Check.assertEquals(listOf(2, 0, 1), actions.map { it.sdkId }, "Core 绝不重排")
        }

        test("不修改入参：state 与 plan 在调用前后完全不变") {
            val plan = planOf(entry(0, requiresConsent = 1))
            val state = RoState(consentState = RoConsentState.DENIED, triggeredMask = 0b0001)
            val before = state
            run(plan, 0, state)
            Check.assertEquals(before, state, "Core 不得修改传入的 state")
            Check.assertEquals(1, plan.entries.size, "Core 不得修改传入的 plan")
            Check.assertEquals(1, plan.entries[0].requiresConsent, "entry 不得被改动")
        }

        test("Core 绝不产出 reason 3/4/5 与 action 3（宿主专属）") {
            val vectors = GoldenVectors.load(SourceScan.goldenVectorsFile())
            val forbiddenReasons = setOf(RoReason.LOGIN_PENDING, RoReason.BUDGET, RoReason.CIRCUIT_OPEN)
            val out = ArrayList<RoAction>()
            for (vector in vectors) {
                for (goldenCase in vector.cases) {
                    out.clear()
                    RoCore.onEvent(vector.plan, goldenCase.event, goldenCase.nowMs, goldenCase.state, out)
                    for (action in out) {
                        Check.assertNotEquals(
                            RoActionType.REPORT,
                            action.action,
                            "Core 不得产出 ACTION_REPORT：${vector.id}/${goldenCase.name}",
                        )
                        Check.assertTrue(
                            action.reason !in forbiddenReasons,
                            "Core 不得产出 reason ${action.reason}：${vector.id}/${goldenCase.name}",
                        )
                        Check.assertTrue(
                            action.action == RoActionType.INIT_SDK || action.action == RoActionType.SKIP_SDK,
                            "Core 只能产出 init 或 skip：${vector.id}/${goldenCase.name}",
                        )
                    }
                }
            }
        }

        test("零分配通道（RoActionBuffer）与列表通道行为完全一致") {
            val vectors = GoldenVectors.load(SourceScan.goldenVectorsFile())
            val buffer = RoActionBuffer(RoCore.MAX_ENTRIES)
            val list = ArrayList<RoAction>()
            for (vector in vectors) {
                for (goldenCase in vector.cases) {
                    list.clear()
                    RoCore.onEvent(vector.plan, goldenCase.event, goldenCase.nowMs, goldenCase.state, list)
                    RoCore.onEventInto(vector.plan, goldenCase.event, goldenCase.nowMs, goldenCase.state, buffer)
                    Check.assertEquals(list.size, buffer.size, "两个通道的动作条数必须一致")
                    for (i in 0 until list.size) {
                        Check.assertEquals(list[i].action, buffer.actionAt(i), "action 必须一致")
                        Check.assertEquals(list[i].sdkId, buffer.sdkIdAt(i), "sdk_id 必须一致")
                        Check.assertEquals(list[i].reason, buffer.reasonAt(i), "reason 必须一致")
                    }
                }
            }
        }

        test("缓冲满了也不抛异常（只是丢弃多余的动作）") {
            val buffer = RoActionBuffer(1)
            val plan = planOf(entry(0), entry(1))
            val ok = RoCore.onEventInto(plan, 1, 0L, RoState(triggeredMask = 0b0010), buffer)
            Check.assertTrue(ok, "合法输入必须返回 true")
            Check.assertEquals(1, buffer.size, "超出容量的动作被丢弃，不抛异常")
        }
    }
}
