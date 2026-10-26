package com.ro.adapter.firebase.ios

import com.ro.adapter.RoAdapter
import com.ro.adapter.RoAdapterDeclaration
import com.ro.adapter.RoAdapterException
import com.ro.adapter.RoContext
import com.ro.adapter.RoIosPlatformGuard
import com.ro.adapter.RoPlatform
import com.ro.stub.ios.firebase.FIRAnalytics

/**
 * Firebase Analytics 适配器（iOS）—— **契约锚点**，不是 iOS 的可交付产物。
 *
 * | 项 | 值 | 出处 |
 * |---|---|---|
 * | `sdk_id` | 3 | spec/sdk-enum.json |
 * | `adapter_id` | 7 | spec/adapter-enum.json |
 * | artifact | `ro-adapter-firebase-analytics-ios` | spec/adapter-enum.json |
 * | 初始化锚点 | `FIRAnalytics#configure()` | spec/sdk-enum.json |
 *
 * ## 为什么 iOS 侧是「守卫」
 *
 * iOS 的真实适配器是 Swift 实现（`ro/core/swift`）；本类固定契约、供 conformance 自动校验，
 * 且 **不进 iOS 产物**。
 *
 * ## `requiresMainThread = false` 的理由
 *
 * `FIRAnalytics.configure()` 做的是 Firebase 组件装配（磁盘 I/O），不触碰 UI，
 * 与 Android 端一致，Swift 侧可放到后台队列，让 `trigger: idle` 编排有意义。
 */
class FirebaseAnalyticsIosAdapter : RoAdapter, RoAdapterDeclaration, RoIosPlatformGuard {

    override val sdkId: Int = SDK_ID

    /** 见类注释：与 Android 端一致，初始化不占用主线程。 */
    override val requiresMainThread: Boolean = false

    override val adapterId: Int = ADAPTER_ID
    override val artifactName: String = ARTIFACT
    override val platform: RoPlatform = RoPlatform.IOS
    override val sdkKey: String = "firebase_analytics"
    override val entryPointSymbol: String = "FIRAnalytics"
    override val entryPointSignature: String = "configure()"

    override val swiftSymbol: String = "FIRAnalytics"
    override val swiftEntryPoint: String = "configure()"
    override val swiftTarget: String = "ROAdapterFirebaseAnalyticsIOS"

    /**
     * 执行 Firebase Analytics 初始化（iOS 语义）。
     *
     * @param context 宿主上下文；iOS 上通常不需要 context，故不做强校验。
     * @param timeoutMs 超时预算，**由宿主据此中断**；本方法不读时钟。
     * @throws RoAdapterException Firebase configure 失败（原始异常保留在 cause 链上）。
     */
    override fun init(context: RoContext, timeoutMs: Int) {
        try {
            FIRAnalytics.configure()
        } catch (t: Throwable) {
            throw RoAdapterException("Firebase Analytics(iOS) 初始化失败（adapter_id=$ADAPTER_ID）", t)
        }
    }

    companion object {
        const val SDK_ID: Int = 3
        const val ADAPTER_ID: Int = 7
        const val ARTIFACT: String = "ro-adapter-firebase-analytics-ios"
    }
}
