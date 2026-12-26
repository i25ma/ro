package com.ro.test

import com.ro.core.RoAction
import com.ro.core.RoActionBuffer
import com.ro.core.RoActionType
import com.ro.core.RoConditionTimeout
import com.ro.core.RoConsentState
import com.ro.core.RoCore
import com.ro.core.RoEvent
import com.ro.core.RoLoginState
import com.ro.core.RoPlan
import com.ro.core.RoReason
import com.ro.core.RoSdkEntry
import com.ro.core.RoState
import com.ro.core.RoTrigger
import com.ro.core.host.BudgetExecutor
import com.ro.core.host.CompositeSdkDisableGate
import com.ro.core.host.HealthGuard
import com.ro.core.host.HostExecutor
import com.ro.core.host.MainThreadDispatcher
import com.ro.core.host.PlanLoader
import com.ro.core.host.RoOrchestrator
import com.ro.core.host.SdkDisableGate
import com.ro.core.telemetry.RoClock
import com.ro.core.telemetry.SessionContext
import com.ro.core.telemetry.TelemetryClient
import com.ro.core.telemetry.TelemetryMode
import com.ro.core.telemetry.VariantProvider
import com.ro.core.trigger.ChoreographerFirstFrameHook
import com.ro.core.trigger.ChoreographerLike
import com.ro.core.trigger.ConsentTriggerSource
import com.ro.core.trigger.FirstFrameHook
import com.ro.core.trigger.IdleTriggerSource
import com.ro.core.trigger.ManualTriggerSource
import com.ro.core.trigger.OrchestratorTriggerSink
import com.ro.core.trigger.RoTriggers
import com.ro.core.trigger.TriggerSink
import com.ro.testkit.Check
import com.ro.testkit.TestRegistry
import java.io.File
import java.security.MessageDigest
import java.util.concurrent.CountDownLatch
import java.util.concurrent.RejectedExecutionException
import java.util.concurrent.TimeUnit
import kotlin.jvm.functions.Function3

// ---------------------------------------------------------------------------
// 本文件自己的小工具（**文件级私有**，不与别的测试文件重名）
// ---------------------------------------------------------------------------

/** 造一条 entry（默认值与 `RoSdkEntry` 的默认值一致）。 */
private fun covEntry(
    sdkId: Int,
    trigger: Int = RoTrigger.FIRST_FRAME,
    requiresConsent: Int = 0,
    requiresLogin: Int = 0,
    onConditionTimeout: Int = RoConditionTimeout.SKIP,
    depsMask: Int = 0,
    enabled: Int = 1,
    priority: Int = 100,
    timeoutMs: Int = 200,
) = RoSdkEntry(
    sdkId = sdkId,
    priority = priority,
    trigger = trigger,
    requiresConsent = requiresConsent,
    requiresLogin = requiresLogin,
    onConditionTimeout = onConditionTimeout,
    depsMask = depsMask,
    enabled = enabled,
    timeoutMs = timeoutMs,
)

/** 造一份计划（`entry_count` 默认等于条目数）。 */
private fun covPlan(vararg entries: RoSdkEntry, entryCount: Int = entries.size) =
    RoPlan(entries = Array(entries.size) { entries[it] }, entryCount = entryCount)

/** 走 **公开入口** [RoCore.onEvent] 跑一次，返回动作序列。 */
private fun publicActions(plan: RoPlan, state: RoState): List<RoAction> {
    val out = ArrayList<RoAction>()
    RoCore.onEvent(plan, RoEvent.FIRST_FRAME, 0L, state, out)
    return out
}

/**
 * `RoCore` 的 **私有算法内核** `evaluate`。
 *
 * 为什么需要反射：
 * `RoCore.evaluate` 声明成 `private inline fun`——Kotlin 会把它 **内联** 进
 * `onEvent` / `onEventInto`，同时在字节码里留一份同名私有方法（**永远不会被调用**）。
 * 于是「内联后的副本」被覆盖了，「内核本身」却一次都没跑过：
 * 公开入口能证明行为对，却证明不了 **内核没被改坏**。
 * 这里反射调用内核本身，断言它与公开入口 **逐条一致**。
 */
private val KERNEL: java.lang.reflect.Method = try {
    val method = RoCore::class.java.getDeclaredMethod(
        "evaluate",
        RoPlan::class.java,
        RoState::class.java,
        Function3::class.java,
    )
    method.isAccessible = true
    method
} catch (e: NoSuchMethodException) {
    throw AssertionError("RoCore 的私有算法内核 evaluate 找不到了（签名被改了？）", e)
}

/** 直接调用 **私有算法内核**，返回动作序列（与公开入口应当逐条一致）。 */
private fun kernelActions(plan: RoPlan, state: RoState): List<RoAction> {
    val collected = ArrayList<RoAction>()
    val sink = object : Function3<Int, Int, Int, Unit> {
        override fun invoke(p1: Int, p2: Int, p3: Int) {
            collected.add(RoAction(p1, p2, p3))
        }
    }
    KERNEL.invoke(RoCore, plan, state, sink)
    return collected
}

/** 一个只会禁用固定几个 sdk_id 的闸门（测试用）。 */
private class FixedGate(
    private val disabled: Set<Int>,
    private val reason: Int,
) : SdkDisableGate {
    override fun isDisabled(sdkId: Int): Boolean = sdkId in disabled
    override fun reasonOf(sdkId: Int): Int = if (sdkId in disabled) reason else RoReason.NONE
}

/** 记录 `post` 次数的主线程调度器（测试用）。 */
private class RecordingDispatcher : MainThreadDispatcher {
    var postCount: Int = 0
        private set

    override fun post(block: () -> Unit) {
        postCount++
        block()
    }

    override val isMainThread: Boolean = true
}

/** 只在第 N 次调用时抛异常的双时钟（测试用，模拟宿主时钟实现坏了）。 */
private class OneShotBrokenClock(private val failOnCall: Int) : RoClock {
    var calls: Int = 0
        private set

    override fun monoMs(): Long {
        calls++
        if (calls == failOnCall) throw IllegalStateException("宿主时钟坏了")
        return 0L
    }

    override fun wallMs(): Long = 0L
}

/** **每次**调用都抛异常的双时钟（测试用：宿主时钟实现彻底坏了）。 */
private class AlwaysBrokenClock : RoClock {
    var calls: Int = 0
        private set

    override fun monoMs(): Long {
        calls++
        throw IllegalStateException("宿主时钟彻底坏了")
    }

    override fun wallMs(): Long = 0L
}

// ---- plan.bin 的字节级补丁工具（按 spec/plan-layout.md §2 / §3 的偏移）----

private const val HEADER_STATIC_OFFSET = 12
private const val HEADER_STATIC_LEN = 16
private const val HEADER_DYNAMIC_OFFSET = 20
private const val HEADER_DYNAMIC_LEN = 24
private const val HEADER_STATIC_HASH = 44
private const val STATIC_SEGMENT_START = PlanLoader.HEADER_SIZE
private const val STATIC_ENTRY_START = PlanLoader.HEADER_SIZE + PlanLoader.STATIC_HEADER_SIZE

private fun readU32(bytes: ByteArray, offset: Int): Int =
    (bytes[offset].toInt() and 0xFF) or
        ((bytes[offset + 1].toInt() and 0xFF) shl 8) or
        ((bytes[offset + 2].toInt() and 0xFF) shl 16) or
        ((bytes[offset + 3].toInt() and 0xFF) shl 24)

private fun patchU32(bytes: ByteArray, offset: Int, value: Int) {
    bytes[offset] = (value and 0xFF).toByte()
    bytes[offset + 1] = ((value ushr 8) and 0xFF).toByte()
    bytes[offset + 2] = ((value ushr 16) and 0xFF).toByte()
    bytes[offset + 3] = ((value ushr 24) and 0xFF).toByte()
}

/**
 * 改完静态段之后 **重算** `static_hash`（头部偏移 44，32 字节）。
 *
 * 不重算的话，loader 会先在 hash 校验那里拒绝（plan-layout.md §2.1 第 2 条），
 * 根本走不到「字段非法」那几条分支——那就测不到真正想测的东西。
 */
private fun refreshStaticHash(bytes: ByteArray) {
    val staticOffset = readU32(bytes, HEADER_STATIC_OFFSET)
    val staticLen = readU32(bytes, HEADER_STATIC_LEN)
    val digest = MessageDigest.getInstance("SHA-256")
    digest.update(bytes, staticOffset, staticLen)
    val hash = digest.digest()
    for (i in 0 until 32) bytes[HEADER_STATIC_HASH + i] = hash[i]
}

/** 一个「entry 字段越界」的补丁用例（测试用）。 */
private data class FieldCase(
    val what: String,
    val offset: Int,
    val value: Int,
    val keyword: String,
)

/** 断言 loader **拒绝**了这份 plan，并检查拒绝原因里含有指定关键字。 */
private fun assertRejected(result: PlanLoader.PlanLoadResult, keyword: String, what: String) {
    Check.assertTrue(
        result is PlanLoader.PlanLoadResult.Rejected,
        "$what 必须被整份拒绝，实际：$result",
    )
    val reason = (result as PlanLoader.PlanLoadResult.Rejected).reason
    Check.assertTrue(
        reason.contains(keyword),
        "$what 的拒绝原因里应当含有 '$keyword'，实际：$reason",
    )
}

/**
 * **`com.ro.core` + `com.ro.core.host` + `com.ro.core.trigger` 的覆盖率补齐套件**。
 *
 * 缺口最大的三块：
 * · `RoCore`（纯函数 Core 的 **非法输入分支** 与少见的条件组合）；
 * · `HostExecutor`（超时 / 异常 / 适配器找不到 / 主线程调度 四条分支）；
 * · `HealthGuard`（熔断计数与恢复阈值）。
 *
 * ## 为什么要有这个套件
 *
 * 前面几个套件（`CoreAlgorithm` / `HostLayer` / `TriggerSources`）测的是 **主路径**；
 * 这里补的是 **主路径之外的分支**——它们在真机上一样会发生，只是更难被写到：
 *
 * | 块 | 补的是什么 | 规范依据 |
 * |---|---|---|
 * | `RoCore` | 跨事件的依赖、同意门闩的 **逐 SDK** 生效、trigger→reason 映射、`entry_count` 的语义、32 条上限的边界 | core-abi.md §3 / §5.1 / §4.3 |
 * | `RoPlan` | `equals` / `hashCode` / `toString`（数组字段的深比较） | core-abi.md §2 |
 * | `HostExecutor` | 后台线程池的 **成功 / 超时 / 异常**、主线程切换、兜底 catch、线程池关闭 | adapter-interface.md §4.1 |
 * | `HealthGuard` | 熔断阈值的 **越线那一次**、手动复位、跨会话快照与恢复 | core-abi.md §5.6 |
 * | `PlanLoader` | 每一条 **拒绝理由**（严格解码：任何一处对不上就整份拒绝） | plan-layout.md §2.1 / §4.3 |
 * | `CompositeSdkDisableGate` | 「任一子闸门命中即禁用」与原因归属 | core-abi.md §5.4 |
 * | `OrchestratorTriggerSink` | 事件号 → 编排器入口的映射 | core-abi.md §4.1 / §5.2 |
 */
fun coreCoverageSuite(r: TestRegistry) {
    r.suite("CoreCoverage") {

        // =====================================================================
        // 一、RoCore —— 纯调度器
        // =====================================================================

        test("Core：算法内核与公开入口逐条一致（Core 只有一份调度实现）") {
            // 覆盖 §5.1 的每一步：触发 / 幂等 / 同意 / 登录 / 依赖 / trigger 闩锁。
            val cases = listOf(
                Triple("全部满足 → init", covPlan(covEntry(0)), RoState(triggeredMask = 0b0010)),
                Triple("enabled=0 → 什么都不产出", covPlan(covEntry(0, enabled = 0)), RoState(triggeredMask = 0b0010)),
                Triple("已执行 → 幂等", covPlan(covEntry(0)), RoState(triggeredMask = 0b0010, executedMask = 0b1)),
                Triple("已跳过 → 幂等", covPlan(covEntry(0)), RoState(triggeredMask = 0b0010, skippedMask = 0b1)),
                Triple(
                    "同意被拒 → skip(consent_denied)",
                    covPlan(covEntry(0, requiresConsent = 1)),
                    RoState(consentState = RoConsentState.DENIED, triggeredMask = 0b0010),
                ),
                Triple(
                    "同意未知 → skip(consent_unknown)",
                    covPlan(covEntry(0, requiresConsent = 1)),
                    RoState(consentState = RoConsentState.UNKNOWN, triggeredMask = 0b0010),
                ),
                Triple(
                    "等登录 → pending",
                    covPlan(covEntry(0, requiresLogin = 1)),
                    RoState(loginState = RoLoginState.UNKNOWN, triggeredMask = 0b0010),
                ),
                Triple(
                    "登出 + skip → 仍然 pending",
                    covPlan(covEntry(0, requiresLogin = 1, onConditionTimeout = RoConditionTimeout.SKIP)),
                    RoState(loginState = RoLoginState.LOGGED_OUT, triggeredMask = 0b0010),
                ),
                Triple(
                    "登出 + init_anyway → 直接 init",
                    covPlan(covEntry(0, requiresLogin = 1, onConditionTimeout = RoConditionTimeout.INIT_ANYWAY)),
                    RoState(loginState = RoLoginState.LOGGED_OUT, triggeredMask = 0),
                ),
                Triple(
                    "依赖方不在计划里 → pending",
                    covPlan(covEntry(1, depsMask = 0b100)),
                    RoState(triggeredMask = 0b0010),
                ),
                Triple(
                    "依赖方已被跳过 → 连带跳过",
                    covPlan(covEntry(1, depsMask = 0b1)),
                    RoState(triggeredMask = 0b0010, skippedMask = 0b1),
                ),
                Triple(
                    "trigger 未到达 → pending",
                    covPlan(covEntry(0)),
                    RoState(triggeredMask = 0),
                ),
                Triple(
                    "同意门闩逐 SDK 生效",
                    covPlan(covEntry(0, requiresConsent = 1), covEntry(1)),
                    RoState(consentState = RoConsentState.DENIED, triggeredMask = 0b0010),
                ),
            )

            for ((name, plan, state) in cases) {
                val viaPublic = publicActions(plan, state)
                val viaKernel = kernelActions(plan, state)
                Check.assertEquals(
                    viaPublic,
                    viaKernel,
                    "算法内核与公开入口必须逐条一致：$name",
                )
            }

            // 顺带把每种组合的 **期望输出** 钉死（不只是「两边一样」）。
            Check.assertEquals(
                listOf(RoAction(RoActionType.INIT_SDK, 0, RoReason.TRIGGER_FIRST_FRAME)),
                kernelActions(covPlan(covEntry(0)), RoState(triggeredMask = 0b0010)),
                "条件全满足时必须产出 init + reason=trigger_first_frame",
            )
            Check.assertEquals(
                listOf(RoAction(RoActionType.SKIP_SDK, 0, RoReason.CONSENT_DENIED)),
                kernelActions(
                    covPlan(covEntry(0, requiresConsent = 1)),
                    RoState(consentState = RoConsentState.DENIED, triggeredMask = 0b0010),
                ),
                "同意被拒必须产出 skip + reason=consent_denied",
            )
            Check.assertEquals(
                listOf(RoAction(RoActionType.SKIP_SDK, 1, RoReason.DEPEND_BLOCKED)),
                kernelActions(
                    covPlan(covEntry(1, depsMask = 0b1)),
                    RoState(triggeredMask = 0b0010, skippedMask = 0b1),
                ),
                "被依赖方被跳过时依赖方必须连带跳过 + reason=depend_blocked",
            )
            Check.assertEquals(
                emptyList<RoAction>(),
                kernelActions(
                    covPlan(covEntry(0, requiresLogin = 1, onConditionTimeout = RoConditionTimeout.SKIP)),
                    RoState(loginState = RoLoginState.LOGGED_OUT, triggeredMask = 0b0010),
                ),
                "登出 + skip 策略必须保持 pending（core-abi.md §5.3）",
            )
        }

        test("Core：同意门闩只对声明了 requires:[consent] 的 SDK 生效（gate-semantics §5.3 / G-10）") {
            val plan = covPlan(covEntry(0, requiresConsent = 1), covEntry(1))
            val actions = publicActions(plan, RoState(consentState = RoConsentState.DENIED, triggeredMask = 0b0010))
            Check.assertEquals(2, actions.size, "两个 SDK 都要有结论")
            Check.assertEquals(RoActionType.SKIP_SDK, actions[0].action, "声明了同意的 SDK 必须被跳过")
            Check.assertEquals(RoReason.CONSENT_DENIED, actions[0].reason, "reason 必须是 consent_denied")
            Check.assertEquals(RoActionType.INIT_SDK, actions[1].action, "没声明同意的 SDK 必须照常初始化")
            Check.assertEquals(RoReason.TRIGGER_FIRST_FRAME, actions[1].reason, "reason 取该 entry 自己的 trigger")
        }

        test("Core：跨事件的依赖 —— 被依赖方已在 executed_mask → 依赖方直接 init") {
            // 这是 core-abi.md §5.2「skipped_mask / executed_mask 由宿主持有」的用武之地：
            // 被依赖方在 **上一次事件** 里就初始化完了，本次事件里依赖方应当立刻放行。
            val plan = covPlan(covEntry(1, depsMask = 0b1))
            val actions = publicActions(plan, RoState(triggeredMask = 0b0010, executedMask = 0b1))
            Check.assertEquals(1, actions.size, "依赖已满足时必须产出 1 条动作")
            Check.assertEquals(RoActionType.INIT_SDK, actions[0].action, "必须是 init")
            Check.assertEquals(1, actions[0].sdkId, "被初始化的应当是依赖方")
        }

        test("Core：跨事件的依赖 —— 被依赖方已在 skipped_mask → 依赖方连带跳过（reason=depend_blocked）") {
            val plan = covPlan(covEntry(1, depsMask = 0b1))
            val actions = publicActions(plan, RoState(triggeredMask = 0b0010, skippedMask = 0b1))
            Check.assertEquals(1, actions.size, "必须产出 1 条动作")
            Check.assertEquals(RoActionType.SKIP_SDK, actions[0].action, "必须是 skip")
            Check.assertEquals(RoReason.DEPEND_BLOCKED, actions[0].reason, "reason 必须是 depend_blocked")
        }

        test("Core：trigger → reason 的映射是 8/9/10/11（core-abi.md §4.3）") {
            val expected = listOf(
                RoReason.TRIGGER_CONSENT,
                RoReason.TRIGGER_FIRST_FRAME,
                RoReason.TRIGGER_IDLE,
                RoReason.TRIGGER_MANUAL,
            )
            for (trigger in 0..3) {
                val plan = covPlan(covEntry(0, trigger = trigger))
                val actions = publicActions(plan, RoState(triggeredMask = 1 shl trigger))
                Check.assertEquals(1, actions.size, "trigger=$trigger 必须产出 1 条动作")
                Check.assertEquals(
                    expected[trigger],
                    actions[0].reason,
                    "trigger=$trigger 的 reason 必须是 ${expected[trigger]}",
                )
            }
        }

        test("Core：entry_count 只用于合法性判定，实际按 entries 数组评估（core-abi.md §3）") {
            // 头部声明 1 条、数组里却有 2 条：Core **不要求二者相等**，
            // 只看「有没有超过 32」；评估时遍历的是 entries 数组本身。
            val plan = covPlan(covEntry(0), covEntry(1), entryCount = 1)
            Check.assertTrue(RoCore.isLegal(plan), "entry_count=1 且条目数=2 属于合法计划")
            val actions = publicActions(plan, RoState(triggeredMask = 0b0010))
            Check.assertEquals(2, actions.size, "entries 数组里的两条都要被评估")
            Check.assertEquals(listOf(0, 1), actions.map { it.sdkId }, "输出顺序 = entries 数组顺序")
        }

        test("Core：32 条刚好合法，33 条整体拒绝（core-abi.md §2 / §3）") {
            val legal = covPlan(*Array(32) { covEntry(it) })
            Check.assertTrue(RoCore.isLegal(legal), "32 条必须合法")
            val ok = publicActions(legal, RoState(triggeredMask = 0b0010))
            Check.assertEquals(32, ok.size, "32 条都要被评估")

            val illegal = covPlan(*Array(33) { covEntry(it) })
            Check.assertFalse(RoCore.isLegal(illegal), "33 条必须非法")
            Check.assertEquals(
                emptyList<RoAction>(),
                publicActions(illegal, RoState(triggeredMask = 0b0010)),
                "非法计划必须整份拒绝，绝不部分加载",
            )
        }

        // =====================================================================
        // 二、RoPlan —— 逻辑计划的值语义
        // =====================================================================

        test("RoPlan：内容相同的计划相等且哈希相同；任一字段不同则不等") {
            val a = RoPlan(
                entries = arrayOf(covEntry(0), covEntry(1)),
                entryCount = 2,
                consentMode = 1,
                consentTimeoutMs = 800,
                onTimeoutDeny = 1,
                initBudgetMs = 350,
            )
            val b = RoPlan(
                entries = arrayOf(covEntry(0), covEntry(1)),
                entryCount = 2,
                consentMode = 1,
                consentTimeoutMs = 800,
                onTimeoutDeny = 1,
                initBudgetMs = 350,
            )
            Check.assertEquals(a, b, "字段全同的两份计划必须相等（entries 按内容比较）")
            Check.assertEquals(a.hashCode(), b.hashCode(), "相等的计划哈希必须相同")

            val differentEntryCount = RoPlan(
                entries = arrayOf(covEntry(0), covEntry(1)),
                entryCount = 1,
                consentMode = 1,
                consentTimeoutMs = 800,
                onTimeoutDeny = 1,
                initBudgetMs = 350,
            )
            Check.assertNotEquals(a, differentEntryCount, "entry_count 不同必须不相等")

            val differentBudget = RoPlan(
                entries = arrayOf(covEntry(0), covEntry(1)),
                entryCount = 2,
                consentMode = 1,
                consentTimeoutMs = 800,
                onTimeoutDeny = 1,
                initBudgetMs = 351,
            )
            Check.assertNotEquals(a, differentBudget, "init 预算不同必须不相等")

            Check.assertFalse(a.equals("不是 RoPlan"), "与别的类型比较必须不相等")
            Check.assertTrue(a.equals(a), "与自己比较必须相等")
        }

        test("RoPlan：toString 如实反映 entry_count 与 entries.size 的差异") {
            val plan = covPlan(covEntry(0), covEntry(1), entryCount = 7)
            val text = plan.toString()
            Check.assertTrue(text.contains("entryCount=7"), "toString 必须写出 entry_count，实际：$text")
            Check.assertTrue(text.contains("entries=2"), "toString 必须写出实际条目数，实际：$text")
        }

        // =====================================================================
        // 三、HostExecutor —— 宿主执行层
        // =====================================================================

        test("HostExecutor：后台线程池里初始化成功 → OK，预算按实际耗时记账") {
            val adapter = FakeAdapter(sdkId = 0)
            val clock = FakeClock()
            val budget = BudgetExecutor(1_000)
            val pool = HostExecutor.defaultBackgroundPool(1)
            val executor = HostExecutor(
                adapterFactory = FakeFactory(mapOf(0 to adapter)),
                budget = budget,
                background = pool,
                clock = clock,
            )
            try {
                val outcome = executor.executeInit(covEntry(0, timeoutMs = 500), 0)
                Check.assertEquals(HostExecutor.InitOutcome.OK, outcome, "初始化成功必须是 OK")
                Check.assertEquals(1, adapter.initCount, "适配器必须被调用一次")
                Check.assertEquals(500, adapter.lastTimeoutMs, "超时预算必须原样传给适配器")
                Check.assertEquals(1, executor.succeededInitCount, "成功计数必须是 1")
                Check.assertEquals(0, executor.totalInitMs, "假时钟不动 → 累计耗时必须是 0")
                Check.assertEquals(0, budget.spentMs, "预算记账用真实耗时，假时钟下必须是 0")
            } finally {
                executor.close()
            }
        }

        test("HostExecutor：适配器在后台线程抛异常 → EXCEPTION（异常被隔离），并计入熔断") {
            val boom = FakeAdapter(sdkId = 0) { _, _ -> throw IllegalStateException("boom") }
            val clock = FakeClock()
            val guard = HealthGuard(failureThreshold = 3)
            val pool = HostExecutor.defaultBackgroundPool(1)
            val executor = HostExecutor(
                adapterFactory = FakeFactory(mapOf(0 to boom)),
                healthGuard = guard,
                budget = BudgetExecutor(10_000),
                background = pool,
                clock = clock,
            )
            try {
                val outcome = executor.executeInit(covEntry(0), 0)
                Check.assertEquals(HostExecutor.InitOutcome.EXCEPTION, outcome, "适配器抛异常必须是 EXCEPTION")
                Check.assertEquals(1, boom.initCount, "适配器被调用过一次")
                Check.assertEquals(1, guard.failureCount(0), "失败必须计入连续失败计数")
                Check.assertFalse(guard.isCircuitOpen(0), "只失败 1 次不该熔断")
                Check.assertEquals(0, executor.succeededInitCount, "失败不算成功初始化")
            } finally {
                executor.close()
            }
        }

        test("HostExecutor：init 超时 → TIMEOUT（超时被记账，工作被中断）") {
            // 适配器一直阻塞，直到测试结束才放行 → 必然超时（结果确定，不依赖机器快慢）。
            val release = CountDownLatch(1)
            val blocked = FakeAdapter(sdkId = 0) { _, _ -> release.await(30, TimeUnit.SECONDS) }
            val clock = FakeClock()
            val guard = HealthGuard(failureThreshold = 3)
            val pool = HostExecutor.defaultBackgroundPool(1)
            val executor = HostExecutor(
                adapterFactory = FakeFactory(mapOf(0 to blocked)),
                healthGuard = guard,
                budget = BudgetExecutor(10_000),
                background = pool,
                clock = clock,
            )
            try {
                val outcome = executor.executeInit(covEntry(0, timeoutMs = 50), 0)
                Check.assertEquals(HostExecutor.InitOutcome.TIMEOUT, outcome, "超时必须是 TIMEOUT")
                Check.assertEquals(1, guard.failureCount(0), "超时也要计入连续失败计数")
                Check.assertEquals(0, executor.succeededInitCount, "超时不算成功初始化")
            } finally {
                release.countDown()
                executor.close()
            }
        }

        test("HostExecutor：需要主线程的适配器 → 必须经主线程调度器派发（adapter-interface §4.1）") {
            val mainThreadAdapter = FakeAdapter(sdkId = 0, requiresMainThread = true)
            val workerAdapter = FakeAdapter(sdkId = 1, requiresMainThread = false)
            val dispatcher = RecordingDispatcher()
            val clock = FakeClock()
            val pool = HostExecutor.defaultBackgroundPool(2)
            val executor = HostExecutor(
                adapterFactory = FakeFactory(mapOf(0 to mainThreadAdapter, 1 to workerAdapter)),
                budget = BudgetExecutor(10_000),
                mainThread = dispatcher,
                background = pool,
                clock = clock,
            )
            try {
                Check.assertEquals(
                    HostExecutor.InitOutcome.OK,
                    executor.executeInit(covEntry(0), 0),
                    "主线程适配器初始化必须成功",
                )
                Check.assertEquals(1, dispatcher.postCount, "声明了 requiresMainThread 就必须派发到主线程")
                Check.assertEquals(1, mainThreadAdapter.initCount, "主线程适配器必须被调用一次")

                Check.assertEquals(
                    HostExecutor.InitOutcome.OK,
                    executor.executeInit(covEntry(1), 1),
                    "工作线程适配器初始化必须成功",
                )
                Check.assertEquals(1, dispatcher.postCount, "没声明 requiresMainThread 就不该走主线程")
                Check.assertEquals(1, workerAdapter.initCount, "工作线程适配器必须被调用一次")
            } finally {
                executor.close()
            }
        }

        test("HostExecutor：宿主时钟在**读耗时**时炸了 → init 仍然算成功（时钟的锅不许算到 SDK 头上）") {
            // ⚠️ **这条断言的语义是被改过的**（改的是**代码**，不是断言）。
            //   此前时钟在读耗时处抛异常 → 被兜底 `catch` 接住 → 记成 `EXCEPTION`
            //   → `healthGuard.onFailure()` → **计入连续失败计数**。
            //   也就是说：**宿主时钟坏一次，就足以把 SDK 判成失败、进而打开熔断**——
            //   而那个 SDK 本身好得很。这比「异常逃出去」还糟。
            //   现在读不到时间就记 0：**适配器成功就是成功**。
            val adapter = FakeAdapter(sdkId = 0)
            val clock = OneShotBrokenClock(failOnCall = 2)
            val guard = HealthGuard(failureThreshold = 3)
            val executor = HostExecutor(
                adapterFactory = FakeFactory(mapOf(0 to adapter)),
                healthGuard = guard,
                budget = BudgetExecutor(10_000),
                clock = clock,
            )
            val outcome = executor.executeInit(covEntry(0), 0)
            Check.assertEquals(HostExecutor.InitOutcome.OK, outcome, "适配器成功就是成功——时钟坏了不许改判")
            Check.assertEquals(0, guard.failureCount(0), "时钟故障不许计入 SDK 的连续失败计数")
            Check.assertEquals(1, executor.succeededInitCount, "成功的 init 必须计入成功计数")
            Check.assertEquals(0, executor.totalInitMs, "读不到时间就记 0")
        }

        test("HostExecutor：宿主时钟**一直**炸了也不许把游戏带崩 → OK，耗时记 0") {
            // ⚠️ 这条钉的是**真缺陷**：上一条用的是「只抛一次」的假时钟，
            //   兜底 `catch` 里那次 `clock.monoMs()` 正好**没抛** → 缺陷被放过。
            //   时钟**每次都抛**时，两条路都会让异常逃出 `executeInit()`：
            //   ① 第一次取时钟（在 `try` 之外）就抛 → 直接逃出去；
            //   ② 就算第一次不抛，兜底 `catch` 里再取一次也会抛 → 同样逃出去。
            //   → 「连 init 炸了也不许把游戏带崩」这个承诺当时是**假的**。
            val adapter = FakeAdapter(sdkId = 0)
            val executor = HostExecutor(
                adapterFactory = FakeFactory(mapOf(0 to adapter)),
                healthGuard = HealthGuard(failureThreshold = 3),
                budget = BudgetExecutor(10_000),
                clock = AlwaysBrokenClock(),
            )
            val outcome = executor.executeInit(covEntry(0), 0)
            Check.assertEquals(HostExecutor.InitOutcome.OK, outcome, "时钟坏了不许把 init 拖成异常")
            Check.assertEquals(1, adapter.initCount, "适配器必须真的被调用过")
            Check.assertEquals(0, executor.totalInitMs, "读不到时间就记 0")
        }

        test("HostExecutor：宿主时钟一直炸 + 适配器抛异常 → 兜底仍是 EXCEPTION（不许逃出去）") {
            val boom = FakeAdapter(sdkId = 0) { _, _ -> throw IllegalStateException("boom") }
            val executor = HostExecutor(
                adapterFactory = FakeFactory(mapOf(0 to boom)),
                healthGuard = HealthGuard(failureThreshold = 3),
                budget = BudgetExecutor(10_000),
                clock = AlwaysBrokenClock(),
            )
            val outcome = executor.executeInit(covEntry(0), 0)
            Check.assertEquals(HostExecutor.InitOutcome.EXCEPTION, outcome, "兜底分支必须把异常转成 EXCEPTION")
            Check.assertEquals(1, boom.initCount, "适配器必须真的被调用过")
        }

        test("HostExecutor：close() 之后工作线程池被关闭（不再接受新任务）") {
            val pool = HostExecutor.defaultBackgroundPool(1)
            val executor = HostExecutor(
                adapterFactory = FakeFactory(emptyMap()),
                budget = BudgetExecutor(350),
                background = pool,
                clock = FakeClock(),
            )
            executor.close()
            var rejected = false
            try {
                pool.submit { }
            } catch (e: RejectedExecutionException) {
                rejected = true
            }
            Check.assertTrue(rejected, "close() 之后线程池必须拒绝新任务")
        }

        test("HostExecutor 的 Companion：defaultBackgroundPool 造出来的线程是守护线程且名为 ro-init") {
            val pool = HostExecutor.defaultBackgroundPool(1)
            try {
                val threadName = pool.submit<String> { Thread.currentThread().name }.get(5, TimeUnit.SECONDS)
                val daemon = pool.submit<Boolean> { Thread.currentThread().isDaemon }.get(5, TimeUnit.SECONDS)
                Check.assertEquals("ro-init", threadName, "工作线程名必须是 ro-init")
                Check.assertTrue(daemon, "工作线程必须是守护线程（不许拖住进程退出）")
            } finally {
                pool.shutdownNow()
            }
        }

        test("HostExecutor：宿主线程被中断 → EXCEPTION，且中断标记必须被保留（不许被吞掉）") {
            // ⚠️ **必须让初始化阻塞在闩锁上**（见 `FakeAdapter.initGate`）：
            //    否则适配器可能在调用方的中断**被察觉之前**就完成 → `future.get()` 直接返回 →
            //    这次 init 被记成 OK 而不是 EXCEPTION → 这条用例**偶发红**。
            val gate = java.util.concurrent.CountDownLatch(1)
            val adapter = FakeAdapter(sdkId = 0, initGate = gate)
            val clock = FakeClock()
            val pool = HostExecutor.defaultBackgroundPool(1)
            val executor = HostExecutor(
                adapterFactory = FakeFactory(mapOf(0 to adapter)),
                budget = BudgetExecutor(10_000),
                background = pool,
                clock = clock,
            )
            try {
                // 宿主线程在等待 init 结果时被中断（例如宿主正在被拆除）。
                Thread.currentThread().interrupt()
                val outcome = executor.executeInit(covEntry(0, timeoutMs = 5_000), 0)
                Check.assertEquals(HostExecutor.InitOutcome.EXCEPTION, outcome, "被中断的 init 必须记为 EXCEPTION")
                Check.assertTrue(
                    Thread.currentThread().isInterrupted,
                    "中断标记必须被保留下来交给上层处理（吞掉中断是经典 bug）",
                )
            } finally {
                // 先放行工作线程（它可能还卡在 initGate 上），再清掉本测试留下的中断标记。
                gate.countDown()
                Thread.interrupted()
                executor.close()
            }
        }

        test("HostExecutor：默认主线程调度器 → 需要主线程的适配器照样初始化成功") {
            // 不传 mainThread → 用默认的 ImmediateMainThreadDispatcher（同步执行）。
            val adapter = FakeAdapter(sdkId = 0, requiresMainThread = true)
            val pool = HostExecutor.defaultBackgroundPool(1)
            val executor = HostExecutor(
                adapterFactory = FakeFactory(mapOf(0 to adapter)),
                budget = BudgetExecutor(10_000),
                background = pool,
                clock = FakeClock(),
            )
            try {
                Check.assertEquals(
                    HostExecutor.InitOutcome.OK,
                    executor.executeInit(covEntry(0), 0),
                    "默认调度器下初始化必须成功",
                )
                Check.assertEquals(1, adapter.initCount, "适配器必须被调用一次")
            } finally {
                executor.close()
            }
        }

        test("HostExecutor 的 Companion：defaultBackgroundPool 不传参数 → 默认 2 个线程") {
            val pool = HostExecutor.defaultBackgroundPool()
            try {
                val running = pool.submit<Int> { 1 }.get(5, TimeUnit.SECONDS)
                Check.assertEquals(1, running, "默认线程池也必须能正常执行任务")
            } finally {
                pool.shutdownNow()
            }
        }

        test("HostExecutor：禁用闸门命中 → CIRCUIT_OPEN，且上报的是闸门给的原因") {
            val adapter = FakeAdapter(sdkId = 0)
            val clock = FakeClock()
            val transport = RecordingTransport()
            val telemetry = TelemetryClient(
                session = SessionContext("session-gate", clock),
                transport = transport,
            )
            val executor = HostExecutor(
                adapterFactory = FakeFactory(mapOf(0 to adapter)),
                budget = BudgetExecutor(350),
                clock = clock,
                telemetry = telemetry,
                disableGate = FixedGate(setOf(0), RoReason.DISABLED),
            )
            val outcome = executor.executeInit(covEntry(0), 0)
            Check.assertEquals(HostExecutor.InitOutcome.CIRCUIT_OPEN, outcome, "被闸门禁用时必须是 CIRCUIT_OPEN")
            Check.assertEquals(0, adapter.initCount, "被禁用时绝不许调用适配器")

            telemetry.flush(force = true)
            val skipped = transport.sent.filter { it.type.eventType == "ro.sdk.init.skipped" }
            Check.assertEquals(1, skipped.size, "应当上报一条 ro.sdk.init.skipped")
            Check.assertEquals("disabled", skipped[0].payload.reason, "reason 必须是闸门给的 disabled")
        }

        // =====================================================================
        // 四、HealthGuard —— 连续失败计数 + 熔断（core-abi.md §5.6）
        // =====================================================================

        test("HealthGuard：连续失败到阈值才打开熔断，且只在越线那一次返回 true") {
            val guard = HealthGuard(failureThreshold = 3)
            Check.assertFalse(guard.onFailure(0), "第 1 次失败不该打开熔断")
            Check.assertEquals(1, guard.failureCount(0), "第 1 次失败后计数是 1")
            Check.assertFalse(guard.onFailure(0), "第 2 次失败不该打开熔断")
            Check.assertEquals(2, guard.failureCount(0), "第 2 次失败后计数是 2")
            Check.assertTrue(guard.onFailure(0), "第 3 次失败（越线那一次）必须打开熔断并返回 true")
            Check.assertTrue(guard.isCircuitOpen(0), "熔断必须已打开")
            Check.assertFalse(guard.onFailure(0), "熔断打开后再失败不得重复上报「刚刚打开」")
            Check.assertEquals(4, guard.failureCount(0), "计数必须继续累加")
        }

        test("HealthGuard：成功一次 → 计数清零 + 熔断关闭") {
            val guard = HealthGuard(failureThreshold = 2)
            guard.onFailure(0)
            guard.onFailure(0)
            Check.assertTrue(guard.isCircuitOpen(0), "连续失败 2 次必须熔断")
            guard.onSuccess(0)
            Check.assertEquals(0, guard.failureCount(0), "成功后失败计数必须清零")
            Check.assertFalse(guard.isCircuitOpen(0), "成功后熔断必须关闭")
        }

        test("HealthGuard：reset() 手动清零（客户在设置页点「重试」）") {
            val guard = HealthGuard(failureThreshold = 1)
            guard.onFailure(3)
            Check.assertTrue(guard.isCircuitOpen(3), "失败 1 次（阈值 1）必须熔断")
            guard.reset(3)
            Check.assertEquals(0, guard.failureCount(3), "reset 后计数必须是 0")
            Check.assertFalse(guard.isCircuitOpen(3), "reset 后熔断必须关闭")
        }

        test("HealthGuard：snapshot() 只导出有失败记录的 SDK") {
            val guard = HealthGuard(failureThreshold = 3)
            Check.assertEquals(emptyMap<Int, Int>(), guard.snapshot(), "没有失败时快照必须为空")
            guard.onFailure(2)
            guard.onFailure(7)
            val snapshot = guard.snapshot()
            Check.assertEquals(2, snapshot.size, "快照里应当只有 2 个 SDK")
            Check.assertEquals(1, snapshot[2], "sdk 2 的失败计数是 1")
            Check.assertEquals(1, snapshot[7], "sdk 7 的失败计数是 1")
            Check.assertFalse(snapshot.containsKey(0), "没失败的 SDK 不得进快照")
        }

        test("HealthGuard：restore() 恢复计数，并按阈值重开熔断；越界 sdk_id 被忽略") {
            val guard = HealthGuard(failureThreshold = 2)
            guard.restore(mapOf(0 to 2, 1 to 1, 99 to 5))
            Check.assertEquals(2, guard.failureCount(0), "恢复后计数必须是 2")
            Check.assertTrue(guard.isCircuitOpen(0), "恢复的计数达到阈值 → 熔断必须打开")
            Check.assertEquals(1, guard.failureCount(1), "恢复后计数必须是 1")
            Check.assertFalse(guard.isCircuitOpen(1), "恢复的计数没到阈值 → 熔断必须关闭")
            Check.assertEquals(0, guard.failureCount(99), "越界的 sdk_id 必须被忽略（不许越界写数组）")
            Check.assertFalse(guard.isCircuitOpen(99), "越界的 sdk_id 不可能有熔断")
        }

        test("HealthGuard：越界的 sdk_id 一律当作「没有失败」，且不崩") {
            val guard = HealthGuard(failureThreshold = 1)
            Check.assertEquals(0, guard.failureCount(99), "越界 sdk_id 的失败计数必须是 0")
            Check.assertFalse(guard.isCircuitOpen(99), "越界 sdk_id 不可能有熔断")
            Check.assertFalse(guard.onFailure(99), "越界 sdk_id 的失败不得打开熔断")
            guard.onSuccess(99)
            guard.reset(99)
            Check.assertEquals(0, guard.failureCount(99), "越界 sdk_id 的一切操作都不得留下痕迹")
        }

        // =====================================================================
        // 五、PlanLoader —— 严格解码（plan-layout.md §2.1）
        // =====================================================================

        test("PlanLoader：文件不存在 → 整份拒绝（fail-safe 降级）") {
            val dir = tempDir("plan-missing")
            val file = File(dir, "not-there.bin")
            val result = PlanLoader.load(file)
            assertRejected(result, "plan 文件不存在", "文件不存在")
        }

        test("PlanLoader：从文件加载合法计划 → 成功（与从字节加载等价）") {
            val bytes = PlanBinaryBuilder().build(
                entries = listOf(
                    PlanBinaryBuilder.Entry(sdkId = 0, adapterId = 2, trigger = 1),
                    PlanBinaryBuilder.Entry(sdkId = 3, adapterId = 4, trigger = 2),
                ),
            )
            val dir = tempDir("plan-file")
            val file = File(dir, "plan.bin")
            file.writeBytes(bytes)

            val result = PlanLoader.load(file)
            Check.assertTrue(result is PlanLoader.PlanLoadResult.Loaded, "合法文件必须加载成功，实际：$result")
            val loaded = result as PlanLoader.PlanLoadResult.Loaded
            Check.assertEquals(2, loaded.plan.entries.size, "条目数不对")
            Check.assertEquals(4, loaded.adapterIds[1], "adapter_id 不对")
            Check.assertEquals(loaded.header.magic, "ROPL", "magic 必须是 ROPL")
            Check.assertEquals(64, loaded.header.staticHash.length, "static_hash 必须是 32 字节的十六进制文本")
        }

        test("PlanLoader：static_offset 不对 → 整份拒绝") {
            val bytes = PlanBinaryBuilder().build(entries = listOf(PlanBinaryBuilder.Entry(sdkId = 0)))
            patchU32(bytes, HEADER_STATIC_OFFSET, 100)
            assertRejected(PlanLoader.load(bytes), "static_offset", "static_offset 不是 96")
        }

        test("PlanLoader：static_len 太小 → 整份拒绝") {
            val bytes = PlanBinaryBuilder().build(entries = listOf(PlanBinaryBuilder.Entry(sdkId = 0)))
            patchU32(bytes, HEADER_STATIC_LEN, 0)
            assertRejected(PlanLoader.load(bytes), "static_len", "static_len 小于静态段头长度")
        }

        test("PlanLoader：静态段越界 → 整份拒绝") {
            val bytes = PlanBinaryBuilder().build(entries = listOf(PlanBinaryBuilder.Entry(sdkId = 0)))
            patchU32(bytes, HEADER_STATIC_LEN, bytes.size)
            assertRejected(PlanLoader.load(bytes), "静态段越界", "静态段长度超出文件末尾")
        }

        test("PlanLoader：dynamic_offset 不对 → 整份拒绝") {
            val bytes = PlanBinaryBuilder().build(entries = listOf(PlanBinaryBuilder.Entry(sdkId = 0)))
            patchU32(bytes, HEADER_DYNAMIC_OFFSET, 0)
            assertRejected(PlanLoader.load(bytes), "dynamic_offset", "dynamic_offset 不是 static 段末尾")
        }

        test("PlanLoader：动态段越界 → 整份拒绝") {
            val bytes = PlanBinaryBuilder().build(entries = listOf(PlanBinaryBuilder.Entry(sdkId = 0)))
            patchU32(bytes, HEADER_DYNAMIC_LEN, bytes.size)
            assertRejected(PlanLoader.load(bytes), "动态段越界", "动态段长度超出文件末尾")
        }

        test("PlanLoader：consent_mode 非法 → 整份拒绝") {
            val bytes = PlanBinaryBuilder().build(entries = listOf(PlanBinaryBuilder.Entry(sdkId = 0)))
            patchU32(bytes, STATIC_SEGMENT_START + 4, 3)
            refreshStaticHash(bytes)
            assertRejected(PlanLoader.load(bytes), "consent_mode", "consent_mode 越界")
        }

        test("PlanLoader：entry 字段越界一律整份拒绝（sdk_id / adapter_id / trigger / requires_mask / on_condition_timeout）") {
            val cases = listOf(
                FieldCase("sdk_id 越界", STATIC_ENTRY_START + 0, 32, "sdk_id"),
                FieldCase("adapter_id 越界", STATIC_ENTRY_START + 4, 32, "adapter_id"),
                FieldCase("trigger 非法", STATIC_ENTRY_START + 12, 4, "trigger"),
                FieldCase("requires_mask 含未知位", STATIC_ENTRY_START + 16, 0b100, "requires_mask"),
                FieldCase("on_condition_timeout 非法", STATIC_ENTRY_START + 32, 2, "on_condition_timeout"),
            )
            for ((what, offset, value, keyword) in cases) {
                val bytes = PlanBinaryBuilder().build(entries = listOf(PlanBinaryBuilder.Entry(sdkId = 0)))
                patchU32(bytes, offset, value)
                refreshStaticHash(bytes)
                assertRejected(PlanLoader.load(bytes), keyword, what)
            }
        }

        test("PlanLoader：动态段太短（不足 4 字节的段头）→ 整份拒绝") {
            val bytes = PlanBinaryBuilder().build(entries = listOf(PlanBinaryBuilder.Entry(sdkId = 0)))
            // 动态段原本缺省（长度 0）→ 补 2 个字节并把 dynamic_len 改成 2。
            patchU32(bytes, HEADER_DYNAMIC_LEN, 2)
            val padded = bytes.copyOf(bytes.size + 2)
            assertRejected(PlanLoader.load(padded), "动态段太短", "动态段长度不足 4")
        }

        test("PlanLoader：dynamic_len 与 override_count 不匹配 → 整份拒绝") {
            val bytes = PlanBinaryBuilder().build(
                entries = listOf(PlanBinaryBuilder.Entry(sdkId = 0)),
                dynamicOverrides = listOf(PlanBinaryBuilder.Override(sdkId = 0, fieldMask = 0b0001, trigger = 2)),
            )
            val dynamicOffset = readU32(bytes, HEADER_DYNAMIC_OFFSET)
            patchU32(bytes, dynamicOffset, 2) // override_count 改成 2，但动态段只放得下 1 条
            assertRejected(PlanLoader.load(bytes), "override_count", "动态段长度与 override_count 不匹配")
        }

        // =====================================================================
        // 六、CompositeSdkDisableGate —— 组合闸门（core-abi.md §5.4）
        // =====================================================================

        test("CompositeSdkDisableGate：任一子闸门命中即禁用，原因归第一个命中的子闸门") {
            val circuit = FixedGate(setOf(1), RoReason.CIRCUIT_OPEN)
            val remote = FixedGate(setOf(2), RoReason.DISABLED)
            val both = FixedGate(setOf(3), RoReason.DISABLED)
            val composite = CompositeSdkDisableGate(listOf(circuit, remote, both))

            Check.assertFalse(composite.isDisabled(0), "没有任何子闸门命中 → 不禁用")
            Check.assertTrue(composite.isDisabled(1), "崩溃熔断子闸门命中 → 禁用")
            Check.assertTrue(composite.isDisabled(2), "远程开关子闸门命中 → 禁用")
            Check.assertTrue(composite.isDisabled(3), "子闸门命中 → 禁用")

            Check.assertEquals(RoReason.NONE, composite.reasonOf(0), "未禁用时原因必须是 none")
            Check.assertEquals(RoReason.CIRCUIT_OPEN, composite.reasonOf(1), "原因必须来自命中的子闸门")
            Check.assertEquals(RoReason.DISABLED, composite.reasonOf(2), "原因必须来自命中的子闸门")
            Check.assertEquals(RoReason.DISABLED, composite.reasonOf(3), "原因必须来自命中的子闸门")
        }

        test("CompositeSdkDisableGate：空组合 → 永不禁用") {
            val composite = CompositeSdkDisableGate(emptyList())
            Check.assertFalse(composite.isDisabled(0), "空组合不得禁用任何 SDK")
            Check.assertEquals(RoReason.NONE, composite.reasonOf(0), "空组合的原因必须是 none")
        }

        // =====================================================================
        // 七、OrchestratorTriggerSink —— 事件号 → 编排器入口（core-abi.md §4.1）
        // =====================================================================

        test("OrchestratorTriggerSink：五种事件分别落到编排器的对应入口") {
            val clock = FakeClock()
            val adapter = FakeAdapter(sdkId = 0)
            val orchestrator = RoOrchestrator(
                plan = covPlan(covEntry(0, trigger = RoTrigger.FIRST_FRAME)),
                adapterIds = intArrayOf(0),
                executor = HostExecutor(
                    adapterFactory = FakeFactory(mapOf(0 to adapter)),
                    budget = BudgetExecutor(350),
                    clock = clock,
                ),
                clock = clock,
            )
            val sink = OrchestratorTriggerSink(orchestrator)

            sink.onTrigger(RoEvent.FIRST_FRAME)
            Check.assertEquals(
                1 shl RoTrigger.FIRST_FRAME,
                orchestrator.currentState().triggeredMask,
                "首帧事件必须闩住 firstFrame 位",
            )
            Check.assertEquals(1, adapter.initCount, "首帧之后对应的 SDK 必须被初始化")

            sink.onTrigger(RoEvent.IDLE)
            Check.assertEquals(
                (1 shl RoTrigger.FIRST_FRAME) or (1 shl RoTrigger.IDLE),
                orchestrator.currentState().triggeredMask,
                "空闲事件必须闩住 idle 位",
            )

            sink.onTrigger(RoEvent.MANUAL)
            Check.assertEquals(
                (1 shl RoTrigger.FIRST_FRAME) or (1 shl RoTrigger.IDLE) or (1 shl RoTrigger.MANUAL),
                orchestrator.currentState().triggeredMask,
                "手动事件必须闩住 manual 位",
            )

            sink.onTrigger(RoEvent.CONSENT_CHANGED)
            Check.assertEquals(
                RoConsentState.UNKNOWN,
                orchestrator.currentState().consentState,
                "同意事件必须用 sink 记住的同意状态去更新编排器（默认 unknown）",
            )
            Check.assertTrue(
                (orchestrator.currentState().triggeredMask and (1 shl RoEvent.CONSENT_CHANGED)) != 0,
                "同意事件必须闩住 consent 位",
            )

            sink.onTrigger(RoEvent.LOGIN_CHANGED)
            Check.assertEquals(
                RoLoginState.UNKNOWN,
                orchestrator.currentState().loginState,
                "登录事件必须用 sink 记住的登录态去更新编排器（默认 unknown）",
            )
            Check.assertTrue(
                (orchestrator.currentState().triggeredMask and (1 shl RoEvent.LOGIN_CHANGED)) != 0,
                "登录事件必须闩住 login 位",
            )
        }

        test("OrchestratorTriggerSink：未知事件被忽略，绝不崩溃") {
            val clock = FakeClock()
            val orchestrator = RoOrchestrator(
                plan = covPlan(covEntry(0)),
                adapterIds = intArrayOf(0),
                executor = HostExecutor(
                    adapterFactory = FakeFactory(emptyMap()),
                    budget = BudgetExecutor(350),
                    clock = clock,
                ),
                clock = clock,
            )
            val sink = OrchestratorTriggerSink(orchestrator)
            sink.onTrigger(999)
            Check.assertEquals(0, orchestrator.currentState().triggeredMask, "未知事件不得闩住任何 trigger 位")
        }

        test("OrchestratorTriggerSink：onConsentChanged / onLoginChanged 同时更新记忆值与编排器状态") {
            val clock = FakeClock()
            val orchestrator = RoOrchestrator(
                plan = covPlan(covEntry(0)),
                adapterIds = intArrayOf(0),
                executor = HostExecutor(
                    adapterFactory = FakeFactory(emptyMap()),
                    budget = BudgetExecutor(350),
                    clock = clock,
                ),
                clock = clock,
            )
            val sink = OrchestratorTriggerSink(orchestrator)

            sink.onConsentChanged(RoConsentState.GRANTED)
            Check.assertEquals(RoConsentState.GRANTED, sink.consentState, "sink 必须记住最新的同意状态")
            Check.assertEquals(
                RoConsentState.GRANTED,
                orchestrator.currentState().consentState,
                "编排器的同意状态必须同步更新",
            )

            sink.onLoginChanged(RoLoginState.LOGGED_IN)
            Check.assertEquals(RoLoginState.LOGGED_IN, sink.loginState, "sink 必须记住最新的登录态")
            Check.assertEquals(
                RoLoginState.LOGGED_IN,
                orchestrator.currentState().loginState,
                "编排器的登录态必须同步更新",
            )
        }

        // =====================================================================
        // 九、触发源包里剩下的分支（TriggerSink 默认实现 / 门面 / 钩子适配器）
        // =====================================================================

        test("TriggerSink：默认的 onConsentChanged / onLoginChanged 必须派发对应的事件号") {
            // core-abi.md §5.2：宿主收到同意/登录变化时，必须 **更新状态 + 派发事件**。
            // 只实现 onTrigger 的下游拿到的就是默认实现 → 它派发的事件号必须是对的。
            val events = ArrayList<Int>()
            val sink = object : TriggerSink {
                override fun onTrigger(event: Int) {
                    events.add(event)
                }
            }
            sink.onConsentChanged(RoConsentState.GRANTED)
            sink.onLoginChanged(RoLoginState.LOGGED_IN)
            Check.assertEquals(
                listOf(RoEvent.CONSENT_CHANGED, RoEvent.LOGIN_CHANGED),
                events,
                "默认实现必须派发 CONSENT_CHANGED / LOGIN_CHANGED",
            )
        }

        test("触发源：各自的 trigger 值，以及 detach 不改变派发能力（这三类没有要释放的资源）") {
            val events = ArrayList<Int>()
            val sink = object : TriggerSink {
                override fun onTrigger(event: Int) {
                    events.add(event)
                }
            }
            val consent = ConsentTriggerSource(sink)
            val manual = ManualTriggerSource(sink)
            val idle = IdleTriggerSource(sink)
            try {
                Check.assertEquals(RoTrigger.CONSENT, consent.trigger, "同意触发源的 trigger 必须是 consent")
                Check.assertEquals(RoTrigger.MANUAL, manual.trigger, "手动触发源的 trigger 必须是 manual")
                Check.assertEquals(RoTrigger.IDLE, idle.trigger, "空闲触发源的 trigger 必须是 idle")

                consent.detach()
                manual.detach()
                idle.detach()

                // 这三类触发源没有需要释放的资源 → detach 之后仍然照常转发。
                consent.onConsentChanged(RoConsentState.GRANTED)
                manual.fire()
                Check.assertEquals(
                    listOf(RoEvent.CONSENT_CHANGED, RoEvent.MANUAL),
                    events,
                    "同意/手动触发源 detach 之后仍必须转发事件（它们没有要释放的资源）",
                )
            } finally {
                idle.close()
            }
        }

        test("触发源门面：onManual 派发 MANUAL；onIdle 在工作线程派发 IDLE；挂上首帧钩子后首帧能触发") {
            val events = ArrayList<Int>()
            val idleArrived = CountDownLatch(1)
            val triggers = RoTriggers(object : TriggerSink {
                override fun onTrigger(event: Int) {
                    events.add(event)
                    if (event == RoEvent.IDLE) idleArrived.countDown()
                }
            })
            try {
                triggers.onManual()
                Check.assertEquals(listOf(RoEvent.MANUAL), events, "手动触发必须派发 MANUAL")

                triggers.onIdle()
                Check.assertTrue(idleArrived.await(5, TimeUnit.SECONDS), "空闲触发必须在工作线程上派发 IDLE")
                Check.assertTrue(events.contains(RoEvent.IDLE), "空闲触发必须派发 IDLE")

                val hook = object : FirstFrameHook {
                    override fun postFirstFrameCallback(onFrame: (Long) -> Unit) {
                        onFrame(7L)
                    }
                }
                triggers.attachFirstFrameHook(hook)
                Check.assertTrue(
                    events.contains(RoEvent.FIRST_FRAME),
                    "挂上钩子后，钩子回调的第一帧必须派发 FIRST_FRAME",
                )
            } finally {
                triggers.close()
            }
        }

        test("首帧钩子适配器：把帧回调原样转给 Choreographer（帧时间戳不许被改写）") {
            var registered: ((Long) -> Unit)? = null
            val choreographer = object : ChoreographerLike {
                override fun postFrameCallback(callback: (Long) -> Unit) {
                    registered = callback
                }
            }
            val hook = ChoreographerFirstFrameHook(choreographer)
            var seen = -1L
            hook.postFirstFrameCallback { nanos -> seen = nanos }
            val callback = Check.assertNotNull(registered, "必须向 Choreographer 注册帧回调")
            callback.invoke(42L)
            Check.assertEquals(42L, seen, "帧时间戳必须原样透传")
        }

        // =====================================================================
        // 十、RoOrchestrator 的便捷入口（宿主唯一要调用的门面）
        // =====================================================================

        test("RoOrchestrator：setConsent / requestConsent / setVariantProvider 三个便捷入口") {
            val clock = FakeClock()
            val telemetry = TelemetryClient(
                session = SessionContext("session-orch", clock),
                transport = RecordingTransport(),
            )
            var consentRequested = 0
            val orchestrator = RoOrchestrator(
                plan = covPlan(covEntry(0)),
                adapterIds = intArrayOf(0),
                executor = HostExecutor(
                    adapterFactory = FakeFactory(emptyMap()),
                    budget = BudgetExecutor(350),
                    clock = clock,
                ),
                telemetry = telemetry,
                clock = clock,
                consentRequester = { consentRequested++ },
            )

            orchestrator.setConsent(RoConsentState.GRANTED)
            Check.assertEquals(
                RoConsentState.GRANTED,
                orchestrator.currentState().consentState,
                "setConsent 必须更新同意状态（等价于 onConsentChanged）",
            )

            orchestrator.requestConsent()
            Check.assertEquals(1, consentRequested, "requestConsent 必须调用宿主注入的钩子")

            val provider = VariantProvider { "exp_2026q3_sku_b" }
            orchestrator.setVariantProvider(provider)
            Check.assertEquals(
                "exp_2026q3_sku_b",
                telemetry.variantProvider?.currentVariant(),
                "setVariantProvider 必须把回调交给遥测子系统（只读、惰性、绝不缓存）",
            )
        }

        test("RoOrchestrator：遥测关闭时 endSession() 返回 false（会话结束事件产不出来）") {
            val clock = FakeClock()
            val telemetry = TelemetryClient(
                session = SessionContext("session-off", clock),
                transport = RecordingTransport(mode = TelemetryMode.OFF),
            )
            val orchestrator = RoOrchestrator(
                plan = covPlan(covEntry(0)),
                adapterIds = intArrayOf(0),
                executor = HostExecutor(
                    adapterFactory = FakeFactory(emptyMap()),
                    budget = BudgetExecutor(350),
                    clock = clock,
                ),
                telemetry = telemetry,
                clock = clock,
            )
            Check.assertFalse(orchestrator.beginSession(), "遥测关闭时会话开始事件产不出来")
            Check.assertFalse(orchestrator.endSession(), "遥测关闭时会话结束事件产不出来")
        }

        // =====================================================================
        // 十一、几个数据类的便捷访问器
        // =====================================================================

        test("RoAction / RoSdkEntry / RoState：便捷访问器与字段语义一致") {
            val init = RoAction(RoActionType.INIT_SDK, 1, RoReason.TRIGGER_FIRST_FRAME)
            Check.assertTrue(init.isInit, "init 动作的 isInit 必须是 true")
            Check.assertFalse(init.isSkip, "init 动作的 isSkip 必须是 false")

            val skip = RoAction(RoActionType.SKIP_SDK, 1, RoReason.CONSENT_DENIED)
            Check.assertTrue(skip.isSkip, "skip 动作的 isSkip 必须是 true")
            Check.assertFalse(skip.isInit, "skip 动作的 isInit 必须是 false")

            Check.assertTrue(covEntry(0).copy(onMainThread = 1).isMainThread, "on_main_thread=1 必须在主线程")
            Check.assertFalse(covEntry(0).copy(onMainThread = 0).isMainThread, "on_main_thread=0 不必在主线程")

            val state = RoState(triggeredMask = 0b0010)
            Check.assertTrue(state.isTriggered(RoTrigger.FIRST_FRAME), "triggered_mask 的 firstFrame 位必须读得到")
            Check.assertFalse(state.isTriggered(RoTrigger.IDLE), "未置位的 trigger 必须读不到")
        }

        test("RoActionBuffer：容量就是构造时给的条数（默认 32 条 = Core 的上限）") {
            Check.assertEquals(RoCore.MAX_ENTRIES, RoActionBuffer().capacity, "默认容量必须是 Core 的 32 条上限")
            Check.assertEquals(1, RoActionBuffer(1).capacity, "自定义容量必须生效")
            val buffer = RoActionBuffer(1)
            Check.assertTrue(buffer.push(RoActionType.INIT_SDK, 0, RoReason.NONE), "还有余量时 push 必须成功")
            Check.assertFalse(buffer.push(RoActionType.INIT_SDK, 0, RoReason.NONE), "装满后再 push 必须失败")
            Check.assertEquals(1, buffer.size, "装满后 size 必须是 1")
        }
    }
}
