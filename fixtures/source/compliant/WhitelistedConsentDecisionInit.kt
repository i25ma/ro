package com.example.game.whitelisted

import com.appsflyer.AppsFlyerLib
import com.ro.core.RoConsentState

/**
 * 白名单样本（规则 **R3 · 同意状态白名单**）：init 调用附近有**放行方向**的同意判定。
 *
 * 这里出现的是 `RoConsentState.GRANTED` —— 业务在**问门闩**，而不是绕过门闩。
 * 白名单只认「已同意」方向：**拒绝方向不豁免**（见 `edge/DeniedDirectionIsNotExempt.kt`）。
 *
 * 期望：verdict = **compliant**（命中 R3），不是 bypass。
 */
class WhitelistedConsentDecisionInit {

    fun onConsentChanged(state: RoConsentState) {
        if (state == RoConsentState.GRANTED) {
            AppsFlyerLib.getInstance().init(config, null)
        }
    }
}
