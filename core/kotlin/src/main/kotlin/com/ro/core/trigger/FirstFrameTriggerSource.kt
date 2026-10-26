package com.ro.core.trigger

import com.ro.core.RoEvent
import com.ro.core.RoTrigger
import java.util.concurrent.atomic.AtomicBoolean

/**
 * **首帧钩子**（平台侧实现）。
 *
 * 平台的「首帧」信号长这样：
 *
 * | 平台 | 原生 API | 回调参数 |
 * |---|---|---|
 * | Android | `Choreographer.getInstance().postFrameCallback { ... }` | `frameTimeNanos` |
 * | iOS | `CADisplayLink` 的首次回调 | `timestamp` |
 *
 * ## 为什么是接口
 *
 * 本模块 **不依赖 Android SDK / Xcode**（同 `ro/adapters/adapter-api` 的
 * `RoContext.appContext: Any?` 手法），因此：
 *
 * - **本模块** 只声明 [FirstFrameHook] 契约；
 * - **宿主工程**（Android / iOS 模块）写 3 行胶水把它接上。
 *
 * 胶水示例（写在客户的 Android 模块里，不在本仓）：
 *
 * ```kotlin
 * class AndroidChoreographerHook(
 *     private val choreographer: android.view.Choreographer,
 * ) : FirstFrameHook {
 *     override fun postFirstFrameCallback(onFrame: (Long) -> Unit) {
 *         choreographer.postFrameCallback { nanos -> onFrame(nanos) }
 *     }
 * }
 * ```
 */
interface FirstFrameHook {

    /**
     * 注册「下一帧渲染完成」的回调。
     *
     * @param onFrame 帧时间戳（**纳秒**，平台原样传入）。
     */
    fun postFirstFrameCallback(onFrame: (frameTimeNanos: Long) -> Unit)
}

/**
 * **Android `Choreographer` 的最小抽象**（可选）。
 *
 * 与 [FirstFrameHook] 的区别：本接口 **直接就是** Choreographer 的形状，
 * 宿主可以用一行胶水实现它（见 [FirstFrameHook] 的示例）。
 *
 * 存在的意义：让「Android 首帧」这件事在 **没有 Android SDK** 的环境下
 * 也能被写出来、被单测覆盖。
 */
interface ChoreographerLike {

    /** 注册一帧回调（参数 = 帧时间戳，纳秒）。 */
    fun postFrameCallback(callback: (frameTimeNanos: Long) -> Unit)
}

/**
 * [ChoreographerLike] → [FirstFrameHook] 的适配器。
 */
class ChoreographerFirstFrameHook(private val choreographer: ChoreographerLike) : FirstFrameHook {

    override fun postFirstFrameCallback(onFrame: (frameTimeNanos: Long) -> Unit) {
        choreographer.postFrameCallback(onFrame)
    }
}

/**
 * **首帧触发源**（`trigger: firstFrame`）。
 *
 * ## 两条硬规则
 *
 * 1. **只在首帧渲染完成之后触发** —— 触发信号来自平台的帧回调，
 *    也就是说：**回调被调用 = 那一帧已经渲染完成**。
 *    在回调之前，本类 **一次都不会派发**。
 * 2. **只触发一次（闩锁）** —— 首帧一辈子只有一次；
 *    之后的帧回调全部忽略（`compareAndSet` 保证并发下也只闩一次）。
 *
 * ## 帧时间戳
 *
 * [onFrameRendered] 会把该帧的时间戳 **原样记住**（[firstFrameTimeNanos]），
 * 供宿主做归因（这一帧到底花了多久）。RO **不会**用它做任何调度判定——
 * Core 不读时钟（core-abi.md §1）。
 *
 * @property sink 事件下游。
 */
class FirstFrameTriggerSource(private val sink: TriggerSink) : TriggerSource {

    override val trigger: Int = RoTrigger.FIRST_FRAME

    /** 闩锁：保证「只触发一次」（并发安全）。 */
    private val latched = AtomicBoolean(false)

    /** 首帧时间戳（纳秒）；尚未触发时为 0。 */
    @Volatile
    var firstFrameTimeNanos: Long = 0L
        private set

    /** 是否已经闩锁（= 是否已经触发过）。 */
    val isLatched: Boolean get() = latched.get()

    /**
     * 平台帧回调：**该帧渲染完成**。
     *
     * 只有第一次调用会被接受；之后的帧回调一律忽略。
     */
    fun onFrameRendered(frameTimeNanos: Long) {
        // 闩锁：只有第一帧能通过。
        if (!latched.compareAndSet(false, true)) return
        firstFrameTimeNanos = frameTimeNanos
        // 派发发生在「渲染完成」之后，绝不早于帧回调。
        sink.onTrigger(RoEvent.FIRST_FRAME)
    }

    /**
     * 挂上平台钩子：钩子回调的第一帧会自动触发本触发源。
     */
    fun attachHook(hook: FirstFrameHook) {
        hook.postFirstFrameCallback { nanos -> onFrameRendered(nanos) }
    }

    override fun detach() {
        // 首帧闩锁 **不可撤销**：首帧只发生一次，撤销它没有意义。
    }
}
