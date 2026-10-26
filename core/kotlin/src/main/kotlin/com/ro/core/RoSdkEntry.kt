package com.ro.core

/**
 * 一条 SDK 编排条目（core-abi.md §2 的 `RoSdkEntry`）。
 *
 * 字段语义与 ABI **逐项对齐**；物理内存布局不要求一致（core-abi.md §2 开头）。
 *
 * @property sdkId 预定义枚举编号（`spec/sdk-enum.json`），取值 ∈ [0,31]。
 * @property priority 调度优先级（0–999）。**只解释排序，不表示执行时刻**。
 * @property trigger 触发器：0=consent 1=firstFrame 2=idle 3=manual。
 * @property requiresConsent 是否要求已同意（0/1）。
 * @property requiresLogin 是否要求已登录（0/1）。
 * @property onMainThread 是否必须在主线程初始化（0/1）。
 * @property timeoutMs 单次 init 的超时预算（毫秒）。
 * @property conditionTimeoutMs 条件等待超时（0 = 不等待）。
 * @property onConditionTimeout 条件超时策略：0=skip 1=init_anyway。
 * @property depsMask 依赖的其它 sdk_id 位图（bit N = 依赖 sdk_id N）。
 * @property enabled 是否启用（0/1）。
 */
data class RoSdkEntry(
    val sdkId: Int,
    val priority: Int = 0,
    val trigger: Int = RoTrigger.FIRST_FRAME,
    val requiresConsent: Int = 0,
    val requiresLogin: Int = 0,
    val onMainThread: Int = 0,
    val timeoutMs: Int = 0,
    val conditionTimeoutMs: Int = 0,
    val onConditionTimeout: Int = RoConditionTimeout.SKIP,
    val depsMask: Int = 0,
    val enabled: Int = 1,
) {
    /** 是否启用（便捷访问器，语义与 [enabled] 一致）。 */
    val isEnabled: Boolean get() = enabled != 0

    /** 是否必须落在主线程初始化（便捷访问器）。 */
    val isMainThread: Boolean get() = onMainThread != 0
}
