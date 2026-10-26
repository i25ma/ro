package com.onesignal

/**
 * ⚠️⚠️ **编译期替身（stub）** —— 不是真的 OneSignal SDK ⚠️⚠️
 *
 * 真实 artifact `com.onesignal:onesignal-sdk` **不可再分发**。
 * 生产接入时删除本文件，改用 `implementation("com.onesignal:onesignal-sdk:<version>")`。
 */

/** `OneSignalPush` 的最小替身（真实类用于配置推送开关）。 */
class OneSignalPush(
    val enableOnSession: Boolean = true,
)

object OneSignal {

    /** 已发生的调用序列（测试用）。 */
    val calls: MutableList<String> = java.util.Collections.synchronizedList(mutableListOf<String>())

    /** 下一次调用要抛出的异常（测试用；null = 不抛）。 */
    @Volatile
    var failure: Throwable? = null

    /** 真实 API：`OneSignal.init(context, OneSignalPush)`。 */
    fun init(context: Any?, push: OneSignalPush) {
        calls += "init"
        failure?.let { throw it }
    }

    /** 测试用：清空状态。 */
    fun reset() {
        calls.clear()
        failure = null
    }
}
