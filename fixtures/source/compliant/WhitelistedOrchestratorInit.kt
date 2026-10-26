package com.example.game.whitelisted

import android.content.Context
import com.onesignal.OneSignal
import com.onesignal.OneSignalPush
import com.ro.core.RoOrchestrator

/**
 * 白名单样本（规则 **R2 · 编排器白名单**）：init 调用出现在 **RO 编排器驱动**的回调里。
 *
 * 关键点：**业务不做任何同意判断**——它把「什么时候初始化」整个交给 RO，
 * RO 在门闩放行之后才回调这段初始化代码。
 * 因此这里不存在第二个门闩，也不存在「业务自己决定要不要初始化」的空间。
 *
 * 期望：verdict = **compliant**（命中 R2），不是 bypass。
 */
class WhitelistedOrchestratorInit(private val context: Context) {

    fun start() {
        RoOrchestrator.instance.init(sdkId = 2) {
            OneSignal.init(context, OneSignalPush())
        }
    }
}
