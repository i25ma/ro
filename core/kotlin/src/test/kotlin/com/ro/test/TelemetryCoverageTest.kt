package com.ro.test

import com.ro.core.RoConsentMode
import com.ro.core.RoConsentState
import com.ro.core.RoReason
import com.ro.core.RoTrigger
import com.ro.core.telemetry.EndpointTelemetryTransport
import com.ro.core.telemetry.EventId
import com.ro.core.telemetry.EventQueue
import com.ro.core.telemetry.HttpTelemetryTransport
import com.ro.core.telemetry.OffTelemetryTransport
import com.ro.core.telemetry.Outbox
import com.ro.core.telemetry.SessionContext
import com.ro.core.telemetry.SystemRoClock
import com.ro.core.telemetry.TelemetryCodec
import com.ro.core.telemetry.TelemetryEvent
import com.ro.core.telemetry.TelemetryEventType
import com.ro.core.telemetry.TelemetryMode
import com.ro.core.telemetry.TelemetryNames
import com.ro.core.telemetry.TelemetryPayload
import com.ro.core.telemetry.TelemetryPriority
import com.ro.testkit.Check
import com.ro.testkit.TestRegistry
import com.sun.net.httpserver.HttpServer
import java.io.File
import java.net.InetSocketAddress
import java.util.zip.GZIPInputStream

/**
 * **`com.ro.core.telemetry` 的覆盖率补齐套件**（主计划 T1.2）。
 *
 * ## 为什么这几个类此前一行都没被测过
 *
 * · [HttpTelemetryTransport] 是**进程外**的：CI 只会用 `ro-cli` 跑一次
 *   端到端脚本，单测 JVM 里从没跑过它 → 整类 0%；
 * · `Outbox` 的**文件版**分支（写不下时怎么腾空间、坏行怎么跳过）此前没被触发；
 * · `TelemetryEventType.requiredFields` / `optionalFields` 是 **8 个分支的 `when`**，
 *   此前只走到过其中一支。
 *
 * ## 纪律
 *
 * 每条用例都断言**具体行为**（字节、状态码、文件内容、字段集合），
 * 绝不写「调了不抛异常」这种空断言——那种用例刷的是行数，不是信心。
 */
fun telemetryCoverageSuite(r: TestRegistry) {

    // ---------------------------------------------------------------------
    // 传输层
    // ---------------------------------------------------------------------
    r.suite("TelemetryTransportCoverage") {

        test("回归：gzip POST 必须真的把**压缩体**发出去（`setFixedLengthStreamingMode(0)` 不等于 chunked）") {
            // ⚠️ 这条用例钉住一个**真实缺陷**：传输层曾经写
            //   `setFixedLengthStreamingMode(0)` + 直接灌 `GZIPOutputStream`，
            //   意图是「长度未知 → chunked」。但那个 API 只是把 `Content-Length` 设成 **0**，
            //   写任何字节都抛 `IOException: too many bytes written` → 被 catch 吞掉 →
            //   `send()` 永远返回 false → **默认传输层从未成功发出去过一条遥测**，
            //   而且失败是**静默**的。这个缺陷此前**从未被发现**，
            //   因为 HTTP 传输层的覆盖率一直是 0%。
            CapturingServer(status = 200).use { server ->
                val transport = HttpTelemetryTransport(server.url, timeoutMs = 3_000, gzip = true)
                val ok = transport.send(listOf(eventOfType(TelemetryEventType.SESSION_START), eventOfType(TelemetryEventType.SDK_INIT_END)))

                Check.assertTrue(ok, "gzip POST 必须成功——否则默认传输层一条遥测都发不出去")
                Check.assertEquals(1, server.bodies.size, "一批事件应当只发一次请求")
                Check.assertEquals("gzip", server.encodings[0], "gzip 模式必须带 Content-Encoding: gzip")
                Check.assertTrue(server.bodies[0].isNotEmpty(), "服务端必须收到**非空**的压缩体")
                val body = gunzip(server.bodies[0])
                Check.assertTrue(body.startsWith("["), "解压后必须是一个 JSON 数组：$body")
                Check.assertTrue(body.endsWith("]"), "解压后必须以 ] 结尾：$body")
                Check.assertTrue(body.contains("ro.session.start"), "请求体里必须有会话声明：$body")
                Check.assertTrue(body.contains("ro.sdk.init.end"), "请求体里必须有 init 结束事件：$body")
            }
        }

        test("不压缩的批量 POST：请求体是明文 JSON 数组") {
            CapturingServer(status = 200).use { server ->
                val transport = HttpTelemetryTransport(server.url, timeoutMs = 3_000, gzip = false)
                val ok = transport.send(listOf(eventOfType(TelemetryEventType.CONSENT_STATE)))

                Check.assertTrue(ok, "服务端 2xx 时发送必须成功")
                Check.assertEquals(null, server.encodings[0], "不压缩时不得带 Content-Encoding")
                val body = server.bodies[0].toString(Charsets.UTF_8)
                Check.assertTrue(body.startsWith("["), "请求体必须是一个 JSON 数组：$body")
                Check.assertTrue(body.contains("ro.consent.state"), "请求体里必须有同意事件：$body")
            }
        }

        test("空批次 → 直接返回成功，且**一个请求都不发**") {
            CapturingServer(status = 200).use { server ->
                val transport = HttpTelemetryTransport(server.url, timeoutMs = 3_000)
                val ok = transport.send(emptyList())

                Check.assertTrue(ok, "空批次没有东西可失败，必须返回成功")
                Check.assertEquals(0, server.bodies.size, "空批次绝不能发出请求")
            }
        }

        test("服务端返回 5xx → 发送失败（调用方据此把事件留在 outbox 里）") {
            CapturingServer(status = 500).use { server ->
                val transport = HttpTelemetryTransport(server.url, timeoutMs = 3_000)
                val ok = transport.send(listOf(eventOfType(TelemetryEventType.SESSION_START)))

                Check.assertFalse(ok, "非 2xx 必须判失败，否则事件会被误清")
                Check.assertEquals(1, server.bodies.size, "请求确实发出去了（只是没被接受）")
            }
        }

        test("连不上服务端 → 发送失败但**不抛异常**（绝不因遥测影响游戏）") {
            // 先占一个端口再立刻释放 → 拿到一个几乎肯定连不上的端口。
            val deadServer = HttpServer.create(InetSocketAddress("127.0.0.1", 0), 0)
            val deadPort = deadServer.address.port
            deadServer.stop(0)
            val transport = HttpTelemetryTransport("http://127.0.0.1:$deadPort/ingest", timeoutMs = 1_000)
            val ok = transport.send(listOf(eventOfType(TelemetryEventType.SESSION_START)))

            Check.assertFalse(ok, "连不上必须判失败")
        }

        test("私有化端点：模式是 ENDPOINT，行为与 HTTP 相同") {
            CapturingServer(status = 200).use { server ->
                val transport = EndpointTelemetryTransport(server.url, timeoutMs = 3_000)
                Check.assertEquals(TelemetryMode.ENDPOINT, transport.mode, "端点模式的标记必须正确")
                Check.assertTrue(transport.send(listOf(eventOfType(TelemetryEventType.SESSION_START))), "端点模式也必须能发送成功")
            }
        }

        test("off 模式：丢弃一切遥测并返回「已处理」") {
            val transport = OffTelemetryTransport()
            Check.assertEquals(TelemetryMode.OFF, transport.mode, "off 模式的标记必须正确")
            Check.assertTrue(transport.send(listOf(eventOfType(TelemetryEventType.SESSION_START))), "off 模式不发送、不失败")
        }
    }

    // ---------------------------------------------------------------------
    // 事件目录：必填 / 可选字段（8 个分支的 when）
    // ---------------------------------------------------------------------
    r.suite("TelemetryCatalogCoverage") {

        test("必填字段：8 个事件各一份，且全部在 §3 字段字典闭集里") {
            val expected = mapOf(
                TelemetryEventType.SESSION_START to listOf("session_id", "seq", "t_mono", "t_wall", "platform", "app_version"),
                TelemetryEventType.SDK_INIT_BEGIN to listOf("session_id", "seq", "t_mono", "t_wall", "sdk_id", "trigger", "priority"),
                TelemetryEventType.SDK_INIT_END to listOf("session_id", "seq", "t_mono", "t_wall", "sdk_id", "duration_ms", "result"),
                TelemetryEventType.SDK_INIT_SKIPPED to listOf("session_id", "seq", "t_mono", "t_wall", "sdk_id", "reason"),
                TelemetryEventType.SDK_CIRCUIT_OPEN to listOf("session_id", "seq", "t_mono", "t_wall", "sdk_id", "consecutive_failures", "fault_domain"),
                TelemetryEventType.CONSENT_STATE to listOf("session_id", "seq", "t_mono", "t_wall", "state", "source"),
                TelemetryEventType.BUDGET_EXCEEDED to listOf("session_id", "seq", "t_mono", "t_wall", "budget_kind", "actual", "limit"),
                TelemetryEventType.SESSION_END to listOf("session_id", "seq", "t_mono", "t_wall", "total_init_ms", "sdk_count"),
            )
            Check.assertEquals(8, expected.size, "事件目录恰好 8 个（封闭集合）")
            for ((type, fields) in expected) {
                Check.assertEquals(fields, TelemetryEventType.requiredFields(type), "$type 的必填字段必须与规范 §2 一致")
                for (field in fields) {
                    Check.assertTrue(
                        TelemetryPayload.FIELD_NAMES.contains(field),
                        "$type 的必填字段 $field 必须属于 §3 的 33 字段闭集",
                    )
                }
            }
        }

        test("可选字段：只有 4 个事件允许携带 variant_id") {
            val supports = TelemetryEventType.entries.filter { TelemetryEventType.supportsVariantId(it) }
            Check.assertEquals(
                listOf(
                    TelemetryEventType.SESSION_START,
                    TelemetryEventType.SDK_INIT_BEGIN,
                    TelemetryEventType.SDK_INIT_END,
                    TelemetryEventType.SDK_INIT_SKIPPED,
                ),
                supports,
                "规范 §2 的可选字段列里只有这 4 个事件列了 variant_id",
            )
            Check.assertFalse(
                TelemetryEventType.supportsVariantId(TelemetryEventType.SESSION_END),
                "会话结束事件不允许携带 variant_id",
            )
        }

        test("事件名目录：恰好 8 个，名字与规范一致") {
            val names = TelemetryEventType.ALL_EVENT_TYPES
            Check.assertEquals(8, names.size, "事件目录是封闭集合，恰好 8 个")
            Check.assertTrue(names.contains("ro.session.start"), "目录里必须有会话声明")
            Check.assertTrue(names.contains("ro.sdk.init.begin"), "目录里必须有 init 开始")
            Check.assertTrue(names.contains("ro.sdk.init.end"), "目录里必须有 init 结束")
            Check.assertTrue(names.contains("ro.sdk.init.skipped"), "目录里必须有 init 跳过")
            Check.assertTrue(names.contains("ro.sdk.circuit.open"), "目录里必须有熔断事件")
            Check.assertTrue(names.contains("ro.consent.state"), "目录里必须有同意事件")
            Check.assertTrue(names.contains("ro.budget.exceeded"), "目录里必须有预算事件")
            Check.assertTrue(names.contains("ro.session.end"), "目录里必须有会话结束")
        }

        test("优先级：熔断是 P0，init 族与会话声明是 P1，其余是 P2") {
            Check.assertEquals(TelemetryPriority.P0, TelemetryEventType.SDK_CIRCUIT_OPEN.priority, "熔断必须 P0（永不丢）")
            Check.assertEquals(TelemetryPriority.P1, TelemetryEventType.SDK_INIT_BEGIN.priority, "init 族必须 P1")
            Check.assertEquals(TelemetryPriority.P1, TelemetryEventType.SESSION_START.priority, "会话声明自 v1.8 起是 P1")
            Check.assertEquals(TelemetryPriority.P2, TelemetryEventType.SESSION_END.priority, "会话结束是 P2")
            Check.assertEquals(TelemetryPriority.P2, TelemetryEventType.CONSENT_STATE.priority, "同意事件是 P2")
        }
    }

    // ---------------------------------------------------------------------
    // 数值枚举 → 线上字符串（规范 §2.2 / §3）
    // ---------------------------------------------------------------------
    r.suite("TelemetryNamesCoverage") {

        test("trigger 数值 → 字符串（连字符风格由规范固定）") {
            Check.assertEquals("consent", TelemetryNames.trigger(RoTrigger.CONSENT), "trigger 0 = consent")
            Check.assertEquals("first_frame", TelemetryNames.trigger(RoTrigger.FIRST_FRAME), "trigger 1 = first_frame（不是 firstFrame）")
            Check.assertEquals("idle", TelemetryNames.trigger(RoTrigger.IDLE), "trigger 2 = idle")
            Check.assertEquals("manual", TelemetryNames.trigger(RoTrigger.MANUAL), "trigger 3 = manual")
            Check.assertEquals("unknown", TelemetryNames.trigger(99), "越界 trigger 映射成 unknown")
        }

        test("reason 数值 → 字符串（恒等映射 1..7，未知 → none）") {
            Check.assertEquals("consent_denied", TelemetryNames.reason(RoReason.CONSENT_DENIED), "reason 1")
            Check.assertEquals("consent_unknown", TelemetryNames.reason(RoReason.CONSENT_UNKNOWN), "reason 2")
            Check.assertEquals("login_pending", TelemetryNames.reason(RoReason.LOGIN_PENDING), "reason 3")
            Check.assertEquals("budget", TelemetryNames.reason(RoReason.BUDGET), "reason 4")
            Check.assertEquals("circuit_open", TelemetryNames.reason(RoReason.CIRCUIT_OPEN), "reason 5")
            Check.assertEquals("disabled", TelemetryNames.reason(RoReason.DISABLED), "reason 6")
            Check.assertEquals("depend_blocked", TelemetryNames.reason(RoReason.DEPEND_BLOCKED), "reason 7")
            Check.assertEquals("none", TelemetryNames.reason(RoReason.NONE), "reason 0 = none")
            Check.assertEquals("none", TelemetryNames.reason(99), "未知 reason 映射成 none")
        }

        test("同意状态 / 同意来源 → 字符串") {
            Check.assertEquals("granted", TelemetryNames.consentState(RoConsentState.GRANTED), "同意状态 granted")
            Check.assertEquals("denied", TelemetryNames.consentState(RoConsentState.DENIED), "同意状态 denied")
            Check.assertEquals("unknown", TelemetryNames.consentState(RoConsentState.UNKNOWN), "同意状态 unknown")
            Check.assertEquals("att", TelemetryNames.consentSource(RoConsentMode.ATT), "同意来源 att")
            Check.assertEquals("cmp", TelemetryNames.consentSource(RoConsentMode.CMP), "同意来源 cmp")
            Check.assertEquals("manual", TelemetryNames.consentSource(99), "其余同意来源映射成 manual")
        }
    }

    // ---------------------------------------------------------------------
    // outbox：落盘 → 补报 → 确认后清
    // ---------------------------------------------------------------------
    r.suite("OutboxCoverage") {

        test("追加 → 落盘 → pending 按落盘顺序读回（补报时携带原 event_id）") {
            withTempFile { file ->
                val outbox = Outbox(file)
                val e1 = eventOfType(TelemetryEventType.SESSION_START, sdkId = 0)
                val e2 = eventOfType(TelemetryEventType.SDK_INIT_END, sdkId = 1)

                Check.assertTrue(outbox.append(e1), "追加必须成功")
                Check.assertTrue(outbox.append(e2), "追加必须成功")
                Check.assertTrue(file.isFile, "事件必须先落盘（Android 进程随时被杀）")

                val pending = outbox.pending()
                Check.assertEquals(2, pending.size, "两条都要读回来")
                Check.assertEquals(e1.eventId, pending[0].eventId, "读回顺序必须与落盘顺序一致")
                Check.assertEquals(e2.eventId, pending[1].eventId, "读回顺序必须与落盘顺序一致")
                Check.assertEquals(TelemetryEventType.SDK_INIT_END, pending[1].event.type, "补报时事件类型必须保持")
            }
        }

        test("ack 单条 → 只清掉那一条，其余保留") {
            withTempFile { file ->
                val outbox = Outbox(file)
                val e1 = eventOfType(TelemetryEventType.SESSION_START, sdkId = 0)
                val e2 = eventOfType(TelemetryEventType.SDK_INIT_END, sdkId = 1)
                outbox.append(e1)
                outbox.append(e2)

                outbox.ack(e1.eventId)

                val pending = outbox.pending()
                Check.assertEquals(1, pending.size, "确认一条之后只剩一条")
                Check.assertEquals(e2.eventId, pending[0].eventId, "被确认的必须是那一条")
            }
        }

        test("ackAll → 确认一批，其余保留") {
            withTempFile { file ->
                val outbox = Outbox(file)
                val e1 = eventOfType(TelemetryEventType.SESSION_START, sdkId = 0)
                val e2 = eventOfType(TelemetryEventType.SDK_INIT_END, sdkId = 1)
                val e3 = eventOfType(TelemetryEventType.SDK_INIT_BEGIN, sdkId = 2)
                outbox.append(e1)
                outbox.append(e2)
                outbox.append(e3)

                outbox.ackAll(listOf(e1.eventId, e3.eventId))

                val pending = outbox.pending()
                Check.assertEquals(1, pending.size, "确认两条之后只剩一条")
                Check.assertEquals(e2.eventId, pending[0].eventId, "未被确认的那条必须留着")
            }
        }

        test("clear → 清空；sizeBytes / isEmpty 随之变化") {
            withTempFile { file ->
                val outbox = Outbox(file)
                Check.assertTrue(outbox.isEmpty(), "新建的 outbox 是空的")
                Check.assertEquals(0, outbox.sizeBytes(), "空 outbox 占 0 字节")

                outbox.append(eventOfType(TelemetryEventType.SESSION_START))
                Check.assertFalse(outbox.isEmpty(), "追加之后不为空")
                Check.assertTrue(outbox.sizeBytes() > 0, "追加之后占用字节数必须大于 0")

                outbox.clear()
                Check.assertTrue(outbox.isEmpty(), "clear 之后必须为空")
                Check.assertEquals(0, outbox.sizeBytes(), "clear 之后占 0 字节")
            }
        }

        test("容量不足 → 先丢 P2 再丢 P1；P0 永不丢") {
            withTempFile { file ->
                // 容量压到很小，逼出「腾空间」这条路径。
                val outbox = Outbox(file, capacityBytes = 400)
                val p0 = eventOfType(TelemetryEventType.SDK_CIRCUIT_OPEN, sdkId = 0)
                outbox.append(p0)
                // 再塞几条 P2 与 P1，把空间占满。
                repeat(6) { i ->
                    outbox.append(eventOfType(TelemetryEventType.SESSION_END, sdkId = i))
                    outbox.append(eventOfType(TelemetryEventType.SDK_INIT_END, sdkId = i))
                }

                val pending = outbox.pending()
                Check.assertTrue(
                    pending.any { it.event.eventId == p0.eventId },
                    "P0 事件在任何情况下都不许被丢（规范 §6.4）",
                )
                Check.assertTrue(
                    pending.all { it.event.type.priority != TelemetryPriority.P2 },
                    "空间不够时应当先丢 P2",
                )
                Check.assertTrue(
                    pending.size < 12,
                    "腾空间必须真的丢掉了一部分（实际剩 ${pending.size} 条）",
                )
            }
        }

        test("坏行（缺分隔符 / 坏 JSON）→ 跳过，不影响其余记录") {
            withTempFile { file ->
                val outbox = Outbox(file)
                val good = eventOfType(TelemetryEventType.SESSION_START)
                outbox.append(good)
                // 手工塞两条坏行：没有 tab、以及 JSON 不合法。
                file.appendText("没有分隔符的一行\n", Charsets.UTF_8)
                file.appendText("bad-id\t{不是合法 JSON}\n", Charsets.UTF_8)

                val pending = outbox.pending()
                Check.assertEquals(1, pending.size, "坏行必须被跳过，好行必须留下")
                Check.assertEquals(good.eventId, pending[0].eventId, "留下的必须是那条好记录")
            }
        }

        test("线格式解码：未知事件名 / 缺 event_id / 非法 JSON → null（不抛异常）") {
            Check.assertNull(
                TelemetryCodec.decode("{\"event_type\":\"ro.not.in.catalog\"}"),
                "闭集外的事件名必须解不出来",
            )
            Check.assertNull(
                TelemetryCodec.decode("{\"event_type\":\"ro.session.start\"}"),
                "缺 event_id 必须解不出来",
            )
            Check.assertNull(TelemetryCodec.decode("完全不是 JSON"), "非法 JSON 必须解不出来")
            Check.assertNull(TelemetryCodec.decode(""), "空串必须解不出来")
        }
    }

    // ---------------------------------------------------------------------
    // 分级队列：丢弃优先级
    // ---------------------------------------------------------------------
    r.suite("EventQueueCoverage") {

        test("分级计数：P0 / P1 / P2 各算各的") {
            val queue = EventQueue(FakeClock(), capacity = 16)
            queue.offer(eventOfType(TelemetryEventType.SDK_CIRCUIT_OPEN, sdkId = 0))
            queue.offer(eventOfType(TelemetryEventType.SDK_INIT_BEGIN, sdkId = 1))
            queue.offer(eventOfType(TelemetryEventType.CONSENT_STATE, sdkId = 2))

            Check.assertEquals(1, queue.p0Count(), "P0 一条")
            Check.assertEquals(1, queue.p1Count(), "P1 一条")
            Check.assertEquals(1, queue.p2Count(), "P2 一条")
            Check.assertEquals(3, queue.size(), "总数是三条")
            Check.assertFalse(queue.isEmpty(), "队列不为空")
        }

        test("容量不足 → 先丢 P2，再丢 P1；只剩 P0 时**停止丢弃**") {
            val queue = EventQueue(FakeClock(), capacity = 3)
            repeat(3) { i -> queue.offer(eventOfType(TelemetryEventType.CONSENT_STATE, sdkId = i)) }
            Check.assertEquals(0, queue.droppedCount, "还没超容量，不该丢")

            // 第 4 条 P2 → 超容量 → 先丢最早的 P2。
            queue.offer(eventOfType(TelemetryEventType.CONSENT_STATE, sdkId = 9))
            Check.assertEquals(1, queue.droppedCount, "超容量后必须丢一条 P2")
            Check.assertEquals(3, queue.p2Count(), "P2 仍然保留 3 条（丢的是最早那条）")

            // 再塞 P1 → 仍然先丢 P2。
            queue.offer(eventOfType(TelemetryEventType.SDK_INIT_BEGIN, sdkId = 8))
            Check.assertEquals(2, queue.droppedCount, "又超容量，再丢一条")

            // 把 P2 全部挤掉后，P1 才开始被丢。
            repeat(5) { queue.offer(eventOfType(TelemetryEventType.SDK_INIT_BEGIN, sdkId = it)) }
            Check.assertEquals(0, queue.p2Count(), "P2 应当先被丢光")
            Check.assertTrue(queue.droppedCount >= 2, "丢弃计数必须累加")

            // 只剩 P0 时永远不丢。
            val p0Only = EventQueue(FakeClock(), capacity = 1)
            repeat(5) { p0Only.offer(eventOfType(TelemetryEventType.SDK_CIRCUIT_OPEN, sdkId = it)) }
            Check.assertEquals(5, p0Only.p0Count(), "P0 永不丢（规范 §6.4）")
            Check.assertEquals(0, p0Only.droppedCount, "只有 P0 时不许丢")
        }
    }

    // ---------------------------------------------------------------------
    // 双时钟 / 会话 ID / event_id
    // ---------------------------------------------------------------------
    r.suite("ClockAndIdCoverage") {

        test("SystemRoClock：单调时钟不为负，wall clock 是正的 epoch 毫秒") {
            val clock = SystemRoClock()
            val mono = clock.monoMs()
            val wall = clock.wallMs()

            Check.assertTrue(mono >= 0L, "单调时钟不能为负（进程启动后递增）")
            Check.assertTrue(wall > 1_600_000_000_000L, "wall clock 必须是正的 epoch 毫秒，实际 $wall")
            Check.assertTrue(clock.monoMs() >= mono, "单调时钟不能倒退")
        }

        test("SessionContext.newSessionId：36 位 UUID，且两次不同") {
            val a = SessionContext.newSessionId()
            val b = SessionContext.newSessionId()
            Check.assertEquals(36, a.length, "session_id 必须是 36 位 UUID 字符串")
            Check.assertNotEquals(a, b, "session_id 不跨会话复用")
        }

        test("EventId.of(event) 与 compute(...) 一致（sdk_id 为 null 时用 NO_SDK_ID）") {
            val withSdk = eventOfType(TelemetryEventType.SDK_INIT_END, sdkId = 7)
            Check.assertEquals(
                EventId.compute(withSdk.payload.sessionId, 7, TelemetryEventType.SDK_INIT_END.eventType, withSdk.payload.seq),
                EventId.of(withSdk),
                "带 sdk_id 时必须与手算一致",
            )

            val noSdk = eventOfType(TelemetryEventType.SESSION_START, sdkId = null)
            Check.assertEquals(
                EventId.compute(noSdk.payload.sessionId, EventId.NO_SDK_ID, TelemetryEventType.SESSION_START.eventType, noSdk.payload.seq),
                EventId.of(noSdk),
                "无 sdk_id 时用 NO_SDK_ID 占位",
            )
        }
    }
}

// ---------------------------------------------------------------------------
// 本文件私有的辅助件（不与其他测试文件共享，避免并行改动冲突）
// ---------------------------------------------------------------------------

/** 造一条只带最小字段的事件（够传输层与队列用）。 */
private fun eventOfType(type: TelemetryEventType, sdkId: Int? = 0): TelemetryEvent {
    val sessionId = "session-for-coverage"
    val seq = 0L
    val payload = TelemetryPayload(
        sessionId = sessionId,
        seq = seq,
        tMono = 1L,
        tWall = 1_700_000_000_000L,
        sdkId = sdkId,
    )
    val id = EventId.compute(sessionId, sdkId ?: EventId.NO_SDK_ID, type.eventType, seq)
    return TelemetryEvent(type, id, payload)
}

/** 一个**本机回环**的 HTTP 接收端：记录请求体与 Content-Encoding。 */
private class CapturingServer(private val status: Int = 200) : AutoCloseable {

    private val server: HttpServer = HttpServer.create(InetSocketAddress("127.0.0.1", 0), 0)

    /** 收到的请求体（原始字节）。 */
    val bodies = ArrayList<ByteArray>()

    /** 每次请求的 `Content-Encoding`（未压缩时为 null）。 */
    val encodings = ArrayList<String?>()

    /** 端点地址。 */
    val url: String get() = "http://127.0.0.1:${server.address.port}/ingest"

    init {
        server.createContext("/ingest") { exchange ->
            bodies.add(exchange.requestBody.readBytes())
            encodings.add(exchange.requestHeaders.getFirst("Content-Encoding"))
            val response = "ok".toByteArray()
            exchange.sendResponseHeaders(status, response.size.toLong())
            exchange.responseBody.use { it.write(response) }
        }
        server.start()
    }

    override fun close() {
        server.stop(0)
    }
}

/** 解 gzip。 */
private fun gunzip(bytes: ByteArray): String =
    GZIPInputStream(bytes.inputStream()).use { it.readBytes().toString(Charsets.UTF_8) }

/** 给一个**临时文件**跑一段逻辑，结束后删掉。 */
private inline fun withTempFile(block: (File) -> Unit) {
    val file = File.createTempFile("ro-outbox-", ".txt")
    try {
        block(file)
    } finally {
        // ⚠️ 只删自己建的那个文件：**绝不**去删父目录 —— 父目录是系统临时目录，
        // 里面还有别的进程的文件。
        file.delete()
    }
}
