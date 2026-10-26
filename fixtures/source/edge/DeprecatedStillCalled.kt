package com.example.game.legacy

import android.content.Context
import com.onesignal.OneSignal
import com.onesignal.OneSignalPush

/**
 * 边界样本：`@Deprecated` 的旧路径仍然被调用。
 *
 * 期望：**flagged** —— deprecated 代码照样进包、照样在 `onCreate` 里执行。
 *
 * 这条用来卡住「扫描器跳过 @Deprecated 标记」的实现：
 * 客户项目里 deprecated 的旧初始化路径恰恰是最常见的绕过来源。
 */
@Deprecated("请改用 RoOrchestrator.instance.onConsent(...)")
class LegacyPushBootstrap {

    fun start(context: Context) {
        OneSignal.init(context, OneSignalPush())
    }
}
