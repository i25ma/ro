package com.ro.adapter.firebase.android

import com.google.firebase.analytics.FirebaseAnalytics
import com.ro.adapter.RoAdapter
import com.ro.adapter.RoAdapterDeclaration
import com.ro.adapter.RoAdapterException
import com.ro.adapter.RoContext
import com.ro.adapter.RoPlatform

/**
 * Firebase Analytics 适配器（Android）。
 *
 * | 项 | 值 | 出处 |
 * |---|---|---|
 * | `sdk_id` | 3 | spec/sdk-enum.json |
 * | `adapter_id` | 6 | spec/adapter-enum.json |
 * | artifact | `ro-adapter-firebase-analytics-android` | spec/adapter-enum.json |
 * | 初始化锚点 | `com.google.firebase.analytics.FirebaseAnalytics#getInstance(Context)` | spec/sdk-enum.json |
 *
 * ## `requiresMainThread = false` 的理由
 *
 * `getInstance()` 触发的是 Firebase 各组件的 **懒初始化**（磁盘 I/O + 组件装配），
 * Firebase 自身不要求这段发生在主线程。放到工作线程可以避免在冷启动关键路径上阻塞首帧，
 * 也让 plan T3.6 的 `trigger: idle` 编排真正有意义。
 *
 * ⚠️ C2 仍需人工在真机复核（见 conformance/MANUAL-REVIEW.md）。
 *
 * ## 边界（spec §5.1）
 *
 * 只调用 Firebase Analytics 的初始化锚点；不判断同意状态、不读时钟、不调其它 SDK、
 * 不额外发请求。事件上报本身 **不在** 本接口范围内（spec §8 前言 / ADR-006）。
 */
class FirebaseAnalyticsAndroidAdapter : RoAdapter, RoAdapterDeclaration {

    override val sdkId: Int = SDK_ID

    /** 见类注释：Firebase 的懒初始化不要求主线程。 */
    override val requiresMainThread: Boolean = false

    override val adapterId: Int = ADAPTER_ID
    override val artifactName: String = ARTIFACT
    override val platform: RoPlatform = RoPlatform.ANDROID
    override val sdkKey: String = "firebase_analytics"
    override val entryPointSymbol: String = "com.google.firebase.analytics.FirebaseAnalytics"
    override val entryPointSignature: String = "getInstance(Context)"

    /**
     * 执行 Firebase Analytics 初始化。
     *
     * @param context 宿主上下文；真机上 `appContext` 就是 `android.content.Context`。
     * @param timeoutMs 超时预算，**由宿主据此中断**；本方法不读时钟。
     * @throws RoAdapterException Firebase 初始化失败（原始异常保留在 cause 链上）。
     */
    override fun init(context: RoContext, timeoutMs: Int) {
        val appContext = context.appContext
            ?: throw RoAdapterException("Firebase Analytics 初始化需要宿主提供 appContext")

        try {
            FirebaseAnalytics.getInstance(appContext)
        } catch (t: Throwable) {
            throw RoAdapterException("Firebase Analytics 初始化失败（adapter_id=$ADAPTER_ID）", t)
        }
    }

    companion object {
        const val SDK_ID: Int = 3
        const val ADAPTER_ID: Int = 6
        const val ARTIFACT: String = "ro-adapter-firebase-analytics-android"
    }
}
