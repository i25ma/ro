@file:JvmName("AppsFlyerAndroidAdapterTest")

package com.ro.adapter.appsflyer.android

import com.appsflyer.AppsFlyerLib
import com.ro.adapter.RoAdapterException
import com.ro.adapter.RoContext
import com.ro.adapter.testkit.RoAssert
import com.ro.adapter.testkit.RoTestSuite

/**
 * AppsFlyer Android 适配器的单元测试。
 *
 * 覆盖：sdkId / adapterId / requiresMainThread / stub 记录 / 异常穿出 / 重复 init 安全。
 */
fun main() {
    val suite = RoTestSuite("AppsFlyer · Android")
    val adapter = AppsFlyerAndroidAdapter(devKey = "unit-test-dev-key")
    val context = RoContext(appContext = Any())

    suite.test("sdkId == 0（spec/sdk-enum.json）") {
        RoAssert.assertEquals(0, adapter.sdkId, "sdkId 与 spec/sdk-enum.json 不一致")
    }

    suite.test("adapterId == 0（spec/adapter-enum.json）") {
        RoAssert.assertEquals(0, adapter.adapterId, "adapterId 与 spec/adapter-enum.json 不一致")
    }

    suite.test("artifact 命名符合 ro-adapter-<sdk>-<platform>") {
        RoAssert.assertEquals("ro-adapter-appsflyer-android", adapter.artifactName, "artifact 名不对")
    }

    suite.test("requiresMainThread == false") {
        RoAssert.assertFalse(adapter.requiresMainThread, "AppsFlyer 不应要求主线程")
    }

    suite.test("init() 确实调用了 SDK 的 init 入口") {
        AppsFlyerLib.reset()
        adapter.init(context, timeoutMs = 1_000)
        RoAssert.assertTrue(
            AppsFlyerLib.calls.contains("init"),
            "stub 没记录到 init 调用，实际：${AppsFlyerLib.calls}",
        )
    }

    suite.test("init() 没有调用 SDK 之外的任何入口") {
        AppsFlyerLib.reset()
        adapter.init(context, timeoutMs = 1_000)
        RoAssert.assertEquals(1, AppsFlyerLib.calls.size, "init 只应触发一次 SDK 调用")
        RoAssert.assertEquals("init", AppsFlyerLib.calls.first(), "只应调用 init 入口")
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
        RoAssert.assertEquals(2, AppsFlyerLib.calls.count { it == "init" }, "应记录两次 init")
    }

    suite.test("宿主显式回调只做转发，不自行判断") {
        AppsFlyerLib.reset()
        val hook = AppsFlyerAndroidHostStateHook()
        hook.onConsentGranted()
        hook.onConsentDenied()
        RoAssert.assertEquals(
            listOf("relayTrackingState:true", "relayTrackingState:false"),
            AppsFlyerLib.calls.toList(),
            "钩子应当只转发、不做其它事",
        )
    }

    suite.exit()
}
