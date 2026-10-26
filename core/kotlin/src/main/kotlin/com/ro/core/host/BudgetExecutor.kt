package com.ro.core.host

/**
 * **init 预算执行器**（宿主侧，**不属于 Core**）。
 *
 * > core-abi.md §5.4：`budget(4)` 由宿主产出——预算判定在宿主，不在 Core。
 *
 * 预算的作用：**单个 SDK 的 init 不能吃掉整个冷启动预算**。
 * 预算耗尽后，剩余的 SDK 不再 init（上报 `ro.budget.exceeded`）。
 *
 * @property totalBudgetMs 本次会话的 init 总预算（毫秒）。
 */
class BudgetExecutor(
    val totalBudgetMs: Int,
) {

    /** 已消耗的预算（毫秒）。 */
    var spentMs: Int = 0
        private set

    /** 剩余预算（毫秒）。 */
    fun remainingMs(): Int = totalBudgetMs - spentMs

    /** 预算是否已耗尽。 */
    fun isExhausted(): Boolean = remainingMs() <= 0

    /**
     * 记账一次 init 耗时。
     *
     * @return `true` = 这次 init **超出**了预算（宿主据此上报 `ro.budget.exceeded`）。
     */
    fun record(ms: Int): Boolean {
        spentMs += ms
        return isExhausted()
    }

    /**
     * 本次调用允许分配的超时预算。
     *
     * 规则：`min(条目自带的超时, 剩余预算)` —— 单个 SDK 不能吃掉整个预算。
     */
    fun effectiveTimeoutMs(entryTimeoutMs: Int): Int {
        val remaining = remainingMs()
        if (remaining <= 0) return 0
        return if (entryTimeoutMs <= 0) remaining else minOf(entryTimeoutMs, remaining)
    }

    companion object {
        /** 「不限制」的预算（0 表示不限）。 */
        const val UNLIMITED = 0
    }
}
