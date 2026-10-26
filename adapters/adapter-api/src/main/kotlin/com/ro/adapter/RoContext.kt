package com.ro.adapter

/**
 * 宿主上下文抽象。
 *
 * spec §3.1 里的 `Context` 在本仓实现为 [RoContext]，原因：
 *  - 适配器代码必须在 **没有 Android SDK** 的环境下编译（可 JVM 单测）。
 *  - 真机上 `appContext` 就是 `android.content.Context`；宿主负责包装。
 *
 * ```
 * // Android 宿主
 * RoContext(appContext = applicationContext)
 *
 * // JVM 单测
 * RoContext(appContext = Any())   // 任何占位对象
 * ```
 *
 * @property appContext 底层平台上下文；真机为 `android.content.Context`，测试可为空占位。
 */
class RoContext(val appContext: Any?) {

    /**
     * 真机上的 Android Context。
     *
     * 便捷访问器：适配器把它交给 SDK 的 init 入口。
     * 宿主若传入的不是 Android Context，SDK 会在运行期自行报错——
     * 适配器 **不做类型判断**（那属于宿主的责任）。
     */
    val androidContext: Any?
        get() = appContext

    override fun toString(): String = "RoContext(appContext=${appContext?.let { it::class.java.simpleName } ?: "null"})"
}
