package com.ro.test

import com.ro.core.telemetry.EventId
import com.ro.core.telemetry.TelemetryEvent
import com.ro.core.telemetry.TelemetryEventType
import com.ro.core.telemetry.TelemetryPayload
import com.ro.json.MiniJson
import com.ro.testkit.Check
import com.ro.testkit.SourceScan
import com.ro.testkit.TestRegistry
import java.io.File

/**
 * **线格式冻结向量的断言**（遥测规范 §6.5）。
 *
 * ## 为什么必须有这一组断言
 *
 * 规范此前只描述「报什么」，**从未规定「怎么排版」**。于是两端各写各的：
 * Android 发 `{"event_type",…,"severity":…,"payload":{…}}`，
 * iOS 发 `{"events":[{"event_id",…,"fields":{…}}]}` ——
 * **互不相同**，而且**都不是服务端要的那种**（服务端要**平铺**）。
 * 结果服务端一条都收不了：嵌套键不在可接受键集合里被丢弃，
 * 顶层的 `session_id` / `t_mono` / `t_wall` 又不在，按必填校验整批拒收。
 *
 * 之所以长期没人发现：§3 的字段字典对账只查**字段名集合**，
 * 从不查**键在哪一层**。**集合闭合 ≠ 形状闭合。**
 *
 * 这一组断言就是那根缺失的钉子：Kotlin 端、iOS 端、服务端
 * **各自读同一份冻结向量**（`golden/telemetry/wire_format_vectors.txt`），
 * 任何一端改了形状，它那一侧立刻红。
 *
 * 向量文件由 `scripts/lib/wire_format.py` 从规范 §6.5 生成并核对。
 */
fun wireFormatVectorSuite(r: TestRegistry) {
    r.suite("WireFormatVectors") {

        test("冻结向量的每一条都与本实现一致（遥测规范 §6.5）") {
            val file = SourceScan.wireFormatVectorsFile()
            val rows = readWireFormatVectors(file)
            Check.assertTrue(rows.isNotEmpty(), "线格式冻结向量文件里没有任何用例：${file.path}")
            for (row in rows) {
                val payload = buildPayload(row.payload)
                val eventId = EventId.compute(
                    row.payload["session_id"] as? String ?: "",
                    (row.payload["sdk_id"] as? Number)?.toInt() ?: EventId.NO_SDK_ID,
                    row.eventType,
                    (row.payload["seq"] as? Number)?.toLong() ?: 0L,
                )
                val type = TelemetryEventType.entries.firstOrNull { it.eventType == row.eventType }
                    ?: throw AssertionError("向量 ${row.id} 的事件类型不在封闭目录里：${row.eventType}")
                val encoded = TelemetryEvent(type, eventId, payload).toJson()
                val actual = try {
                    MiniJson.parseObject(encoded) as? Map<String, Any?>
                } catch (e: Exception) {
                    throw AssertionError("向量 ${row.id} 的编码结果不是合法 JSON：${e.message}；原文=$encoded")
                } ?: throw AssertionError("向量 ${row.id} 的编码结果不是 JSON 对象：$encoded")

                // ① 键集合必须完全相同。
                val missing = row.expected.keys - actual.keys
                val extra = actual.keys - row.expected.keys
                Check.assertTrue(
                    missing.isEmpty(),
                    "向量 ${row.id} 的编码少了键：${missing.sorted().joinToString(", ")}",
                )
                Check.assertTrue(
                    extra.isEmpty(),
                    "向量 ${row.id} 的编码多了键：${extra.sorted().joinToString(", ")}",
                )
                // ② 每个键的值必须相同。
                for (key in row.expected.keys.sorted()) {
                    assertSameValue(row.expected[key], actual[key], "向量 ${row.id} 的键 $key")
                }
            }
        }

        test("线格式是平铺的：顶层不得出现嵌套信封键") {
            val file = SourceScan.wireFormatVectorsFile()
            for (row in readWireFormatVectors(file)) {
                val payload = buildPayload(row.payload)
                val type = TelemetryEventType.entries.first { it.eventType == row.eventType }
                val eventId = EventId.compute(
                    row.payload["session_id"] as? String ?: "",
                    (row.payload["sdk_id"] as? Number)?.toInt() ?: EventId.NO_SDK_ID,
                    row.eventType,
                    (row.payload["seq"] as? Number)?.toLong() ?: 0L,
                )
                val actual = MiniJson.parseObject(TelemetryEvent(type, eventId, payload).toJson())
                    as? Map<String, Any?> ?: emptyMap()
                for (nested in listOf("payload", "fields", "data", "body")) {
                    Check.assertTrue(
                        !actual.containsKey(nested),
                        "向量 ${row.id} 的顶层出现了嵌套信封键 $nested（服务端读不到里面的字段）",
                    )
                }
                for ((key, value) in actual) {
                    Check.assertTrue(
                        value !is Map<*, *>,
                        "向量 ${row.id} 的键 $key 的值是嵌套结构（线格式只允许标量）",
                    )
                }
            }
        }

        test("每条事件都带 spec_version，且它等于规范版本号") {
            val file = SourceScan.wireFormatVectorsFile()
            for (row in readWireFormatVectors(file)) {
                val payload = buildPayload(row.payload)
                val type = TelemetryEventType.entries.first { it.eventType == row.eventType }
                val eventId = EventId.compute(
                    row.payload["session_id"] as? String ?: "",
                    (row.payload["sdk_id"] as? Number)?.toInt() ?: EventId.NO_SDK_ID,
                    row.eventType,
                    (row.payload["seq"] as? Number)?.toLong() ?: 0L,
                )
                val actual = MiniJson.parseObject(TelemetryEvent(type, eventId, payload).toJson())
                    as? Map<String, Any?> ?: emptyMap()
                Check.assertEquals(
                    row.expected["spec_version"],
                    actual["spec_version"],
                    "向量 ${row.id} 的 spec_version 与冻结值不一致",
                )
            }
        }
    }
}

/**
 * 一条线格式冻结向量。
 *
 * @property id 用例编号。
 * @property eventType 事件类型（线格式名）。
 * @property payload 事件负载（线格式名 → 值）。
 * @property expected 期望的**完整**线格式事件（顶层平铺）。
 */
private data class WireFormatVectorRow(
    val id: String,
    val eventType: String,
    val payload: Map<String, Any?>,
    val expected: Map<String, Any?>,
)

/**
 * 读线格式冻结向量文件。
 *
 * 格式：**JSONL** —— 每行一个 `{"id":…, "input":…, "expected":…}` 的 JSON 对象。
 *
 * ⚠️ **未知形态不放过**：行不是合法 JSON / 缺字段，一律**判失败**并说明是哪一行 ——
 * 绝不静默跳过。一个会静默放过新写法的解析器，和没有解析器一样危险。
 */
private fun readWireFormatVectors(file: File): List<WireFormatVectorRow> {
    val rows = mutableListOf<WireFormatVectorRow>()
    file.readLines(Charsets.UTF_8).forEachIndexed { index, raw ->
        val line = raw.trim()
        if (line.isEmpty() || line.startsWith("#")) return@forEachIndexed
        val lineno = index + 1
        @Suppress("UNCHECKED_CAST")
        val root = try {
            MiniJson.parseObject(line) as? Map<String, Any?>
        } catch (e: Exception) {
            throw IllegalStateException("线格式冻结向量第 $lineno 行不是合法 JSON：${e.message}")
        } ?: throw IllegalStateException("线格式冻结向量第 $lineno 行不是 JSON 对象：$line")

        val id = root["id"] as? String
            ?: throw IllegalStateException("线格式冻结向量第 $lineno 行缺 id：$line")
        @Suppress("UNCHECKED_CAST")
        val input = root["input"] as? Map<String, Any?>
            ?: throw IllegalStateException("线格式冻结向量第 $lineno 行缺 input：$line")
        val eventType = input["event_type"] as? String
            ?: throw IllegalStateException("线格式冻结向量第 $lineno 行的 input 缺 event_type：$line")
        @Suppress("UNCHECKED_CAST")
        val payload = input["payload"] as? Map<String, Any?>
            ?: throw IllegalStateException("线格式冻结向量第 $lineno 行的 input 缺 payload：$line")
        @Suppress("UNCHECKED_CAST")
        val expected = root["expected"] as? Map<String, Any?>
            ?: throw IllegalStateException("线格式冻结向量第 $lineno 行缺 expected：$line")

        rows += WireFormatVectorRow(id, eventType, payload, expected)
    }
    if (rows.isEmpty()) throw IllegalStateException("线格式冻结向量文件里没有任何用例：${file.path}")
    return rows
}

/** 从线格式名的负载构造 [TelemetryPayload]。 */
private fun buildPayload(fields: Map<String, Any?>): TelemetryPayload {
    fun str(name: String): String = fields[name] as? String ?: ""
    fun int(name: String): Int? = (fields[name] as? Number)?.toInt()
    fun long(name: String): Long = (fields[name] as? Number)?.toLong() ?: 0L
    fun bool(name: String): Boolean? = fields[name] as? Boolean
    return TelemetryPayload(
        sessionId = str("session_id"),
        seq = long("seq"),
        tMono = long("t_mono"),
        tWall = long("t_wall"),
        sdkId = int("sdk_id"),
        sdkVersion = fields["sdk_version"] as? String,
        trigger = fields["trigger"] as? String,
        priority = int("priority"),
        requiresConsent = bool("requires_consent"),
        attempt = int("attempt"),
        durationMs = int("duration_ms"),
        result = fields["result"] as? String,
        resultDetail = fields["result_detail"] as? String,
        reason = fields["reason"] as? String,
        consentState = fields["consent_state"] as? String,
        state = fields["state"] as? String,
        source = fields["source"] as? String,
        faultDomain = fields["fault_domain"] as? String,
        consecutiveFailures = int("consecutive_failures"),
        stackDigest = fields["stack_digest"] as? String,
        budgetKind = fields["budget_kind"] as? String,
        actual = int("actual"),
        limit = int("limit"),
        totalInitMs = int("total_init_ms"),
        sdkCount = int("sdk_count"),
        deferredCount = int("deferred_count"),
        partial = bool("partial"),
        platform = fields["platform"] as? String,
        hostEngine = fields["host_engine"] as? String,
        appVersion = fields["app_version"] as? String,
        coldStart = bool("cold_start"),
        deviceClass = fields["device_class"] as? String,
        variantId = fields["variant_id"] as? String,
    )
}

/** 比对两个值（数值按数值比，其余按文本比）。 */
private fun assertSameValue(expected: Any?, actual: Any?, label: String) {
    if (expected is Number && actual is Number) {
        Check.assertEquals(expected.toLong(), actual.toLong(), "$label 的数值不一致")
        return
    }
    Check.assertEquals(
        expected?.toString() ?: "null",
        actual?.toString() ?: "null",
        "$label 的值不一致",
    )
}
