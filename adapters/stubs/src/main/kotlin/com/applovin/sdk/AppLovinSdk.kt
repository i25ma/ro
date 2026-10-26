package com.applovin.sdk

/**
 * ⚠️⚠️ **编译期替身（stub）** —— 不是真的 AppLovin MAX SDK ⚠️⚠️
 *
 * 真实 artifact `com.applovin:applovin-sdk` **不可再分发**。
 * 生产接入时删除本文件，改用 `implementation("com.applovin:applovin-sdk:<version>")`。
 */
object AppLovinSdk {

    /** 已发生的调用序列（测试用）。 */
    val calls: MutableList<String> = java.util.Collections.synchronizedList(mutableListOf<String>())

    /** 下一次调用要抛出的异常（测试用；null = 不抛）。 */
    @Volatile
    var failure: Throwable? = null

    /** 真实 API：`AppLovinSdk.initializeSdk(context)`。 */
    fun initializeSdk(context: Any?) {
        calls += "initializeSdk"
        failure?.let { throw it }
    }

    /** 测试用：清空状态。 */
    fun reset() {
        calls.clear()
        failure = null
    }
}
