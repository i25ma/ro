package com.ro.core.host

/**
 * **init 预算执行器**（宿主侧，**不属于 Core**）。
 *
 * > core-abi.md §5.4：`budget(4)` 由宿主产出——预算判定在宿主，不在 Core。
 *
 * 预算的作用：**单个 SDK 的 init 不能吃掉整个冷启动预算**。
 * 预算耗尽后，剩余的 SDK 不再 init（上报 `ro.budget.exceeded`）。
 *
 * ## `0` ＝ **不限预算**（不是「一毫秒都不许花」）
 *
 * `init_budget_ms == 0` 被解释为「**没有预算约束**」——
 * 后者会让所有 SDK 永远初始化不了，那不是「预算」，那是「禁用」。
 *
 * ⚠️ 本仓真的踩过这一刀：Kotlin 端曾经把 `0` 判成「**已耗尽**」，
 *    而 Swift 端（`BudgetExecutor.unlimited`）与本类的 `UNLIMITED` 常量
 *    都写的是「不限」——**两端对同一份 `init_budget_ms = 0` 的计划行为分叉**：
 *    Android 端一个 SDK 都初始化不了，iOS 端照常初始化。
 *    三端必须同口径（core-abi.md §5.2.2 附注）。
 *
 * @property totalBudgetMs 本次会话的 init 总预算（毫秒）；`0` ＝ 不限。
 */
class BudgetExecutor(
    val totalBudgetMs: Int,
) {

    /**
     * 是否配置了预算（`0` ＝ **不限**）。
     *
     * 与 Swift 的 `BudgetExecutor.hasBudget` 同口径。
     */
    val hasBudget: Boolean get() = totalBudgetMs != UNLIMITED

    /** 已消耗的预算（毫秒）。 */
    var spentMs: Int = 0
        private set

    /**
     * 剩余预算（毫秒）；**不限预算**时是 [Int.MAX_VALUE]。
     *
     * > 与 Swift 的 `remainingMs`（不限时是 `UInt64.max`）同口径。
     */
    fun remainingMs(): Int = if (!hasBudget) Int.MAX_VALUE else totalBudgetMs - spentMs

    /** 预算是否已耗尽。**不限预算时永远为 `false`**。 */
    fun isExhausted(): Boolean = hasBudget && remainingMs() <= 0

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
     *
     * **不限预算**时没有东西可夹：条目自带超时就用它，没带就用 [DEFAULT_TIMEOUT_MS]
     * （与 Swift 的 `HostExecutor.defaultTimeoutMs` 同值）。
     */
    fun effectiveTimeoutMs(entryTimeoutMs: Int): Int {
        if (!hasBudget) {
            return if (entryTimeoutMs <= 0) DEFAULT_TIMEOUT_MS else entryTimeoutMs
        }
        val remaining = remainingMs()
        if (remaining <= 0) return 0
        return if (entryTimeoutMs <= 0) remaining else minOf(entryTimeoutMs, remaining)
    }

    companion object {
        /** 「不限制」的预算（0 表示不限）。 */
        const val UNLIMITED = 0

        /**
         * 条目**没有**自带超时时用的兜底超时（毫秒）。
         *
         * 与 Swift 的 `HostExecutor.defaultTimeoutMs` 同值 —— 两端必须一致，
         * 否则同一个 SDK 在两端拿到的超时预算不同。
         */
        const val DEFAULT_TIMEOUT_MS = 30_000
    }
}
