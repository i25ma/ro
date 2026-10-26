@file:JvmName("MaxIosAdapterTest")

package com.ro.adapter.max.ios

import com.ro.adapter.RoAdapterException
import com.ro.adapter.RoContext
import com.ro.adapter.testkit.RoAssert
import com.ro.adapter.testkit.RoTestSuite
import com.ro.stub.ios.applovin.ALSdk

/** AppLovin MAX iOS 契约锚点的单元测试。 */
fun main() {
    val suite = RoTestSuite("AppLovin MAX · iOS（契约锚点）")
    val adapter = MaxIosAdapter()
    val context = RoContext(appContext = Any())

    suite.test("sdkId == 1（spec/sdk-enum.json）") {
        RoAssert.assertEquals(1, adapter.sdkId, "sdkId 与 spec/sdk-enum.json 不一致")
    }

    suite.test("adapterId == 3（spec/adapter-enum.json）") {
        RoAssert.assertEquals(3, adapter.adapterId, "adapterId 与 spec/adapter-enum.json 不一致")
    }

    suite.test("artifact 命名符合 ro-adapter-<sdk>-<platform>") {
        RoAssert.assertEquals("ro-adapter-max-ios", adapter.artifactName, "artifact 名不对")
    }

    suite.test("requiresMainThread == false（T3.4：初始化移出主线程）") {
        RoAssert.assertFalse(adapter.requiresMainThread, "MAX(iOS) 初始化不应占用主线程")
    }

    suite.test("Swift 侧入口与 sdk-enum.json 的 iOS 锚点一致") {
        RoAssert.assertEquals("ALSdk", adapter.swiftSymbol, "swiftSymbol 不对")
        RoAssert.assertEquals(
            "startWithCompletionHandler(MediationInitCompletionHandler)",
            adapter.swiftEntryPoint,
            "swiftEntryPoint 不对",
        )
    }

    suite.test("init() 确实调用了 SDK 的初始化锚点") {
        ALSdk.reset()
        adapter.init(context, timeoutMs = 1_000)
        RoAssert.assertTrue(
            ALSdk.calls.contains("startWithCompletionHandler"),
            "stub 没记录到 startWithCompletionHandler 调用，实际：${ALSdk.calls}",
        )
    }

    suite.test("init() 没有调用 SDK 之外的任何入口") {
        ALSdk.reset()
        adapter.init(context, timeoutMs = 1_000)
        RoAssert.assertEquals(listOf("startWithCompletionHandler"), ALSdk.calls.toList(), "只应调用一个入口")
    }

    suite.test("SDK 抛出的异常能穿出适配器（宿主可隔离）") {
        ALSdk.reset()
        ALSdk.failure = IllegalStateException("sdk boom")
        val thrown = RoAssert.assertThrows("应当抛出异常") { adapter.init(context, 1_000) }
        RoAssert.assertTrue(thrown is RoAdapterException, "异常应被包装成 RoAdapterException，实际：$thrown")
        RoAssert.assertCauseChainContains(
            IllegalStateException::class.java,
            thrown,
            "cause 链里应保留 SDK 原始异常",
        )
    }

    suite.test("重复 init 不崩（C7）") {
        ALSdk.reset()
        adapter.init(context, 1_000)
        adapter.init(context, 1_000)
        RoAssert.assertEquals(2, ALSdk.calls.count { it == "startWithCompletionHandler" }, "应记录两次调用")
    }

    suite.exit()
}
