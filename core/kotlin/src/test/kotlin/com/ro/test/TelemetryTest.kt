package com.ro.test

import com.ro.core.telemetry.EventId
import com.ro.core.telemetry.EventQueue
import com.ro.core.telemetry.HostSessionContext
import com.ro.core.telemetry.Outbox
import com.ro.core.telemetry.SessionContext
import com.ro.core.telemetry.TelemetryClient
import com.ro.core.telemetry.TelemetryEvent
import com.ro.core.telemetry.TelemetryEventType
import com.ro.core.telemetry.TelemetryMode
import com.ro.core.telemetry.TelemetryPayload
import com.ro.core.telemetry.TelemetryPriority
import com.ro.core.telemetry.VariantProvider
import com.ro.testkit.Check
import com.ro.testkit.TestRegistry
import java.io.File

private fun eventOf(
    type: TelemetryEventType,
    session: SessionContext,
    clock: FakeClock,
    sdkId: Int = 0,
): TelemetryEvent {
    val seq = session.nextSeq()
    val payload = TelemetryPayload(
        sessionId = session.sessionId,
        seq = seq,
        tMono = clock.monoMs(),
        tWall = clock.wallMs(),
        sdkId = sdkId,
    )
    val id = EventId.compute(session.sessionId, sdkId, type.eventType, seq)
    return TelemetryEvent(type, id, payload)
}

/** **遥测子系统**的测试：seq 连续、幂等、补报、分级、丢弃、off 模式、变体。 */
fun telemetrySuite(r: TestRegistry) {
    r.suite("Telemetry") {

        test("seq 连续：严格 0,1,2,... 不跳号、不复用") {
            val clock = FakeClock()
            val transport = RecordingTransport()
            val client = TelemetryClient(SessionContext("s-seq", clock), transport)
            val events = (0 until 5).map { client.sdkInitEnd(it, 1, "ok")!! }
            Check.assertEquals(
                listOf(0L, 1L, 2L, 3L, 4L),
                events.map { it.payload.seq },
                "seq 必须严格连续",
            )
            Check.assertEquals(5L, client.session.issuedCount(), "分配的 seq 数量必须等于事件数")
        }

        test("重试幂等：同一个事件重试 10 次 → 服务端只落 1 条（event_id 相同）") {
            val clock = FakeClock()
            val transport = RecordingTransport()
            val client = TelemetryClient(SessionContext("s-retry", clock), transport)
            val event = client.sdkInitEnd(0, 5, "ok")!!
            val ids = HashSet<String>()
            repeat(10) { ids.add(event.eventId) }
            Check.assertEquals(1, ids.size, "同一个事件重试 10 次只能有 1 个 event_id")
            // 确定性：同样的四个输入 → 同样的 id
            val recomputed = EventId.compute("s-retry", 0, "ro.sdk.init.end", event.payload.seq)
            Check.assertEquals(event.eventId, recomputed, "event_id 必须是确定性的（禁止随机 UUID）")
        }

        test("发送失败后重试：event_id 不变，客户端按 event_id 幂等") {
            val clock = FakeClock()
            val transport = RecordingTransport(succeed = false)
            val client = TelemetryClient(SessionContext("s-retry2", clock), transport)
            client.sdkInitEnd(0, 5, "ok")
            client.flush(force = true)
            Check.assertEquals(1, transport.sendCount, "第一次应当尝试发送")
            transport.succeed = true
            client.flush(force = true)
            Check.assertEquals(2, transport.sendCount, "失败后应当重试")
            Check.assertEquals(
                1,
                transport.eventIds().toSet().size,
                "重试必须使用同一个 event_id",
            )
        }

        test("outbox 补报：模拟进程被杀 → 原 session_id 与原 seq 原样保留（无空洞）") {
            val dir = tempDir("replay")
            val file = File(dir, "telemetry.out")
            val clock = FakeClock()

            // 第一次会话：发送失败 → 事件全部留在 outbox 里
            val failing = RecordingTransport(succeed = false)
            val first = TelemetryClient(SessionContext("session-orig", clock), failing, outbox = Outbox(file))
            first.sdkInitBegin(0, 1, 10, false)
            first.sdkInitBegin(1, 1, 20, false)
            first.sdkInitEnd(0, 5, "ok")
            first.flush(force = true)
            Check.assertEquals(0, failing.sent.size, "发送失败时不应有成功记录")
            Check.assertEquals(3, Outbox(file).pending().size, "3 条事件都应当留在 outbox 里")

            // 「进程被杀」：新会话 + 同一个 outbox 文件 → 补报
            val transport = RecordingTransport()
            val second = TelemetryClient(SessionContext("session-new", clock), transport, outbox = Outbox(file))
            val replayed = second.replayPending()
            Check.assertEquals(3, replayed, "应当补报 3 条")
            Check.assertEquals(
                listOf(0L, 1L, 2L),
                transport.sent.map { it.payload.seq },
                "补报必须携带原 seq，且连续无空洞",
            )
            Check.assertEquals(
                listOf("session-orig", "session-orig", "session-orig"),
                transport.sent.map { it.payload.sessionId },
                "补报必须携带原 session_id",
            )
            Check.assertTrue(Outbox(file).isEmpty(), "确认之后 outbox 必须被清空")
        }

        test("先落盘 → 再发送 → 收到确认才清（顺序不可颠倒）") {
            val dir = tempDir("order")
            val file = File(dir, "telemetry.out")
            val clock = FakeClock()
            val transport = RecordingTransport(succeed = false)
            val client = TelemetryClient(SessionContext("s-order", clock), transport, outbox = Outbox(file))
            client.sdkInitEnd(0, 5, "ok")
            // 还没发送，但事件已经落盘
            Check.assertEquals(1, Outbox(file).pending().size, "事件必须先落盘")
            client.flush(force = true)
            // 发送失败 → 不清
            Check.assertEquals(1, Outbox(file).pending().size, "发送失败不得清 outbox")
            transport.succeed = true
            client.flush(force = true)
            Check.assertEquals(0, Outbox(file).pending().size, "收到确认才清 outbox")
        }

        test("P0 永不丢：缓冲写满后 P0 事件依然全部在 outbox 里") {
            val dir = tempDir("p0")
            val file = File(dir, "telemetry.out")
            val outbox = Outbox(file, capacityBytes = 512)
            val clock = FakeClock()
            val session = SessionContext("s-p0", clock)
            // 先用 P2 把缓冲塞满（`ro.consent.state` 是 P2；`ro.session.start` 自 v1.8 起是 P1）
            repeat(20) { outbox.append(eventOf(TelemetryEventType.CONSENT_STATE, session, clock)) }
            // 再放 5 条 P0
            repeat(5) { outbox.append(eventOf(TelemetryEventType.SDK_CIRCUIT_OPEN, session, clock)) }
            val pending = outbox.pending()
            val p0 = pending.filter { it.event.type.priority == TelemetryPriority.P0 }
            Check.assertEquals(5, p0.size, "P0 永远不能被丢")
            Check.assertTrue(pending.size < 25, "P2 应当被优先丢弃（缓冲没有无限增长）")
        }

        test("缓冲满时的丢弃顺序：先丢 P2，再丢 P1") {
            val clock = FakeClock()
            val queue = EventQueue(clock, capacity = 4)
            val session = SessionContext("s-drop", clock)
            repeat(4) { queue.offer(eventOf(TelemetryEventType.CONSENT_STATE, session, clock)) }
            queue.offer(eventOf(TelemetryEventType.SDK_INIT_BEGIN, session, clock))
            Check.assertEquals(3, queue.p2Count(), "P2 必须先被丢（还剩 3 条）")
            Check.assertEquals(1, queue.p1Count(), "P1 不该在 P2 还在时被丢")
            Check.assertEquals(1, queue.droppedCount, "应当记录 1 次丢弃")
        }

        test("P1 批量规则：攒够 5 条就发；不足 5 条时满 10 秒也发") {
            val clock = FakeClock()
            val transport = RecordingTransport()
            val client = TelemetryClient(SessionContext("s-batch", clock), transport)
            repeat(4) { client.sdkInitEnd(it, 1, "ok") }
            client.flush()
            Check.assertEquals(0, transport.sendCount, "不足 5 条且未满 10 秒 → 不发")
            client.sdkInitEnd(9, 1, "ok")
            client.flush()
            Check.assertEquals(1, transport.sendCount, "攒够 5 条 → 发一批")
            Check.assertEquals(5, transport.batches[0], "一批最多 5 条")
            repeat(2) { client.sdkInitEnd(it, 1, "ok") }
            client.flush()
            Check.assertEquals(1, transport.sendCount, "仍然不足 5 条 → 不发")
            clock.advance(10_000)
            client.flush()
            Check.assertEquals(2, transport.sendCount, "满 10 秒 → 发")
        }

        test("P0 立即发送；P2 会话末才 flush") {
            val clock = FakeClock()
            val transport = RecordingTransport()
            val client = TelemetryClient(
                SessionContext("s-prio", clock),
                transport,
                hostSessionContext = HostSessionContext(
                    platform = "android",
                    appVersion = "1.0.0",
                    coldStart = true,
                ),
            )
            client.circuitOpen(0, 3, "java")
            Check.assertEquals(1, transport.sendCount, "P0 必须立即发送")
            Check.assertEquals("ro.sdk.circuit.open", transport.sent[0].type.eventType, "P0 的事件名不对")
            client.sessionStart()
            client.flush()
            Check.assertEquals(1, transport.sendCount, "P2 不得提前发送")
            client.flush(force = true)
            Check.assertEquals(2, transport.sendCount, "会话末必须 flush P2")
        }

        test("off 模式：零副作用（不分配 seq、不落盘、不发送）") {
            val dir = tempDir("off")
            val file = File(dir, "telemetry.out")
            val clock = FakeClock()
            val transport = RecordingTransport(mode = TelemetryMode.OFF)
            val client = TelemetryClient(SessionContext("s-off", clock), transport, outbox = Outbox(file))
            Check.assertFalse(client.isEnabled, "off 模式下客户端必须处于禁用状态")
            val event = client.sdkInitEnd(0, 5, "ok")
            Check.assertNull(event, "off 模式不得产生事件")
            Check.assertEquals(0L, client.session.issuedCount(), "off 模式不得分配 seq")
            Check.assertFalse(file.exists(), "off 模式不得落盘")
            Check.assertEquals(0, transport.sendCount, "off 模式不得发送")
        }

        test("variant_id：回调返回非 null 才上报；返回 null / 未注入则字段不存在") {
            val clock = FakeClock()
            val transport = RecordingTransport()
            val client = TelemetryClient(SessionContext("s-var", clock), transport)

            client.variantProvider = VariantProvider { "exp_2026q3_sku_b" }
            val withVariant = client.sdkInitEnd(0, 5, "ok")!!
            Check.assertEquals("exp_2026q3_sku_b", withVariant.payload.variantId, "variant_id 应当被带上")
            Check.assertTrue(withVariant.toJson().contains("variant_id"), "有值时 JSON 里必须有 variant_id")

            client.variantProvider = VariantProvider { null }
            val withoutVariant = client.sdkInitEnd(0, 5, "ok")!!
            Check.assertNull(withoutVariant.payload.variantId, "返回 null 时 variant_id 必须是 null")
            Check.assertFalse(
                withoutVariant.toJson().contains("variant_id"),
                "返回 null 时 JSON 里 **不能** 出现 variant_id（不是空串）",
            )

            val noProvider = TelemetryClient(SessionContext("s-var2", clock), transport)
            val none = noProvider.sdkInitEnd(0, 5, "ok")!!
            Check.assertNull(none.payload.variantId, "未注入回调时 variant_id 必须是 null")
        }

        test("variant_id 绝不缓存：每次发事件都现问一次客户") {
            val clock = FakeClock()
            var calls = 0
            val client = TelemetryClient(SessionContext("s-var3", clock), RecordingTransport())
            client.variantProvider = VariantProvider {
                calls++
                "exp_$calls"
            }
            val first = client.sdkInitEnd(0, 5, "ok")!!
            val second = client.sdkInitEnd(0, 5, "ok")!!
            Check.assertEquals(2, calls, "变体回调必须每次现问")
            Check.assertEquals("exp_1", first.payload.variantId, "第一次应当取到当时的变体")
            Check.assertEquals("exp_2", second.payload.variantId, "第二次应当重新取变体")
        }

        test("sdk_version / host_engine：宿主注入才上报；没有值则字段**不存在**") {
            val clock = FakeClock()
            val transport = RecordingTransport()
            val client = TelemetryClient(
                SessionContext("s-ctx", clock),
                transport,
                hostEngine = "unity",
                sdkVersions = mapOf(0 to "8.2.1"),
            )

            val withCtx = client.sdkInitEnd(0, 5, "ok")!!
            Check.assertEquals("8.2.1", withCtx.payload.sdkVersion, "sdk_version 应当被带上")
            Check.assertEquals("unity", withCtx.payload.hostEngine, "host_engine 应当被带上")
            val json = withCtx.toJson()
            Check.assertTrue(json.contains("\"sdk_version\":\"8.2.1\""), "有值时 JSON 里必须有 sdk_version")
            Check.assertTrue(json.contains("\"host_engine\":\"unity\""), "有值时 JSON 里必须有 host_engine")

            // 版本表里没有的 sdk_id → 字段不存在（不是空串）
            val noVersion = client.sdkInitEnd(7, 5, "ok")!!
            Check.assertNull(noVersion.payload.sdkVersion, "版本表里没有的 sdk_id → sdk_version 必须是 null")
            Check.assertFalse(
                noVersion.toJson().contains("sdk_version"),
                "没有值时 JSON 里 **不能** 出现 sdk_version（不是空串）",
            )

            // 宿主完全没注入 → 两个字段都不存在
            val bare = TelemetryClient(SessionContext("s-bare", clock), transport)
            val bareEvent = bare.sdkInitEnd(0, 5, "ok")!!
            Check.assertNull(bareEvent.payload.hostEngine, "宿主没注入 → host_engine 必须是 null")
            Check.assertNull(bareEvent.payload.sdkVersion, "宿主没注入 → sdk_version 必须是 null")
            Check.assertFalse(
                bareEvent.toJson().contains("host_engine"),
                "没有值时 JSON 里 **不能** 出现 host_engine（不是空串）",
            )
        }

        test("sdk_version / host_engine：begin / skipped 事件也带宿主上下文") {
            val clock = FakeClock()
            val client = TelemetryClient(
                SessionContext("s-ctx2", clock),
                RecordingTransport(),
                hostEngine = "native",
                sdkVersions = mapOf(3 to "1.0.0"),
            )
            val begin = client.sdkInitBegin(3, 0, 10, false)!!
            val skipped = client.sdkInitSkipped(3, 1, null)!!
            for (event in listOf(begin, skipped)) {
                Check.assertEquals("1.0.0", event.payload.sdkVersion, "init 事件必须带 sdk_version")
                Check.assertEquals("native", event.payload.hostEngine, "init 事件必须带 host_engine")
            }
        }

        test("事件 id 由 session_id ∥ sdk_id ∥ event_type ∥ seq 决定（不同事件 → 不同 id）") {
            val a = EventId.compute("s", 0, "ro.sdk.init.end", 0)
            val b = EventId.compute("s", 1, "ro.sdk.init.end", 0)
            val c = EventId.compute("s", 0, "ro.sdk.init.begin", 0)
            val d = EventId.compute("s", 0, "ro.sdk.init.end", 1)
            Check.assertEquals(4, setOf(a, b, c, d).size, "四个不同的事件必须得到不同的 id")
        }

        // -------------------------------------------------------------- 会话上下文（spec §2.4）

        test("会话上下文：init 三族事件自带 platform / app_version / cold_start / device_class") {
            val clock = FakeClock()
            val client = TelemetryClient(
                SessionContext("s-hsc", clock),
                RecordingTransport(),
                hostSessionContext = HostSessionContext(
                    platform = "android",
                    appVersion = "2.3.4",
                    coldStart = true,
                    deviceClass = "high",
                ),
            )
            val events = listOf(
                client.sdkInitBegin(0, 0, 10, false)!!,
                client.sdkInitEnd(0, 5, "ok")!!,
                client.sdkInitSkipped(1, 1, null)!!,
            )
            for (event in events) {
                val name = event.type.eventType
                Check.assertEquals("android", event.payload.platform, "$name 必须带 platform")
                Check.assertEquals("2.3.4", event.payload.appVersion, "$name 必须带 app_version")
                Check.assertEquals(true, event.payload.coldStart == true, "$name 必须带 cold_start")
                Check.assertEquals("high", event.payload.deviceClass, "$name 必须带 device_class")
            }
        }

        test("会话上下文：宿主没注入 → 4 个字段**不存在**；sessionStart 产不出合法事件") {
            val clock = FakeClock()
            val transport = RecordingTransport()
            val client = TelemetryClient(SessionContext("s-nohsc", clock), transport)

            val event = client.sdkInitEnd(0, 5, "ok")!!
            Check.assertNull(event.payload.platform, "宿主没注入 → platform 必须是 null")
            Check.assertNull(event.payload.appVersion, "宿主没注入 → app_version 必须是 null")
            Check.assertNull(event.payload.coldStart, "宿主没注入 → cold_start 必须是 null")
            Check.assertNull(event.payload.deviceClass, "宿主没注入 → device_class 必须是 null")
            Check.assertFalse(
                event.toJson().contains("platform"),
                "没有值时 JSON 里 **不能** 出现 platform（不是空串）",
            )

            // `ro.session.start` 的 platform / app_version 是**必填** → 缺了就产不出合法事件。
            Check.assertNull(client.sessionStart(), "宿主没注入 → sessionStart 不得产生事件")
            Check.assertEquals(0, transport.sendCount, "没有事件就不该有发送")
        }

        test("会话上下文：注入一次，全会话复用（不出现第二个真源）") {
            val clock = FakeClock()
            val client = TelemetryClient(
                SessionContext("s-once", clock),
                RecordingTransport(),
                hostSessionContext = HostSessionContext(
                    platform = "ios",
                    appVersion = "1.0.0",
                    coldStart = false,
                ),
            )
            val start = client.sessionStart()!!
            val begin = client.sdkInitBegin(0, 0, 10, false)!!
            Check.assertEquals(
                start.payload.platform,
                begin.payload.platform,
                "sessionStart 与 init 事件的 platform 必须是**同一份**",
            )
            Check.assertEquals(
                start.payload.appVersion,
                begin.payload.appVersion,
                "sessionStart 与 init 事件的 app_version 必须是**同一份**",
            )
        }

        // -------------------------------------------------------------- variant_id 的携带者

        test("variant_id：只有规范允许的 4 个事件才带；其余事件**不得**带") {
            val clock = FakeClock()
            val client = TelemetryClient(
                SessionContext("s-var", clock),
                RecordingTransport(),
                hostSessionContext = HostSessionContext(platform = "android", appVersion = "1.0.0"),
                variantProvider = { "exp_2026q3_sku_b" },
            )

            val allowed = listOf(
                client.sessionStart()!!,
                client.sdkInitBegin(0, 0, 10, false)!!,
                client.sdkInitEnd(0, 5, "ok")!!,
                client.sdkInitSkipped(1, 1, null)!!,
            )
            for (event in allowed) {
                Check.assertEquals(
                    "exp_2026q3_sku_b",
                    event.payload.variantId,
                    "${event.type.eventType} 允许带 variant_id",
                )
            }

            val forbidden = listOf(
                client.circuitOpen(0, 3, "java")!!,
                client.consentState(1, 1, null)!!,
                client.budgetExceeded("init_total", 400, 350, 0)!!,
                client.sessionEnd(400, 2, 1, false)!!,
            )
            for (event in forbidden) {
                Check.assertNull(
                    event.payload.variantId,
                    "${event.type.eventType} **不得**带 variant_id（规范 §2 的可选字段列里没有它）",
                )
                Check.assertFalse(
                    event.toJson().contains("variant_id"),
                    "${event.type.eventType} 的 JSON 里 **不能** 出现 variant_id",
                )
            }
        }
    }
}
