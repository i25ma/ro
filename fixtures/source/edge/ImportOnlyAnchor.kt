package com.example.game.legacy

import com.appsflyer.AppsFlyerLib

/**
 * 边界样本：只有 import 与 `getInstance()`，**没有** `init` 调用。
 *
 * 期望：**clean** —— 锚点要求 symbol + method 同时命中
 * （`AppsFlyerLib` + `init`），光有 symbol 不算。
 *
 * 顺带覆盖「import 语句本身不应产生 finding」：
 * 每个真实的绕过文件都必然带一行 import，若 import 就算命中，
 * 误报率会瞬间爆表。
 */
class LegacyFactory {

    fun client(): AppsFlyerLib = AppsFlyerLib.getInstance()
}
