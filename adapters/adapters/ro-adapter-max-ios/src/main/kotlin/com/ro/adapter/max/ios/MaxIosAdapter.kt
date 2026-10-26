package com.ro.adapter.max.ios

import com.ro.adapter.RoAdapter
import com.ro.adapter.RoAdapterDeclaration
import com.ro.adapter.RoAdapterException
import com.ro.adapter.RoContext
import com.ro.adapter.RoIosPlatformGuard
import com.ro.adapter.RoPlatform
import com.ro.stub.ios.applovin.ALSdk

/**
 * AppLovin MAX 适配器（iOS）—— **契约锚点**，不是 iOS 的可交付产物。
 *
 * | 项 | 值 | 出处 |
 * |---|---|---|
 * | `sdk_id` | 1 | spec/sdk-enum.json |
 * | `adapter_id` | 3 | spec/adapter-enum.json |
 * | artifact | `ro-adapter-max-ios` | spec/adapter-enum.json |
 * | 初始化锚点 | `ALSdk#startWithCompletionHandler(MediationInitCompletionHandler)` | spec/sdk-enum.json |
 *
 * ## 为什么 iOS 侧是「守卫」
 *
 * iOS 的真实适配器是 Swift 实现（`ro/core/swift`）；本类固定契约、供 conformance 自动校验，
 * 且 **不进 iOS 产物**。
 *
 * ## `requiresMainThread = false` 的理由
 *
 * 与 Android 端保持一致（主计划 T3.4：初始化移出主线程）：
 * `ALSdk.startWithCompletionHandler` 不触碰 UI，Swift 侧可放到后台队列。
 */
class MaxIosAdapter : RoAdapter, RoAdapterDeclaration, RoIosPlatformGuard {

    override val sdkId: Int = SDK_ID

    /** 见类注释：与 Android 端一致，初始化移出主线程。 */
    override val requiresMainThread: Boolean = false

    override val adapterId: Int = ADAPTER_ID
    override val artifactName: String = ARTIFACT
    override val platform: RoPlatform = RoPlatform.IOS
    override val sdkKey: String = "max"
    override val entryPointSymbol: String = "ALSdk"
    override val entryPointSignature: String = "startWithCompletionHandler(MediationInitCompletionHandler)"

    override val swiftSymbol: String = "ALSdk"
    override val swiftEntryPoint: String = "startWithCompletionHandler(MediationInitCompletionHandler)"
    override val swiftTarget: String = "ROAdapterMaxIOS"

    /**
     * 执行 MAX 初始化（iOS 语义）。
     *
     * @param context 宿主上下文；iOS 上通常不需要 context，故不做强校验。
     * @param timeoutMs 超时预算，**由宿主据此中断**；本方法不读时钟。
     * @throws RoAdapterException MAX start 失败（原始异常保留在 cause 链上）。
     */
    override fun init(context: RoContext, timeoutMs: Int) {
        try {
            ALSdk.startWithCompletionHandler(null)
        } catch (t: Throwable) {
            throw RoAdapterException("MAX(iOS) 初始化失败（adapter_id=$ADAPTER_ID）", t)
        }
    }

    companion object {
        const val SDK_ID: Int = 1
        const val ADAPTER_ID: Int = 3
        const val ARTIFACT: String = "ro-adapter-max-ios"
    }
}
