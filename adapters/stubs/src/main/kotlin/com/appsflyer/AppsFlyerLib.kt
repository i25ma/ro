package com.appsflyer

/**
 * ⚠️⚠️ **编译期替身（stub）** —— 不是真的 AppsFlyer SDK ⚠️⚠️
 *
 * 真实 artifact `com.appsflyer:appsflyer-sdk` **不可再分发**，
 * 因此本仓用一个最小的同名声明代替，让适配器代码能在没有真 SDK 的环境下编译与单测。
 *
 * **生产接入时必须删除本文件**，换成：
 * ```kotlin
 * implementation("com.appsflyer:appsflyer-sdk:<version>")
 * ```
 * 真实 SDK 的方法签名以官方文档为准；本替身只保证 **形状** 足够写适配器。
 */

/** `AppsFlyerConversionConfig` 的最小替身：真实类需要 devKey 并可链式设置若干字段。 */
class AppsFlyerConversionConfig(
    val appContext: Any?,
    val devKey: String,
) {
    override fun toString(): String = "AppsFlyerConversionConfig(devKey=$devKey)"
}

/**
 * `com.appsflyer.AppsFlyerLib` 的最小替身。
 *
 * 替身额外提供两个 **仅测试用** 的能力：
 *  - [calls]：记录被调用过的入口，供适配器单测断言；
 *  - [failure]：让下一次 init 抛异常，用于验证宿主的异常隔离。
 */
object AppsFlyerLib {

    /** 已发生的调用序列（测试用）。 */
    val calls: MutableList<String> = java.util.Collections.synchronizedList(mutableListOf<String>())

    /** 下一次 init 要抛出的异常（测试用；null = 不抛）。 */
    @Volatile
    var failure: Throwable? = null

    /** 最近一次收到的跟踪状态转发（测试用；真实 SDK 没有这个概念）。 */
    @Volatile
    var relayedTrackingState: Boolean? = null

    /** 真实 API：`AppsFlyerLib.getInstance()`。 */
    fun getInstance(): AppsFlyerLib = this

    /** 真实 API：`AppsFlyerLib.getInstance().init(config, listener)`。 */
    fun init(config: AppsFlyerConversionConfig, listener: Any?) {
        calls += "init"
        failure?.let { throw it }
    }

    /**
     * ⚠️ **仅替身存在**：真实 AppsFlyer SDK **没有** 这个方法。
     *
     * 它代表「宿主显式同意状态 → 转发给 SDK」这个动作在替身世界的等价物。
     * 真实接入时：若该版本 AppsFlyer 提供了等价 API，把这里换成真实调用；
     * 若没有，删除本方法并把 [com.ro.adapter.RoConsentHook] 的实现退化为 no-op。
     */
    fun relayTrackingState(state: Boolean) {
        calls += "relayTrackingState:$state"
        relayedTrackingState = state
    }

    /** 测试用：清空状态。 */
    fun reset() {
        calls.clear()
        failure = null
        relayedTrackingState = null
    }
}
