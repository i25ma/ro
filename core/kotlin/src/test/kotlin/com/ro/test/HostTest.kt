package com.ro.test

import com.ro.adapter.RoAdapter
import com.ro.adapter.RoAdapterFactory
import com.ro.adapter.RoAdapterRegistry
import com.ro.core.RoConsentState
import com.ro.core.RoReason
import com.ro.core.RoTrigger
import com.ro.core.host.BudgetExecutor
import com.ro.core.host.HostExecutor
import com.ro.core.host.ImmediateMainThreadDispatcher
import com.ro.core.host.PlanLoader
import com.ro.core.host.RoOrchestrator
import com.ro.core.telemetry.SessionContext
import com.ro.core.telemetry.TelemetryClient
import com.ro.core.telemetry.TelemetryMode
import com.ro.testkit.Check
import com.ro.testkit.TestRegistry
import java.io.File
import java.nio.file.Files

/** **宿主执行层**的测试：plan 加载、编排、异常隔离、熔断、预算。 */
fun hostSuite(r: TestRegistry) {
    r.suite("HostLayer") {

        test("plan.bin：合法计划能被正确解码") {
            val bytes = PlanBinaryBuilder().build(
                entries = listOf(
                    PlanBinaryBuilder.Entry(sdkId = 0, adapterId = 2, priority = 10, trigger = 0, requiresMask = 1),
                    PlanBinaryBuilder.Entry(sdkId = 2, adapterId = 4, priority = 20, trigger = 1),
                ),
                budgetInitMs = 350,
            )
            val result = PlanLoader.load(bytes)
            Check.assertTrue(result is PlanLoader.PlanLoadResult.Loaded, "合法计划必须加载成功，实际：$result")
            val loaded = result as PlanLoader.PlanLoadResult.Loaded
            Check.assertEquals(2, loaded.plan.entries.size, "entries 条数不对")
            Check.assertEquals(2, loaded.plan.entryCount, "entry_count 不对")
            Check.assertEquals(350, loaded.plan.initBudgetMs, "init 预算不对")
            Check.assertEquals(2, loaded.adapterIds[0], "adapter_id 不对")
            Check.assertEquals(4, loaded.adapterIds[1], "adapter_id 不对")
            Check.assertEquals(1, loaded.plan.entries[0].requiresConsent, "requires_mask 的 bit0 应当映射成 requires_consent")
            Check.assertEquals(0, loaded.plan.entries[0].requiresLogin, "requires_mask 的 bit1 应当映射成 requires_login")
            Check.assertEquals(1, loaded.plan.entries[0].enabled, "flags 的 bit0 应当映射成 enabled")
            Check.assertEquals(RoTrigger.FIRST_FRAME, loaded.plan.entries[1].trigger, "trigger 不对")
        }

        test("plan.bin：hash 不匹配 → 整份计划被拒绝（fail-safe 降级）") {
            val bytes = PlanBinaryBuilder().build(
                entries = listOf(PlanBinaryBuilder.Entry(sdkId = 0)),
                corruptHash = true,
            )
            val result = PlanLoader.load(bytes)
            Check.assertTrue(result is PlanLoader.PlanLoadResult.Rejected, "hash 不匹配必须被拒绝")
        }

        test("plan.bin：format_version 不支持 → 整份计划被拒绝") {
            val bytes = PlanBinaryBuilder().build(
                entries = listOf(PlanBinaryBuilder.Entry(sdkId = 0)),
                formatVersion = 2,
            )
            val result = PlanLoader.load(bytes)
            Check.assertTrue(result is PlanLoader.PlanLoadResult.Rejected, "版本不匹配必须被拒绝")
        }

        test("plan.bin：core_abi_version 不支持 → 整份计划被拒绝") {
            val bytes = PlanBinaryBuilder().build(
                entries = listOf(PlanBinaryBuilder.Entry(sdkId = 0)),
                coreAbiVersion = 2,
            )
            val result = PlanLoader.load(bytes)
            Check.assertTrue(result is PlanLoader.PlanLoadResult.Rejected, "core ABI 版本不匹配必须被拒绝")
        }

        test("plan.bin：被截断 / magic 不对 → 整份计划被拒绝") {
            val truncated = PlanBinaryBuilder().build(entries = listOf(PlanBinaryBuilder.Entry(sdkId = 0)))
            Check.assertTrue(
                PlanLoader.load(truncated.copyOfRange(0, 40)) is PlanLoader.PlanLoadResult.Rejected,
                "截断的 plan 必须被拒绝",
            )
            val badMagic = truncated.copyOf()
            badMagic[0] = 'X'.code.toByte()
            Check.assertTrue(
                PlanLoader.load(badMagic) is PlanLoader.PlanLoadResult.Rejected,
                "magic 不对的 plan 必须被拒绝",
            )
        }

        test("plan.bin：entry_count 与实际条目数不符 → 整份计划被拒绝") {
            val bytes = PlanBinaryBuilder().build(
                entries = listOf(PlanBinaryBuilder.Entry(sdkId = 0)),
                entryCount = 2,
            )
            val result = PlanLoader.load(bytes)
            Check.assertTrue(result is PlanLoader.PlanLoadResult.Rejected, "长度对不上必须被拒绝")
        }

        test("plan.bin：entry_count 超过 32 → 整份计划被拒绝") {
            val bytes = PlanBinaryBuilder().build(
                entries = listOf(PlanBinaryBuilder.Entry(sdkId = 0)),
                entryCount = 99,
            )
            val result = PlanLoader.load(bytes)
            Check.assertTrue(result is PlanLoader.PlanLoadResult.Rejected, "entry_count 越界必须被拒绝")
        }

        test("plan.bin：动态段可以覆盖 trigger / priority / enabled / condition_timeout_ms") {
            val bytes = PlanBinaryBuilder().build(
                entries = listOf(PlanBinaryBuilder.Entry(sdkId = 0, trigger = 1, priority = 10)),
                dynamicOverrides = listOf(
                    PlanBinaryBuilder.Override(sdkId = 0, fieldMask = 0b0001, trigger = 2),
                    PlanBinaryBuilder.Override(sdkId = 0, fieldMask = 0b0010, priority = 99),
                    PlanBinaryBuilder.Override(sdkId = 0, fieldMask = 0b0100, enabled = 0),
                    PlanBinaryBuilder.Override(sdkId = 0, fieldMask = 0b1000, conditionTimeoutMs = 1234),
                ),
            )
            val result = PlanLoader.load(bytes)
            Check.assertTrue(result is PlanLoader.PlanLoadResult.Loaded, "合法动态段必须加载成功")
            val entry = (result as PlanLoader.PlanLoadResult.Loaded).plan.entries[0]
            Check.assertEquals(RoTrigger.IDLE, entry.trigger, "trigger 覆盖没生效")
            Check.assertEquals(99, entry.priority, "priority 覆盖没生效")
            Check.assertEquals(0, entry.enabled, "enabled 覆盖没生效")
            Check.assertEquals(1234, entry.conditionTimeoutMs, "condition_timeout_ms 覆盖没生效")
        }

        test("plan.bin：动态段试图覆盖静态字段 → 整份计划被拒绝") {
            val bytes = PlanBinaryBuilder().build(
                entries = listOf(PlanBinaryBuilder.Entry(sdkId = 0)),
                dynamicOverrides = listOf(
                    PlanBinaryBuilder.Override(sdkId = 0, fieldMask = 0b10000, trigger = 2),
                ),
            )
            val result = PlanLoader.load(bytes)
            Check.assertTrue(result is PlanLoader.PlanLoadResult.Rejected, "越界的 field_mask 必须被拒绝")
        }

        test("plan.bin：动态段覆盖不存在的 sdk_id → 整份计划被拒绝") {
            val bytes = PlanBinaryBuilder().build(
                entries = listOf(PlanBinaryBuilder.Entry(sdkId = 0)),
                dynamicOverrides = listOf(
                    PlanBinaryBuilder.Override(sdkId = 7, fieldMask = 0b0001, trigger = 2),
                ),
            )
            val result = PlanLoader.load(bytes)
            Check.assertTrue(result is PlanLoader.PlanLoadResult.Rejected, "未知 sdk_id 必须被拒绝")
        }

        test("编排器：首帧事件 → 适配器被调用，executed_mask 被更新") {
            val adapter = FakeAdapter(sdkId = 0)
            val registry = FakeFactory(mapOf(0 to adapter))
            val clock = FakeClock()
            val telemetry = TelemetryClient(
                session = SessionContext("session-1", clock),
                transport = RecordingTransport(),
            )
            val executor = HostExecutor(
                adapterFactory = registry,
                budget = BudgetExecutor(350),
                clock = clock,
                telemetry = telemetry,
            )
            val plan = com.ro.core.RoPlan(
                entries = arrayOf(
                    com.ro.core.RoSdkEntry(sdkId = 0, trigger = RoTrigger.FIRST_FRAME),
                ),
            )
            val orchestrator = RoOrchestrator(
                plan = plan,
                adapterIds = intArrayOf(0),
                executor = executor,
                telemetry = telemetry,
                clock = clock,
            )

            orchestrator.onFirstFrame()
            Check.assertEquals(1, adapter.initCount, "首帧之后应当初始化一次")
            Check.assertEquals(0b1L, orchestrator.currentState().executedMask, "executed_mask 应当被更新")
            Check.assertEquals(0b10, orchestrator.currentState().triggeredMask, "triggered_mask 应当被更新")

            // 再来一次事件：幂等，不再初始化
            orchestrator.onIdle()
            Check.assertEquals(1, adapter.initCount, "同一个 SDK 不应被重复初始化")
        }

        test("编排器：同意被拒 → 产出 skip（skipped_mask 被更新），适配器不被调用") {
            val adapter = FakeAdapter(sdkId = 0)
            val registry = FakeFactory(mapOf(0 to adapter))
            val clock = FakeClock()
            val transport = RecordingTransport()
            val telemetry = TelemetryClient(
                session = SessionContext("session-2", clock),
                transport = transport,
            )
            val executor = HostExecutor(
                adapterFactory = registry,
                budget = BudgetExecutor(350),
                clock = clock,
                telemetry = telemetry,
            )
            val plan = com.ro.core.RoPlan(
                entries = arrayOf(
                    com.ro.core.RoSdkEntry(sdkId = 0, trigger = RoTrigger.CONSENT, requiresConsent = 1),
                ),
            )
            val orchestrator = RoOrchestrator(
                plan = plan,
                adapterIds = intArrayOf(0),
                executor = executor,
                telemetry = telemetry,
                clock = clock,
            )

            orchestrator.onConsentChanged(RoConsentState.DENIED)
            Check.assertEquals(0, adapter.initCount, "同意被拒时不得初始化")
            Check.assertEquals(0b1L, orchestrator.currentState().skippedMask, "skipped_mask 应当被更新")
            telemetry.flush(force = true)
            val skipped = transport.sent.filter { it.type.eventType == "ro.sdk.init.skipped" }
            Check.assertEquals(1, skipped.size, "应当上报一条 ro.sdk.init.skipped")
            Check.assertEquals("consent_denied", skipped[0].payload.reason, "reason 应当是 consent_denied")
        }

        test("编排器：门闩回升 —— 先拒绝后同意 → skipped_mask 清空，SDK 重新初始化（热生效）") {
            val adapter = FakeAdapter(sdkId = 0)
            val registry = FakeFactory(mapOf(0 to adapter))
            val clock = FakeClock()
            val transport = RecordingTransport()
            val telemetry = TelemetryClient(
                session = SessionContext("session-2b", clock),
                transport = transport,
            )
            val executor = HostExecutor(
                adapterFactory = registry,
                budget = BudgetExecutor(350),
                clock = clock,
                telemetry = telemetry,
            )
            val plan = com.ro.core.RoPlan(
                entries = arrayOf(
                    com.ro.core.RoSdkEntry(sdkId = 0, trigger = RoTrigger.CONSENT, requiresConsent = 1),
                ),
            )
            val orchestrator = RoOrchestrator(
                plan = plan,
                adapterIds = intArrayOf(0),
                executor = executor,
                telemetry = telemetry,
                clock = clock,
            )

            // 1. 先拒绝 → 跳过
            orchestrator.onConsentChanged(RoConsentState.DENIED)
            Check.assertEquals(0, adapter.initCount, "同意被拒时不得初始化")
            Check.assertEquals(0b1L, orchestrator.currentState().skippedMask, "skipped_mask 应当被更新")

            // 2. 再同意 → 门闩回升（core-abi.md §5.2.1）：skipped_mask 必须清空，
            //    该 SDK 必须重新初始化 —— 这就是「改选后热生效，无需重启」。
            orchestrator.onConsentChanged(RoConsentState.GRANTED)
            Check.assertEquals(0L, orchestrator.currentState().skippedMask, "同意后 skipped_mask 必须被清空")
            Check.assertEquals(1, adapter.initCount, "同意后必须重新初始化（热生效）")
            Check.assertEquals(0b1L, orchestrator.currentState().executedMask, "executed_mask 应当被更新")

            // 3. 幂等：再次同意不得重复初始化
            orchestrator.onConsentChanged(RoConsentState.GRANTED)
            Check.assertEquals(1, adapter.initCount, "同一个 SDK 不应被重复初始化")
        }

        test("编排器：plan 缺失（降级）→ 什么都不做，也不崩溃") {
            val clock = FakeClock()
            val executor = HostExecutor(
                adapterFactory = FakeFactory(emptyMap()),
                budget = BudgetExecutor(350),
                clock = clock,
            )
            val orchestrator = RoOrchestrator(
                plan = null,
                adapterIds = intArrayOf(),
                executor = executor,
                clock = clock,
            )
            Check.assertTrue(orchestrator.isDegraded, "缺 plan 时必须处于降级状态")
            orchestrator.onFirstFrame()
            orchestrator.onManual()
            Check.assertEquals(0L, orchestrator.currentState().executedMask, "降级状态下不得初始化任何 SDK")
        }

        test("执行层：适配器抛异常 → 被隔离（游戏不受影响），并计入熔断") {
            val boom = FakeAdapter(sdkId = 0) { _, _ -> throw IllegalStateException("boom") }
            val clock = FakeClock()
            val telemetry = TelemetryClient(
                session = SessionContext("session-3", clock),
                transport = RecordingTransport(),
            )
            val executor = HostExecutor(
                adapterFactory = FakeFactory(mapOf(0 to boom)),
                budget = BudgetExecutor(10_000),
                healthGuard = com.ro.core.host.HealthGuard(failureThreshold = 2),
                clock = clock,
                telemetry = telemetry,
            )
            val entry = com.ro.core.RoSdkEntry(sdkId = 0, timeoutMs = 100)
            Check.assertEquals(
                HostExecutor.InitOutcome.EXCEPTION,
                executor.executeInit(entry, 0),
                "第一次失败应当是 EXCEPTION",
            )
            Check.assertEquals(
                HostExecutor.InitOutcome.EXCEPTION,
                executor.executeInit(entry, 0),
                "第二次失败应当是 EXCEPTION",
            )
            // 熔断打开后：不再尝试
            Check.assertEquals(
                HostExecutor.InitOutcome.CIRCUIT_OPEN,
                executor.executeInit(entry, 0),
                "连续失败后应当熔断",
            )
            Check.assertEquals(2, boom.initCount, "熔断后不得再调用适配器")
        }

        test("执行层：预算耗尽 → 不再 init（budget 是宿主职责）") {
            val adapter = FakeAdapter(sdkId = 0)
            val clock = FakeClock()
            val executor = HostExecutor(
                adapterFactory = FakeFactory(mapOf(0 to adapter)),
                budget = BudgetExecutor(0),
                clock = clock,
            )
            val outcome = executor.executeInit(com.ro.core.RoSdkEntry(sdkId = 0, timeoutMs = 100), 0)
            Check.assertEquals(HostExecutor.InitOutcome.BUDGET_EXCEEDED, outcome, "预算耗尽应当被拦下")
            Check.assertEquals(0, adapter.initCount, "预算耗尽时不得调用适配器")
        }

        test("执行层：找不到适配器 → 上报 adapter_not_found，不崩溃") {
            val clock = FakeClock()
            val transport = RecordingTransport()
            val telemetry = TelemetryClient(
                session = SessionContext("session-4", clock),
                transport = transport,
            )
            val executor = HostExecutor(
                adapterFactory = FakeFactory(emptyMap()),
                budget = BudgetExecutor(350),
                clock = clock,
                telemetry = telemetry,
            )
            val outcome = executor.executeInit(com.ro.core.RoSdkEntry(sdkId = 0), 9)
            Check.assertEquals(HostExecutor.InitOutcome.ADAPTER_NOT_FOUND, outcome, "找不到适配器")
            telemetry.flush(force = true)
            val end = transport.sent.filter { it.type.eventType == "ro.sdk.init.end" }
            Check.assertEquals(1, end.size, "应当上报一条 ro.sdk.init.end")
            Check.assertEquals("adapter_not_found", end[0].payload.resultDetail, "result_detail 应当是 adapter_not_found")
        }

        test("注册表：零反射；未注册的 adapter_id → null；编号不自洽 → null") {
            RoAdapterRegistry.reset()
            Check.assertNull(RoAdapterRegistry.create(0, 0), "没有注册任何适配器时必须返回 null")
            val adapter = FakeAdapter(sdkId = 3)
            RoAdapterRegistry.register(6) { adapter }
            Check.assertNotNull(RoAdapterRegistry.create(3, 6), "注册之后应当能取到")
            Check.assertNull(RoAdapterRegistry.create(0, 6), "sdk_id 与 adapter 不自洽时必须返回 null")
            RoAdapterRegistry.reset()
        }

        test("遥测与宿主解耦：遥测关闭时 SDK 行为不变") {
            val adapter = FakeAdapter(sdkId = 0)
            val clock = FakeClock()
            val telemetry = TelemetryClient(
                session = SessionContext("session-5", clock),
                transport = RecordingTransport(mode = TelemetryMode.OFF),
            )
            val executor = HostExecutor(
                adapterFactory = FakeFactory(mapOf(0 to adapter)),
                budget = BudgetExecutor(350),
                clock = clock,
                telemetry = telemetry,
            )
            val plan = com.ro.core.RoPlan(
                entries = arrayOf(com.ro.core.RoSdkEntry(sdkId = 0, trigger = RoTrigger.FIRST_FRAME)),
            )
            val orchestrator = RoOrchestrator(
                plan = plan,
                adapterIds = intArrayOf(0),
                executor = executor,
                telemetry = telemetry,
                clock = clock,
            )
            orchestrator.onFirstFrame()
            Check.assertEquals(1, adapter.initCount, "遥测关闭时 SDK 初始化必须照常发生")
        }
    }
}

/** 一个简单的适配器工厂（测试用）。 */
class FakeFactory(private val adapters: Map<Int, RoAdapter>) : RoAdapterFactory {
    override fun create(adapterId: Int): RoAdapter? = adapters[adapterId]
    override fun create(sdkId: Int, adapterId: Int): RoAdapter? {
        val adapter = adapters[adapterId] ?: return null
        return if (adapter.sdkId == sdkId) adapter else null
    }
}

/** 临时目录（测试用）。 */
internal fun tempDir(name: String): File {
    val dir = Files.createTempDirectory("ro-$name").toFile()
    dir.deleteOnExit()
    return dir
}
