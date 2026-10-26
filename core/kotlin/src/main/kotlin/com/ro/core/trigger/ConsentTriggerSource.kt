package com.ro.core.trigger

import com.ro.core.RoEvent
import com.ro.core.RoTrigger

/**
 * **同意触发源**（`trigger: consent`）。
 *
 * 由 `RoOrchestrator.onConsentChanged` 驱动（主计划 T1.7 的 `consent` 触发源）。
 *
 * ## 门闩回升（**不要在这里实现**）
 *
 * 「同意从不可初始化迁到 `granted` 时必须清空整个 `skipped_mask`」
 * 是 **宿主的义务**（core-abi.md §5.2.1 / gate-semantics.md §6），
 * 已经由 `RoOrchestrator.onConsentChanged` 实现。
 * 本类只负责 **转发**，**绝不碰 `skipped_mask`**——
 * 否则会出现「两处都清一遍」的重复实现，容易在将来改漏其中一处。
 */
class ConsentTriggerSource(private val sink: TriggerSink) : TriggerSource {

    override val trigger: Int = RoTrigger.CONSENT

    /**
     * 同意状态变化（`RoConsentState.*`）。
     *
     * 下游必须同时完成两件事：更新 `state.consent_state` + 派发 `CONSENT_CHANGED`。
     */
    fun onConsentChanged(consentState: Int) {
        sink.onConsentChanged(consentState)
    }

    override fun detach() {
        // 同意触发源没有需要释放的资源。
    }
}
