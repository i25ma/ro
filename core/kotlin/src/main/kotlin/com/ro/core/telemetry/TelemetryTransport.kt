package com.ro.core.telemetry

import java.net.HttpURLConnection
import java.net.URL
import java.util.zip.GZIPOutputStream

/** 传输模式（telemetry-spec.md §6.3）。 */
enum class TelemetryMode {
    /** 批量 POST（默认；**gzip 可选、默认不压缩**，见 §6.3.1）。 */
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
 * - gzip 压缩：**默认关闭**（见下面的说明）；
 * - 失败指数退避由调用方（[TelemetryClient]）决定重试时机，本类只负责一次尝试。
 *
 * ## 为什么默认 **不** gzip
 *
 * 遥测规范 §6.3.1 规定「gzip **可选、默认不压缩**」，但**三方从来没有同时兑现过「gzip」这一条**：
 *
 * | 端 | gzip 现状 |
 * |---|---|
 * | 服务端 Collector | **不解压**——`handle_ingest` 直接把请求体当 JSON 解析，gzip 字节会被判「请求体非法」整批拒收 |
 * | iOS（Swift） | **不发**——本仓要求零第三方依赖，没有压缩算法；**正好落在 §6.3.1 的默认口径上** |
 * | Android（Kotlin） | 原本 `gzip = true`（默认），**而且那条路根本走不通**（见下） |
 *
 * 所以「默认 gzip」的真实含义是：**Android 端把压缩体发出去，服务端一整批拒收**——
 * 数据一样没有，只是白费了带宽。**默认不压缩**才是与「服务端实际接受什么」一致的那个值。
 *
 * > **两个已修的真缺陷**（本轮靠「HTTP 传输层此前 0% 覆盖」第一次暴露）：
 * > ① 本类曾用 `setFixedLengthStreamingMode(0)` + 直接灌 `GZIPOutputStream`，
 * >    意图是「长度未知 → chunked」。但那个 API 只是把 `Content-Length` 设成 **0**，
 * >    写任何字节都抛 `IOException: too many bytes written` → 被 catch 吞掉 →
 * >    **`send()` 永远返回 false**：Android 端**从来没有成功发出去过一条遥测**，
 * >    而且失败是**静默**的（事件一直堆在 outbox 里，产品看上去一切正常）。
 * > ② gzip 能力本身现在是**真的可用**的（先压成字节、再用真实长度），
 * >    但**默认关闭**——需要压缩的客户可以显式开启，前提是**端点支持解压**
 * >    （自建服务可用带 gunzip 的网关；公有云 Collector 当前不解压）。
 *
 * @property url 接收端点。
 * @property timeoutMs 连接 / 读取超时。
 * @property gzip 是否 gzip 压缩请求体（**默认 false**：服务端当前不解压，见上）。
 */
open class HttpTelemetryTransport(
    private val url: String,
    private val timeoutMs: Int = 5_000,
    private val gzip: Boolean = false,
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
            // ⚠️ **必须先压缩成字节、再用真实长度**。
            //   之前这里写的是 `setFixedLengthStreamingMode(0)` + 直接往输出流里灌 GZIPOutputStream，
            //   意图是「长度未知 → chunked」。**但 `setFixedLengthStreamingMode(0)` 不是 chunked**：
            //   它把 `Content-Length` 设成 **0**，随后写任何字节都会抛
            //   `IOException: too many bytes written`。
            //   那个异常被下面的 `catch` 吞掉 → `send()` 永远返回 false →
            //   **当时的默认传输层（gzip = true）从来没有成功发出去过一条遥测**，
            //   而失败是**静默**的：事件一直堆在 outbox 里，产品看上去一切正常。
            //   （本条缺陷是靠「HTTP 传输层此前 0% 覆盖」第一次被测出来的。）
            val payload: ByteArray = if (gzip) gzipBytes(body) else body
            connection.setFixedLengthStreamingMode(payload.size)
            connection.outputStream.use { it.write(payload) }
            val code = connection.responseCode
            code in 200..299
        } catch (e: Exception) {
            // 网络异常 **不影响游戏**：返回 false，事件留在 outbox 里等下次补报。
            false
        } finally {
            connection?.disconnect()
        }
    }

    /** gzip 压缩（**零依赖**：JDK 自带的 `GZIPOutputStream`）。 */
    private fun gzipBytes(raw: ByteArray): ByteArray {
        val buffer = java.io.ByteArrayOutputStream()
        GZIPOutputStream(buffer).use { it.write(raw) }
        return buffer.toByteArray()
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
    gzip: Boolean = false,
) : HttpTelemetryTransport(url, timeoutMs, gzip, TelemetryMode.ENDPOINT)
