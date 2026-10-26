package com.google.firebase.analytics

/**
 * ⚠️⚠️ **编译期替身（stub）** —— 不是真的 Firebase Analytics SDK ⚠️⚠️
 *
 * 真实 artifact `com.google.firebase:firebase-analytics` **不可再分发**。
 * 生产接入时删除本文件，改用 `implementation("com.google.firebase:firebase-analytics:<version>")`。
 */
object FirebaseAnalytics {

    /** 已发生的调用序列（测试用）。 */
    val calls: MutableList<String> = java.util.Collections.synchronizedList(mutableListOf<String>())

    /** 下一次调用要抛出的异常（测试用；null = 不抛）。 */
    @Volatile
    var failure: Throwable? = null

    /** 真实 API：`FirebaseAnalytics.getInstance(context)`。 */
    fun getInstance(context: Any?): FirebaseAnalytics {
        calls += "getInstance"
        failure?.let { throw it }
        return this
    }

    /** 测试用：清空状态。 */
    fun reset() {
        calls.clear()
        failure = null
    }
}
