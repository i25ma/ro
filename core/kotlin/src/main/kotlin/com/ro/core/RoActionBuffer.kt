package com.ro.core

/**
 * **调用方拥有的**动作输出缓冲（零分配的 Core 输出通道）。
 *
 * 为什么需要它：
 *  - Core 的契约是「输出写入调用方提供的缓冲区，Core 不分配」
 *    （core-abi.md §1 / §3）；
 *  - [RoCore.onEvent] 的 `MutableList<RoAction>` 通道里，每条动作都是一个
 *    值对象（Kotlin data class 的必然结果）——容器不分配，但值对象会分配；
 *  - 本类用 **三个 Int 数组**承载三元组，`push` 全程不装箱、不分配，
 *    因此是真正的 **零分配热路径**。
 *
 * 生命周期：**由调用方持有**。数组只在构造时分配一次，之后反复复用。
 * 线程安全：与 Core 一样 **不是线程安全的**（每次调用方自己保证独占）。
 */
class RoActionBuffer(capacity: Int = RoCore.MAX_ENTRIES) {

    private val actions = IntArray(capacity)
    private val sdkIds = IntArray(capacity)
    private val reasons = IntArray(capacity)

    /** 当前已写入的动作条数。 */
    var size: Int = 0
        private set

    /** 缓冲容量（最多能装多少条动作）。 */
    val capacity: Int get() = actions.size

    /** 清空缓冲（不释放数组）。 */
    fun clear() {
        size = 0
    }

    /**
     * 追加一条动作。
     *
     * @return `false` 表示缓冲已满（动作被丢弃，**不抛异常**）。
     */
    fun push(action: Int, sdkId: Int, reason: Int): Boolean {
        if (size >= actions.size) return false
        actions[size] = action
        sdkIds[size] = sdkId
        reasons[size] = reason
        size++
        return true
    }

    /** 第 [index] 条动作的 action。 */
    fun actionAt(index: Int): Int = actions[index]

    /** 第 [index] 条动作的 sdk_id。 */
    fun sdkIdAt(index: Int): Int = sdkIds[index]

    /** 第 [index] 条动作的 reason。 */
    fun reasonAt(index: Int): Int = reasons[index]
}
