package com.ro.core.trigger

import com.ro.core.RoEvent
import com.ro.core.RoTrigger
import java.util.concurrent.Executor
import java.util.concurrent.ExecutorService
import java.util.concurrent.Executors

/**
 * **空闲触发源**（`trigger: idle`）。
 *
 * ## 硬规则：**不许占用主线程**
 *
 * `idle` 的语义是「主线程没活干了」——如果回调本身跑在主线程上，
 * 它就会 **占住** 那个它刚刚判定为空闲的线程，反而拖慢下一帧。
 *
 * 因此本类 **一律把派发动作投给工作线程**（[worker]），
 * 调用方（主线程）只付出一次入队的成本。
 *
 * ## 闩锁
 *
 * 本类 **不闩锁**：每次 [notifyIdle] 都会派发一次 `IDLE` 事件。
 * 重复派发是安全的（Core 的 trigger 是闩锁条件，见 core-abi.md §5.0）。
 *
 * @property sink 事件下游。
 * @property worker 工作线程执行器；**必须是后台线程**，不得是主线程直执行器。
 */
class IdleTriggerSource(
    private val sink: TriggerSink,
    private val worker: Executor? = null,
) : TriggerSource {

    override val trigger: Int = RoTrigger.IDLE

    /** 自建的工作线程池（`null` = 由调用方提供，本类不负责关闭）。 */
    private val ownedWorker: ExecutorService? =
        if (worker == null) defaultWorker() else null

    /** 实际使用的执行器。 */
    private val executor: Executor get() = worker ?: ownedWorker!!

    /**
     * 主机空闲 → **投递到工作线程**（绝不占用主线程）。
     */
    fun notifyIdle() {
        executor.execute {
            sink.onTrigger(RoEvent.IDLE)
        }
    }

    /** 关闭自建的工作线程（调用方提供的执行器不受影响）。 */
    fun close() {
        ownedWorker?.shutdownNow()
    }

    override fun detach() {
        // 空闲触发源没有「挂载」概念：它随时可以派发。
    }

    companion object {
        /**
         * 默认工作线程（单线程、守护线程、名字可辨）。
         *
         * 线程数刻意压到 **1**：RO 的 init 是低频事件，
         * 空闲回调也不需要并发。
         */
        fun defaultWorker(): ExecutorService =
            Executors.newSingleThreadExecutor { runnable ->
                Thread(runnable, "ro-trigger-idle").apply { isDaemon = true }
            }
    }
}
