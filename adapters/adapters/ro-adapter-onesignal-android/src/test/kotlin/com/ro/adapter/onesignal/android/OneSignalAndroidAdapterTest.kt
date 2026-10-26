@file:JvmName("OneSignalAndroidAdapterTest")

package com.ro.adapter.onesignal.android

import com.onesignal.OneSignal
import com.ro.adapter.RoAdapterException
import com.ro.adapter.RoContext
import com.ro.adapter.testkit.RoAssert
import com.ro.adapter.testkit.RoTestSuite

/** OneSignal Android 适配器的单元测试。 */
fun main() {
    val suite = RoTestSuite("OneSignal · Android")
    val adapter = OneSignalAndroidAdapter()
    val context = RoContext(appContext = Any())

    suite.test("sdkId == 2（spec/sdk-enum.json）") {
        RoAssert.assertEquals(2, adapter.sdkId, "sdkId 与 spec/sdk-enum.json 不一致")
    }

    suite.test("adapterId == 4（spec/adapter-enum.json）") {
        RoAssert.assertEquals(4, adapter.adapterId, "adapterId 与 spec/adapter-enum.json 不一致")
    }

    suite.test("artifact 命名符合 ro-adapter-<sdk>-<platform>") {
        RoAssert.assertEquals("ro-adapter-onesignal-android", adapter.artifactName, "artifact 名不对")
    }

    suite.test("requiresMainThread == false") {
        RoAssert.assertFalse(adapter.requiresMainThread, "OneSignal 初始化不应占用主线程")
    }

    suite.test("init() 确实调用了 SDK 的 init 入口") {
        OneSignal.reset()
        adapter.init(context, timeoutMs = 1_000)
        RoAssert.assertTrue(
            OneSignal.calls.contains("init"),
            "stub 没记录到 init 调用，实际：${OneSignal.calls}",
        )
    }

    suite.test("init() 没有调用 SDK 之外的任何入口") {
        OneSignal.reset()
        adapter.init(context, timeoutMs = 1_000)
        RoAssert.assertEquals(listOf("init"), OneSignal.calls.toList(), "只应调用 init 入口")
    }

    suite.test("SDK 抛出的异常能穿出适配器（宿主可隔离）") {
        OneSignal.reset()
        OneSignal.failure = IllegalStateException("sdk boom")
        val thrown = RoAssert.assertThrows("应当抛出异常") { adapter.init(context, 1_000) }
        RoAssert.assertTrue(thrown is RoAdapterException, "异常应被包装成 RoAdapterException，实际：$thrown")
        RoAssert.assertCauseChainContains(
            IllegalStateException::class.java,
            thrown,
            "cause 链里应保留 SDK 原始异常",
        )
    }

    suite.test("重复 init 不崩（C7）") {
        OneSignal.reset()
        adapter.init(context, 1_000)
        adapter.init(context, 1_000)
        RoAssert.assertEquals(2, OneSignal.calls.count { it == "init" }, "应记录两次调用")
    }

    suite.exit()
}
