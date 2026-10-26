package com.example.game.compliance

import com.ro.core.RoConsent
import com.ro.core.RoOrchestrator

/**
 * 合规样本：Android CMP 的结果喂给门闩。
 *
 * 合规的关键是**只喂状态，不自己初始化 SDK**。
 * 宿主不需要知道有哪几个 SDK、也不知道它们什么时候该初始化。
 */
class ConsentBridge(private val onStateChanged: (RoConsent) -> Unit = {}) {

    fun onCmpResult(granted: Boolean) {
        val state = if (granted) RoConsent.GRANTED else RoConsent.DENIED

        // 门闩放行 / 拒绝由 RO 决定要跳过哪些 SDK
        RoOrchestrator.instance.onConsent(state)

        onStateChanged(state)
    }
}
