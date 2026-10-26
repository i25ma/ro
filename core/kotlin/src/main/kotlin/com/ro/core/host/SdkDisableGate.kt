package com.ro.core.host

import com.ro.core.RoReason

/**
 * **SDK 禁用闸门**（宿主注入）。
 *
 * ## 为什么需要它
 *
 * 有两条路径会让某个 SDK **本次不被初始化**，而它们都 **不属于调度算法**：
 *
 * | 路径 | 归属 | reason |
 * |---|---|---|
 * | 崩溃熔断（native crash 连续失败） | 宿主（T4.4） | `circuit_open(5)` |
 * | 远程 kill-switch / 动态段 `enabled = 0` | 宿主（T4.5） | `disabled(6)` |
 *
 * 两者都是 **宿主产出** 的 reason（core-abi.md §5.4）——
 * Core 不认识「熔断」也不认识「远程开关」，它只认识 `enabled` 字段。
 *
 * 闸门放在 **执行层**（而不是编排器）的原因：
 * 编排器只产出「请初始化这个 SDK」，**是否真的初始化**由执行层说了算；
 * 这样「跳过」与「初始化失败」在遥测里也是两回事
 * （前者一条 `ro.sdk.init.skipped`，后者 `ro.sdk.init.begin` + `ro.sdk.init.end`）。
 */
interface SdkDisableGate {

    /** 该 SDK 当前是否被禁用。 */
    fun isDisabled(sdkId: Int): Boolean

    /** 禁用原因（`RoReason.*`）；未禁用时返回 `RoReason.NONE`。 */
    fun reasonOf(sdkId: Int): Int
}

/**
 * **组合闸门** —— 任一子闸门命中即视为禁用。
 *
 * 典型用法：崩溃熔断闸门 + 远程策略闸门，两个都要生效。
 */
class CompositeSdkDisableGate(private val gates: List<SdkDisableGate>) : SdkDisableGate {

    override fun isDisabled(sdkId: Int): Boolean {
        for (gate in gates) {
            if (gate.isDisabled(sdkId)) return true
        }
        return false
    }

    override fun reasonOf(sdkId: Int): Int {
        for (gate in gates) {
            if (gate.isDisabled(sdkId)) return gate.reasonOf(sdkId)
        }
        return RoReason.NONE
    }
}
