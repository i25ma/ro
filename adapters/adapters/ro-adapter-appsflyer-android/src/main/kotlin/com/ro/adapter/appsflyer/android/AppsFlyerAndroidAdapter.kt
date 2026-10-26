package com.ro.adapter.appsflyer.android

import com.appsflyer.AppsFlyerConversionConfig
import com.appsflyer.AppsFlyerLib
import com.ro.adapter.RoAdapter
import com.ro.adapter.RoAdapterDeclaration
import com.ro.adapter.RoAdapterException
import com.ro.adapter.RoContext
import com.ro.adapter.RoPlatform

/**
 * AppsFlyer 适配器（Android）。
 *
 * | 项 | 值 | 出处 |
 * |---|---|---|
 * | `sdk_id` | 0 | spec/sdk-enum.json |
 * | `adapter_id` | 0 | spec/adapter-enum.json |
 * | artifact | `ro-adapter-appsflyer-android` | spec/adapter-enum.json |
 * | 初始化锚点 | `com.appsflyer.AppsFlyerLib#init(Settings, ConversionListener)` | spec/sdk-enum.json |
 *
 * ## `requiresMainThread = false` 的理由
 *
 * AppsFlyer 的 init 入口 **没有** 主线程要求：它做的是 SDK 内部的磁盘 / 网络准备，
 * 不触碰 UI、也不需要 Looper。把它放到工作线程可以避免在冷启动关键路径上阻塞首帧。
 *
 * ⚠️ 这一点属于 spec §8 的 **C2**，自动化只能校验「声明值与评审基线一致」，
 * **是否与真机约束相符必须人工在真机复核**（见 conformance/MANUAL-REVIEW.md）。
 *
 * ## 边界（spec §5.1）
 *
 * 本类 **只做** 一件事：调用 AppsFlyer 的 init 入口。
 *  - **不** 判断同意状态（那是 RO Core 的门闩）；
 *  - **不** 读系统时钟做业务判断；
 *  - **不** 调用其它 SDK；
 *  - **不** 在 init 之外发网络请求。
 */
class AppsFlyerAndroidAdapter(
    /**
     * AppsFlyer dev key。
     *
     * `RoAdapter` 接口没有配置参数（spec §3.1），所以密钥只能由 **构造期** 注入：
     * 宿主 / 构建期注册表负责传真实值。占位符会让 SDK init 失败，
     * 失败会被宿主隔离（上报 `ro.sdk.init.end(result=exception)`），不会带崩游戏。
     */
    private val devKey: String = DEV_KEY_PLACEHOLDER,
) : RoAdapter, RoAdapterDeclaration {

    override val sdkId: Int = SDK_ID

    /** 见类注释：AppsFlyer 的 init 不要求主线程。 */
    override val requiresMainThread: Boolean = false

    override val adapterId: Int = ADAPTER_ID
    override val artifactName: String = ARTIFACT
    override val platform: RoPlatform = RoPlatform.ANDROID
    override val sdkKey: String = "appsflyer"
    override val entryPointSymbol: String = "com.appsflyer.AppsFlyerLib"
    override val entryPointSignature: String = "init(Settings, ConversionListener)"

    /**
     * 执行 AppsFlyer 初始化。
     *
     * @param context 宿主上下文；`appContext` 在真机上就是 `android.content.Context`。
     * @param timeoutMs 超时预算，**由宿主据此中断**；本方法不读时钟、不自己判超时。
     * @throws RoAdapterException AppsFlyer init 失败（原始异常保留在 cause 链上）。
     */
    override fun init(context: RoContext, timeoutMs: Int) {
        val appContext = context.appContext
            ?: throw RoAdapterException("AppsFlyer 初始化需要宿主提供 appContext")

        try {
            AppsFlyerLib.getInstance().init(
                AppsFlyerConversionConfig(appContext, devKey),
                null,
            )
        } catch (t: Throwable) {
            throw RoAdapterException("AppsFlyer 初始化失败（adapter_id=$ADAPTER_ID）", t)
        }
    }

    companion object {
        const val SDK_ID: Int = 0
        const val ADAPTER_ID: Int = 0
        const val ARTIFACT: String = "ro-adapter-appsflyer-android"

        /** 未注入真实 dev key 时使用的占位符。 */
        const val DEV_KEY_PLACEHOLDER: String = "RO_ADAPTER_PLACEHOLDER_DEV_KEY"
    }
}
