package com.ro.core

/**
 * 一条编排动作（core-abi.md §2 的 `RoAction`）。
 *
 * @property action 动作：0=none 1=init_sdk 2=skip_sdk 3=report（Core 只产出 1 和 2）。
 * @property sdkId 目标 SDK 编号。
 * @property reason 原因码（core-abi.md §4.3）。
 * @property reserved 保留字段（恒为 0）。
 */
data class RoAction(
    val action: Int,
    val sdkId: Int,
    val reason: Int,
    val reserved: Int = 0,
) {
    /** 是否是「请宿主初始化」的动作。 */
    val isInit: Boolean get() = action == RoActionType.INIT_SDK

    /** 是否是「决定不初始化」的动作。 */
    val isSkip: Boolean get() = action == RoActionType.SKIP_SDK
}
