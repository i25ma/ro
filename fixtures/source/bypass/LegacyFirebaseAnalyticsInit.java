package com.example.game.legacy;

import android.app.Application;

import com.google.firebase.analytics.FirebaseAnalytics;

/**
 * 绕过样本：Java 工程里直接取 Firebase Analytics 实例。
 *
 * 注意这一条锚点的 method 是 getInstance 而不是 init——
 * 扫描器的规则表必须同时使用 symbol + method 两个维度，
 * 否则「只 import 不调用」「拿实例但不用」都会被误报。
 *
 * 期望：flagged（anchor = com.google.firebase.analytics.FirebaseAnalytics#getInstance）
 */
public class LegacyGameApplication extends Application {

    @Override
    public void onCreate() {
        super.onCreate();

        FirebaseAnalytics.getInstance(this);
    }
}
