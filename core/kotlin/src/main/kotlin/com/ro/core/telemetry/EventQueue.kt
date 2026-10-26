package com.ro.core.telemetry

/**
 * **分级队列**（telemetry-spec.md §6.1）。
 *
 * | 级别 | 事件 | 发送时机 | 落盘 |
 * |---|---|---|---|
 * | **P0** | `ro.sdk.circuit.open` | **立即** | ✅ 必须 |
 * | **P1** | `ro.sdk.init.*` | 攒够 **5 条** 或 **10 秒**（先到者） | ✅ 必须 |
 * | **P2** | `ro.session.*` / `ro.consent.state` / `ro.budget.exceeded` | 会话末 flush | ✅ 必须 |
 *
 * ## 丢弃策略（telemetry-spec.md §6.4）
 *
 * 缓冲满时 **按优先级丢弃**：先丢 P2，再丢 P1，**P0 永不丢**。
 *
 * @property clock 双时钟（时间基准的唯一归属在遥测子系统）。
 * @property capacity 队列容量（超出后按上面的策略丢弃）。
 */
class EventQueue(
    private val clock: RoClock,
    private val capacity: Int = DEFAULT_CAPACITY,
) {

    private val p0 = ArrayDeque<TelemetryEvent>()
    private val p1 = ArrayDeque<TelemetryEvent>()
    private val p2 = ArrayDeque<TelemetryEvent>()

    /** 第一条 P1 进入队列的时刻（用于 10 秒批量窗口）。 */
    private var firstP1AtMs: Long = 0L

    /** 因容量不足被丢弃的事件数（`dropped_count` 是规范 v1.2 的候选字段，**当前不上报**）。 */
    var droppedCount: Int = 0
        private set

    /** 入队一条事件。 */
    fun offer(event: TelemetryEvent) {
        when (event.type.priority) {
            TelemetryPriority.P0 -> p0.addLast(event)
            TelemetryPriority.P1 -> {
                if (p1.isEmpty()) firstP1AtMs = clock.monoMs()
                p1.addLast(event)
            }
            TelemetryPriority.P2 -> p2.addLast(event)
        }
        enforceCapacity()
    }

    /** 取出全部 P0（立即发送）。 */
    fun takeImmediate(): List<TelemetryEvent> {
        if (p0.isEmpty()) return emptyList()
        val out = p0.toList()
        p0.clear()
        return out
    }

    /**
     * 取出 P1 批次。
     *
     * 规则：**攒够 5 条** 或 **距首条 P1 满 10 秒**（先到者）才返回批次；
     * 否则返回空列表（继续攒）。
     */
    fun takeBatch(): List<TelemetryEvent> {
        if (p1.isEmpty()) return emptyList()
        val elapsed = clock.monoMs() - firstP1AtMs
        if (p1.size < BATCH_SIZE && elapsed < BATCH_INTERVAL_MS) return emptyList()
        val count = minOf(p1.size, BATCH_SIZE)
        val out = ArrayList<TelemetryEvent>(count)
        repeat(count) { out.add(p1.removeFirst()) }
        if (p1.isEmpty()) firstP1AtMs = 0L
        return out
    }

    /** 取出全部事件（会话末 flush：P2 在这里一起发）。 */
    fun takeAll(): List<TelemetryEvent> {
        val out = ArrayList<TelemetryEvent>(p0.size + p1.size + p2.size)
        out.addAll(p0)
        out.addAll(p1)
        out.addAll(p2)
        p0.clear()
        p1.clear()
        p2.clear()
        firstP1AtMs = 0L
        return out
    }

    /** 队列里当前的事件总数。 */
    fun size(): Int = p0.size + p1.size + p2.size

    /** 队列是否为空。 */
    fun isEmpty(): Boolean = size() == 0

    /** P0 的条数。 */
    fun p0Count(): Int = p0.size

    /** P1 的条数。 */
    fun p1Count(): Int = p1.size

    /** P2 的条数。 */
    fun p2Count(): Int = p2.size

    /** 按优先级丢弃超出容量的事件：先 P2，再 P1，**P0 永不丢**。 */
    private fun enforceCapacity() {
        while (size() > capacity) {
            when {
                p2.isNotEmpty() -> {
                    p2.removeFirst()
                    droppedCount++
                }
                p1.isNotEmpty() -> {
                    p1.removeFirst()
                    droppedCount++
                }
                else -> return // 只剩 P0 —— 永不丢
            }
        }
    }

    companion object {
        /** P1 的批量条数（telemetry-spec.md §6.1）。 */
        const val BATCH_SIZE = 5

        /** P1 的批量时间窗口（毫秒）。 */
        const val BATCH_INTERVAL_MS = 10_000L

        /** 默认容量。 */
        const val DEFAULT_CAPACITY = 256
    }
}
