@file:JvmName("TemplateAdapterTest")

package com.ro.adapter.template

import com.ro.adapter.RoAdapterException
import com.ro.adapter.RoContext
import com.ro.adapter.testkit.RoAssert
import com.ro.adapter.testkit.RoTestSuite
import com.ro.stub.template.ExampleSdk

/**
 * 模板自测：证明「骨架 + 假 SDK」这套结构能跑通。
 *
 * 复制模板后，把这些用例改成你 SDK 的真实断言。
 */
fun main() {
    val suite = RoTestSuite("adapter-sdk 模板")
    val adapter = TemplateAdapter(apiKey = "unit-test-key")
    val context = RoContext(appContext = Any())

    suite.test("骨架能调用 SDK 的初始化入口") {
        ExampleSdk.reset()
        adapter.init(context, timeoutMs = 1_000)
        RoAssert.assertTrue(
            ExampleSdk.calls.contains("initialize"),
            "没记录到 initialize 调用，实际：${ExampleSdk.calls}",
        )
    }

    suite.test("SDK 抛出的异常能穿出适配器") {
        ExampleSdk.reset()
        ExampleSdk.failure = IllegalStateException("sdk boom")
        val thrown = RoAssert.assertThrows("应当抛出异常") { adapter.init(context, 1_000) }
        RoAssert.assertTrue(thrown is RoAdapterException, "异常应被包装成 RoAdapterException")
        RoAssert.assertCauseChainContains(
            IllegalStateException::class.java,
            thrown,
            "cause 链里应保留 SDK 原始异常",
        )
    }

    suite.test("注册片段能登记到映射表") {
        val map = mutableMapOf<Int, () -> com.ro.adapter.RoAdapter>()
        TemplateRegistration.register(map)
        RoAssert.assertTrue(map.containsKey(TemplateRegistration.ADAPTER_ID), "注册片段没有登记 adapter_id")
        RoAssert.assertTrue(map[TemplateRegistration.ADAPTER_ID]?.invoke() != null, "注册片段创建不出适配器")
    }

    suite.exit()
}
