package com.ro.adapter.max.android

import com.applovin.sdk.AppLovinSdk
import com.ro.adapter.RoAdapter
import com.ro.adapter.RoAdapterDeclaration
import com.ro.adapter.RoAdapterException
import com.ro.adapter.RoContext
import com.ro.adapter.RoPlatform

/**
 * AppLovin MAX 适配器（Android）。
 *
 * | 项 | 值 | 出处 |
 * |---|---|---|
 * | `sdk_id` | 1 | spec/sdk-enum.json |
 * | `adapter_id` | 2 | spec/adapter-enum.json |
 * | artifact | `ro-adapter-max-android` | spec/adapter-enum.json |
 * | 初始化锚点 | `com.applovin.sdk.AppLovinSdk#initializeSdk(Context)` | spec/sdk-enum.json |
 *
 * ## `requiresMainThread = false` 的理由
 *
 * 主计划 **T3.4** 明确要求「初始化移出主线程」。
 * `AppLovinSdk.initializeSdk` 只做 SDK 内部初始化调度（不触碰 UI、不需要 Looper），
 * 放到工作线程可以避免在冷启动关键路径上阻塞首帧。
 *
 * ⚠️ C2 仍需人工在真机复核（见 conformance/MANUAL-REVIEW.md）。
 *
 * ## 边界（spec §5.1）
 *
 * 只调用 MAX 的 init 入口；不判断同意状态、不读时钟、不调其它 SDK、不额外发请求。
 * 广告位在同意前不请求，是 **RO Core 的门闩** 负责的事（plan T3.4），不是本类的事。
 */
class MaxAndroidAdapter : RoAdapter, RoAdapterDeclaration {

    override val sdkId: Int = SDK_ID

    /** 见类注释：主计划 T3.4 要求初始化移出主线程。 */
    override val requiresMainThread: Boolean = false

    override val adapterId: Int = ADAPTER_ID
    override val artifactName: String = ARTIFACT
    override val platform: RoPlatform = RoPlatform.ANDROID
    override val sdkKey: String = "max"
    override val entryPointSymbol: String = "com.applovin.sdk.AppLovinSdk"
    override val entryPointSignature: String = "initializeSdk(Context)"

    /**
     * 执行 MAX 初始化。
     *
     * @param context 宿主上下文；真机上 `appContext` 就是 `android.content.Context`。
     * @param timeoutMs 超时预算，**由宿主据此中断**；本方法不读时钟。
     * @throws RoAdapterException MAX init 失败（原始异常保留在 cause 链上）。
     */
    override fun init(context: RoContext, timeoutMs: Int) {
        val appContext = context.appContext
            ?: throw RoAdapterException("MAX 初始化需要宿主提供 appContext")

        try {
            AppLovinSdk.initializeSdk(appContext)
        } catch (t: Throwable) {
            throw RoAdapterException("MAX 初始化失败（adapter_id=$ADAPTER_ID）", t)
        }
    }

    companion object {
        const val SDK_ID: Int = 1
        const val ADAPTER_ID: Int = 2
        const val ARTIFACT: String = "ro-adapter-max-android"
    }
}
