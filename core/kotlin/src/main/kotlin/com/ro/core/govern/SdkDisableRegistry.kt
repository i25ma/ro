package com.ro.core.govern

import com.ro.core.RoReason
import com.ro.core.host.SdkDisableGate
import java.util.concurrent.ConcurrentHashMap

/**
 * **运行期 SDK 禁用登记表** —— 远程策略（kill-switch / `enabled = 0`）的落地点。
 *
 * 实现 [SdkDisableGate]，因此可以被执行层（`HostExecutor`）直接消费：
 * 命中闸门的 SDK **不会**被初始化，并上报一条
 * `ro.sdk.init.skipped`（reason = `disabled(6)`）。
 *
 * ## 两种禁用
 *
 * | 方式 | 作用范围 | reason |
 * |---|---|---|
 * | `disable(sdkId)` | 单个 SDK | `disabled(6)` |
 * | `setKillSwitch(true)` | **全部** SDK（全局急停） | `disabled(6)` |
 *
 * @property sdkIds 计划里的全部 SDK（全局急停时用来逐个落闸，诊断用）。
 */
class SdkDisableRegistry(private val sdkIds: IntArray = intArrayOf()) : SdkDisableGate {

    private val disabled = ConcurrentHashMap<Int, Int>()

    /** 全局急停（kill-switch）。 */
    @Volatile
    var killSwitch: Boolean = false
        private set

    /** 禁用某个 SDK。 */
    fun disable(sdkId: Int, reason: Int = RoReason.DISABLED) {
        disabled[sdkId] = reason
    }

    /** 重新启用某个 SDK。 */
    fun enable(sdkId: Int) {
        disabled.remove(sdkId)
    }

    /** 打开 / 关闭全局急停。 */
    fun setKillSwitch(on: Boolean) {
        killSwitch = on
    }

    /** 该 SDK 是否被禁用（[SdkDisableGate]）。 */
    override fun isDisabled(sdkId: Int): Boolean = killSwitch || disabled.containsKey(sdkId)

    /** 该 SDK 的禁用原因（[SdkDisableGate]）。 */
    override fun reasonOf(sdkId: Int): Int {
        val reason = disabled[sdkId]
        if (reason != null) return reason
        if (killSwitch) return RoReason.DISABLED
        return RoReason.NONE
    }

    /** 当前被禁用的 SDK（`sdk_id` → reason）。 */
    fun snapshot(): Map<Int, Int> = LinkedHashMap(disabled)

    /** 计划里的全部 SDK（全局急停时逐个落闸用）。 */
    fun planSdkIds(): List<Int> = sdkIds.toList()

    /** 清空（急停解除 / 重新初始化时用）。 */
    fun clear() {
        disabled.clear()
        killSwitch = false
    }
}
