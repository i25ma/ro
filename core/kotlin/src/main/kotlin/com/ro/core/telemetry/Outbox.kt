package com.ro.core.telemetry

import com.ro.json.MiniJson
import java.io.File

/**
 * 遥测事件的 **编解码**（线格式，见 `telemetry-spec.md` §6.5）。
 *
 * 一条事件 = **一个平铺的 JSON 对象**：顶层就是字段本体，
 * **没有 `payload` / `fields` 之类的嵌套信封**。
 *
 * 顶层键 = 传输层字段（`event_id` / `spec_version` / `event_type`）
 * \+ 该事件实际携带的规范字段（`telemetry-spec.md §3` 的 **33 字段闭集**）。
 *
 * ⚠️ `severity` **不上线**（§6.5.2）：它是 §2 事件目录的元数据，
 * 不在 33 字段闭集里，服务端也不接受。
 *
 * ⚠️ **落盘的字节 = 上报的字节** —— outbox 存的就是线格式本身，
 * 补报时不需要再转一次（也就没有「转一次就漂移一次」的机会）。
 */
object TelemetryCodec {

    /** 编码成一行 JSON（不含换行）。 */
    fun encode(event: TelemetryEvent): String = event.toJson()

    /**
     * 解码一行 JSON（**线格式**）。
     *
     * @return 解不出来时返回 `null`（**不抛异常**——落盘数据可能来自旧版本）。
     */
    fun decode(json: String): TelemetryEvent? {
        return try {
            val root = MiniJson.parseObject(json)
            val type = TelemetryEventType.entries.firstOrNull { it.eventType == root["event_type"] }
                ?: return null
            val eventId = root["event_id"] as? String ?: return null
            // ⚠️ 线格式是**平铺**的（§6.5）：顶层就是字段本体，**没有 `payload` 嵌套层**。
            val payloadMap = root
            val payload = TelemetryPayload(
                sessionId = payloadMap.str("session_id"),
                seq = payloadMap.long("seq"),
                tMono = payloadMap.long("t_mono"),
                tWall = payloadMap.long("t_wall"),
                sdkId = payloadMap.intOrNull("sdk_id"),
                sdkVersion = payloadMap.strOrNull("sdk_version"),
                trigger = payloadMap.strOrNull("trigger"),
                priority = payloadMap.intOrNull("priority"),
                requiresConsent = payloadMap.boolOrNull("requires_consent"),
                attempt = payloadMap.intOrNull("attempt"),
                durationMs = payloadMap.intOrNull("duration_ms"),
                result = payloadMap.strOrNull("result"),
                resultDetail = payloadMap.strOrNull("result_detail"),
                reason = payloadMap.strOrNull("reason"),
                consentState = payloadMap.strOrNull("consent_state"),
                state = payloadMap.strOrNull("state"),
                source = payloadMap.strOrNull("source"),
                faultDomain = payloadMap.strOrNull("fault_domain"),
                consecutiveFailures = payloadMap.intOrNull("consecutive_failures"),
                stackDigest = payloadMap.strOrNull("stack_digest"),
                budgetKind = payloadMap.strOrNull("budget_kind"),
                actual = payloadMap.intOrNull("actual"),
                limit = payloadMap.intOrNull("limit"),
                totalInitMs = payloadMap.intOrNull("total_init_ms"),
                sdkCount = payloadMap.intOrNull("sdk_count"),
                deferredCount = payloadMap.intOrNull("deferred_count"),
                partial = payloadMap.boolOrNull("partial"),
                platform = payloadMap.strOrNull("platform"),
                hostEngine = payloadMap.strOrNull("host_engine"),
                appVersion = payloadMap.strOrNull("app_version"),
                coldStart = payloadMap.boolOrNull("cold_start"),
                deviceClass = payloadMap.strOrNull("device_class"),
                variantId = payloadMap.strOrNull("variant_id"),
            )
            TelemetryEvent(type, eventId, payload)
        } catch (e: Exception) {
            null
        }
    }
}

private fun Map<String, Any?>.str(key: String): String = (this[key] as? String) ?: ""
private fun Map<String, Any?>.strOrNull(key: String): String? = this[key] as? String
private fun Map<String, Any?>.long(key: String): Long = (this[key] as? Number)?.toLong() ?: 0L
private fun Map<String, Any?>.intOrNull(key: String): Int? = (this[key] as? Number)?.toInt()
private fun Map<String, Any?>.boolOrNull(key: String): Boolean? = this[key] as? Boolean

/**
 * **持久化 outbox**（telemetry-spec.md §6.2）——必需项，不是优化项。
 *
 * > Android 进程随时可能被系统回收 → 纯内存队列必然丢数据。
 *
 * ## 顺序（不可颠倒）
 *
 * ```
 * 先落盘 → 满足条件才发 → 收到确认才清
 * ```
 *
 * ## 补报
 *
 * 下次启动时先补报未发事件，**携带原 `session_id` 与原 `seq`**
 * （事件本体就是按行存的，补报时不需要重建）。
 *
 * ## 容量与丢弃
 *
 * 固定大小的环形缓冲（建议 4KB）；写不下时 **先丢 P2，再丢 P1，P0 永不丢**。
 *
 * @property file 落盘文件（每行一条记录：`event_id \t json`）。
 * @property capacityBytes 容量上限（字节）。
 */
class Outbox(
    private val file: File,
    private val capacityBytes: Int = DEFAULT_CAPACITY_BYTES,
) {

    /** 一条待发记录。 */
    data class Record(val eventId: String, val event: TelemetryEvent)

    /** 把一条事件追加到 outbox（**先落盘**）。 */
    fun append(event: TelemetryEvent): Boolean {
        val record = TelemetryCodec.encode(event)
        val line = event.eventId + "\t" + record + "\n"
        ensureSpace(line.toByteArray(Charsets.UTF_8).size)
        file.parentFile?.mkdirs()
        file.appendText(line, Charsets.UTF_8)
        return true
    }

    /** 读出全部未确认的事件（按落盘顺序）。 */
    fun pending(): List<Record> {
        if (!file.isFile) return emptyList()
        val out = ArrayList<Record>()
        for (line in file.readLines(Charsets.UTF_8)) {
            if (line.isBlank()) continue
            val tab = line.indexOf('\t')
            if (tab <= 0) continue
            val eventId = line.substring(0, tab)
            val event = TelemetryCodec.decode(line.substring(tab + 1)) ?: continue
            out.add(Record(eventId, event))
        }
        return out
    }

    /** 确认一条事件（**收到确认才清**）。 */
    fun ack(eventId: String) {
        if (!file.isFile) return
        val kept = ArrayList<String>()
        var changed = false
        for (line in file.readLines(Charsets.UTF_8)) {
            if (line.isBlank()) continue
            val tab = line.indexOf('\t')
            val id = if (tab > 0) line.substring(0, tab) else line
            if (id == eventId) {
                changed = true
            } else {
                kept.add(line)
            }
        }
        if (changed) {
            val sb = StringBuilder()
            for (line in kept) sb.append(line).append('\n')
            file.writeText(sb.toString(), Charsets.UTF_8)
        }
    }

    /** 确认一批事件。 */
    fun ackAll(eventIds: Collection<String>) {
        if (!file.isFile) return
        val ids = eventIds.toSet()
        val kept = ArrayList<String>()
        for (line in file.readLines(Charsets.UTF_8)) {
            if (line.isBlank()) continue
            val tab = line.indexOf('\t')
            val id = if (tab > 0) line.substring(0, tab) else line
            if (id !in ids) kept.add(line)
        }
        val sb = StringBuilder()
        for (line in kept) sb.append(line).append('\n')
        file.writeText(sb.toString(), Charsets.UTF_8)
    }

    /** 清空 outbox。 */
    fun clear() {
        if (file.isFile) file.writeText("", Charsets.UTF_8)
    }

    /** 当前占用的字节数。 */
    fun sizeBytes(): Int = if (file.isFile) file.length().toInt() else 0

    /** 是否为空。 */
    fun isEmpty(): Boolean = sizeBytes() == 0

    /**
     * 为新记录腾空间：写不下时 **先丢 P2，再丢 P1**（**P0 永不丢**）。
     */
    private fun ensureSpace(incomingBytes: Int) {
        if (sizeBytes() + incomingBytes <= capacityBytes) return
        val records = pending()
        val droppable = records.filter { it.event.type.priority != TelemetryPriority.P0 }
        // 先丢 P2，再丢 P1
        val dropOrder = droppable.sortedBy { priorityRank(it.event.type.priority) }
        var freed = 0
        val dropped = HashSet<String>()
        for (record in dropOrder) {
            if (sizeBytes() + incomingBytes - freed <= capacityBytes) break
            val size = (record.eventId.length + 1 + TelemetryCodec.encode(record.event).length + 1)
            freed += size
            dropped.add(record.eventId)
        }
        if (dropped.isNotEmpty()) ackAll(dropped)
    }

    private fun priorityRank(priority: TelemetryPriority): Int = when (priority) {
        TelemetryPriority.P2 -> 0
        TelemetryPriority.P1 -> 1
        TelemetryPriority.P0 -> 2
    }

    companion object {
        /** 建议的环形缓冲大小（telemetry-spec.md §6.2）。 */
        const val DEFAULT_CAPACITY_BYTES = 4 * 1024
    }
}
