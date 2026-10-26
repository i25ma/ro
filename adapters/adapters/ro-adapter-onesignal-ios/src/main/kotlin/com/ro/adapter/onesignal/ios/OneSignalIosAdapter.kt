package com.ro.adapter.onesignal.ios

import com.ro.adapter.RoAdapter
import com.ro.adapter.RoAdapterDeclaration
import com.ro.adapter.RoAdapterException
import com.ro.adapter.RoContext
import com.ro.adapter.RoIosPlatformGuard
import com.ro.adapter.RoPlatform
import com.ro.stub.ios.onesignal.OneSignal

/**
 * OneSignal 适配器（iOS）—— **契约锚点**，不是 iOS 的可交付产物。
 *
 * | 项 | 值 | 出处 |
 * |---|---|---|
 * | `sdk_id` | 2 | spec/sdk-enum.json |
 * | `adapter_id` | 5 | spec/adapter-enum.json |
 * | artifact | `ro-adapter-onesignal-ios` | spec/adapter-enum.json |
 * | 初始化锚点 | `OneSignal#initialize(_:pushNotification:)` | spec/sdk-enum.json |
 *
 * ## 为什么 iOS 侧是「守卫」
 *
 * iOS 的真实适配器是 Swift 实现（`ro/core/swift`）；本类固定契约、供 conformance 自动校验，
 * 且 **不进 iOS 产物**。
 *
 * ## `requiresMainThread = false` 的理由
 *
 * 与 Android 端一致：`OneSignal.initialize` 立即返回，
 * 设备注册与网络握手由 SDK 自己的后台调度器完成，调用本身不需要主线程。
 */
class OneSignalIosAdapter : RoAdapter, RoAdapterDeclaration, RoIosPlatformGuard {

    override val sdkId: Int = SDK_ID

    /** 见类注释：与 Android 端一致，初始化不占用主线程。 */
    override val requiresMainThread: Boolean = false

    override val adapterId: Int = ADAPTER_ID
    override val artifactName: String = ARTIFACT
    override val platform: RoPlatform = RoPlatform.IOS
    override val sdkKey: String = "onesignal"
    override val entryPointSymbol: String = "OneSignal"
    override val entryPointSignature: String = "initialize(_:pushNotification:)"

    override val swiftSymbol: String = "OneSignal"
    override val swiftEntryPoint: String = "initialize(_:pushNotification:)"
    override val swiftTarget: String = "ROAdapterOneSignalIOS"

    /**
     * 执行 OneSignal 初始化（iOS 语义）。
     *
     * @param context 宿主上下文；iOS 上通常不需要 context，故不做强校验。
     * @param timeoutMs 超时预算，**由宿主据此中断**；本方法不读时钟。
     * @throws RoAdapterException OneSignal initialize 失败（原始异常保留在 cause 链上）。
     */
    override fun init(context: RoContext, timeoutMs: Int) {
        try {
            OneSignal.initialize(context.appContext, null)
        } catch (t: Throwable) {
            throw RoAdapterException("OneSignal(iOS) 初始化失败（adapter_id=$ADAPTER_ID）", t)
        }
    }

    companion object {
        const val SDK_ID: Int = 2
        const val ADAPTER_ID: Int = 5
        const val ARTIFACT: String = "ro-adapter-onesignal-ios"
    }
}
