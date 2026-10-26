package com.example.game.edge

import com.onesignal.OneSignal
import com.onesignal.OneSignalPush

/**
 * 边界样本（规则 **R4 · 弱信号**）：上方只有**泛化**门闩词 `gate`。
 *
 * 泛化词**证明不了**这次初始化确实经过了 RO 门闩——`gate` 可能只是业务自己的
 * 一个开关。所以扫描器给 `suspect` 而不是 `compliant`：不误报成合规，也不误报成绕过。
 *
 * 期望：verdict = **suspect**（命中 R4）。
 *
 * ⚠️ 这不是合规结论。默认 `--fail-on bypass` 下 `suspect` **不会**让 CI 失败，
 * 需要人工确认——这正是 `suspect` 这一档存在的意义。
 */
class WeakGateWordOnly(private val context: android.content.Context) {

    fun start() {
        if (gate.enabled) {
            OneSignal.init(context, OneSignalPush())
        }
    }
}
