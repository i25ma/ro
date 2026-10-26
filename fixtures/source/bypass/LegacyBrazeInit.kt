package com.example.game.legacy

import android.app.Application
import com.braze.Braze
import com.braze.BrazeFileUtils

/**
 * 绕过样本：Application.onCreate 里直接初始化 Braze。
 *
 * 期望：flagged（anchor = com.braze.Braze#initialize）
 */
class LegacyGameApplication : Application() {

    override fun onCreate() {
        super.onCreate()

        Braze.initialize(this, BrazeFileUtils.getInstance(this))
    }
}
