@file:JvmName("MaxAndroidAdapterTest")

package com.ro.adapter.max.android

import com.applovin.sdk.AppLovinSdk
import com.ro.adapter.RoAdapterException
import com.ro.adapter.RoContext
import com.ro.adapter.testkit.RoAssert
import com.ro.adapter.testkit.RoTestSuite

/** AppLovin MAX Android 适配器的单元测试。 */
fun main() {
    val suite = RoTestSuite("AppLovin MAX · Android")
    val adapter = MaxAndroidAdapter()
    val context = RoContext(appContext = Any())

    suite.test("sdkId == 1（spec/sdk-enum.json）") {
        RoAssert.assertEquals(1, adapter.sdkId, "sdkId 与 spec/sdk-enum.json 不一致")
    }

    suite.test("adapterId == 2（spec/adapter-enum.json）") {
        RoAssert.assertEquals(2, adapter.adapterId, "adapterId 与 spec/adapter-enum.json 不一致")
    }

    suite.test("artifact 命名符合 ro-adapter-<sdk>-<platform>") {
        RoAssert.assertEquals("ro-adapter-max-android", adapter.artifactName, "artifact 名不对")
    }

    suite.test("requiresMainThread == false（T3.4：初始化移出主线程）") {
        RoAssert.assertFalse(adapter.requiresMainThread, "MAX 初始化不应占用主线程")
    }

    suite.test("init() 确实调用了 SDK 的 init 入口") {
        AppLovinSdk.reset()
        adapter.init(context, timeoutMs = 1_000)
        RoAssert.assertTrue(
            AppLovinSdk.calls.contains("initializeSdk"),
            "stub 没记录到 initializeSdk 调用，实际：${AppLovinSdk.calls}",
        )
    }

    suite.test("init() 没有调用 SDK 之外的任何入口") {
        AppLovinSdk.reset()
        adapter.init(context, timeoutMs = 1_000)
        RoAssert.assertEquals(listOf("initializeSdk"), AppLovinSdk.calls.toList(), "只应调用 initializeSdk")
    }

    suite.test("SDK 抛出的异常能穿出适配器（宿主可隔离）") {
        AppLovinSdk.reset()
        AppLovinSdk.failure = IllegalStateException("sdk boom")
        val thrown = RoAssert.assertThrows("应当抛出异常") { adapter.init(context, 1_000) }
        RoAssert.assertTrue(thrown is RoAdapterException, "异常应被包装成 RoAdapterException，实际：$thrown")
        RoAssert.assertCauseChainContains(
            IllegalStateException::class.java,
            thrown,
            "cause 链里应保留 SDK 原始异常",
        )
    }

    suite.test("重复 init 不崩（C7）") {
        AppLovinSdk.reset()
        adapter.init(context, 1_000)
        adapter.init(context, 1_000)
        RoAssert.assertEquals(2, AppLovinSdk.calls.count { it == "initializeSdk" }, "应记录两次调用")
    }

    suite.exit()
}
