package com.example.game.legacy

import android.app.Activity
import android.os.Bundle
import com.applovin.sdk.AppLovinSdk

/**
 * 绕过样本：Activity 里直接初始化 AppLovin MAX。
 *
 * 常见于「先把 MAX 拉起来，等会儿再请求广告位」的老写法。
 * 问题：① 抢首帧；② 门闩未放行就已经产生广告请求；③ 无法延迟到 idle。
 *
 * 期望：flagged（anchor = com.applovin.sdk.AppLovinSdk#initializeSdk）
 */
class LegacySplashActivity : Activity() {

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        AppLovinSdk.initializeSdk(this)
    }
}
