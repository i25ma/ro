package com.example.game.manual

import com.ro.core.RoOrchestrator
import com.ro.core.SdkId

/**
 * 合规样本：手动触发（trigger: manual）的初始化请求。
 *
 * 关键点：**即使调用方自己已经知道"用户同意了"，初始化请求仍然交给 RO**。
 * 门闩检查走 RO 自己的状态，而不是自己判断一个本地 bool——
 * 只有这样，耗时才会进遥测、崩溃才会被隔离、executed_mask 才能保证只初始化一次。
 */
object ManualBootstrap {

    fun requestAttributionInit() {
        if (!RoOrchestrator.instance.gate.isConsentGranted) {
            // 门闩未放行：不初始化，也不自己兜底
            return
        }

        RoOrchestrator.instance.init(
            sdkId = SdkId.APPSFLYER,
            gate = RoOrchestrator.instance.gate
        )
    }
}
