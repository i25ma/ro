package com.example.game.legacy

import android.app.Application
import com.appsflyer.AppsFlyerConversionListener
import com.appsflyer.AppsFlyerLib
import com.appsflyer.AppsFlyerSettings

/**
 * 绕过样本：Application.onCreate 里直接初始化 AppsFlyer。
 *
 * 为什么是绕过：
 *  - 初始化发生在"同意状态未知"的时刻 → 违反门闩语义（iOS 会被拒审）；
 *  - 时机无法被 plan.bin 编排，也无法向审核方说明"哪些 SDK 在什么条件下初始化"；
 *  - 崩溃不会被 Health Guard 隔离，归因表里也查不到它。
 *
 * 期望：flagged（anchor = com.appsflyer.AppsFlyerLib#init）
 */
class LegacyGameApplication : Application() {

    override fun onCreate() {
        super.onCreate()

        val settings = AppsFlyerSettings.getInstance()
        settings.appId = "REPLACE_ME"
        settings.devKey = "REPLACE_ME"

        AppsFlyerLib.getInstance().init(settings, object : AppsFlyerConversionListener {
            override fun onConversionDataSuccess(map: MutableMap<String, Any>?) = Unit
            override fun onConversionDataFail(error: String?) = Unit
            override fun onAppAttributionFailure(error: String?) = Unit
            override fun onAppAttributionSuccess(map: MutableMap<String, Any>?) = Unit
        })
    }
}
