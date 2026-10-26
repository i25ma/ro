package com.ro.core.trigger

import com.ro.core.RoConsentState
import com.ro.core.RoEvent
import com.ro.core.RoLoginState
import com.ro.core.RoTrigger
import com.ro.core.host.RoOrchestrator
import java.util.concurrent.Executor

/**
 * **触发源**（主计划 T1.7）—— 把平台的「时机信号」翻译成 Core 事件。
 *
 * ## 为什么要抽象一层
 *
 * Core 只认 **4 个 trigger**（`consent` / `firstFrame` / `idle` / `manual`，
 * 见 `spec/core-abi.md` §4.1），但**平台侧的信号千差万别**：
 *
 * | Core trigger | 平台实现 | 难点 |
 * |---|---|---|
 * | `firstFrame` | Android `Choreographer` / iOS `CADisplayLink` | 必须 **渲染完成之后** 才能触发；只能触发 **一次** |
 * | `idle` | 主线程空闲回调 / `IdleHandler` | **不许占用主线程** |
 * | `consent` | Android CMP / iOS ATT | 还要处理「门闩回升」（见 `gate-semantics.md` §6） |
 * | `manual` | 业务代码 | 无 |
 *
 * 本包把这四件事 **各自收进一个小类**，并把「平台 API」挡在接口后面，
 * 因此本模块 **不需要 Android SDK / Xcode** 就能编译与单测
 * （与 `ro/adapters/adapter-api` 用 `RoContext.appContext: Any?` 的手法一致）。
 *
 * ## 与 Core 的关系
 *
 * 触发源 **不碰调度算法**：它只负责「把事件交给编排器」，
 * 由编排器负责把 `bit(event)` 置入 `state.triggered_mask`（core-abi.md §5.2）。
 */
interface TriggerSource {

    /** 该触发源对应的 Core trigger 值（`RoTrigger.*`）。 */
    val trigger: Int

    /**
     * 摘掉下游（停止派发）。
     *
     * `firstFrame` 的闩锁 **不可撤销**（首帧只发生一次）；
     * 其它触发源摘掉后不再派发。
     */
    fun detach()
}

/**
 * **触发事件的下游**（由编排器或测试替身实现）。
 *
 * 默认实现把「同意 / 登录态变化」当作一次普通事件派发；
 * [OrchestratorTriggerSink] 会把它们转成编排器的专用入口。
 */
interface TriggerSink {

    /** 派发一个 Core 事件（`RoEvent.*`）。 */
    fun onTrigger(event: Int)

    /**
     * 同意状态变化。
     *
     * 宿主必须 **同时** 更新 `state.consent_state` 并派发 `CONSENT_CHANGED`
     * （core-abi.md §5.2）。
     */
    fun onConsentChanged(consentState: Int) {
        onTrigger(RoEvent.CONSENT_CHANGED)
    }

    /**
     * 登录态变化。
     *
     * 宿主必须 **同时** 更新 `state.login_state` 并派发 `LOGIN_CHANGED`。
     */
    fun onLoginChanged(loginState: Int) {
        onTrigger(RoEvent.LOGIN_CHANGED)
    }
}

/**
 * **编排器适配器** —— 把 [TriggerSink] 的通用事件转成编排器的专用入口。
 *
 * 这样触发源包 **不认识** 编排器的具体方法名，编排器也 **不认识** 触发源，
 * 两边只通过事件号耦合。
 *
 * @property orchestrator 宿主编排器。
 */
class OrchestratorTriggerSink(private val orchestrator: RoOrchestrator) : TriggerSink {

    override fun onTrigger(event: Int) {
        when (event) {
            RoEvent.FIRST_FRAME -> orchestrator.onFirstFrame()
            RoEvent.IDLE -> orchestrator.onIdle()
            RoEvent.MANUAL -> orchestrator.onManual()
            RoEvent.CONSENT_CHANGED -> orchestrator.onConsentChanged(consentState)
            RoEvent.LOGIN_CHANGED -> orchestrator.onLoginChanged(loginState)
            else -> Unit // 未知事件：忽略（绝不崩溃）
        }
    }

    override fun onConsentChanged(consentState: Int) {
        this.consentState = consentState
        orchestrator.onConsentChanged(consentState)
    }

    override fun onLoginChanged(loginState: Int) {
        this.loginState = loginState
        orchestrator.onLoginChanged(loginState)
    }

    /** 最近一次已知的同意状态（供 [onTrigger] 派发 `CONSENT_CHANGED` 时使用）。 */
    var consentState: Int = RoConsentState.UNKNOWN

    /** 最近一次已知的登录态（供 [onTrigger] 派发 `LOGIN_CHANGED` 时使用）。 */
    var loginState: Int = RoLoginState.UNKNOWN
}

/**
 * **触发源门面** —— 一次装配四个来源（主计划 T1.7 的宿主入口）。
 *
 * 典型用法：
 *
 * ```kotlin
 * val triggers = RoTriggers(OrchestratorTriggerSink(orchestrator))
 * triggers.attachFirstFrameHook(androidChoreographerHook)  // 首帧渲染完成
 * triggers.onConsentChanged(RoConsentState.GRANTED)        // CMP / ATT 回调
 * triggers.onIdle()                                        // 主机空闲
 * triggers.onManual()                                      // 业务手动触发
 * ```
 *
 * @property sink 事件下游。
 * @property manual 手动触发源。
 * @property idle 空闲触发源（**在工作线程派发**）。
 * @property consent 同意触发源。
 * @property firstFrame 首帧触发源（**闩锁一次**）。
 */
class RoTriggers(
    private val sink: TriggerSink,
    idleWorker: Executor? = null,
) {

    /** 手动触发源。 */
    val manual: ManualTriggerSource = ManualTriggerSource(sink)

    /** 空闲触发源。 */
    val idle: IdleTriggerSource = IdleTriggerSource(sink, idleWorker)

    /** 同意触发源。 */
    val consent: ConsentTriggerSource = ConsentTriggerSource(sink)

    /** 首帧触发源。 */
    val firstFrame: FirstFrameTriggerSource = FirstFrameTriggerSource(sink)

    /** 业务手动触发。 */
    fun onManual() = manual.fire()

    /** 主机空闲（**内部转投工作线程**）。 */
    fun onIdle() = idle.notifyIdle()

    /** 同意状态变化。 */
    fun onConsentChanged(consentState: Int) = consent.onConsentChanged(consentState)

    /** 首帧渲染完成（帧时间戳单位：纳秒）。 */
    fun onFirstFrameRendered(frameTimeNanos: Long) = firstFrame.onFrameRendered(frameTimeNanos)

    /** 挂上平台的首帧钩子。 */
    fun attachFirstFrameHook(hook: FirstFrameHook) = firstFrame.attachHook(hook)

    /** 释放资源（关闭自建的工作线程）。 */
    fun close() {
        idle.close()
        firstFrame.detach()
    }
}
