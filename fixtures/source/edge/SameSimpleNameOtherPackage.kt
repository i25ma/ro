package com.example.game.push

import com.example.push.OneSignal

/**
 * 边界样本：客户自己有一个**同名**的 `OneSignal` 类，但包名不同
 * （`com.example.push.OneSignal` ≠ `com.onesignal.OneSignal`）。
 *
 * 期望：**flagged** —— v1 的锚点匹配只取全限定名的**最后一段**（简单类名），
 * 因此这个调用**会被命中**（verdict = bypass）。
 *
 * ⚠️ **这是一条已知误报来源，不是合规结论。**
 * v1 的锚点匹配不解析 import 的包名，因此无法区分「客户的同名类」
 * 与「真正的 SDK 类」。这类误报在真实客户代码库里的规模，
 * 正是主计划「误报率 < 2%」必须用**真实语料**测量的原因
 * （合成语料只能证明功能正确性，见 README §5）。
 *
 * 这条语料的作用：把「简单名匹配」这个已知行为**锁死**，
 * 将来扫描器支持全限定名时，它会从 flagged 变成 clean——
 * 那一刻这条语料的失败就是提醒，而不是事故。
 */
class PushBootstrap {

    fun start() {
        OneSignal.init(this, "REPLACE_ME")
    }
}
