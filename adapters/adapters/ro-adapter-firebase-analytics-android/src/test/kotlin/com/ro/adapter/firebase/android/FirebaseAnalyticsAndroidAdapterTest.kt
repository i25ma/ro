@file:JvmName("FirebaseAnalyticsAndroidAdapterTest")

package com.ro.adapter.firebase.android

import com.google.firebase.analytics.FirebaseAnalytics
import com.ro.adapter.RoAdapterException
import com.ro.adapter.RoContext
import com.ro.adapter.testkit.RoAssert
import com.ro.adapter.testkit.RoTestSuite

/** Firebase Analytics Android 适配器的单元测试。 */
fun main() {
    val suite = RoTestSuite("Firebase Analytics · Android")
    val adapter = FirebaseAnalyticsAndroidAdapter()
    val context = RoContext(appContext = Any())

    suite.test("sdkId == 3（spec/sdk-enum.json）") {
        RoAssert.assertEquals(3, adapter.sdkId, "sdkId 与 spec/sdk-enum.json 不一致")
    }

    suite.test("adapterId == 6（spec/adapter-enum.json）") {
        RoAssert.assertEquals(6, adapter.adapterId, "adapterId 与 spec/adapter-enum.json 不一致")
    }

    suite.test("artifact 命名符合 ro-adapter-<sdk>-<platform>") {
        RoAssert.assertEquals(
            "ro-adapter-firebase-analytics-android",
            adapter.artifactName,
            "artifact 名不对",
        )
    }

    suite.test("requiresMainThread == false") {
        RoAssert.assertFalse(adapter.requiresMainThread, "Firebase 初始化不应占用主线程")
    }

    suite.test("init() 确实调用了 SDK 的初始化锚点") {
        FirebaseAnalytics.reset()
        adapter.init(context, timeoutMs = 1_000)
        RoAssert.assertTrue(
            FirebaseAnalytics.calls.contains("getInstance"),
            "stub 没记录到 getInstance 调用，实际：${FirebaseAnalytics.calls}",
        )
    }

    suite.test("init() 没有调用 SDK 之外的任何入口") {
        FirebaseAnalytics.reset()
        adapter.init(context, timeoutMs = 1_000)
        RoAssert.assertEquals(listOf("getInstance"), FirebaseAnalytics.calls.toList(), "只应调用 getInstance")
    }

    suite.test("SDK 抛出的异常能穿出适配器（宿主可隔离）") {
        FirebaseAnalytics.reset()
        FirebaseAnalytics.failure = IllegalStateException("sdk boom")
        val thrown = RoAssert.assertThrows("应当抛出异常") { adapter.init(context, 1_000) }
        RoAssert.assertTrue(thrown is RoAdapterException, "异常应被包装成 RoAdapterException，实际：$thrown")
        RoAssert.assertCauseChainContains(
            IllegalStateException::class.java,
            thrown,
            "cause 链里应保留 SDK 原始异常",
        )
    }

    suite.test("重复 init 不崩（C7）") {
        FirebaseAnalytics.reset()
        adapter.init(context, 1_000)
        adapter.init(context, 1_000)
        RoAssert.assertEquals(2, FirebaseAnalytics.calls.count { it == "getInstance" }, "应记录两次调用")
    }

    suite.exit()
}
