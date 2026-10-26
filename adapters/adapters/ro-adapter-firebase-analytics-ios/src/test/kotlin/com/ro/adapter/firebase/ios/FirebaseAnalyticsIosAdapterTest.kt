@file:JvmName("FirebaseAnalyticsIosAdapterTest")

package com.ro.adapter.firebase.ios

import com.ro.adapter.RoAdapterException
import com.ro.adapter.RoContext
import com.ro.adapter.testkit.RoAssert
import com.ro.adapter.testkit.RoTestSuite
import com.ro.stub.ios.firebase.FIRAnalytics

/** Firebase Analytics iOS 契约锚点的单元测试。 */
fun main() {
    val suite = RoTestSuite("Firebase Analytics · iOS（契约锚点）")
    val adapter = FirebaseAnalyticsIosAdapter()
    val context = RoContext(appContext = Any())

    suite.test("sdkId == 3（spec/sdk-enum.json）") {
        RoAssert.assertEquals(3, adapter.sdkId, "sdkId 与 spec/sdk-enum.json 不一致")
    }

    suite.test("adapterId == 7（spec/adapter-enum.json）") {
        RoAssert.assertEquals(7, adapter.adapterId, "adapterId 与 spec/adapter-enum.json 不一致")
    }

    suite.test("artifact 命名符合 ro-adapter-<sdk>-<platform>") {
        RoAssert.assertEquals(
            "ro-adapter-firebase-analytics-ios",
            adapter.artifactName,
            "artifact 名不对",
        )
    }

    suite.test("requiresMainThread == false") {
        RoAssert.assertFalse(adapter.requiresMainThread, "Firebase(iOS) 初始化不应占用主线程")
    }

    suite.test("Swift 侧入口与 sdk-enum.json 的 iOS 锚点一致") {
        RoAssert.assertEquals("FIRAnalytics", adapter.swiftSymbol, "swiftSymbol 不对")
        RoAssert.assertEquals("configure()", adapter.swiftEntryPoint, "swiftEntryPoint 不对")
    }

    suite.test("init() 确实调用了 SDK 的初始化锚点") {
        FIRAnalytics.reset()
        adapter.init(context, timeoutMs = 1_000)
        RoAssert.assertTrue(
            FIRAnalytics.calls.contains("configure"),
            "stub 没记录到 configure 调用，实际：${FIRAnalytics.calls}",
        )
    }

    suite.test("init() 没有调用 SDK 之外的任何入口") {
        FIRAnalytics.reset()
        adapter.init(context, timeoutMs = 1_000)
        RoAssert.assertEquals(listOf("configure"), FIRAnalytics.calls.toList(), "只应调用 configure 入口")
    }

    suite.test("SDK 抛出的异常能穿出适配器（宿主可隔离）") {
        FIRAnalytics.reset()
        FIRAnalytics.failure = IllegalStateException("sdk boom")
        val thrown = RoAssert.assertThrows("应当抛出异常") { adapter.init(context, 1_000) }
        RoAssert.assertTrue(thrown is RoAdapterException, "异常应被包装成 RoAdapterException，实际：$thrown")
        RoAssert.assertCauseChainContains(
            IllegalStateException::class.java,
            thrown,
            "cause 链里应保留 SDK 原始异常",
        )
    }

    suite.test("重复 init 不崩（C7）") {
        FIRAnalytics.reset()
        adapter.init(context, 1_000)
        adapter.init(context, 1_000)
        RoAssert.assertEquals(2, FIRAnalytics.calls.count { it == "configure" }, "应记录两次调用")
    }

    suite.exit()
}
