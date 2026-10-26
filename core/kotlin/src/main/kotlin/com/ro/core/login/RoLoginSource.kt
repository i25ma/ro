package com.ro.core.login

import com.ro.core.RoLoginState

/**
 * **登录态来源**（主计划 T3.9）—— push 型契约。
 *
 * ## RO 只「消费」登录态，不「生产」登录态
 *
 * 登录态来自 **客户自己的账号系统**（自研账号 / 托管认证服务 / 第三方 SDK）。
 * RO **不拉账号、不管认证、不存凭据**，只接收一个 **三值状态**：
 *
 * | 值 | 含义 |
 * |---|---|
 * | `unknown(0)` | 还在等（不知道） |
 * | `logged_in(1)` | 已登录 |
 * | `logged_out(2)` | 已登出（宿主给出的「等不到了」信号） |
 *
 * ## ⚠️ RO **不携带任何用户标识**
 *
 * 本接口的入参只有 `Int`——**没有 user id、没有它的哈希、没有 token、没有邮箱**。
 * 这不只是「不主动上报」，而是 **API 层面就传不进来**：
 * 想传也传不了，因此不存在「某天不小心把 id 塞进遥测」的可能。
 *
 * 遥测侧同样如此：登录相关的遥测负载里只有 **枚举状态**（见
 * `RoLoginCoordinator.reportLoginPending`）。
 */
interface RoLoginSource {

    /**
     * 登录态变化（push）。
     *
     * @param state `RoLoginState` 的三个值之一；**其它值一律按 `unknown` 处理**。
     */
    fun onLoginChanged(state: Int)
}

/**
 * **登录态的下游**（谁消费登录态）。
 *
 * `RoOrchestrator` 天然满足这个形状（它有 `onLoginChanged(state: Int)`），
 * 因此 **不需要写适配器**，也不需要改编排器的任何现有 API。
 */
fun interface LoginStateSink {

    /** 登录态变化（`RoLoginState` 的三个值之一）。 */
    fun onLoginChanged(state: Int)
}

/**
 * **token 存在性探针**（客户实现）。
 *
 * 客户回答「**现在有没有会话凭据**」，**只回答有/无**：
 *
 * - ✅ 凭据 **在客户那边**（RO 永远看不到内容）；
 * - ❌ RO 不要求、不接收、不存储凭据本身。
 */
interface TokenPresenceProbe {

    /** 当前是否有会话凭据（`true` = 有）。 */
    fun hasSessionToken(): Boolean
}

/**
 * **登录态提供者**（客户实现）。
 *
 * 宿主轮询型来源用它问「当前登录态是什么」。
 */
interface LoginStateProvider {

    /** 当前登录态（`RoLoginState` 的三个值之一）。 */
    fun currentLoginState(): Int
}

/**
 * **来源形态 1：客户账号系统回调**。
 *
 * 客户在自己的账号系统里拿到登录态后，直接调 [onLoginChanged] 即可：
 *
 * ```kotlin
 * val source = CallbackLoginSource(coordinator)
 * // 客户的账号系统回调里：
 * source.onLoginChanged(RoLoginState.LOGGED_IN)
 * ```
 *
 * @property downstream 下游（一般是 [RoLoginCoordinator]）。
 */
class CallbackLoginSource(private val downstream: RoLoginSource) : RoLoginSource {

    override fun onLoginChanged(state: Int) {
        downstream.onLoginChanged(state)
    }
}

/**
 * **来源形态 2：token 存在性观察者**。
 *
 * 客户实现 [TokenPresenceProbe]（只回答有/无），在凭据变化时调 [refresh]：
 *
 * ```kotlin
 * val source = TokenPresenceLoginSource(coordinator, object : TokenPresenceProbe {
 *     override fun hasSessionToken(): Boolean = myAccount.hasSession()
 * })
 * source.refresh()   // 凭据变化时调一次
 * ```
 *
 * RO **只问「有/无」**，不接触凭据内容。
 *
 * @property downstream 下游（一般是 [RoLoginCoordinator]）。
 * @property probe 客户提供的探针。
 */
class TokenPresenceLoginSource(
    private val downstream: RoLoginSource,
    private val probe: TokenPresenceProbe,
) {

    /**
     * 重新问一次探针，并把结论推给下游。
     *
     * 「有」→ `logged_in`；「无」→ `logged_out`。
     */
    fun refresh() {
        val state = if (probe.hasSessionToken()) RoLoginState.LOGGED_IN else RoLoginState.LOGGED_OUT
        downstream.onLoginChanged(state)
    }
}

/**
 * **来源形态 3：宿主轮询**。
 *
 * 客户实现 [LoginStateProvider]，宿主在自己的定时器里调 [poll]：
 *
 * ```kotlin
 * val source = PolledLoginSource(coordinator, object : LoginStateProvider {
 *     override fun currentLoginState(): Int =
 *         if (myAccount.isSignedIn) RoLoginState.LOGGED_IN else RoLoginState.LOGGED_OUT
 * })
 * source.poll()   // 定时器里调
 * ```
 *
 * @property downstream 下游（一般是 [RoLoginCoordinator]）。
 * @property provider 客户提供的状态提供者。
 */
class PolledLoginSource(
    private val downstream: RoLoginSource,
    private val provider: LoginStateProvider,
) {

    /** 问一次提供者，并把结果推给下游。 */
    fun poll() {
        downstream.onLoginChanged(provider.currentLoginState())
    }
}
