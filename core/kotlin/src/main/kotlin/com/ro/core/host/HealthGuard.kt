package com.ro.core.host

/**
 * **Health Guard** —— 异常隔离 + 单 SDK 熔断器（宿主侧，**不属于 Core**）。
 *
 * > core-abi.md §5.4：`circuit_open(5)` 由宿主产出——熔断状态在宿主持久化，
 * > 不在 plan 里；Core 只产出「初始化」或「跳过」两种动作。
 *
 * ## 归属
 *
 * | 概念 | 归属 | 说明 |
 * |---|---|---|
 * | 连续失败计数 | **宿主** | 宿主捕获异常后累加，**跨会话持久化** |
 * | 熔断打开 | **宿主** | 达到阈值 → 后续事件中该 SDK 直接跳过（reason = circuit_open） |
 * | 适配器 | 只负责抛异常 | **不自己计数、不自己熔断** |
 *
 * @property failureThreshold 连续失败多少次后熔断。
 */
class HealthGuard(
    private val failureThreshold: Int = DEFAULT_FAILURE_THRESHOLD,
) {

    private val consecutiveFailures = IntArray(MAX_SDK_ID + 1)
    private val open = BooleanArray(MAX_SDK_ID + 1)

    /** 该 SDK 是否已熔断。 */
    fun isCircuitOpen(sdkId: Int): Boolean = indexOf(sdkId) in 0..MAX_SDK_ID && open[indexOf(sdkId)]

    /** 连续失败次数。 */
    fun failureCount(sdkId: Int): Int {
        val i = indexOf(sdkId)
        return if (i in 0..MAX_SDK_ID) consecutiveFailures[i] else 0
    }

    /** 初始化成功：清零计数，关闭熔断。 */
    fun onSuccess(sdkId: Int) {
        val i = indexOf(sdkId)
        if (i !in 0..MAX_SDK_ID) return
        consecutiveFailures[i] = 0
        open[i] = false
    }

    /**
     * 初始化失败：累加计数。
     *
     * @return `true` 表示 **本次刚好把熔断打开**（宿主据此上报 `ro.sdk.circuit.open`）。
     */
    fun onFailure(sdkId: Int): Boolean {
        val i = indexOf(sdkId)
        if (i !in 0..MAX_SDK_ID) return false
        consecutiveFailures[i]++
        if (!open[i] && consecutiveFailures[i] >= failureThreshold) {
            open[i] = true
            return true
        }
        return false
    }

    /** 手动关闭熔断（客户在设置页里「重试」时调用）。 */
    fun reset(sdkId: Int) {
        val i = indexOf(sdkId)
        if (i !in 0..MAX_SDK_ID) return
        consecutiveFailures[i] = 0
        open[i] = false
    }

    /** 导出跨会话持久化的状态（连续失败计数 + 熔断标记）。 */
    fun snapshot(): Map<Int, Int> {
        val out = LinkedHashMap<Int, Int>()
        for (i in 0..MAX_SDK_ID) {
            if (open[i] || consecutiveFailures[i] > 0) out[i] = consecutiveFailures[i]
        }
        return out
    }

    /** 从持久化状态恢复。 */
    fun restore(snapshot: Map<Int, Int>) {
        for ((sdkId, failures) in snapshot) {
            val i = indexOf(sdkId)
            if (i !in 0..MAX_SDK_ID) continue
            consecutiveFailures[i] = failures
            open[i] = failures >= failureThreshold
        }
    }

    private fun indexOf(sdkId: Int): Int = sdkId

    companion object {
        /** 默认连续失败阈值。 */
        const val DEFAULT_FAILURE_THRESHOLD = 3

        /** `sdk_id` 上限。 */
        const val MAX_SDK_ID = 31
    }
}
