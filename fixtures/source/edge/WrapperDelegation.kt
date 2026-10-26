package com.example.game.wrapped

import com.appsflyer.AppsFlyerLib
import com.appsflyer.AppsFlyerSettings

/**
 * 边界样本：init 调用被包了一层业务封装（「看起来很合规」的代码）。
 *
 * 期望：**flagged** —— 封装不是豁免。
 *
 * 理由：门闩的价值在于「所有 init 都从同一个可审计的点出来」。
 * 一旦允许任意封装，审核方就无法回答"哪些 SDK 在什么条件下初始化"，
 * 门闩形同虚设（主计划 §2.5.1 的可审计性要求）。
 */
class AttributionBootstrap {

    fun bootstrap(appId: String, devKey: String) {
        val settings = AppsFlyerSettings.getInstance()
        settings.appId = appId
        settings.devKey = devKey

        AppsFlyerLib.getInstance().init(settings, null)
    }
}
