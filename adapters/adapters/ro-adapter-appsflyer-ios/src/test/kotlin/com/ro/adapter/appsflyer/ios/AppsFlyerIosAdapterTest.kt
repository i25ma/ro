@file:JvmName("AppsFlyerIosAdapterTest")

package com.ro.adapter.appsflyer.ios

import com.ro.adapter.RoAdapterException
import com.ro.adapter.RoContext
import com.ro.adapter.testkit.RoAssert
import com.ro.adapter.testkit.RoTestSuite
import com.ro.stub.ios.appsflyer.AppsFlyerLib

/** AppsFlyer iOS 契约锚点的单元测试。 */
fun main() {
    val suite = RoTestSuite("AppsFlyer · iOS（契约锚点）")
    val adapter = AppsFlyerIosAdapter(appId = "unit-test-app-id", devKey = "unit-test-dev-key")
    val context = RoContext(appContext = Any())

    suite.test("sdkId == 0（spec/sdk-enum.json）") {
        RoAssert.assertEquals(0, adapter.sdkId, "sdkId 与 spec/sdk-enum.json 不一致")
    }

    suite.test("adapterId == 1（spec/adapter-enum.json）") {
        RoAssert.assertEquals(1, adapter.adapterId, "adapterId 与 spec/adapter-enum.json 不一致")
    }

    suite.test("artifact 命名符合 ro-adapter-<sdk>-<platform>") {
        RoAssert.assertEquals("ro-adapter-appsflyer-ios", adapter.artifactName, "artifact 名不对")
    }

    suite.test("平台 = ios") {
        RoAssert.assertEquals("ios", adapter.platform.wireName, "platform 应为 ios")
    }

    suite.test("requiresMainThread == false") {
        RoAssert.assertFalse(adapter.requiresMainThread, "AppsFlyer(iOS) 初始化不应占用主线程")
    }

    suite.test("Swift 侧入口与 sdk-enum.json 的 iOS 锚点一致") {
        RoAssert.assertEquals("AppsFlyerLib", adapter.swiftSymbol, "swiftSymbol 不对")
        RoAssert.assertEquals("start(Options, completionHandler:)", adapter.swiftEntryPoint, "swiftEntryPoint 不对")
    }

    suite.test("init() 确实调用了 SDK 的初始化锚点") {
        AppsFlyerLib.reset()
        adapter.init(context, timeoutMs = 1_000)
        RoAssert.assertTrue(
            AppsFlyerLib.calls.contains("start"),
            "stub 没记录到 start 调用，实际：${AppsFlyerLib.calls}",
        )
    }

    suite.test("init() 没有调用 SDK 之外的任何入口") {
        AppsFlyerLib.reset()
        adapter.init(context, timeoutMs = 1_000)
        RoAssert.assertEquals(listOf("start"), AppsFlyerLib.calls.toList(), "只应调用 start 入口")
    }

    suite.test("SDK 抛出的异常能穿出适配器（宿主可隔离）") {
        AppsFlyerLib.reset()
        AppsFlyerLib.failure = IllegalStateException("sdk boom")
        val thrown = RoAssert.assertThrows("应当抛出异常") { adapter.init(context, 1_000) }
        RoAssert.assertTrue(thrown is RoAdapterException, "异常应被包装成 RoAdapterException，实际：$thrown")
        RoAssert.assertCauseChainContains(
            IllegalStateException::class.java,
            thrown,
            "cause 链里应保留 SDK 原始异常",
        )
    }

    suite.test("重复 init 不崩（C7）") {
        AppsFlyerLib.reset()
        adapter.init(context, 1_000)
        adapter.init(context, 1_000)
        RoAssert.assertEquals(2, AppsFlyerLib.calls.count { it == "start" }, "应记录两次调用")
    }

    suite.exit()
}
