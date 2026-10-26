package com.ro.stub.ios.firebase

/**
 * ⚠️⚠️ **编译期替身（stub）** —— 模拟 iOS 侧 Firebase Analytics 的 Swift/ObjC 入口 ⚠️⚠️
 *
 * iOS 的真实适配器是 Swift 实现（`ro/core/swift`）；本替身只用于固定入口形状。
 */
object FIRAnalytics {

    /** 已发生的调用序列（测试用）。 */
    val calls: MutableList<String> = java.util.Collections.synchronizedList(mutableListOf<String>())

    /** 下一次调用要抛出的异常（测试用；null = 不抛）。 */
    @Volatile
    var failure: Throwable? = null

    /** 真实 API（Swift）：`FIRAnalytics.configure()`。 */
    fun configure() {
        calls += "configure"
        failure?.let { throw it }
    }

    /** 测试用：清空状态。 */
    fun reset() {
        calls.clear()
        failure = null
    }
}
