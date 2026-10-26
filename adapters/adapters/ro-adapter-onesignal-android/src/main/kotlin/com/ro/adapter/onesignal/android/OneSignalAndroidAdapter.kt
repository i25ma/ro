package com.ro.adapter.onesignal.android

import com.onesignal.OneSignal
import com.onesignal.OneSignalPush
import com.ro.adapter.RoAdapter
import com.ro.adapter.RoAdapterDeclaration
import com.ro.adapter.RoAdapterException
import com.ro.adapter.RoContext
import com.ro.adapter.RoPlatform

/**
 * OneSignal 适配器（Android）。
 *
 * | 项 | 值 | 出处 |
 * |---|---|---|
 * | `sdk_id` | 2 | spec/sdk-enum.json |
 * | `adapter_id` | 4 | spec/adapter-enum.json |
 * | artifact | `ro-adapter-onesignal-android` | spec/adapter-enum.json |
 * | 初始化锚点 | `com.onesignal.OneSignal#init(Context, OneSignalPush)` | spec/sdk-enum.json |
 *
 * ## `requiresMainThread = false` 的理由
 *
 * OneSignal v5 的 init 入口 **立即返回**：设备注册、网络握手都由 SDK 自己的
 * 后台调度器完成。调用本身不触碰 UI、不需要 Looper，因此放到工作线程是安全的，
 * 还能避免在冷启动关键路径上阻塞首帧。
 *
 * ⚠️ C2 仍需人工在真机复核（见 conformance/MANUAL-REVIEW.md）。
 *
 * ## 边界（spec §5.1）
 *
 * 只调用 OneSignal 的 init 入口；不判断同意状态、不读时钟、不调其它 SDK、不额外发请求。
 * 「推送注册在同意后触发」由 **RO Core 的门闩** 负责（plan T3.5），不是本类的事。
 */
class OneSignalAndroidAdapter : RoAdapter, RoAdapterDeclaration {

    override val sdkId: Int = SDK_ID

    /** 见类注释：OneSignal 的 init 不要求主线程。 */
    override val requiresMainThread: Boolean = false

    override val adapterId: Int = ADAPTER_ID
    override val artifactName: String = ARTIFACT
    override val platform: RoPlatform = RoPlatform.ANDROID
    override val sdkKey: String = "onesignal"
    override val entryPointSymbol: String = "com.onesignal.OneSignal"
    override val entryPointSignature: String = "init(Context, OneSignalPush)"

    /**
     * 执行 OneSignal 初始化。
     *
     * @param context 宿主上下文；真机上 `appContext` 就是 `android.content.Context`。
     * @param timeoutMs 超时预算，**由宿主据此中断**；本方法不读时钟。
     * @throws RoAdapterException OneSignal init 失败（原始异常保留在 cause 链上）。
     */
    override fun init(context: RoContext, timeoutMs: Int) {
        val appContext = context.appContext
            ?: throw RoAdapterException("OneSignal 初始化需要宿主提供 appContext")

        try {
            OneSignal.init(appContext, OneSignalPush(enableOnSession = true))
        } catch (t: Throwable) {
            throw RoAdapterException("OneSignal 初始化失败（adapter_id=$ADAPTER_ID）", t)
        }
    }

    companion object {
        const val SDK_ID: Int = 2
        const val ADAPTER_ID: Int = 4
        const val ARTIFACT: String = "ro-adapter-onesignal-android"
    }
}
