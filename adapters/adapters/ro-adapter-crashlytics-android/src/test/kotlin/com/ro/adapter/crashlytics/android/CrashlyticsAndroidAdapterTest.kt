@file:JvmName("CrashlyticsAndroidAdapterTest")

package com.ro.adapter.crashlytics.android

import com.google.firebase.crashlytics.FirebaseCrashlytics
import com.ro.adapter.RoAdapterException
import com.ro.adapter.RoContext
import com.ro.adapter.testkit.RoAssert
import com.ro.adapter.testkit.RoTestSuite

/** Firebase Crashlytics Android 适配器的单元测试。 */
fun main() {
    val suite = RoTestSuite("Firebase Crashlytics · Android")
    val adapter = CrashlyticsAndroidAdapter()
    val context = RoContext(appContext = Any())

    suite.test("sdkId == 4（spec/sdk-enum.json）") {
        RoAssert.assertEquals(4, adapter.sdkId, "sdkId 与 spec/sdk-enum.json 不一致")
    }

    suite.test("adapterId == 8（spec/adapter-enum.json）") {
        RoAssert.assertEquals(8, adapter.adapterId, "adapterId 与 spec/adapter-enum.json 不一致")
    }

    suite.test("artifact 命名符合 ro-adapter-<sdk>-<platform>") {
        RoAssert.assertEquals(
            "ro-adapter-crashlytics-android",
            adapter.artifactName,
            "artifact 名不对",
        )
    }

    suite.test("requiresMainThread == false") {
        RoAssert.assertFalse(adapter.requiresMainThread, "Crashlytics 初始化不应占用主线程")
    }

    suite.test("初始化锚点声明与 spec/sdk-enum.json 一致") {
        RoAssert.assertEquals(
            "com.google.firebase.crashlytics.FirebaseCrashlytics",
            adapter.entryPointSymbol,
            "初始化锚点符号不对",
        )
        RoAssert.assertEquals(
            "getInstance()",
            adapter.entryPointSignature,
            "初始化锚点签名不对",
        )
    }

    suite.test("init() 确实调用了 SDK 的初始化锚点") {
        FirebaseCrashlytics.reset()
        adapter.init(context, timeoutMs = 1_000)
        RoAssert.assertTrue(
            FirebaseCrashlytics.calls.contains("getInstance"),
            "stub 没记录到 getInstance 调用，实际：${FirebaseCrashlytics.calls}",
        )
    }

    suite.test("init() 没有调用 SDK 之外的任何入口") {
        FirebaseCrashlytics.reset()
        adapter.init(context, timeoutMs = 1_000)
        RoAssert.assertEquals(listOf("getInstance"), FirebaseCrashlytics.calls.toList(), "只应调用 getInstance")
    }

    suite.test("SDK 抛出的异常能穿出适配器（宿主可隔离）") {
        FirebaseCrashlytics.reset()
        FirebaseCrashlytics.failure = IllegalStateException("sdk boom")
        val thrown = RoAssert.assertThrows("应当抛出异常") { adapter.init(context, 1_000) }
        RoAssert.assertTrue(thrown is RoAdapterException, "异常应被包装成 RoAdapterException，实际：$thrown")
        RoAssert.assertCauseChainContains(
            IllegalStateException::class.java,
            thrown,
            "cause 链里应保留 SDK 原始异常",
        )
    }

    suite.test("重复 init 不崩（C7）") {
        FirebaseCrashlytics.reset()
        adapter.init(context, 1_000)
        adapter.init(context, 1_000)
        RoAssert.assertEquals(2, FirebaseCrashlytics.calls.count { it == "getInstance" }, "应记录两次调用")
    }

    suite.exit()
}
