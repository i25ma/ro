package com.ro.adapter.crashlytics.android

import com.google.firebase.crashlytics.FirebaseCrashlytics
import com.ro.adapter.RoAdapter
import com.ro.adapter.RoAdapterDeclaration
import com.ro.adapter.RoAdapterException
import com.ro.adapter.RoContext
import com.ro.adapter.RoPlatform

/**
 * Firebase Crashlytics 适配器（Android）。
 *
 * | 项 | 值 | 出处 |
 * |---|---|---|
 * | `sdk_id` | 4 | spec/sdk-enum.json |
 * | `adapter_id` | 8 | spec/adapter-enum.json |
 * | artifact | `ro-adapter-crashlytics-android` | spec/adapter-enum.json |
 * | 初始化锚点 | `com.google.firebase.crashlytics.FirebaseCrashlytics#getInstance()` | spec/sdk-enum.json |
 *
 * ## `requiresMainThread = false` 的理由
 *
 * `getInstance()` 触发的是 Crashlytics 的**懒初始化**（加载 native 崩溃采集库 + 读磁盘配置），
 * Crashlytics 自身不要求这段发生在主线程。放到工作线程可以避免在冷启动关键路径上阻塞首帧。
 *
 * ⚠️ C2 仍需人工在真机复核（见 conformance/MANUAL-REVIEW.md）。
 *
 * ## 为什么 `init()` 不需要 `appContext`
 *
 * Crashlytics 的初始化锚点是 **无参** 的 `getInstance()`：
 * FirebaseApp 由 Android 端的 `FirebaseInitProvider` 在应用启动时自动初始化，
 * 适配器不需要（也不应该）自己去取 Context 再喂给 SDK —— 那会多一次依赖，
 * 而且 `FirebaseInitProvider` 缺席时应当由宿主按自己的方式处理，不属于适配器的职责。
 *
 * ## 边界（spec §5.1）
 *
 * 只调用 Crashlytics 的初始化锚点；不自行判断同意状态、不读时钟、不调其它 SDK、
 * 不额外发请求。崩溃上报本身 **不在** 本接口范围内（spec §8 前言 / ADR-006）。
 */
class CrashlyticsAndroidAdapter : RoAdapter, RoAdapterDeclaration {

    override val sdkId: Int = SDK_ID

    /** 见类注释：Crashlytics 的懒初始化不要求主线程。 */
    override val requiresMainThread: Boolean = false

    override val adapterId: Int = ADAPTER_ID
    override val artifactName: String = ARTIFACT
    override val platform: RoPlatform = RoPlatform.ANDROID
    override val sdkKey: String = "crashlytics"
    override val entryPointSymbol: String = "com.google.firebase.crashlytics.FirebaseCrashlytics"
    override val entryPointSignature: String = "getInstance()"

    /**
     * 执行 Firebase Crashlytics 初始化。
     *
     * @param context 宿主上下文；本适配器的锚点是无参的，**不需要**它。
     * @param timeoutMs 超时预算，**由宿主据此中断**；本方法不读时钟。
     * @throws RoAdapterException Crashlytics 初始化失败（原始异常保留在 cause 链上）。
     */
    override fun init(context: RoContext, timeoutMs: Int) {
        try {
            FirebaseCrashlytics.getInstance()
        } catch (t: Throwable) {
            throw RoAdapterException("Firebase Crashlytics 初始化失败（adapter_id=$ADAPTER_ID）", t)
        }
    }

    companion object {
        const val SDK_ID: Int = 4
        const val ADAPTER_ID: Int = 8
        const val ARTIFACT: String = "ro-adapter-crashlytics-android"
    }
}
