package com.ro.core.telemetry

/**
 * **双时钟**（telemetry-spec.md §4.1）。
 *
 * | 时钟 | 定义 | 用途 |
 * |---|---|---|
 * | `t_mono` | 进程启动后的单调毫秒 | **同一会话内**事件排序 |
 * | `t_wall` | UTC wall clock 毫秒 | **跨会话 / 跨设备**关联 |
 *
 * ⚠️ **只允许报一个时间戳的实现不合规。**
 *
 * ## 唯一归属
 *
 * 时钟基准属于 **Telemetry 子系统**（telemetry-spec.md §4.1 末段）：
 * 宿主执行层 **不得** 再实现一套时钟——两处实现必然漂移。
 * 因此宿主执行层（超时、预算）拿到的也是这里的 [RoClock] 实例。
 */
interface RoClock {

    /** 单调毫秒（进程启动后）。会话内排序用。 */
    fun monoMs(): Long

    /** UTC wall clock 毫秒。跨会话 / 跨设备关联用。 */
    fun wallMs(): Long
}

/**
 * 默认的 JVM 实现：[monoMs] 基于 [System.nanoTime]（不受用户改系统时间影响），
 * [wallMs] 基于 [System.currentTimeMillis]。
 *
 * Android 上应替换为 `SystemClock.uptimeMillis()` / `System.currentTimeMillis()`，
 * 但 **接口不变**，因此上层的遥测与宿主代码 **一行都不用改**。
 */
class SystemRoClock : RoClock {

    private val startNanos: Long = System.nanoTime()

    override fun monoMs(): Long = (System.nanoTime() - startNanos) / 1_000_000L

    override fun wallMs(): Long = System.currentTimeMillis()
}
