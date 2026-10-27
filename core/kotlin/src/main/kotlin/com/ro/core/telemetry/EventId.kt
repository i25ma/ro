package com.ro.core.telemetry

import java.security.MessageDigest

/**
 * **确定性幂等键**（遥测规范 §5.1 的 L2 协议层）。
 *
 * ```
 * E        = u32be(len(S)) ‖ S ‖ i32be(sdk_id) ‖ u32be(len(T)) ‖ T ‖ u32be(seq)
 * event_id = lowercase_hex( SHA256(E)[0..16] )
 * ```
 *
 * 其中 `S = UTF-8(session_id)`、`T = UTF-8(event_type)`。
 *
 * ⚠️ **禁止随机 UUID**：传输失败重试时必须用 **同一个** `event_id`，
 * 服务端按 `event_id` 唯一索引幂等落库；随机 ID 会让重试变成重复事件，
 * 去重直接失效（遥测规范 §5.2）。
 *
 * 这里取 SHA-256 的前 16 字节（128 位），以小写十六进制输出（32 字符）。
 * 没有任何随机成分：同样的四个输入 **永远** 得到同样的 `event_id`。
 *
 * ## 为什么必须逐字节对齐（历史教训）
 *
 * v1.1 的规范只规定了输入 **顺序**，没规定 **字节编码**。于是三份实现各写各的：
 * Kotlin 端用 `0x00` 分隔符、Swift 端用 FNV-1a 64、服务端兜底用第三种顺序。
 * 三份实现**各自自洽**、各自测试全绿，**却从不产生相同的 `event_id`** ——
 * 因为没有任何一条测试断言「两端对同一组输入给出同一个值」。
 *
 * v1.2 把编码写进规范，并用**冻结向量**
 * （`golden/telemetry/event_id_vectors.txt`）把三端钉在同一组值上。
 * 本实现的向量断言在 `core/kotlin/src/test/kotlin/com/ro/test/EventIdVectorTest.kt`。
 */
object EventId {

    /** 无 `sdk_id` 的会话级事件使用的哨兵值（编码为 `i32be(-1)`）。 */
    const val NO_SDK_ID: Int = -1

    /** `seq` 的上界 —— 协议字段 `seq` 的类型是 `uint32`（遥测规范 §3）。 */
    const val MAX_SEQ: Long = 0xFFFF_FFFFL

    /**
     * 计算 `event_id`。
     *
     * @param sessionId 会话 ID。
     * @param sdkId SDK 编号；会话级事件用 [NO_SDK_ID]。
     * @param eventType 事件名（例如 `ro.sdk.init.end`）。
     * @param seq 会话内序号（协议里是 `uint32`）。
     */
    fun compute(sessionId: String, sdkId: Int, eventType: String, seq: Long): String {
        require(seq >= 0 && seq <= MAX_SEQ) {
            "seq 超出 uint32 范围（遥测规范 §3）：$seq"
        }
        val s = sessionId.toByteArray(Charsets.UTF_8)
        val t = eventType.toByteArray(Charsets.UTF_8)

        val digest = MessageDigest.getInstance("SHA-256")
        digest.update(u32be(s.size))
        digest.update(s)
        digest.update(i32be(sdkId))
        digest.update(u32be(t.size))
        digest.update(t)
        digest.update(u32be(seq.toInt()))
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

    /** 4 字节大端无符号整数。 */
    private fun u32be(value: Int): ByteArray = byteArrayOf(
        (value ushr 24).toByte(),
        (value ushr 16).toByte(),
        (value ushr 8).toByte(),
        value.toByte(),
    )

    /** 4 字节大端**有符号**整数（`-1` = 无 SDK）。 */
    private fun i32be(value: Int): ByteArray = byteArrayOf(
        (value ushr 24).toByte(),
        (value ushr 16).toByte(),
        (value ushr 8).toByte(),
        value.toByte(),
    )
}
