package com.ro.test

import com.ro.core.host.RoUnityTelemetry
import com.ro.core.telemetry.TelemetryCodec
import com.ro.testkit.Check
import com.ro.testkit.TestRegistry

/**
 * **Unity 遥测门面**（主计划 T1.5 · 欠账②）的测试。
 *
 * 覆盖三条最要紧的不变量：
 *
 *  1. **默认关闭**：没 `install` 之前，面门 **一条事件都不产生**；
 *  2. 装上之后产出的 **是规范格式事件**——带 `session_id` / `seq` / 双时钟 /
 *     `event_id` / `spec_version`，且 `ro.session.start` 是 **第一条**；
 *  3. 会话级聚合按规范口径算（`total_init_ms` / `sdk_count` / `deferred_count`），
 *     而 `partial` 由 **原生侧** 自己判（调用方不传）。
 */
fun unityTelemetrySuite(r: TestRegistry) {
    r.suite("UnityTelemetry") {

        // ------------------------------------------------------------ 默认关闭

        test("默认关闭：没装上时门面的每个入口都是空操作") {
            RoUnityTelemetry.uninstall()
            Check.assertFalse(RoUnityTelemetry.isInstalled(), "默认必须是「没装上」")
            Check.assertFalse(RoUnityTelemetry.sessionStart(), "没装上时不得产出会话声明")
            Check.assertFalse(RoUnityTelemetry.sessionEnd(0, 0, 0), "没装上时不得产出会话结束")

            // 这些调用必须 **什么都不做**（不抛异常、不分配、不产生事件）。
            RoUnityTelemetry.sdkInitBegin(sdkId = 0, trigger = 1, priority = 0, requiresConsent = false)
            RoUnityTelemetry.sdkInitEnd(sdkId = 0, durationMs = 12, result = "ok")
            RoUnityTelemetry.sdkInitSkipped(sdkId = 0, reason = 1, consentState = 0)
            RoUnityTelemetry.consentState(state = 1, source = 2, reason = null)
            RoUnityTelemetry.budgetExceeded(budgetKind = "init", actual = 100, limit = 50, sdkId = 0)
            RoUnityTelemetry.flush()

            Check.assertFalse(RoUnityTelemetry.isInstalled(), "空操作之后仍然是「没装上」")
        }

        test("装不上：端点 / 平台 / 版本号缺一不可") {
            RoUnityTelemetry.uninstall()
            Check.assertFalse(
                RoUnityTelemetry.install(endpoint = "", platform = "android", appVersion = "1.0.0"),
                "空端点必须装不上（没有默认端点，也绝不隐式上报）",
            )
            Check.assertFalse(
                RoUnityTelemetry.install(endpoint = "https://example.invalid/ro", platform = "", appVersion = "1.0.0"),
                "空平台必须装不上（platform 是 ro.session.start 的必填字段）",
            )
            Check.assertFalse(
                RoUnityTelemetry.install(endpoint = "https://example.invalid/ro", platform = "android", appVersion = ""),
                "空版本号必须装不上（app_version 是 ro.session.start 的必填字段）",
            )
            Check.assertFalse(RoUnityTelemetry.isInstalled(), "装不上时必须仍然是「没装上」")
        }

        // ------------------------------------------------------------ 规范格式

        test("装上之后产出的是规范格式事件：session_id / seq / event_id / spec_version 齐全") {
            val transport = RecordingTransport()
            RoUnityTelemetry.uninstall()
            Check.assertTrue(
                RoUnityTelemetry.install(
                    endpoint = "https://example.invalid/ro",
                    platform = "android",
                    appVersion = "1.2.3",
                    coldStart = true,
                    deviceClass = "high",
                    sdkVersions = mapOf(0 to "8.2.1"),
                    transport = transport,
                ),
                "装上应当成功",
            )
            Check.assertTrue(RoUnityTelemetry.isInstalled(), "装上后必须报告已装上")

            Check.assertTrue(RoUnityTelemetry.sessionStart(), "会话声明应当产出")

            RoUnityTelemetry.sdkInitBegin(sdkId = 0, trigger = 1, priority = 0, requiresConsent = false)
            RoUnityTelemetry.sdkInitEnd(sdkId = 0, durationMs = 42, result = "ok")
            RoUnityTelemetry.sdkInitSkipped(sdkId = 1, reason = 1, consentState = 0)
            RoUnityTelemetry.consentState(state = 1, source = 2, reason = null)

            // 会话末强制冲刷（规范 §3.2.2 的顺序 ①）。
            Check.assertTrue(
                RoUnityTelemetry.sessionEnd(totalInitMs = 42, sdkCount = 1, deferredCount = 2),
                "会话结束事件应当产出",
            )

            val sent = transport.sent
            Check.assertTrue(sent.isNotEmpty(), "应当有事件被发出去（实际 ${sent.size} 条）")

            // ① ro.session.start 必须是 **第一条**（规范 §3.2.1）。
            Check.assertEquals(
                "ro.session.start",
                sent.first().type.eventType,
                "会话声明必须是本会话的第一条事件（全部：${sent.map { it.type.eventType }}）",
            )

            // ② 每条事件都带齐规范格式的协议层字段。
            for (event in sent) {
                Check.assertTrue(event.eventId.isNotEmpty(), "事件 ${event.type.eventType} 缺 event_id")
                Check.assertTrue(
                    event.payload.sessionId.isNotEmpty(),
                    "事件 ${event.type.eventType} 缺 session_id",
                )
                Check.assertTrue(event.payload.seq >= 0L, "事件 ${event.type.eventType} 的 seq 非法")
            }

            // ③ seq 在会话内严格连续、不跳号（规范 §4.3）。
            val seqs = sent.map { it.payload.seq }
            Check.assertEquals(
                seqs.sorted(),
                seqs,
                "seq 必须严格递增（实际：$seqs）",
            )

            // ④ 宿主会话上下文与宿主引擎都带上了（规范 §2.4 / §3）。
            //    ⚠️ `host_engine` **不在** `ro.session.start` 的可选字段列里（规范 §2）——
            //    它只挂在 `ro.sdk.init.*` 上；这里因此在 init 事件上断言。
            val start = sent.first()
            Check.assertEquals("android", start.payload.platform, "ro.session.start 必须带 platform")
            Check.assertEquals("1.2.3", start.payload.appVersion, "ro.session.start 必须带 app_version")
            val initBegin = sent.first { it.type.eventType == "ro.sdk.init.begin" }
            Check.assertEquals("unity", initBegin.payload.hostEngine, "宿主引擎必须是 unity")
            Check.assertEquals("8.2.1", initBegin.payload.sdkVersion, "sdk_version 必须来自宿主注入的对照表")
            Check.assertEquals("android", initBegin.payload.platform, "init 事件也必须带会话上下文")

            // ⑤ 线格式：每条事件是一个 **平铺** 的 JSON 对象，且带 spec_version（规范 §6.5）。
            val encoded = TelemetryCodec.encode(sent.first())
            Check.assertTrue(encoded.contains("\"spec_version\":\"1.8\""), "线格式必须带 spec_version：$encoded")
            Check.assertTrue(!encoded.contains("\"payload\""), "线格式必须是平铺的（不得有嵌套信封）：$encoded")
            Check.assertTrue(!encoded.contains("\"severity\""), "severity 不上线（规范 §6.5）：$encoded")

            // ⑥ 会话级聚合按口径算（规范 §3.2.3）。
            val end = sent.first { it.type.eventType == "ro.session.end" }
            Check.assertEquals(42, end.payload.totalInitMs, "total_init_ms ≡ Σ init.end.duration_ms")
            Check.assertEquals(1, end.payload.sdkCount, "sdk_count = result = ok 的个数")
            Check.assertEquals(2, end.payload.deferredCount, "deferred_count = 从未被调度的 SDK 个数")

            RoUnityTelemetry.uninstall()
            Check.assertFalse(RoUnityTelemetry.isInstalled(), "卸下之后必须报告未装上")
        }

        test("业务态优先于三值派生的名字；不给业务态时退回派生的名字（向后兼容）") {
            val transport = RecordingTransport()
            RoUnityTelemetry.uninstall()
            RoUnityTelemetry.install(
                endpoint = "https://example.invalid/ro",
                platform = "android",
                appVersion = "1.0.0",
                transport = transport,
            )

            // ① 「撤回」在 Core 侧与 denied 同义，但遥测侧必须能区分（不变量 G-7）。
            RoUnityTelemetry.consentState(state = 2, source = 2, reason = null, businessState = "revoked")
            // ② 不给业务态 → 退回由三值派生的名字（向后兼容）。
            RoUnityTelemetry.consentState(state = 2, source = 2, reason = null, businessState = null)
            // ③ 空串 = 未提供 → 同样退回派生的名字。
            RoUnityTelemetry.consentState(state = 1, source = 2, reason = null, businessState = "")
            // ④ ro.sdk.init.skipped 同理。
            RoUnityTelemetry.sdkInitSkipped(sdkId = 7, reason = 1, consentState = 2, businessState = "revoked")
            RoUnityTelemetry.sdkInitSkipped(sdkId = 8, reason = 1, consentState = 2, businessState = null)

            // 会话末强制冲刷（否则事件还在队列里）。
            RoUnityTelemetry.sessionEnd(totalInitMs = 0, sdkCount = 0, deferredCount = 0)

            val consents = transport.sent.filter { it.type.eventType == "ro.consent.state" }
            Check.assertEquals(3, consents.size, "应当产出三条 ro.consent.state（实际 ${consents.size} 条）")
            Check.assertEquals("revoked", consents[0].payload.state, "业务态必须优先于三值派生的名字")
            Check.assertEquals("denied", consents[1].payload.state, "不给业务态 → 退回派生的名字")
            Check.assertEquals("granted", consents[2].payload.state, "空串 = 未提供 → 退回派生的名字")

            val skipped = transport.sent.filter { it.type.eventType == "ro.sdk.init.skipped" }
            Check.assertEquals(2, skipped.size, "应当产出两条 ro.sdk.init.skipped（实际 ${skipped.size} 条）")
            Check.assertEquals("revoked", skipped[0].payload.consentState, "业务态必须优先于三值派生的名字")
            Check.assertEquals("denied", skipped[1].payload.consentState, "不给业务态 → 退回派生的名字")

            RoUnityTelemetry.uninstall()
        }

        test("会话声明只产生一条：显式调与自动补发合起来也只有一条") {
            val transport = RecordingTransport()
            RoUnityTelemetry.uninstall()
            RoUnityTelemetry.install(
                endpoint = "https://example.invalid/ro",
                platform = "android",
                appVersion = "1.0.0",
                transport = transport,
            )

            Check.assertTrue(RoUnityTelemetry.sessionStart(), "第一次会话声明应当产出")
            Check.assertFalse(RoUnityTelemetry.sessionStart(), "第二次会话声明不得再产出")

            // 先发一条 init 事件（它会触发「自动补发」那条路径），再收尾。
            RoUnityTelemetry.sdkInitBegin(sdkId = 0, trigger = 1, priority = 0, requiresConsent = false)
            RoUnityTelemetry.sessionEnd(totalInitMs = 0, sdkCount = 0, deferredCount = 1)

            val starts = transport.sent.count { it.type.eventType == "ro.session.start" }
            Check.assertEquals(1, starts, "本会话只能有一条会话声明（全部：${transport.sent.map { it.type.eventType }}）")

            RoUnityTelemetry.uninstall()
        }
    }
}
