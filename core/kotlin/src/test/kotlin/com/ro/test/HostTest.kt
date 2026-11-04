package com.ro.test

import com.ro.adapter.RoAdapter
import com.ro.adapter.RoAdapterFactory
import com.ro.adapter.RoAdapterRegistry
import com.ro.adapter.RoConsentHook
import com.ro.adapter.RoContext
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
import java.util.concurrent.Executors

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

        test("编排器：撤回同意 → 遥测 state=revoked + 已初始化的 SDK 收到 onConsentDenied()（G-7 / G-8）") {
            val inited = ConsentHookAdapter(sdkId = 0)
            val gated = ConsentHookAdapter(sdkId = 1)
            val registry = FakeFactory(mapOf(0 to inited, 1 to gated))
            val clock = FakeClock()
            val transport = RecordingTransport()
            val telemetry = TelemetryClient(
                session = SessionContext("session-2c", clock),
                transport = transport,
            )
            val executor = HostExecutor(
                adapterFactory = registry,
                budget = BudgetExecutor(350),
                clock = clock,
                telemetry = telemetry,
            )
            // sdk0：不需要同意，首帧就初始化（验证「撤回后要停用它」）；
            // sdk1：需要同意、且触发器是 manual（撤回时它还 pending）。
            //
            // ⚠️ **时序不能乱**（这一版踩过两次）：
            //   Core 的判定顺序是 **同意检查 → 触发器检查**（core-abi §5.1 的 c 步
            //   「合规优先，不再检查 trigger」）→ 所以**任何**需要同意的 SDK，
            //   在**第一次事件**就会被跳过。于是：
            //   · 若先首帧再撤回 → sdk1 在首帧时就被跳过（reason=consent_unknown），
            //     而 `skipped_mask` 是**幂等**的 → 撤回后再评估**不产生第二条** skip 事件
            //     → 「consent_state=revoked」永远验不到；
            //   · 若一开始就撤回 → sdk1 在撤回那次事件里被跳过 → reason=consent_denied ✓
            //     但 sdk0 就还没初始化过 → G-8 验不到。
            // → 唯一能同时验到 G-7 与 G-8 的时序是：
            //   ① 先同意（两个 SDK 都还 pending）→ ② 首帧（sdk0 初始化，sdk1 仍 pending）
            //   → ③ 撤回（sdk0 收到停用通知；sdk1 此刻才第一次被评估 → skip + revoked）。
            val plan = com.ro.core.RoPlan(
                entries = arrayOf(
                    com.ro.core.RoSdkEntry(sdkId = 0, trigger = RoTrigger.FIRST_FRAME),
                    com.ro.core.RoSdkEntry(sdkId = 1, trigger = RoTrigger.MANUAL, requiresConsent = 1),
                ),
            )
            val orchestrator = RoOrchestrator(
                plan = plan,
                adapterIds = intArrayOf(0, 1),
                executor = executor,
                telemetry = telemetry,
                clock = clock,
            )

            // 1. 先同意 → 两个 SDK 都还 pending（sdk1 的触发器没到，sdk0 的也没到）。
            orchestrator.onConsentChanged(RoConsentState.GRANTED)
            Check.assertEquals(0, inited.initCount, "触发器没到时不得初始化")
            Check.assertEquals(0, gated.initCount, "触发器没到时不得初始化")

            // 2. 首帧 → sdk0 初始化；sdk1 的触发器（manual）还没到，仍然 pending。
            orchestrator.onFirstFrame()
            Check.assertEquals(1, inited.initCount, "sdk0 首帧必须初始化")
            Check.assertEquals(0, gated.initCount, "sdk1 还没到触发器，不得初始化")

            // 3. 撤回同意。
            orchestrator.onConsentRevoked()

            // G-8：已初始化的 SDK 必须收到停用通知；没初始化的**不该**收到。
            Check.assertEquals(1, inited.deniedCount, "撤回后已初始化的 SDK 必须收到 onConsentDenied()")
            Check.assertEquals(0, gated.deniedCount, "没初始化的 SDK 不该收到停用通知")

            // 撤回**不是**门闩回升：executed_mask 必须保留（已初始化的不重复初始化）。
            Check.assertEquals(0b1L, orchestrator.currentState().executedMask, "撤回后 executed_mask 必须保留")

            // G-7：遥测的 state 必须记 revoked（**不是** denied —— Core 侧同义，遥测侧不同义）。
            telemetry.flush(force = true)
            val consentEvents = transport.sent.filter { it.type.eventType == "ro.consent.state" }
            Check.assertTrue(consentEvents.isNotEmpty(), "撤回必须上报 ro.consent.state")
            Check.assertEquals("revoked", consentEvents.last().payload.state, "state 必须记 revoked")

            // G-7 的可观测行为：被门闩跳过的 SDK，consent_state 字段必须带 revoked。
            //
            // ⚠️ **不要在这里按具体 sdk_id 过滤** —— 边界断言 ②-B
            //    （`assert-no-hardcoded-decisions.sh`）会把「按具体 sdk_id 分支」
            //    判成**按 SDK 硬编码的排期决策**，而它扫的是 `core/` **全树**（**含测试**）。
            //    本机真踩过（第一次跑门禁就被它抓住；连这段解释用的注释都被它一并抓住
            //    —— 它只剥字符串字面量，**不剥反引号里的代码**）。
            //    → 改成断言「整个流程只产生 **一条** skip 事件」：
            //      既躲开了那条误伤，又**更强**（多一条就红）。
            val skipped = transport.sent.filter { it.type.eventType == "ro.sdk.init.skipped" }
            Check.assertEquals(1, skipped.size, "整个流程只应有一条 skip 事件（被门闩跳过的那个 SDK）")
            Check.assertEquals("consent_denied", skipped[0].payload.reason, "reason 应当是 consent_denied")
            Check.assertEquals(
                "revoked",
                skipped[0].payload.consentState,
                "skip 事件的 consent_state 必须是 revoked",
            )
        }

        test("编排器：同意等待超时 → 报一条 ro.consent.state（state=unknown / reason=consent_unknown）") {
            val adapter = FakeAdapter(sdkId = 0)
            val registry = FakeFactory(mapOf(0 to adapter))
            val clock = FakeClock()
            val transport = RecordingTransport()
            val telemetry = TelemetryClient(
                session = SessionContext("session-2d", clock),
                transport = transport,
            )
            val executor = HostExecutor(
                adapterFactory = registry,
                budget = BudgetExecutor(350),
                clock = clock,
                telemetry = telemetry,
            )
            // 一个**需要同意**的 SDK + 800ms 的等待上限。
            val plan = com.ro.core.RoPlan(
                entries = arrayOf(
                    com.ro.core.RoSdkEntry(sdkId = 0, trigger = RoTrigger.CONSENT, requiresConsent = 1),
                ),
                consentTimeoutMs = 800,
            )
            val orchestrator = RoOrchestrator(
                plan = plan,
                adapterIds = intArrayOf(0),
                executor = executor,
                telemetry = telemetry,
                clock = clock,
            )

            // 1. 第一次派发 → 开始等待同意（同意态仍是 unknown）。
            orchestrator.onFirstFrame()
            Check.assertEquals(0, adapter.initCount, "没同意时不得初始化")
            telemetry.flush(force = true)
            Check.assertEquals(
                0,
                transport.sent.count { it.type.eventType == "ro.consent.state" },
                "还没到超时，不该有同意状态事件",
            )

            // 2. 差 1 毫秒 → 还没超时。
            clock.advance(799)
            orchestrator.tick()
            telemetry.flush(force = true)
            Check.assertEquals(
                0,
                transport.sent.count { it.type.eventType == "ro.consent.state" },
                "未到上限时不得报超时",
            )

            // 3. 再过 1 毫秒 → 超时 → 报**一条**。
            clock.advance(1)
            orchestrator.tick()
            telemetry.flush(force = true)
            val consentEvents = transport.sent.filter { it.type.eventType == "ro.consent.state" }
            Check.assertEquals(1, consentEvents.size, "超时必须上报且只上报一条 ro.consent.state")
            Check.assertEquals("unknown", consentEvents[0].payload.state, "state 必须记 unknown")
            Check.assertEquals("att", consentEvents[0].payload.source, "source 必须记实际等待的来源")
            Check.assertEquals(
                "consent_unknown",
                consentEvents[0].payload.reason,
                "reason 必须记 consent_unknown（超时在遥测里就是 unknown）",
            )

            // 4. 超时**不改** Core 的同意值（G-4），也**不重复**上报。
            Check.assertEquals(
                RoConsentState.UNKNOWN,
                orchestrator.currentState().consentState,
                "超时后 Core 收到的仍必须是 unknown(0)",
            )
            clock.advance(5_000)
            orchestrator.tick()
            telemetry.flush(force = true)
            Check.assertEquals(
                1,
                transport.sent.count { it.type.eventType == "ro.consent.state" },
                "超时只能发生一次",
            )
        }

        test("编排器：同意在超时前到达 → 不报超时（等待结束）") {
            val adapter = FakeAdapter(sdkId = 0)
            val registry = FakeFactory(mapOf(0 to adapter))
            val clock = FakeClock()
            val transport = RecordingTransport()
            val telemetry = TelemetryClient(
                session = SessionContext("session-2e", clock),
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
                consentTimeoutMs = 800,
            )
            val orchestrator = RoOrchestrator(
                plan = plan,
                adapterIds = intArrayOf(0),
                executor = executor,
                telemetry = telemetry,
                clock = clock,
            )

            orchestrator.onFirstFrame()   // 开始等待
            clock.advance(100)
            orchestrator.onConsentChanged(RoConsentState.GRANTED)   // 有答案了 → 等待结束

            clock.advance(5_000)
            orchestrator.tick()
            telemetry.flush(force = true)
            val consentEvents = transport.sent.filter { it.type.eventType == "ro.consent.state" }
            Check.assertEquals(1, consentEvents.size, "只有「同意」这一条状态事件，不该有超时事件")
            Check.assertEquals("granted", consentEvents[0].payload.state, "state 必须是 granted")
            Check.assertNull(consentEvents[0].payload.reason, "同意事件不该带 reason")
        }

        test("编排器：consent.timeoutMs = 0 → 不计时（没有「等」这回事）") {
            val adapter = FakeAdapter(sdkId = 0)
            val registry = FakeFactory(mapOf(0 to adapter))
            val clock = FakeClock()
            val transport = RecordingTransport()
            val telemetry = TelemetryClient(
                session = SessionContext("session-2f", clock),
                transport = transport,
            )
            val executor = HostExecutor(
                adapterFactory = registry,
                budget = BudgetExecutor(350),
                clock = clock,
                telemetry = telemetry,
            )
            // consentTimeoutMs 缺省就是 0 = 不等待（与 conditionTimeoutMs 同约定）。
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

            orchestrator.onFirstFrame()
            clock.advance(60_000)
            orchestrator.tick()
            telemetry.flush(force = true)
            Check.assertEquals(
                0,
                transport.sent.count { it.type.eventType == "ro.consent.state" },
                "不计时时不得报超时",
            )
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

        // ---------------------------------------------------------------------------
        // 熔断打开时的上报（`spec/core-abi.md` §5.6）
        //   「熔断打开时上报 ro.sdk.circuit.open（P0，立即发送，必填
        //    sdk_id / consecutive_failures / fault_domain）」
        //   ⚠️ 这条义务**没有限定失败来源** → 异常 / 超时 / 适配器没注册
        //      **三条路径都要报**。
        //   此前：Kotlin 端只有「抛异常」那条报（另外两条漏报）；
        //         Swift 端**三条都不报** → 同一个 SDK 因为失败来源不同而
        //         「上报与否」不同 = **遥测在骗人**。
        // ---------------------------------------------------------------------------

        test("执行层：熔断打开 → 三条失败来源都要上报 ro.sdk.circuit.open（spec §5.6）") {
            // 每一段都用**全新的** HealthGuard（阈值 1）→ 第一次失败就打开熔断。
            fun circuitOpens(transport: RecordingTransport) =
                transport.sent.filter { it.type.eventType == "ro.sdk.circuit.open" }

            // ① 适配器抛异常
            run {
                val clock = FakeClock()
                val transport = RecordingTransport()
                val telemetry = TelemetryClient(
                    session = SessionContext("a2-exception", clock),
                    transport = transport,
                )
                val boom = FakeAdapter(sdkId = 0) { _, _ -> throw IllegalStateException("boom") }
                val executor = HostExecutor(
                    adapterFactory = FakeFactory(mapOf(0 to boom)),
                    budget = BudgetExecutor(10_000),
                    healthGuard = com.ro.core.host.HealthGuard(failureThreshold = 1),
                    clock = clock,
                    telemetry = telemetry,
                )
                executor.executeInit(com.ro.core.RoSdkEntry(sdkId = 0, timeoutMs = 100), 0)
                val events = circuitOpens(transport)
                Check.assertEquals(1, events.size, "① 抛异常 → 熔断打开 → 必须上报一条 ro.sdk.circuit.open")
                Check.assertEquals(0, events[0].payload.sdkId, "① sdk_id 必须是出问题的那个 SDK")
                Check.assertEquals(1, events[0].payload.consecutiveFailures, "① consecutive_failures 必须是 1")
                Check.assertEquals("java", events[0].payload.faultDomain, "① fault_domain 必须是 java")
            }

            // ② init 超时
            //
            // ⚠️ **必须真的给一个工作线程池** —— 没有它时 `runInit` 在当前线程同步跑，
            //    **超时分支根本不可达**（`HostExecutor` 的 `background = null` 语义）。
            run {
                val clock = FakeClock()
                val transport = RecordingTransport()
                val telemetry = TelemetryClient(
                    session = SessionContext("a2-timeout", clock),
                    transport = transport,
                )
                val slow = FakeAdapter(sdkId = 0) { _, _ -> Thread.sleep(400) }
                val executor = HostExecutor(
                    adapterFactory = FakeFactory(mapOf(0 to slow)),
                    budget = BudgetExecutor(10_000),
                    healthGuard = com.ro.core.host.HealthGuard(failureThreshold = 1),
                    background = Executors.newSingleThreadExecutor(),
                    clock = clock,
                    telemetry = telemetry,
                )
                executor.executeInit(com.ro.core.RoSdkEntry(sdkId = 0, timeoutMs = 20), 0)
                executor.close()
                val events = circuitOpens(transport)
                Check.assertEquals(1, events.size, "② init 超时 → 熔断打开 → 同样必须上报一条")
                Check.assertEquals("java", events[0].payload.faultDomain, "② fault_domain 必须是 java")
            }

            // ③ 适配器压根没注册
            //
            // ⚠️ 这一条**也**记连续失败（§3.17 裁决：没注册适配器也是「这个 SDK 一直起不来」）
            //    → 它**同样**能把熔断打开 → 同样必须上报。
            run {
                val clock = FakeClock()
                val transport = RecordingTransport()
                val telemetry = TelemetryClient(
                    session = SessionContext("a2-not-found", clock),
                    transport = transport,
                )
                val executor = HostExecutor(
                    adapterFactory = FakeFactory(emptyMap()),
                    budget = BudgetExecutor(10_000),
                    healthGuard = com.ro.core.host.HealthGuard(failureThreshold = 1),
                    clock = clock,
                    telemetry = telemetry,
                )
                executor.executeInit(com.ro.core.RoSdkEntry(sdkId = 0, timeoutMs = 100), 0)
                val events = circuitOpens(transport)
                Check.assertEquals(1, events.size, "③ 适配器没注册 → 熔断打开 → 同样必须上报一条")
                Check.assertEquals("java", events[0].payload.faultDomain, "③ fault_domain 必须是 java")
            }
        }

        test("执行层：预算耗尽 → 不再 init（budget 是宿主职责）") {
            val adapter = FakeAdapter(sdkId = 0)
            val clock = FakeClock()
            // ⚠️ 预算必须是**真的**耗尽：`BudgetExecutor(0)` ＝「不限预算」（§5.2.2 附注），
            //    用 0 来表示「耗尽」曾经把这条用例变成「锁定缺陷行为」。
            val budget = BudgetExecutor(10)
            budget.record(10) // 预算用光
            val executor = HostExecutor(
                adapterFactory = FakeFactory(mapOf(0 to adapter)),
                budget = budget,
                clock = clock,
            )
            val outcome = executor.executeInit(com.ro.core.RoSdkEntry(sdkId = 0, timeoutMs = 100), 0)
            Check.assertEquals(HostExecutor.InitOutcome.BUDGET_EXCEEDED, outcome, "预算耗尽应当被拦下")
            Check.assertEquals(0, adapter.initCount, "预算耗尽时不得调用适配器")
        }

        test("执行层：预算 0 ＝ 不限预算（不是「一毫秒都不许花」）") {
            // 三端必须同口径（Swift 的 BudgetExecutor.unlimited ＝ 0；Kotlin 的 UNLIMITED ＝ 0）。
            // 曾经 Kotlin 把 0 判成「已耗尽」→ 一份 init_budget_ms = 0 的计划在 Android 端
            // **一个 SDK 都初始化不了**，而 iOS 端照常初始化 —— 两端行为分叉。
            val adapter = FakeAdapter(sdkId = 0)
            val clock = FakeClock()
            val executor = HostExecutor(
                adapterFactory = FakeFactory(mapOf(0 to adapter)),
                budget = BudgetExecutor(BudgetExecutor.UNLIMITED),
                clock = clock,
            )
            val outcome = executor.executeInit(com.ro.core.RoSdkEntry(sdkId = 0, timeoutMs = 100), 0)
            Check.assertEquals(HostExecutor.InitOutcome.OK, outcome, "不限预算时必须照常初始化")
            Check.assertEquals(1, adapter.initCount, "不限预算时适配器必须被调用")
        }

        // ---------------------------------------------------------------------------
        // init 预算的记账口径
        //   规范真源：`spec/adapter-interface.md` §4
        //     「无论成败 → 累加 init 预算；预算耗尽 → 上报 ro.budget.exceeded」
        //   Swift 端同口径：`core/swift/Sources/RoCoreHost/HostExecutor.swift:280`
        //     在分支判断**之前**无条件 `budget.consume(elapsed)`。
        // ---------------------------------------------------------------------------

        test("执行层：适配器 init 抛异常 → 这次耗时照样从 init 预算里扣掉（spec §4「无论成败」）") {
            // ⚠️ 这条钉的是**真缺陷**（三端行为分叉）：
            //   Kotlin 端此前**只有** OK / TIMEOUT 分支记 init 预算，
            //   EXCEPTION 分支只调 `onAdapterFailure()` —— 那是**遥测会话级汇总**
            //   （`total_init_ms` / `sdk_count`）的记账点，**不是** init 预算
            //   → **抛异常的 SDK 的耗时没进预算**。
            //   而 Swift 端在分支判断**之前**就无条件 `budget.consume(elapsed)`
            //   → 同一份计划、同样耗时，Android 会比 iOS **多初始化几个 SDK** 才耗尽预算。
            val clock = FakeClock()
            // 这个适配器跑了 8ms 才炸 → 这 8ms **必须**从 init 预算里扣掉。
            val boom = FakeAdapter(sdkId = 0) { _, _ ->
                clock.advance(8)
                throw IllegalStateException("boom")
            }
            val budget = BudgetExecutor(10)
            val executor = HostExecutor(
                adapterFactory = FakeFactory(mapOf(0 to boom)),
                budget = budget,
                clock = clock,
            )
            Check.assertEquals(
                HostExecutor.InitOutcome.EXCEPTION,
                executor.executeInit(com.ro.core.RoSdkEntry(sdkId = 0, timeoutMs = 100), 0),
                "适配器抛异常必须是 EXCEPTION",
            )
            // 预算 10ms - 8ms = 2ms。**不是** 10ms（异常路径此前压根没记账）。
            Check.assertEquals(
                2,
                budget.remainingMs(),
                "适配器抛异常的耗时必须从 init 预算里扣掉（10 - 8 = 2，不是 10）",
            )
            Check.assertFalse(budget.isExhausted(), "还剩 2ms → 预算没耗尽")
        }

        test("执行层：异常吃光 init 预算 → 后续 SDK 被跳过（可观测的最终效果）") {
            // 上一条断言的是「剩余预算变少」；这条断言的是**端上真正兑现的效果**：
            // 「后面的 SDK 真的被挡住了」—— 这才是规范 §4「预算耗尽 → 上报 ro.budget.exceeded」
            // 在宿主侧的样子。**只断言内部字段**的用例抓不住「口径整体反了」这类缺陷。
            val clock = FakeClock()
            val transport = RecordingTransport()
            val telemetry = TelemetryClient(
                session = SessionContext("session-6", clock),
                transport = transport,
            )
            // 第一个 SDK：跑了 12ms（预算只有 10ms）然后炸了。
            val boom = FakeAdapter(sdkId = 0) { _, _ ->
                clock.advance(12)
                throw IllegalStateException("boom")
            }
            val next = FakeAdapter(sdkId = 1)
            val budget = BudgetExecutor(10)
            val executor = HostExecutor(
                adapterFactory = FakeFactory(mapOf(0 to boom, 1 to next)),
                budget = budget,
                clock = clock,
                telemetry = telemetry,
            )

            Check.assertEquals(
                HostExecutor.InitOutcome.EXCEPTION,
                executor.executeInit(com.ro.core.RoSdkEntry(sdkId = 0, timeoutMs = 100), 0),
                "第一个 SDK 抛异常",
            )
            Check.assertEquals(
                HostExecutor.InitOutcome.BUDGET_EXCEEDED,
                executor.executeInit(com.ro.core.RoSdkEntry(sdkId = 1, timeoutMs = 100), 1),
                "异常吃掉的那 12ms 必须把预算耗尽 → 第二个 SDK 被宿主否决",
            )
            Check.assertEquals(1, boom.initCount, "第一个适配器确实被调用过")
            Check.assertEquals(0, next.initCount, "预算耗尽 → 第二个适配器根本不该被调用")

            // 预算耗尽必须上报一条 ro.budget.exceeded（规范 §4）。
            telemetry.flush(force = true)
            val exceeded = transport.sent.filter { it.type.eventType == "ro.budget.exceeded" }
            Check.assertEquals(1, exceeded.size, "预算耗尽必须上报且只上报一条 ro.budget.exceeded")
            Check.assertEquals("init_total", exceeded[0].payload.budgetKind, "budget_kind 必须是 init_total")
        }

        test("执行层：成功与异常扣的预算一样多（「无论成败」＝ 同一个数）") {
            // 同一个耗时（8ms），一个成功、一个炸了 → 两边扣掉的预算必须**一样多**。
            // 这条把「无论成败」钉成**对称**的口径：
            // 既挡住「失败不扣」，也挡住「失败扣两遍」。
            val clockOk = FakeClock()
            val okBudget = BudgetExecutor(10)
            val okExecutor = HostExecutor(
                adapterFactory = FakeFactory(mapOf(0 to FakeAdapter(sdkId = 0) { _, _ -> clockOk.advance(8) })),
                budget = okBudget,
                clock = clockOk,
            )
            Check.assertEquals(
                HostExecutor.InitOutcome.OK,
                okExecutor.executeInit(com.ro.core.RoSdkEntry(sdkId = 0, timeoutMs = 100), 0),
                "对照组必须成功",
            )

            val clockBoom = FakeClock()
            val boomBudget = BudgetExecutor(10)
            val boomExecutor = HostExecutor(
                adapterFactory = FakeFactory(
                    mapOf(
                        0 to FakeAdapter(sdkId = 0) { _, _ ->
                            clockBoom.advance(8)
                            throw IllegalStateException("boom")
                        },
                    ),
                ),
                budget = boomBudget,
                clock = clockBoom,
            )
            Check.assertEquals(
                HostExecutor.InitOutcome.EXCEPTION,
                boomExecutor.executeInit(com.ro.core.RoSdkEntry(sdkId = 0, timeoutMs = 100), 0),
                "实验组必须抛异常",
            )

            Check.assertEquals(8, okBudget.spentMs, "成功路径扣掉 8ms")
            Check.assertEquals(8, boomBudget.spentMs, "异常路径必须扣掉**同样多**的 8ms")
            Check.assertEquals(
                okBudget.remainingMs(),
                boomBudget.remainingMs(),
                "成功与异常的剩余预算必须一致",
            )
        }

        test("执行层：适配器根本没被调用 → 不记 init 预算（三种否决都不扣）") {
            // 反向钉住「**没跑过就不扣**」：③ 适配器未注册 / ① 熔断打开 / ② 预算耗尽
            // 这三条路径**适配器压根没被调用** → 没有耗时 → 没有东西可扣。
            // （Swift 端同理：这三个分支都在 `budget.consume(...)` **之前**就 return 了。）
            // → 记预算的口径只有一条：**适配器被调用过了**（成功 / 超时 / 抛异常 都算）。

            // ③ 适配器未注册 → 适配器没被调用 → 预算不许动。
            val clockNotFound = FakeClock()
            val notFoundBudget = BudgetExecutor(10)
            val notFoundExecutor = HostExecutor(
                adapterFactory = FakeFactory(emptyMap()),
                budget = notFoundBudget,
                clock = clockNotFound,
            )
            Check.assertEquals(
                HostExecutor.InitOutcome.ADAPTER_NOT_FOUND,
                notFoundExecutor.executeInit(com.ro.core.RoSdkEntry(sdkId = 0), 0),
                "没注册适配器 → ADAPTER_NOT_FOUND",
            )
            Check.assertEquals(10, notFoundBudget.remainingMs(), "适配器没被调用 → 预算不许被扣")

            // ① 熔断打开 → 适配器没被调用 → 预算不许动。
            val clockCircuit = FakeClock()
            val circuitBudget = BudgetExecutor(10)
            val guard = com.ro.core.host.HealthGuard(failureThreshold = 3)
            guard.restore(mapOf(0 to 3)) // 直接把该 SDK 置成「已熔断」
            val circuitAdapter = FakeAdapter(sdkId = 0)
            val circuitExecutor = HostExecutor(
                adapterFactory = FakeFactory(mapOf(0 to circuitAdapter)),
                healthGuard = guard,
                budget = circuitBudget,
                clock = clockCircuit,
            )
            Check.assertEquals(
                HostExecutor.InitOutcome.CIRCUIT_OPEN,
                circuitExecutor.executeInit(com.ro.core.RoSdkEntry(sdkId = 0), 0),
                "已熔断 → CIRCUIT_OPEN",
            )
            Check.assertEquals(0, circuitAdapter.initCount, "熔断 → 适配器不得被调用")
            Check.assertEquals(10, circuitBudget.remainingMs(), "适配器没被调用 → 预算不许被扣")

            // ② 预算已耗尽 → 适配器没被调用 → 已花的预算不许再涨。
            val clockBudget = FakeClock()
            val exhaustedBudget = BudgetExecutor(10)
            exhaustedBudget.record(10) // 预算用光
            val exhaustedAdapter = FakeAdapter(sdkId = 0)
            val exhaustedExecutor = HostExecutor(
                adapterFactory = FakeFactory(mapOf(0 to exhaustedAdapter)),
                budget = exhaustedBudget,
                clock = clockBudget,
            )
            Check.assertEquals(
                HostExecutor.InitOutcome.BUDGET_EXCEEDED,
                exhaustedExecutor.executeInit(com.ro.core.RoSdkEntry(sdkId = 0), 0),
                "预算耗尽 → BUDGET_EXCEEDED",
            )
            Check.assertEquals(0, exhaustedAdapter.initCount, "预算耗尽 → 适配器不得被调用")
            Check.assertEquals(10, exhaustedBudget.spentMs, "适配器没被调用 → 已花的预算不许再涨")
        }

        test("编排器：适配器抛异常吃光预算 → 后面的 SDK 被跳过（端到端）") {
            // 走**完整的编排链路**（Core 产出动作 → 宿主执行 → 写回位图），
            // 断言的是**用户能看见的结果**：后一个 SDK 没起来、且被记成 skipped。
            val clock = FakeClock()
            val boom = FakeAdapter(sdkId = 0) { _, _ ->
                clock.advance(12)
                throw IllegalStateException("boom")
            }
            val next = FakeAdapter(sdkId = 1)
            val executor = HostExecutor(
                adapterFactory = FakeFactory(mapOf(0 to boom, 1 to next)),
                budget = BudgetExecutor(10),
                clock = clock,
            )
            val plan = com.ro.core.RoPlan(
                entries = arrayOf(
                    com.ro.core.RoSdkEntry(sdkId = 0, trigger = RoTrigger.FIRST_FRAME),
                    com.ro.core.RoSdkEntry(sdkId = 1, trigger = RoTrigger.FIRST_FRAME),
                ),
            )
            val orchestrator = RoOrchestrator(
                plan = plan,
                adapterIds = intArrayOf(0, 1),
                executor = executor,
                clock = clock,
            )

            orchestrator.onFirstFrame()
            Check.assertEquals(1, boom.initCount, "第一个适配器确实被调用过")
            Check.assertEquals(0, next.initCount, "异常吃光预算 → 后一个 SDK 不得被初始化")
            Check.assertEquals(0b1L, orchestrator.currentState().executedMask, "只有第一个 SDK 算「执行过」")
            Check.assertEquals(
                0b10L,
                orchestrator.currentState().skippedMask,
                "后一个 SDK 被宿主否决 → 改记 skipped_mask",
            )
        }

        test("编排器：宿主否决初始化（适配器未注册）→ 改记 skipped，依赖方连带跳过") {
            // core-abi.md §5.2.2。Swift / TS 两端有**同名同场景**的用例，三端必须一致。
            //
            // 计划：sdk 0（firstFrame）→ sdk 1（idle，依赖 sdk 0）
            // 事件：先 firstFrame，后 idle
            // 期望：sdk 0 没有适配器 → 宿主否决（适配器**根本没被调用**）→ sdk 0 记 skipped；
            //       第二个事件里 sdk 1 看到被依赖方被跳过 → 连带跳过（reason = depend_blocked(7)）
            val clock = FakeClock()
            val dependent = FakeAdapter(sdkId = 1)
            val executor = HostExecutor(
                // 只有 sdk 1 有适配器 —— sdk 0 的适配器没注册 → 宿主否决
                adapterFactory = FakeFactory(mapOf(1 to dependent)),
                budget = BudgetExecutor(350),
                clock = clock,
            )
            val plan = com.ro.core.RoPlan(
                entries = arrayOf(
                    com.ro.core.RoSdkEntry(sdkId = 0, trigger = RoTrigger.FIRST_FRAME),
                    com.ro.core.RoSdkEntry(sdkId = 1, trigger = RoTrigger.IDLE, depsMask = 1),
                ),
            )
            val orchestrator = RoOrchestrator(
                plan = plan,
                adapterIds = intArrayOf(0, 1),
                executor = executor,
                clock = clock,
            )

            orchestrator.onFirstFrame()
            Check.assertEquals(
                0L,
                orchestrator.currentState().executedMask,
                "适配器根本没被调用 → executed_mask 不得留位（否则依赖方会被误判成「已就绪」）",
            )
            Check.assertEquals(1L, orchestrator.currentState().skippedMask, "宿主否决 → 改记 skipped_mask")

            orchestrator.onIdle()
            Check.assertEquals(0, dependent.initCount, "被依赖方压根没起来 → 依赖方不得被拉起来")
            Check.assertEquals(0L, orchestrator.currentState().executedMask, "依赖方也不得进 executed_mask")
            Check.assertEquals(3L, orchestrator.currentState().skippedMask, "两个 SDK 都记 skipped")
        }

        test("编排器：预算耗尽 → 宿主否决 → 改记 skipped（不是 executed）") {
            // 预算是**宿主**在动手之前就否决掉的典型情形（core-abi.md §5.2.2）。
            val clock = FakeClock()
            val adapter = FakeAdapter(sdkId = 0)
            val budget = BudgetExecutor(10)
            budget.record(10) // 预算用光
            val executor = HostExecutor(
                adapterFactory = FakeFactory(mapOf(0 to adapter)),
                budget = budget,
                clock = clock,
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
                clock = clock,
            )

            orchestrator.onFirstFrame()
            Check.assertEquals(0, adapter.initCount, "预算耗尽 → 适配器不得被调用")
            Check.assertEquals(
                0L,
                orchestrator.currentState().executedMask,
                "预算耗尽 → 不得留在 executed_mask（那一位的语义是「已执行过」）",
            )
            Check.assertEquals(1L, orchestrator.currentState().skippedMask, "预算耗尽 → 改记 skipped_mask")
        }

        test("编排器：适配器被调用但抛异常 → 保持 executed（初始化机会已经用掉）") {
            // §5.2.2 的另一半：判据是「适配器**有没有被调用**」，不是「成功没有」。
            // 调用过了（哪怕炸了）→ 保持 executed → 同意回升清空 skipped_mask 后也不会再初始化一次。
            val clock = FakeClock()
            val boom = FakeAdapter(sdkId = 0) { _, _ -> throw IllegalStateException("boom") }
            val executor = HostExecutor(
                adapterFactory = FakeFactory(mapOf(0 to boom)),
                budget = BudgetExecutor(350),
                clock = clock,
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
                clock = clock,
            )

            orchestrator.onFirstFrame()
            Check.assertEquals(1, boom.initCount, "适配器确实被调用过")
            Check.assertEquals(1L, orchestrator.currentState().executedMask, "调用过了 → 保持 executed")
            Check.assertEquals(0L, orchestrator.currentState().skippedMask, "不记 skipped")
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

        test("执行层：找不到适配器 → **也要记一次连续失败**（2026-11-04 裁决，两端同口径）") {
            // 合同裁决：「触发这个分支的，**不管什么端**都要记」。
            // Swift 端一直记（`HostExecutor.swift` 的 adapter_not_found 分支），
            // Kotlin 端此前不记 → 两端的连续失败计数与**熔断时机**分叉。
            // ⚠️ 这一条**两端都要有断言** —— 少了任何一端的断言，
            // 那一端把 `recordFailure` / `onFailure` 删掉都不会红（分叉会静默回来）。
            val clock = FakeClock()
            val guard = com.ro.core.host.HealthGuard(failureThreshold = 3)
            val budget = BudgetExecutor(350)
            val executor = HostExecutor(
                adapterFactory = FakeFactory(emptyMap()),
                healthGuard = guard,
                budget = budget,
                clock = clock,
            )

            // 第 1 次：记一次失败，不熔断。
            Check.assertEquals(
                HostExecutor.InitOutcome.ADAPTER_NOT_FOUND,
                executor.executeInit(com.ro.core.RoSdkEntry(sdkId = 0), 9),
                "找不到适配器",
            )
            Check.assertEquals(1, guard.failureCount(0), "adapter_not_found 必须记一次连续失败")
            Check.assertFalse(guard.isCircuitOpen(0), "第 1 次不许熔断")

            // 第 2、3 次：计数继续涨；第 3 次刚好打开熔断（阈值 3）。
            executor.executeInit(com.ro.core.RoSdkEntry(sdkId = 0), 9)
            executor.executeInit(com.ro.core.RoSdkEntry(sdkId = 0), 9)
            Check.assertEquals(3, guard.failureCount(0), "连续 3 次失败")
            Check.assertTrue(guard.isCircuitOpen(0), "连续失败达到阈值 → 熔断打开")

            // 第 4 次：熔断已打开 → 走 CIRCUIT_OPEN 分支（压根不再查适配器）。
            Check.assertEquals(
                HostExecutor.InitOutcome.CIRCUIT_OPEN,
                executor.executeInit(com.ro.core.RoSdkEntry(sdkId = 0), 9),
                "熔断打开后不再尝试",
            )
            Check.assertEquals(3, guard.failureCount(0), "熔断打开后不再累加计数")

            // ⚠️ **熔断记的是「失败」，init 预算记的是「耗时」—— 两笔账不是一回事**：
            // 「适配器压根没被调用」→ 没有耗时 → **预算不许动**（同一个 budget 实例）。
            Check.assertEquals(350, budget.remainingMs(), "adapter_not_found 不扣 init 预算")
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

/**
 * 一个**实现了同意钩子**的假适配器（撤回时要被通知停用 · `spec/gate-semantics.md` §5.4）。
 *
 * 为什么单独一个类：`FakeAdapter` 只实现 `RoAdapter`（init），
 * 而 G-8 要验的是**撤回后宿主会调 `onConsentDenied()`** → 必须实现 `RoConsentHook`。
 */
class ConsentHookAdapter(override val sdkId: Int) : RoAdapter, RoConsentHook {

    override val requiresMainThread: Boolean = false

    /** 被初始化的次数。 */
    var initCount: Int = 0
        private set

    /** 收到 `onConsentGranted()` 的次数。 */
    var grantedCount: Int = 0
        private set

    /** 收到 `onConsentDenied()` 的次数（撤回 / 拒绝各算一次）。 */
    var deniedCount: Int = 0
        private set

    override fun init(context: RoContext, timeoutMs: Int) {
        initCount++
    }

    override fun onConsentGranted() {
        grantedCount++
    }

    override fun onConsentDenied() {
        deniedCount++
    }
}

/** 临时目录（测试用）。 */
internal fun tempDir(name: String): File {
    val dir = Files.createTempDirectory("ro-$name").toFile()
    dir.deleteOnExit()
    return dir
}
