package com.ro.core.host

import com.ro.core.RoActionType
import com.ro.core.RoActionBuffer
import com.ro.core.RoConsentMode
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
 *    - 宿主**否决**了 `ACTION_INIT_SDK`（适配器**根本没被调用**：预算耗尽 / 熔断 /
 *      禁用 / 适配器未注册）→ 把那一位**从 `executed_mask` 撤回**、改记
 *      `state.skipped_mask`（**§5.2.2**）；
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

    /**
     * 宿主级同意**业务态**（`RoHostConsentState`）——Core 侧测不出「撤回」，
     * 那是宿主的账（`spec/gate-semantics.md` §7）。
     *
     * 它决定两件事：遥测 `state` 字段报什么、skip 事件的 `consent_state` 报什么。
     */
    private var consentBusiness: RoHostConsentState = RoHostConsentState.UNKNOWN

    /**
     * 「等待同意表态」的计时器（`spec/gate-semantics.md` §5.5）。
     *
     * 超时上限来自计划的 `consent.timeoutMs`；`0` = **不计时**。
     */
    private val consentWait = RoConsentWait(plan?.consentTimeoutMs ?: 0)

    /**
     * 计划里是否存在**启用的**、声明了 `requires: [consent]` 的 SDK。
     *
     * 没有它就**不值得等**：没有 SDK 需要同意 → 同意来不来都无所谓 → 不计时。
     * `enabled: false` 的 SDK 根本不进编排（core-abi.md §5.1 的 a 步），同样不值得等。
     */
    private val hasConsentGatedSdk: Boolean =
        plan?.entries?.any { it.requiresConsent != 0 && it.isEnabled } == true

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
     * 为什么清空**整个**掩码：掩码里可能有「同意门闩直接跳过」（reason 1/2）、
     * 「连带跳过」（reason 7）与「宿主否决」（§5.2.2：预算耗尽 / 熔断打开 /
     * 禁用闸门命中 / 适配器未注册）几类位。前两类因同意回升而失效；
     * 第三类多半**不变**（预算与熔断状态不会因为用户改了同意而恢复），
     * 但清掉它也**无害**——宿主会**再否决一次**，结果与原来一样；
     * `enabled: false` 的 SDK 根本不产生 skip 动作，不会在掩码里留下位。
     * 详见 core-abi.md §5.2.1。
     *
     * `executed_mask` **不受影响**——已初始化过的 SDK 仍不会二次初始化。
     *
     * ⚠️ **「拒绝」与「撤回」不是一回事**：本入口只表达 Core 的三值，
     *    它**无法**表达 revoked —— 撤回要走 [onConsentRevoked]。
     */
    fun onConsentChanged(consentState: Int) {
        val wasBlocked = state.consentState != RoConsentState.GRANTED
        state = state.copy(consentState = consentState)
        consentBusiness = RoHostConsentState.fromCoreValue(consentState)
        // 同意已经有答案 → 等待结束（§5.5）：此后不再计时，也不会再报「超时」。
        // ⚠️ 报 `unknown` **不算**答案 —— 那正是「还在等」的意思。
        if (consentBusiness != RoHostConsentState.UNKNOWN) consentWait.settle()
        if (wasBlocked && consentState == RoConsentState.GRANTED) {
            state = state.copy(skippedMask = 0L)
        }
        telemetry?.consentState(
            consentState,
            plan?.consentMode ?: 0,
            businessState = consentBusiness.telemetryName,
        )
        dispatch(RoEvent.CONSENT_CHANGED)
    }

    /**
     * **用户撤回同意**（`spec/gate-semantics.md` §2.1 的 revoked · §5.4 · 不变量 G-7 / G-8）。
     *
     * ## 它与「拒绝」差在哪
     * ---------------------
     * | | 拒绝（denied） | **撤回（revoked）** |
     * |---|---|---|
     * | Core 输入 | `denied(2)` | `denied(2)`（**同义**，§2.3） |
     * | Core 动作 | skip，reason 1 | skip，reason 1（**一样**） |
     * | 遥测 `state` | `denied` | **`revoked`**（G-7） |
     * | 已初始化的 SDK | 没什么可停的（本来就没初始化） | **要停**（G-8：收到 `onConsentDenied()`） |
     * | 门闩回升 | 有（之后同意 → 清 `skipped_mask`） | **没有**（撤回不是同意） |
     *
     * ## 动作顺序（为什么是这个顺序）
     * --------------------------------
     * 1. 先把业务态记成 `revoked`、Core 值置 `denied(2)`；
     * 2. 再上报遥测 `ro.consent.state`（`state=revoked`）；
     * 3. 再**停用已初始化的 SDK**（G-8）；
     * 4. 最后才派发 `CONSENT_CHANGED` → Core 重新评估 → 未初始化的 SDK 被 skip，
     *    这些 skip 事件的 `consent_state` 字段带 **`revoked`**。
     *
     * 顺序反了会怎样：先派发再记业务态 → skip 事件会带成 `denied`（G-7 的后半段落空），
     * 而且「已初始化」这件事还没发生 → G-8 的通知也发不出去。
     */
    fun onConsentRevoked() {
        consentBusiness = RoHostConsentState.REVOKED
        state = state.copy(consentState = RoHostConsentState.REVOKED.coreValue)
        // 撤回也是答案 → 等待结束（§5.5）。
        consentWait.settle()
        telemetry?.consentState(
            RoHostConsentState.REVOKED.coreValue,
            plan?.consentMode ?: 0,
            businessState = RoHostConsentState.REVOKED.telemetryName,
        )
        // G-8：撤回 → **停用已初始化的 SDK**（适配器只做转发，见 §5.4 第 3 条）。
        executor.notifyConsentDenied()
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
     * **推进同意等待计时**（`spec/gate-semantics.md` §5.5）。
     *
     * ## 为什么需要宿主来调
     *
     * Core 不读时钟（core-abi.md §1），而「宿主从什么时候开始等同意」只有宿主知道
     * → 超时只能由宿主发现。
     *
     * **不调用也能工作**：每次派发事件（首帧 / 空闲 / 手动 / 同意变化）都会顺带检查一次。
     * 但宿主若在等待期间**不再派发任何事件**，就永远发现不了超时 →
     * 想及时上报，就得定期调它（与 `RoLoginCoordinator.tick()` 同一个道理）。
     */
    fun tick() {
        consentWaitTick()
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

    /**
     * 同意等待的计时推进（`spec/gate-semantics.md` §5.5）。
     *
     * - **什么时候开始等**：第一次派发事件时，且计划里真的有**启用的**
     *   `requires: [consent]` 的 SDK，且同意态仍是 `unknown`。
     *   同意早就有了答案 → 没有「等」这回事 → 不计时、不报超时。
     * - **超时了怎么办**：上报**一条** `ro.consent.state`
     *   （`state=unknown` / `source=<att|cmp|manual>` / `reason=consent_unknown`）。
     *   **不改** Core 的同意值、**不碰** `skipped_mask`、**不**重新派发 ——
     *   超时前后的 Core 判定输入完全一样（理由见 [RoConsentWait]）。
     */
    private fun consentWaitTick() {
        if (consentWait.timeoutMs <= 0) return
        if (consentBusiness != RoHostConsentState.UNKNOWN) return
        val now = clock.monoMs()
        if (!consentWait.isWaiting) {
            if (!hasConsentGatedSdk) return
            consentWait.begin(now)
            return
        }
        if (consentWait.poll(now)) {
            telemetry?.consentState(
                RoConsentState.UNKNOWN,
                plan?.consentMode ?: RoConsentMode.ATT,
                reason = "consent_unknown",
                businessState = RoHostConsentState.UNKNOWN.telemetryName,
            )
        }
    }

    private fun dispatch(event: Int) {
        val plan = plan ?: return // fail-safe 降级：全部手动初始化
        // 同意等待的计时（§5.5）：每次派发都顺带检查一次超时。
        consentWaitTick()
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
                    // ⚠️ 先置 executed_mask，再执行 —— 否则适配器 init 里同步再触发事件会重复初始化。
                    //    否决了再**撤回**（core-abi.md §5.2.2）：适配器**没被调用** ⇒ 这一位归 skipped_mask。
                    state = state.copy(executedMask = state.executedMask or (1L shl sdkId))
                    val entry = entryOf(plan, sdkId)
                    if (entry == null) {
                        // 计划里没有这条 entry（防御性路径）：适配器根本没被调用 → 改记 skipped。
                        markSkipped(sdkId)
                        continue
                    }
                    val outcome = executor.executeInit(entry, adapterIdOf(sdkId))
                    if (!outcome.adapterInvoked) {
                        // 宿主否决了这次初始化（预算耗尽 / 熔断 / 禁用 / 适配器未注册）→
                        // 这一位不能留在 executed_mask 里（否则依赖方会被误判成「已就绪」）。
                        markSkipped(sdkId)
                    }
                }
                RoActionType.SKIP_SDK -> {
                    state = state.copy(skippedMask = state.skippedMask or (1L shl sdkId))
                    telemetry?.sdkInitSkipped(
                        sdkId,
                        reason,
                        state.consentState,
                        businessState = consentBusiness.telemetryName,
                    )
                }
                else -> Unit // Core 只产出 init / skip 两种动作
            }
        }
    }

    private fun entryOf(plan: RoPlan, sdkId: Int): RoSdkEntry? {
        val index = entryIndexBySdkId[sdkId] ?: return null
        return plan.entries.getOrNull(index)
    }

    /**
     * 把 `sdk_id` 的位**从 `executed_mask` 撤回**，并置入 `skipped_mask`。
     *
     * 宿主**否决**了一次初始化（适配器**根本没被调用**：预算耗尽 / 熔断打开 /
     * 禁用闸门命中 / 适配器未注册）时调用 —— core-abi.md §5.2.2。
     *
     * ## 为什么必须**撤回**，而不是「只置 skipped」
     *
     * `executed_mask` 的语义是「**已执行过**」（幂等去重）。
     * 留着它 → Core 第 d 步把「被依赖方已就绪」当成事实 → **依赖方照常初始化**，
     * 而被依赖方其实压根没起来。
     * 冻结向量 `v035_budget_exhausted_by_host` 写的就是另一条：
     * 宿主把 sdk 0 标记为 skipped → 依赖方 sdk 1 被 `depend_blocked(7)` 连带跳过。
     *
     * ## 为什么撤回之后**不会**被再初始化一次
     *
     * 撤回后这一位落在 `skipped_mask` 里，而 Core 第 b2 步对 `skipped_mask`
     * 同样幂等 → 后续事件**不会**再产出这个 SDK 的 `init`。
     */
    private fun markSkipped(sdkId: Int) {
        val bit = 1L shl sdkId
        state = state.copy(
            executedMask = state.executedMask and bit.inv(),
            skippedMask = state.skippedMask or bit,
        )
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
