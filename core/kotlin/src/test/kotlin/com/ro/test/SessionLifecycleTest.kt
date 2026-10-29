package com.ro.test

import com.ro.core.RoConsentState
import com.ro.core.RoPlan
import com.ro.core.RoSdkEntry
import com.ro.core.RoTrigger
import com.ro.core.host.BudgetExecutor
import com.ro.core.host.HostExecutor
import com.ro.core.host.RoOrchestrator
import com.ro.core.telemetry.HostSessionContext
import com.ro.core.telemetry.SessionContext
import com.ro.core.telemetry.TelemetryClient
import com.ro.core.telemetry.TelemetryMode
import com.ro.testkit.Check
import com.ro.testkit.TestRegistry

/**
 * **会话生命周期**的测试（遥测规范 §3.2）。
 *
 * 覆盖三条不变量：
 *  1. `ro.session.start` 是**本会话的第一条事件**（§3.2.1）；
 *  2. `ro.session.end` 的四个聚合字段按**规范口径**算（§3.2.3）；
 *  3. `partial` 由**端上**判，且只在**试发之后**才判得出来（§3.2.2）。
 */
fun sessionLifecycleSuite(r: TestRegistry) {
    r.suite("SessionLifecycle") {

        // ------------------------------------------------------------ §3.2.1

        test("会话声明必须是本会话的第一条事件：宿主没调 beginSession 也自动补发") {
            val clock = FakeClock()
            val transport = RecordingTransport()
            val telemetry = TelemetryClient(
                session = SessionContext("sess-a", clock),
                transport = transport,
                hostSessionContext = HostSessionContext(platform = "android", appVersion = "1.0.0"),
            )
            val executor = HostExecutor(
                adapterFactory = FakeFactory(mapOf(0 to FakeAdapter(sdkId = 0))),
                budget = BudgetExecutor(350),
                clock = clock,
                telemetry = telemetry,
            )
            val orchestrator = RoOrchestrator(
                plan = RoPlan(entries = arrayOf(RoSdkEntry(sdkId = 0, trigger = RoTrigger.FIRST_FRAME))),
                adapterIds = intArrayOf(0),
                executor = executor,
                telemetry = telemetry,
                clock = clock,
            )

            // 宿主**没有**调用 beginSession
            orchestrator.onFirstFrame()
            telemetry.flush(force = true)

            val types = transport.sent.map { it.type.eventType }
            Check.assertEquals(
                "ro.session.start",
                types.firstOrNull(),
                "会话声明必须是第一条事件，实际第一条是 ${types.firstOrNull()}（全部：$types）",
            )
            Check.assertEquals(
                1,
                types.count { it == "ro.session.start" },
                "本会话只能有一条会话声明（全部：$types）",
            )
        }

        test("显式调 beginSession 不会产生第二条会话声明") {
            val clock = FakeClock()
            val transport = RecordingTransport()
            val telemetry = TelemetryClient(
                session = SessionContext("sess-b", clock),
                transport = transport,
                hostSessionContext = HostSessionContext(platform = "android", appVersion = "1.0.0"),
            )
            val executor = HostExecutor(
                adapterFactory = FakeFactory(mapOf(0 to FakeAdapter(sdkId = 0))),
                budget = BudgetExecutor(350),
                clock = clock,
                telemetry = telemetry,
            )
            val orchestrator = RoOrchestrator(
                plan = RoPlan(entries = arrayOf(RoSdkEntry(sdkId = 0, trigger = RoTrigger.FIRST_FRAME))),
                adapterIds = intArrayOf(0),
                executor = executor,
                telemetry = telemetry,
                clock = clock,
            )

            Check.assertTrue(orchestrator.beginSession(), "显式 beginSession 必须产出会话声明")
            Check.assertFalse(orchestrator.beginSession(), "第二次 beginSession 不得再产出一条")
            orchestrator.onFirstFrame()
            telemetry.flush(force = true)

            val types = transport.sent.map { it.type.eventType }
            Check.assertEquals(
                1,
                types.count { it == "ro.session.start" },
                "显式 + 自动两条路径合起来也只能有一条会话声明（全部：$types）",
            )
            Check.assertEquals(
                "ro.session.start",
                types.firstOrNull(),
                "会话声明必须仍然是第一条",
            )
        }

        test("宿主没注入会话上下文 → 会话声明产不出来，但 init 事件照发（服务端按 §2.4.3 兜底）") {
            val clock = FakeClock()
            val transport = RecordingTransport()
            val telemetry = TelemetryClient(
                session = SessionContext("sess-c", clock),
                transport = transport,
                // **没有** hostSessionContext
            )
            val executor = HostExecutor(
                adapterFactory = FakeFactory(mapOf(0 to FakeAdapter(sdkId = 0))),
                budget = BudgetExecutor(350),
                clock = clock,
                telemetry = telemetry,
            )
            val orchestrator = RoOrchestrator(
                plan = RoPlan(entries = arrayOf(RoSdkEntry(sdkId = 0, trigger = RoTrigger.FIRST_FRAME))),
                adapterIds = intArrayOf(0),
                executor = executor,
                telemetry = telemetry,
                clock = clock,
            )

            Check.assertFalse(orchestrator.beginSession(), "没有会话上下文时不得产出会话声明")
            orchestrator.onFirstFrame()
            telemetry.flush(force = true)

            val types = transport.sent.map { it.type.eventType }
            Check.assertEquals(
                0,
                types.count { it == "ro.session.start" },
                "没有会话上下文时不得凭空造出会话声明",
            )
            Check.assertTrue(
                types.contains("ro.sdk.init.end"),
                "init 事件照发（init 事件上的会话上下文字段是可选的）",
            )
        }

        // ------------------------------------------------------------ §3.2.3

        test("会话结束事件：total_init_ms ≡ Σ duration_ms；sdk_count 只数成功的；deferred 不含被跳过的") {
            val clock = FakeClock()
            val transport = RecordingTransport()
            val telemetry = TelemetryClient(
                session = SessionContext("sess-d", clock),
                transport = transport,
                hostSessionContext = HostSessionContext(platform = "android", appVersion = "1.0.0"),
            )
            // sdk 0：成功，耗时 7ms；sdk 1：抛异常，耗时 5ms
            val okAdapter = FakeAdapter(sdkId = 0) { _, _ -> clock.advance(7) }
            val boomAdapter = FakeAdapter(sdkId = 1) { _, _ -> clock.advance(5); throw IllegalStateException("boom") }
            val executor = HostExecutor(
                adapterFactory = FakeFactory(mapOf(0 to okAdapter, 1 to boomAdapter)),
                budget = BudgetExecutor(350),
                clock = clock,
                telemetry = telemetry,
            )
            val orchestrator = RoOrchestrator(
                plan = RoPlan(
                    entries = arrayOf(
                        RoSdkEntry(sdkId = 0, trigger = RoTrigger.FIRST_FRAME),
                        RoSdkEntry(sdkId = 1, trigger = RoTrigger.FIRST_FRAME),
                        // sdk 2：trigger = manual → 本会话从不触发 → deferred
                        RoSdkEntry(sdkId = 2, trigger = RoTrigger.MANUAL),
                        // sdk 3：同意被拒 → skipped（**不算** deferred）
                        RoSdkEntry(sdkId = 3, trigger = RoTrigger.CONSENT, requiresConsent = 1),
                    ),
                ),
                adapterIds = intArrayOf(0, 1, 2, 3),
                executor = executor,
                telemetry = telemetry,
                clock = clock,
            )

            orchestrator.onConsentChanged(RoConsentState.DENIED) // sdk 3 → skipped
            orchestrator.onFirstFrame()                        // sdk 0 成功 / sdk 1 异常
            Check.assertTrue(orchestrator.endSession(), "endSession 必须产出会话结束事件")

            val sessionEnd = Check.assertNotNull(
                transport.sent.lastOrNull { it.type.eventType == "ro.session.end" },
                "必须上报一条 ro.session.end",
            )

            // 口径 1：total_init_ms ≡ Σ 同会话全部 ro.sdk.init.end.duration_ms
            val sumDurations = transport.sent
                .filter { it.type.eventType == "ro.sdk.init.end" }
                .sumOf { it.payload.durationMs ?: 0 }
            Check.assertEquals(
                sumDurations,
                sessionEnd.payload.totalInitMs,
                "total_init_ms 必须等于全部 init.end 的 duration_ms 之和",
            )
            Check.assertEquals(12, sessionEnd.payload.totalInitMs, "7ms（成功）+ 5ms（异常）= 12ms")

            // 口径 2：sdk_count 只数成功的
            Check.assertEquals(1, sessionEnd.payload.sdkCount, "只有成功的那个 SDK 计入 sdk_count")

            // 口径 3：deferred_count = 从未被调度的 enabled SDK 数；**被跳过的不算**
            Check.assertEquals(1, sessionEnd.payload.deferredCount, "只有 sdk 2（manual，从不触发）算 deferred")

            // 口径 4：发送成功 → partial = false
            Check.assertEquals(false, sessionEnd.payload.partial, "一切正常时 partial 必须是 false")
        }

        test("partial：事件发不出去 → partial = true（端上能判的那种不完整）") {
            val clock = FakeClock()
            val transport = RecordingTransport(succeed = false)
            val telemetry = TelemetryClient(
                session = SessionContext("sess-e", clock),
                transport = transport,
                hostSessionContext = HostSessionContext(platform = "android", appVersion = "1.0.0"),
            )
            val executor = HostExecutor(
                adapterFactory = FakeFactory(mapOf(0 to FakeAdapter(sdkId = 0))),
                budget = BudgetExecutor(350),
                clock = clock,
                telemetry = telemetry,
            )
            val orchestrator = RoOrchestrator(
                plan = RoPlan(entries = arrayOf(RoSdkEntry(sdkId = 0, trigger = RoTrigger.FIRST_FRAME))),
                adapterIds = intArrayOf(0),
                executor = executor,
                telemetry = telemetry,
                clock = clock,
            )

            orchestrator.onFirstFrame()
            // 传输层失败 → 事件没能发出去 → 本会话数据不完整
            orchestrator.endSession()

            // 事件没发出去，所以把传输层修好再冲一次，把会话结束事件取出来断言
            transport.succeed = true
            telemetry.flush(force = true)
            val sessionEnd = Check.assertNotNull(
                transport.sent.lastOrNull { it.type.eventType == "ro.session.end" },
                "必须能取到会话结束事件",
            )
            Check.assertEquals(true, sessionEnd.payload.partial, "事件没能发出时 partial 必须是 true")
        }

        test("会话结束事件的顺序：先结清其余事件 → 再判 partial → 最后发会话结束") {
            val clock = FakeClock()
            val transport = RecordingTransport()
            val telemetry = TelemetryClient(
                session = SessionContext("sess-f", clock),
                transport = transport,
                hostSessionContext = HostSessionContext(platform = "android", appVersion = "1.0.0"),
            )
            val executor = HostExecutor(
                adapterFactory = FakeFactory(mapOf(0 to FakeAdapter(sdkId = 0))),
                budget = BudgetExecutor(350),
                clock = clock,
                telemetry = telemetry,
            )
            val orchestrator = RoOrchestrator(
                plan = RoPlan(entries = arrayOf(RoSdkEntry(sdkId = 0, trigger = RoTrigger.FIRST_FRAME))),
                adapterIds = intArrayOf(0),
                executor = executor,
                telemetry = telemetry,
                clock = clock,
            )

            orchestrator.onFirstFrame()
            orchestrator.endSession()

            val types = transport.sent.map { it.type.eventType }
            val initEndAt = types.indexOf("ro.sdk.init.end")
            val sessionEndAt = types.indexOf("ro.session.end")
            Check.assertTrue(initEndAt >= 0, "必须先发出 init.end")
            Check.assertTrue(sessionEndAt >= 0, "必须发出 session.end")
            Check.assertTrue(
                sessionEndAt > initEndAt,
                "会话结束事件必须排在 init 事件**之后**（全部：$types）",
            )
            Check.assertEquals(
                "ro.session.start",
                types.firstOrNull(),
                "会话声明仍然必须是第一条（全部：$types）",
            )
        }
    }
}
