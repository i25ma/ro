package com.ro.core

/**
 * 一份编排计划（core-abi.md §2 的 `RoPlan`）。
 *
 * ⚠️ **entries 的顺序 = 拓扑序**（构建期由 `ro-build` 固化，见 `spec/plan-layout.md` §3.2）。
 * Core **不重排**——重排需要分配内存，会破坏「零分配」约束。
 *
 * @property entries 条目数组（顺序即输出顺序）。
 * @property entryCount 头部声明的条目数。**与 [entries.size] 可能不一致**——
 *   Core 的合法性判定只看「是否超过 32」，不要求二者相等（与参考实现一致）。
 * @property consentMode 同意模式：0=att 1=cmp 2=manual。
 * @property consentTimeoutMs 同意等待超时（毫秒）。
 * @property onTimeoutDeny 同意超时是否按拒绝处理（安全默认，恒为 1）。
 * @property initBudgetMs 本次会话的 init 预算（毫秒，**宿主使用**）。
 */
class RoPlan(
    val entries: Array<RoSdkEntry>,
    val entryCount: Int = entries.size,
    val consentMode: Int = RoConsentMode.ATT,
    val consentTimeoutMs: Int = 0,
    val onTimeoutDeny: Int = 1,
    val initBudgetMs: Int = 0,
) {
    /**
     * 手写 `equals` / `hashCode`：[entries] 是数组，默认的引用相等不符合直觉。
     */
    override fun equals(other: Any?): Boolean {
        if (this === other) return true
        if (other !is RoPlan) return false
        return entryCount == other.entryCount &&
            consentMode == other.consentMode &&
            consentTimeoutMs == other.consentTimeoutMs &&
            onTimeoutDeny == other.onTimeoutDeny &&
            initBudgetMs == other.initBudgetMs &&
            entries.contentEquals(other.entries)
    }

    override fun hashCode(): Int {
        var result = entries.contentHashCode()
        result = 31 * result + entryCount
        result = 31 * result + consentMode
        result = 31 * result + consentTimeoutMs
        result = 31 * result + onTimeoutDeny
        result = 31 * result + initBudgetMs
        return result
    }

    override fun toString(): String =
        "RoPlan(entryCount=$entryCount, entries=${entries.size}, consentMode=$consentMode, initBudgetMs=$initBudgetMs)"
}
