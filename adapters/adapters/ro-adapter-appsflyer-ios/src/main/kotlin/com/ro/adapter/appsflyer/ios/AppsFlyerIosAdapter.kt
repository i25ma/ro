package com.ro.adapter.appsflyer.ios

import com.ro.adapter.RoAdapter
import com.ro.adapter.RoAdapterDeclaration
import com.ro.adapter.RoAdapterException
import com.ro.adapter.RoContext
import com.ro.adapter.RoIosPlatformGuard
import com.ro.adapter.RoPlatform
import com.ro.stub.ios.appsflyer.AppsFlyerLib
import com.ro.stub.ios.appsflyer.AppsFlyerOptions

/**
 * AppsFlyer 适配器（iOS）—— **契约锚点**，不是 iOS 的可交付产物。
 *
 * | 项 | 值 | 出处 |
 * |---|---|---|
 * | `sdk_id` | 0 | spec/sdk-enum.json |
 * | `adapter_id` | 1 | spec/adapter-enum.json |
 * | artifact | `ro-adapter-appsflyer-ios` | spec/adapter-enum.json |
 * | 初始化锚点 | `AppsFlyerLib#start(Options, completionHandler:)` | spec/sdk-enum.json |
 *
 * ## 为什么 iOS 侧是「守卫」
 *
 * iOS 的真实适配器是 **Swift 实现**（`ro/core/swift`，由 core owner 负责），
 * 因为 iOS 侧必须用 Swift/ObjC 直接调 SDK。本类存在的意义是：
 *
 * 1. 固定 `sdk_id` / `adapter_id` / 入口符号与签名 —— conformance 能 **自动** 校验
 *    「Swift 侧必须实现同一个入口」，避免两端各写各的；
 * 2. 让 iOS 复用同一套 conformance 规则（C1–C7）；
 * 3. 给出一份 **可执行** 的参考实现。
 *
 * 它 **不进 iOS 产物**（XCFramework 由 Swift 侧构建）。
 *
 * ## `requiresMainThread = false` 的理由
 *
 * `AppsFlyerLib.start` 不触碰 UI、不需要主线程；Swift 侧同样可以放到后台队列。
 */
class AppsFlyerIosAdapter(
    private val appId: String = APP_ID_PLACEHOLDER,
    private val devKey: String = DEV_KEY_PLACEHOLDER,
) : RoAdapter, RoAdapterDeclaration, RoIosPlatformGuard {

    override val sdkId: Int = SDK_ID

    /** 见类注释：AppsFlyer 的 start 不要求主线程。 */
    override val requiresMainThread: Boolean = false

    override val adapterId: Int = ADAPTER_ID
    override val artifactName: String = ARTIFACT
    override val platform: RoPlatform = RoPlatform.IOS
    override val sdkKey: String = "appsflyer"
    override val entryPointSymbol: String = "AppsFlyerLib"
    override val entryPointSignature: String = "start(Options, completionHandler:)"

    override val swiftSymbol: String = "AppsFlyerLib"
    override val swiftEntryPoint: String = "start(Options, completionHandler:)"
    override val swiftTarget: String = "ROAdapterAppsFlyerIOS"

    /**
     * 执行 AppsFlyer 初始化（iOS 语义）。
     *
     * @param context 宿主上下文；iOS 上 `appContext` 通常是 `UIApplication` 或 `nil`。
     * @param timeoutMs 超时预算，**由宿主据此中断**；本方法不读时钟。
     * @throws RoAdapterException AppsFlyer start 失败（原始异常保留在 cause 链上）。
     */
    override fun init(context: RoContext, timeoutMs: Int) {
        try {
            AppsFlyerLib.start(AppsFlyerOptions(appId, devKey), null)
        } catch (t: Throwable) {
            throw RoAdapterException("AppsFlyer(iOS) 初始化失败（adapter_id=$ADAPTER_ID）", t)
        }
    }

    companion object {
        const val SDK_ID: Int = 0
        const val ADAPTER_ID: Int = 1
        const val ARTIFACT: String = "ro-adapter-appsflyer-ios"

        const val APP_ID_PLACEHOLDER: String = "RO_ADAPTER_PLACEHOLDER_APP_ID"
        const val DEV_KEY_PLACEHOLDER: String = "RO_ADAPTER_PLACEHOLDER_DEV_KEY"
    }
}
