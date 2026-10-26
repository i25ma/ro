package com.ro.core.telemetry

import java.net.HttpURLConnection
import java.net.URL
import java.util.zip.GZIPOutputStream

/** 传输模式（telemetry-spec.md §6.3）。 */
enum class TelemetryMode {
    /** 批量 POST + gzip（默认）。 */
    HTTP,

    /** 客户自有端点（私有化）：证书由客户自管，数据不出境。 */
    ENDPOINT,

    /** 关闭：**SDK 功能完全不受影响**，仅失去云端数据。 */
    OFF,
}

/**
 * **可插拔的传输层**（telemetry-spec.md §6.3）。
 *
 * 规范只约束「行为契约」，不绑定具体 HTTP 客户端实现。
 */
interface TelemetryTransport {

    /** 本传输层的模式。 */
    val mode: TelemetryMode

    /**
     * 发送一批事件。
     *
     * @return `true` = 服务端已确认（调用方才可以清 outbox）；`false` = 失败（保留在 outbox 里等下次补报）。
     */
    fun send(events: List<TelemetryEvent>): Boolean
}

/**
 * `off` 模式：**丢弃一切遥测**。
 *
 * - 队列不落盘、不发送；
 * - **对 SDK 功能零影响**——RO 的编排行为与遥测开关完全解耦。
 */
class OffTelemetryTransport : TelemetryTransport {

    override val mode: TelemetryMode = TelemetryMode.OFF

    /** 直接丢弃并返回「已处理」。 */
    override fun send(events: List<TelemetryEvent>): Boolean = true
}

/**
 * HTTP 传输（`http` 与 `endpoint` 两种模式的共同实现）。
 *
 * - 批量 POST：一次一个 JSON 数组；
 * - gzip 压缩；
 * - 失败指数退避由调用方（[TelemetryClient]）决定重试时机，本类只负责一次尝试。
 *
 * @property url 接收端点。
 * @property timeoutMs 连接 / 读取超时。
 * @property gzip 是否 gzip 压缩请求体。
 */
open class HttpTelemetryTransport(
    private val url: String,
    private val timeoutMs: Int = 5_000,
    private val gzip: Boolean = true,
    override val mode: TelemetryMode = TelemetryMode.HTTP,
) : TelemetryTransport {

    override fun send(events: List<TelemetryEvent>): Boolean {
        if (events.isEmpty()) return true
        val body = encodeBatch(events).toByteArray(Charsets.UTF_8)
        var connection: HttpURLConnection? = null
        return try {
            connection = (URL(url).openConnection() as HttpURLConnection).apply {
                requestMethod = "POST"
                connectTimeout = timeoutMs
                readTimeout = timeoutMs
                doOutput = true
                setRequestProperty("Content-Type", "application/json; charset=utf-8")
                if (gzip) setRequestProperty("Content-Encoding", "gzip")
            }
            if (gzip) {
                connection.setFixedLengthStreamingMode(0)
                connection.outputStream.use { raw ->
                    GZIPOutputStream(raw).use { it.write(body) }
                }
            } else {
                connection.setFixedLengthStreamingMode(body.size)
                connection.outputStream.use { it.write(body) }
            }
            val code = connection.responseCode
            code in 200..299
        } catch (e: Exception) {
            // 网络异常 **不影响游戏**：返回 false，事件留在 outbox 里等下次补报。
            false
        } finally {
            connection?.disconnect()
        }
    }

    private fun encodeBatch(events: List<TelemetryEvent>): String {
        val sb = StringBuilder()
        sb.append('[')
        for (i in events.indices) {
            if (i > 0) sb.append(',')
            sb.append(TelemetryCodec.encode(events[i]))
        }
        sb.append(']')
        return sb.toString()
    }
}

/**
 * 私有化端点传输（`endpoint` 模式）。
 *
 * 与 [HttpTelemetryTransport] 的差别只有 **模式标记** 与 **端点来源**：
 * 证书由客户自管，数据不出境。
 */
class EndpointTelemetryTransport(
    url: String,
    timeoutMs: Int = 5_000,
    gzip: Boolean = true,
) : HttpTelemetryTransport(url, timeoutMs, gzip, TelemetryMode.ENDPOINT)
