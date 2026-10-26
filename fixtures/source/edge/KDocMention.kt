package com.example.game.adapters

/**
 * 边界样本：KDoc 里提到了 SDK 的 init 调用形态，但代码里没有任何调用。
 *
 * 期望：**clean** —— 文档提及不是调用。
 *
 * 这条与 `StringLiteralInit.kt` 一起覆盖「文本出现但不是调用」的两大来源：
 * 注释族（// 、/* */ 、KDoc）与字符串族。
 */
internal object AdapterDoc {

    /**
     * 参照 AppsFlyerLib.getInstance().init(settings, listener) 的形态封装 adapter。
     * 真身见 artifact `ro-adapter-appsflyer-android`。
     */
    fun describe(): String = "adapter 说明见 spec/adapter-enum.json"
}
