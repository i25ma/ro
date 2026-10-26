package com.ro.core

/**
 * 运行期状态（core-abi.md §2 的 `RoState`）。
 *
 * **由宿主持有，Core 不持有、不修改**（core-abi.md §5.0 / §5.2）。
 *
 * @property consentState 同意状态：0=unknown 1=granted 2=denied。
 * @property loginState 登录状态：0=unknown 1=logged_in 2=logged_out。
 * @property executedMask 已执行过的 sdk_id 位图（幂等去重）。
 * @property skippedMask 已被跳过的 sdk_id 位图（跨事件的「连带跳过」语义）。
 * @property triggeredMask 已到达的 trigger 位图：bit0=consent bit1=firstFrame bit2=idle bit3=manual。
 * @property reserved 保留字段（恒为 0）。
 *
 * > **位数**：sdk_id ∈ [0,31]，两个掩码各需 32 位即可；ABI 用 64 位是给未来扩展留空间，
 * > **实现必须忽略高位**（core-abi.md §5.5）。
 */
data class RoState(
    val consentState: Int = RoConsentState.UNKNOWN,
    val loginState: Int = RoLoginState.UNKNOWN,
    val executedMask: Long = 0L,
    val skippedMask: Long = 0L,
    val triggeredMask: Int = 0,
    val reserved: Int = 0,
) {
    /** 该 sdk_id 是否已执行。 */
    fun isExecuted(sdkId: Int): Boolean = (executedMask and bitOf(sdkId)) != 0L

    /** 该 sdk_id 是否已被跳过。 */
    fun isSkipped(sdkId: Int): Boolean = (skippedMask and bitOf(sdkId)) != 0L

    /** 该 trigger 是否已到达（闩锁语义）。 */
    fun isTriggered(trigger: Int): Boolean = (triggeredMask and (1 shl trigger)) != 0

    private companion object {
        fun bitOf(sdkId: Int): Long = 1L shl sdkId
    }
}
