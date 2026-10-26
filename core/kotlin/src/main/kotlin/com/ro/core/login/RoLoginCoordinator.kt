package com.ro.core.login

import com.ro.core.RoLoginState
import com.ro.core.RoReason
import com.ro.core.telemetry.RoClock
import com.ro.core.telemetry.TelemetryClient

/**
 * **登录态协调器**（RO 侧中枢）—— 实现 [RoLoginSource]，即「来源方推给它的入口」。
 *
 * ## 它做三件事
 *
 * 1. **归一化**：来源方给的状态只有三个是合法的，其余一律按 `unknown` 处理；
 * 2. **转发**：把归一化后的状态推给下游（编排器）；
 * 3. **计时**：等待登录态超时 → 用 `logged_out` 表达（core-abi.md §5.3）。
 *
 * ## 条件超时的语义（core-abi.md §5.3）
 *
 > 宿主在调用前判断是否已超时，并用 **修改后的 `state`** 表达——
 > 唯一的超时信号是 **`login_state = logged_out(2)`**。
 *
 * 超时之后：
 *
 * - `on_condition_timeout = skip`（**schema 默认**）→ 该 SDK **保持 pending**
 *   （登出 ≠ 永久拒绝，用户稍后登录仍会初始化）；
 * - `on_condition_timeout = init_anyway` → 该 SDK **直接初始化**（跳过 trigger 检查）。
 *
 * ## ⚠️ v1 的已知简化（core-abi.md §5.3 末段）
 *
 * 宿主 **无法区分**「用户登出」与「等待超时」——两者都是 `logged_out`。
 * 这与 `init_anyway` 的语义一致（「即使登录永远不发生也初始化」），因此可以接受；
 * 将来若要区分，必须给 `RoState` 加字段并升 `core_abi_version`。
 *
 * @property downstream 下游（一般是编排器；用 SAM lambda 注入，**不需要改编排器**）。
 * @property clock 双时钟（`com.ro.core.telemetry.RoClock`）；条件超时计时 **必须** 提供。
 * @property conditionTimeoutMs 等待登录态的超时（毫秒）；`0` = 不等待（不计时）。
 * @property loginGatedSdkIds 声明了 `requires: [login]` 的 SDK（超时上报用）。
 * @property telemetry 遥测客户端（可为空 = 不上报）。
 */
class RoLoginCoordinator(
    private val downstream: LoginStateSink,
    private val clock: RoClock? = null,
    private val conditionTimeoutMs: Int = 0,
    private val loginGatedSdkIds: IntArray = intArrayOf(),
    private val telemetry: TelemetryClient? = null,
) : RoLoginSource {

    /**
     * 当前登录态（**只有三值**，不含任何用户标识）。
     *
     * 宿主持有（core-abi.md §5.0 的 `state.login_state` 由宿主维护）。
     */
    @Volatile
    var state: Int = RoLoginState.UNKNOWN
        private set

    /** 「开始等待登录态」的时刻（单调毫秒）；`-1` = 当前不在等待。 */
    private var waitingSinceMs: Long = -1L

    /**
     * 登录态变化（来源方 push）。
     *
     * @param state 原始状态；非法值按 `unknown` 处理。
     */
    override fun onLoginChanged(state: Int) {
        val normalized = normalize(state)
        this.state = normalized
        if (normalized == RoLoginState.UNKNOWN) {
            // 还在等：开始（或继续）计时。
            // ⚠️ 重复上报 **不能** 重置计时，否则「一直报 unknown」会让超时永远不到。
            if (waitingSinceMs < 0L) waitingSinceMs = nowMs()
        } else {
            waitingSinceMs = -1L
        }
        downstream.onLoginChanged(normalized)
        checkTimeout()
    }

    /**
     * 宿主定时调用：检查「等待登录态」是否已超时。
     *
     * 没有它，等待超时就永远不会被发现（Core 不读时钟，见 core-abi.md §1）。
     */
    fun tick() {
        checkTimeout()
    }

    /**
     * 当前是否仍在等待登录态。
     */
    val isWaiting: Boolean get() = state == RoLoginState.UNKNOWN

    // ------------------------------------------------------------------ 内部

    private fun checkTimeout() {
        if (conditionTimeoutMs <= 0) return
        if (state != RoLoginState.UNKNOWN) return
        val since = waitingSinceMs
        if (since < 0L) {
            // 第一次检查：从现在开始计时。
            waitingSinceMs = nowMs()
            return
        }
        if (nowMs() - since < conditionTimeoutMs) return

        // 超时 → 宿主用 logged_out 表达「等不到了」（core-abi.md §5.3）。
        state = RoLoginState.LOGGED_OUT
        waitingSinceMs = -1L
        downstream.onLoginChanged(RoLoginState.LOGGED_OUT)
        reportLoginPending()
    }

    /**
     * 上报「等登录等不到」。
     *
     * `login_pending(3)` 是 **宿主产出** 的 reason（core-abi.md §5.4），
     * 因此这条事件由宿主发，Core 不发。
     *
     * 负载里 **只有枚举值**（`reason = login_pending`），
     * **没有 user id / token / 邮箱**——RO 不持有用户标识。
     */
    private fun reportLoginPending() {
        val client = telemetry ?: return
        for (sdkId in loginGatedSdkIds) {
            client.sdkInitSkipped(sdkId, RoReason.LOGIN_PENDING)
        }
    }

    private fun nowMs(): Long = clock?.monoMs() ?: 0L

    companion object {
        /**
         * 归一化：只认三个合法值，其余 → `unknown`。
         */
        fun normalize(state: Int): Int = when (state) {
            RoLoginState.LOGGED_IN -> RoLoginState.LOGGED_IN
            RoLoginState.LOGGED_OUT -> RoLoginState.LOGGED_OUT
            else -> RoLoginState.UNKNOWN
        }
    }
}
