package com.ro.core.telemetry

import java.util.UUID

/**
 * **会话上下文**：`session_id` + 全局 `seq` + 双时钟（telemetry-spec.md §4.4）。
 *
 * > **唯一归属**：`session_id` 与全局 `seq` 的生成与持有属于 **Telemetry 子系统**，
 * > 宿主执行层 **只负责把动作转发过来**，**不得** 自行分配 `seq`——
 * > 否则两处序号空间会冲突。
 *
 * @property sessionId 本次会话的唯一 ID（**不跨会话复用**）。
 */
class SessionContext(
    val sessionId: String,
    val clock: RoClock,
) {

    /** 下一个 `seq`（严格连续，不跳号、不复用）。 */
    private var nextSeq: Long = 0L

    /**
     * 取下一个 `seq`。
     *
     * 严格连续：0, 1, 2, ... —— 服务端一旦发现空洞就把该会话标记为 `partial = true`
     * （telemetry-spec.md §4.3）。
     */
    fun nextSeq(): Long = nextSeq++

    /** 当前已经分配出去的 `seq` 数量（= 下一个 seq 的值）。 */
    fun issuedCount(): Long = nextSeq

    /** 读取双时钟：`t_mono` / `t_wall`。 */
    fun now(): Timestamp = Timestamp(clock.monoMs(), clock.wallMs())

    /** 双时钟读数。 */
    data class Timestamp(val monoMs: Long, val wallMs: Long)

    companion object {
        /** 生成一个新的会话 ID（36 位 UUID 字符串，符合 `string(36)`）。 */
        fun newSessionId(): String = UUID.randomUUID().toString()
    }
}
