package com.example.game.legacy

import android.app.Application
import com.onesignal.OneSignal
import com.onesignal.OneSignalPush

/**
 * 绕过样本：Application.onCreate 里直接初始化 OneSignal。
 *
 * 问题：推送注册在用户同意之前就发生；且推送 SDK 的注册时机
 * 本来是可以通过 `trigger: firstFrame` 精确编排的。
 *
 * 期望：flagged（anchor = com.onesignal.OneSignal#init）
 */
class LegacyGameApplication : Application() {

    override fun onCreate() {
        super.onCreate()

        OneSignal.init(this, OneSignalPush())
        OneSignal.setLogLevel(OneSignal.LOG.NONE)
    }
}
