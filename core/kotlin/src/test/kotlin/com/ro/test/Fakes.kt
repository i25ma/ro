package com.ro.test

import com.ro.adapter.RoAdapter
import com.ro.adapter.RoContext
import com.ro.core.telemetry.RoClock
import com.ro.core.telemetry.TelemetryEvent
import com.ro.core.telemetry.TelemetryMode
import com.ro.core.telemetry.TelemetryTransport

/** 可控的双时钟（测试用）。 */
class FakeClock(
    var mono: Long = 0L,
    var wall: Long = 1_700_000_000_000L,
) : RoClock {
    override fun monoMs(): Long = mono
    override fun wallMs(): Long = wall

    /** 推进时间。 */
    fun advance(ms: Long) {
        mono += ms
        wall += ms
    }
}

/** 记录所有发送内容的传输层（测试用）。 */
class RecordingTransport(
    override val mode: TelemetryMode = TelemetryMode.HTTP,
    var succeed: Boolean = true,
) : TelemetryTransport {

    /** 已成功发送的事件（按发送顺序）。 */
    val sent = ArrayList<TelemetryEvent>()

    /** 每次 send 的条数（用于断言批量规则）。 */
    val batches = ArrayList<Int>()

    /** 调用 send 的总次数。 */
    var sendCount: Int = 0
        private set

    override fun send(events: List<TelemetryEvent>): Boolean {
        sendCount++
        batches.add(events.size)
        if (!succeed) return false
        sent.addAll(events)
        return true
    }

    /** 已发送事件的 `event_id` 列表。 */
    fun eventIds(): List<String> = sent.map { it.eventId }
}

/** 可编程的假适配器（测试用）。 */
class FakeAdapter(
    override val sdkId: Int,
    override val requiresMainThread: Boolean = false,
    private val action: (RoContext, Int) -> Unit = { _, _ -> },
) : RoAdapter {

    /** 被调用的次数。 */
    var initCount: Int = 0
        private set

    /** 最后一次调用传进来的超时预算。 */
    var lastTimeoutMs: Int = -1
        private set

    override fun init(context: RoContext, timeoutMs: Int) {
        initCount++
        lastTimeoutMs = timeoutMs
        action(context, timeoutMs)
    }
}
