package com.example.game.edge

import com.appsflyer.AppsFlyerLib
import com.ro.core.RoConsentState

/**
 * 边界样本（规则 **R5 · 兜底**）：附近出现的是**拒绝方向**的判定。
 *
 * 白名单只认「已同意」方向。`RoConsentState.DENIED` 表示业务正在处理
 * 「用户拒绝了」——在这个分支里初始化 SDK，正是门闩要防的事。
 *
 * 如果白名单放宽成「附近有同意相关的符号就豁免」，这条语料会变成 compliant，
 * **真正的绕过就被放过了**。所以它是白名单的**反向护栏**。
 *
 * 期望：verdict = **bypass**。
 */
class DeniedDirectionIsNotExempt {

    fun onConsentChanged(state: RoConsentState) {
        if (state == RoConsentState.DENIED) {
            AppsFlyerLib.getInstance().init(config, null)
        }
    }
}
