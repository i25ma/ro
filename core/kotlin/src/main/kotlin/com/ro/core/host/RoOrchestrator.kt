package com.ro.core.host

import com.ro.core.RoActionType
import com.ro.core.RoActionBuffer
import com.ro.core.RoConsentState
import com.ro.core.RoCore
import com.ro.core.RoEvent
import com.ro.core.RoLoginState
import com.ro.core.RoPlan
import com.ro.core.RoSdkEntry
import com.ro.core.RoState
import com.ro.core.telemetry.RoClock
import com.ro.core.telemetry.TelemetryClient
import com.ro.core.telemetry.VariantProvider

/**
 * **宿主门面** —— 游戏唯一需要调用的类（主计划 T1.5 / T1.7）。
 *
 * ## 它负责什么
 *
 * 1. 持有 [RoState]（`triggered_mask` / `executed_mask` / `skipped_mask`）；
 * 2. 把宿主事件翻译成 Core 调用（core-abi.md §5.2）：
 *    - **调用 Core 之前**把 `bit(event)` 置入 `state.triggered_mask`；
 *    - 收到 `ACTION_INIT_SDK` 后把 `bit(sdk_id)` 置入 `state.executed_mask`；
 *    - 收到 `ACTION_SKIP_SDK` 后把 `bit(sdk_id)` 置入 `state.skipped_mask`；
 * 3. 把 Core 产出的动作交给 [HostExecutor] 执行。
 *
 * ## fail-safe 降级
 *
 * `plan == null`（例如 `plan.bin` 的版本不匹配、hash 对不上）→ 本类 **什么都不做**，
 * 由游戏走「全部手动初始化」的老路径。**绝不崩溃、绝不部分加载**。
 *
 * @property plan 逻辑计划；`null` = 已降级为「全部手动初始化」。
 * @property adapterIds 每个 entry 的 `adapter_id`（下标与 `plan.entries` 一一对应）。
 * @property executor 动作执行器。
 * @property telemetry 遥测客户端（可为空 = 不上报）。
 * @property clock 双时钟（**必须**与遥测子系统用的是同一个实例）。
 * @property consentRequester 平台侧的「请求同意」钩子（Android CMP / iOS ATT）。
 */
class RoOrchestrator(
    private val plan: RoPlan?,
    private val adapterIds: IntArray,
    private val executor: HostExecutor,
    private val telemetry: TelemetryClient? = null,
    private val clock: RoClock,
    private val consentRequester: (() -> Unit)? = null,
) {

    /** 当前状态（宿主持有，Core 只读）。 */
    private var state: RoState = RoState()

    /** 复用的动作缓冲（Core 的零分配输出通道）。 */
    private val actionBuffer = RoActionBuffer(RoCore.MAX_ENTRIES)

    /** `sdk_id → entries 下标`（宿主自己建表，避免每次遍历）。 */
    private val entryIndexBySdkId: Map<Int, Int> = buildMap {
        val entries = plan?.entries ?: return@buildMap
        for (i in entries.indices) put(entries[i].sdkId, i)
    }

    /** 是否已降级为「全部手动初始化」。 */
    val isDegraded: Boolean get() = plan == null

    /** 当前状态快照（只读）。 */
    fun currentState(): RoState = state

    // ------------------------------------------------------------------ 触发源

    /** 首帧渲染完成（Android: Choreographer / iOS: CADisplayLink）。 */
    fun onFirstFrame() = dispatch(RoEvent.FIRST_FRAME)

    /** 主机空闲。 */
    fun onIdle() = dispatch(RoEvent.IDLE)

    /** 业务手动触发。 */
    fun onManual() = dispatch(RoEvent.MANUAL)

    /**
     * 同意状态变化（`state.consent_state` 已更新）。
     *
     * ## 门闩回升（core-abi.md §5.2.1 / spec/gate-semantics.md §6）
     *
     * 同意状态从「不可初始化」（unknown / denied）迁移到 `granted` 时，
     * **必须清空整个 `skipped_mask`**。
     *
     * 不清空的后果：`skipped_mask` 是幂等的（core-abi.md §5.1 第 b2 步），
     * 「用户先拒绝 → 后同意」的那个 SDK 在本会话内**永远不会被初始化**——
     * 「用户在设置里改选后热生效（无需重启）」这条验收标准直接落空。
     *
     * 为什么清空**整个**掩码：掩码里只可能有「同意门闩直接跳过」（reason 1/2）
     * 和「连带跳过」（reason 7）两类位，两者都因同意回升而失效；
     * `enabled: false` 的 SDK 根本不产生 skip 动作，不会在掩码里留下位。
     * 详见 core-abi.md §5.2.1。
     *
     * `executed_mask` **不受影响**——已初始化过的 SDK 仍不会二次初始化。
     */
    fun onConsentChanged(consentState: Int) {
        val wasBlocked = state.consentState != RoConsentState.GRANTED
        state = state.copy(consentState = consentState)
        if (wasBlocked && consentState == RoConsentState.GRANTED) {
            state = state.copy(skippedMask = 0L)
        }
        telemetry?.consentState(consentState, plan?.consentMode ?: 0)
        dispatch(RoEvent.CONSENT_CHANGED)
    }

    /** 登录态变化（`state.login_state` 已更新）。 */
    fun onLoginChanged(loginState: Int) {
        state = state.copy(loginState = loginState)
        dispatch(RoEvent.LOGIN_CHANGED)
    }

    /**
     * 设置同意状态（Android CMP 集成的便捷入口，等价于 [onConsentChanged]）。
     */
    fun setConsent(consentState: Int) = onConsentChanged(consentState)

    /**
     * 请求用户同意。
     *
     * 平台侧（Android CMP / iOS ATT）拿到结果后回调 [onConsentChanged]。
     * 未安装钩子时 **什么都不做**（不崩溃）。
     */
    fun requestConsent() {
        consentRequester?.invoke()
    }

    /**
     * 注入实验变体回调（telemetry-spec.md §8.2）。
     *
     * **只读、可选、惰性、绝不缓存**——RO 不做分桶，只消费客户给的结果。
     */
    fun setVariantProvider(provider: VariantProvider?) {
        telemetry?.variantProvider = provider
    }

    // ------------------------------------------------------ 会话生命周期

    /**
     * **会话开始** —— 宿主门面的会话生命周期入口（遥测规范 §3.2.1 / 主计划 T1.5）。
     *
     * 宿主在**注入会话上下文之后**调用一次即可。
     *
     * **不调用也可以**：遥测子系统会在「本会话第一条其它事件产生前」**自动补发**
     * `ro.session.start`（规范 §3.2.1）—— 两条路径**只会产生一条**。
     * 显式调用的价值是：宿主能**当场知道会话声明有没有产出成功**
     * （没注入会话上下文时它产不出来 —— `platform` / `app_version` 是必填），
     * 于是「宿主漏配了会话上下文」这件事**当场暴露**，而不是等到服务端说数据不对。
     *
     * @return 是否真的产出了 `ro.session.start`。
     */
    fun beginSession(): Boolean = telemetry?.sessionStart() != null

    /**
     * **会话结束** —— 宿主门面的会话生命周期入口（遥测规范 §3.2.2）。
     *
     * **顺序不能反**：
     *  1. 先把本次会话的其它事件发出去；
     *  2. 再判 `partial` —— 「有事件未能补报」这个结论**只有在试发之后**才知道；
     *  3. 最后发 `ro.session.end`，并把它送出去。
     *
     * @return 是否真的产出了 `ro.session.end`。
     */
    fun endSession(): Boolean {
        val t = telemetry ?: return false
        // ① 先结清其余事件（会话末 flush，P2 一起发）
        t.flush(force = true)
        // ② 此刻才能判断「有事件未能补报」
        val incomplete = t.isSessionDataIncomplete()
        // ③ 再发会话结束事件（口径见规范 §3.2.3）
        val event = t.sessionEnd(
            totalInitMs = executor.totalInitMs,
            sdkCount = executor.succeededInitCount,
            deferredCount = pendingSdkCount(),
            partial = incomplete,
        ) ?: return false
        // ④ 把它送出去
        t.flush(force = true)
        return true
    }

    /**
     * 本次会话结束时**从未被调度**的 enabled SDK 数量（规范 §3.2.3 的 `deferred_count`）。
     *
     * **被跳过的不算**：跳过是**已决策**（同意被拒 / 连带 / 熔断），
     * 有 `ro.sdk.init.skipped` 事件可查；
     * `deferred` 说的是「**本会话没轮到**」—— 这才是客户想知道「还有多少没跑起来」的答案。
     */
    private fun pendingSdkCount(): Int {
        val p = plan ?: return 0
        var n = 0
        for (e in p.entries) {
            if (!e.isEnabled) continue
            if (state.isExecuted(e.sdkId)) continue
            if (state.isSkipped(e.sdkId)) continue
            n++
        }
        return n
    }

    // ------------------------------------------------------------------ 内部

    private fun dispatch(event: Int) {
        val plan = plan ?: return // fail-safe 降级：全部手动初始化
        // 宿主职责（core-abi.md §5.2）：调用 Core **之前**把 bit(event) 置入 triggered_mask。
        state = state.copy(triggeredMask = state.triggeredMask or (1 shl event))

        val ok = RoCore.onEventInto(plan, event, clock.monoMs(), state, actionBuffer)
        if (!ok) return

        for (i in 0 until actionBuffer.size) {
            val action = actionBuffer.actionAt(i)
            val sdkId = actionBuffer.sdkIdAt(i)
            val reason = actionBuffer.reasonAt(i)
            when (action) {
                RoActionType.INIT_SDK -> {
                    state = state.copy(executedMask = state.executedMask or (1L shl sdkId))
                    val entry = entryOf(plan, sdkId) ?: continue
                    executor.executeInit(entry, adapterIdOf(sdkId))
                }
                RoActionType.SKIP_SDK -> {
                    state = state.copy(skippedMask = state.skippedMask or (1L shl sdkId))
                    telemetry?.sdkInitSkipped(sdkId, reason, state.consentState)
                }
                else -> Unit // Core 只产出 init / skip 两种动作
            }
        }
    }

    private fun entryOf(plan: RoPlan, sdkId: Int): RoSdkEntry? {
        val index = entryIndexBySdkId[sdkId] ?: return null
        return plan.entries.getOrNull(index)
    }

    private fun adapterIdOf(sdkId: Int): Int {
        val index = entryIndexBySdkId[sdkId] ?: return 0
        return adapterIds.getOrNull(index) ?: 0
    }

    companion object {
        /** 同意状态的便捷常量（与 `RoConsentState` 一致）。 */
        const val CONSENT_UNKNOWN: Int = RoConsentState.UNKNOWN
        const val CONSENT_GRANTED: Int = RoConsentState.GRANTED
        const val CONSENT_DENIED: Int = RoConsentState.DENIED

        /** 登录状态的便捷常量（与 `RoLoginState` 一致）。 */
        const val LOGIN_UNKNOWN: Int = RoLoginState.UNKNOWN
        const val LOGIN_LOGGED_IN: Int = RoLoginState.LOGGED_IN
        const val LOGIN_LOGGED_OUT: Int = RoLoginState.LOGGED_OUT
    }
}
