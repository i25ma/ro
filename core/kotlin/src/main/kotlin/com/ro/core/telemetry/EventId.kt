package com.ro.core.telemetry

import java.security.MessageDigest

/**
 * **确定性幂等键**（telemetry-spec.md §5 的 L2 协议层）。
 *
 * ```
 * event_id = hash(session_id ∥ sdk_id ∥ event_type ∥ seq)
 * ```
 *
 * ⚠️ **禁止随机 UUID**：传输失败重试时必须用 **同一个** `event_id`，
 * 服务端按 `event_id` 唯一索引幂等落库；随机 ID 会让重试变成重复事件，
 * 去重直接失效（telemetry-spec.md §5.1）。
 *
 * 这里的 `hash` 取 SHA-256 的前 16 字节（128 位），以小写十六进制输出（32 字符）。
 * 没有任何随机成分：同样的四个输入 **永远** 得到同样的 `event_id`。
 */
object EventId {

    /** 无 `sdk_id` 的会话级事件使用的占位值。 */
    const val NO_SDK_ID: Int = -1

    /**
     * 计算 `event_id`。
     *
     * @param sessionId 会话 ID。
     * @param sdkId SDK 编号；会话级事件用 [NO_SDK_ID]。
     * @param eventType 事件名（例如 `ro.sdk.init.end`）。
     * @param seq 会话内序号。
     */
    fun compute(sessionId: String, sdkId: Int, eventType: String, seq: Long): String {
        val digest = MessageDigest.getInstance("SHA-256")
        digest.update(sessionId.toByteArray(Charsets.UTF_8))
        digest.update(0x00)
        digest.update(intToBytes(sdkId))
        digest.update(eventType.toByteArray(Charsets.UTF_8))
        digest.update(0x00)
        digest.update(longToBytes(seq))
        val hash = digest.digest()
        val sb = StringBuilder(32)
        for (i in 0 until 16) {
            val b = hash[i].toInt() and 0xFF
            if (b < 0x10) sb.append('0')
            sb.append(Integer.toHexString(b))
        }
        return sb.toString()
    }

    /** 按事件对象计算（`sdk_id` 为 null 时用 [NO_SDK_ID]）。 */
    fun of(event: TelemetryEvent): String =
        compute(event.payload.sessionId, event.payload.sdkId ?: NO_SDK_ID, event.type.eventType, event.payload.seq)

    private fun intToBytes(value: Int): ByteArray = byteArrayOf(
        (value ushr 24).toByte(),
        (value ushr 16).toByte(),
        (value ushr 8).toByte(),
        value.toByte(),
    )

    private fun longToBytes(value: Long): ByteArray = byteArrayOf(
        (value ushr 56).toByte(),
        (value ushr 48).toByte(),
        (value ushr 40).toByte(),
        (value ushr 32).toByte(),
        (value ushr 24).toByte(),
        (value ushr 16).toByte(),
        (value ushr 8).toByte(),
        value.toByte(),
    )
}
