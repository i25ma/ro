package com.ro.stub.ios.appsflyer

/**
 * ⚠️⚠️ **编译期替身（stub）** —— 模拟 iOS 侧 AppsFlyer 的 Swift/ObjC 入口 ⚠️⚠️
 *
 * iOS 的 **真实适配器是 Swift 实现**（`ro/core/swift`，core owner 负责）。
 * 本仓的 Kotlin iOS 适配器是 **契约锚点**：
 * 它固定 `sdk_id` / `adapter_id` / 入口符号与签名，让 conformance 能自动校验
 * 「Swift 侧必须调用同一个入口」。
 *
 * 因此这里的替身 **只用于固定入口形状**，不追求还原真实 SDK。
 */

/** `AppsFlyerOptions` 的最小替身。 */
class AppsFlyerOptions(
    val appId: String,
    val devKey: String,
)

object AppsFlyerLib {

    /** 已发生的调用序列（测试用）。 */
    val calls: MutableList<String> = java.util.Collections.synchronizedList(mutableListOf<String>())

    /** 下一次调用要抛出的异常（测试用；null = 不抛）。 */
    @Volatile
    var failure: Throwable? = null

    /** 真实 API（Swift）：`AppsFlyerLib.start(options, completionHandler:)`。 */
    fun start(options: AppsFlyerOptions, completionHandler: ((String) -> Unit)?) {
        calls += "start"
        failure?.let { throw it }
    }

    /** 测试用：清空状态。 */
    fun reset() {
        calls.clear()
        failure = null
    }
}
