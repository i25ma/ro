package com.ro.conformance.fixtures.violating

import com.appsflyer.AppsFlyerLib
import com.onesignal.OneSignal

/**
 * ⚠️⚠️ **反面样本（故意违规）** —— 只给 conformance 的扫描器测试用 ⚠️⚠️
 *
 * 这个文件 **不会** 被编译（它不在任何 source set 里），
 * 只作为 **文本** 喂给 [com.ro.conformance.SourceScanner]。
 *
 * 它故意违反三条规则：
 *  - **C4**：自己判断同意状态（`if (consentGranted)`）；
 *  - **C5**：读系统时钟（`System.currentTimeMillis()`）；
 *  - **C6**：调用了另一个 SDK（`OneSignal.init`）。
 */
@Suppress("UNUSED_PARAMETER", "unused")
class ViolatingAdapter(private val consentGranted: Boolean) {

    fun init(appContext: Any?, timeoutMs: Int) {
        // C4：适配器自己判断同意状态 —— 硬红线
        if (consentGranted) {
            AppsFlyerLib.getInstance().init(AppsFlyerConversionConfig(appContext, "dev-key"), null)
        }

        // C5：读系统时钟做业务判断
        val startedAt = System.currentTimeMillis()
        if (startedAt > 0) {
            // C6：调用了另一个 SDK
            OneSignal.init(appContext, null)
        }
    }
}
