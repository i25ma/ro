package com.ro.adapter.appsflyer.android

import com.appsflyer.AppsFlyerLib
import com.ro.adapter.RoConsentHook

/**
 * AppsFlyer 的「宿主显式状态回调」契约实现（Android）。
 *
 * ## 为什么需要它
 *
 * 归因 SDK 的真实诉求是：**没拿到同意之前不要初始化**（spec §5.1 第 1 条），
 * 拿到同意之后要把状态同步给 SDK。这两件事必须由 **同一个门闩** 决定，
 * 否则适配器里就会长出第二个门闩。
 *
 * ## 职责划分（不可越界）
 *
 * | 谁 | 做什么 |
 * |---|---|
 * | RO Core / 宿主 | 决定 **什么时候** 调用本类的 `onConsentGranted()` / `onConsentDenied()` |
 * | 本类 | 只做 **转发**，**不判断**、**不分支**、**不决定** 要不要初始化 |
 *
 * 本类里 **没有** 任何 `if` / `when`——conformance 的 C4 静态扫描会检查这一点。
 *
 * ## 真实接入注意
 *
 * [AppsFlyerLib.relayTrackingState] 是 **stub 专用** 方法，真实 AppsFlyer 没有它。
 * 真实接入时二选一：
 *  1. 该版本 AppsFlyer 若提供等价 API → 把 [AppsFlyerStateRelay.SdkRelay] 换成真实调用；
 *  2. 若没有 → 删除 [AppsFlyerStateRelay.SdkRelay] 的实现，本类退化为 no-op（同样合规）。
 */
class AppsFlyerAndroidHostStateHook(
    private val relay: AppsFlyerStateRelay = AppsFlyerStateRelay.SdkRelay,
) : RoConsentHook {

    override fun onConsentGranted() {
        relay.relay(true)
    }

    override fun onConsentDenied() {
        relay.relay(false)
    }
}

/**
 * 「把跟踪状态转发给 SDK」这件事的抽象。
 *
 * 抽出来是为了让真实接入时可以替换实现，而 **不必** 改动 [AppsFlyerAndroidHostStateHook] 的骨架。
 */
interface AppsFlyerStateRelay {

    /** 转发一次状态：`true` = 宿主已放行，`false` = 宿主已拦截。 */
    fun relay(state: Boolean)

    /** 默认实现：调用 stub 的替身入口。 */
    object SdkRelay : AppsFlyerStateRelay {
        override fun relay(state: Boolean) {
            AppsFlyerLib.relayTrackingState(state)
        }
    }
}
