package com.example.game.diagnostics

/**
 * 边界样本：init 调用的文本出现在**字符串字面量**里（诊断文案 / 崩溃提示 / 运营后台提示）。
 *
 * 期望：**clean** —— 字符串不是调用。
 *
 * 这条专门用来卡住「纯正则扫全文」的扫描器实现：
 * 一旦把字面量里的文本也报出来，客户 CI 里会立刻冒出一堆无法处理的噪声。
 */
object Diagnostics {

    const val HINT =
        "若 AppsFlyerLib.getInstance().init(settings, listener) 未被调用，请检查门闩状态"

    fun report(message: String) {
        android.util.Log.w("RO", "$HINT $message")
    }
}
