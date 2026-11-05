@file:JvmName("SourceScannerTest")

package com.ro.conformance

import com.ro.adapter.testkit.RoAssert
import com.ro.adapter.testkit.RoTestSuite
import java.io.File

/**
 * 静态扫描器自身的测试。
 *
 * 两个方向都必须成立：
 *  1. 扫描器 **能** 抓到故意违规的样本；
 *  2. 扫描器 **不会** 在真实适配器上误报。
 *
 * @return 退出码（0 = 全过）
 */
fun runScannerTests(): Int {
    val suite = RoTestSuite("conformance · 静态扫描器")
    val layout = RoRepoLayout.locate()
    val scanner = SourceScanner()

    val fixtureDir = File(layout.adaptersDir, "conformance/fixtures/violating")
    val fixtureScope = ScanScope(module = "violating-fixture", sdkKey = SdkSymbolTable.APPSFLYER)

    suite.test("能找到反面样本目录") {
        RoAssert.assertTrue(fixtureDir.isDirectory, "反面样本目录不存在：$fixtureDir")
    }

    val fixtureViolations = scanner.scanDirectory(fixtureDir, layout.repoRoot, fixtureScope)

    suite.test("反面样本被判出 C4（自行判断同意状态）") {
        val hits = fixtureViolations.filter { it.rule == "C4" }
        RoAssert.assertTrue(hits.isNotEmpty(), "C4 应当被触发，实际违例：$fixtureViolations")
    }

    suite.test("反面样本被判出 C5（读系统时钟）") {
        val hits = fixtureViolations.filter { it.rule == "C5" }
        RoAssert.assertTrue(hits.isNotEmpty(), "C5 应当被触发，实际违例：$fixtureViolations")
    }

    suite.test("反面样本被判出 C6（调用了其它 SDK）") {
        val hits = fixtureViolations.filter { it.rule == "C6" }
        RoAssert.assertTrue(hits.isNotEmpty(), "C6 应当被触发，实际违例：$fixtureViolations")
    }

    suite.test("反面样本的每条违例都指出了行号与片段") {
        fixtureViolations.forEach {
            RoAssert.assertTrue(it.line > 0, "违例缺少行号：$it")
            RoAssert.assertTrue(it.snippet.isNotBlank(), "违例缺少代码片段：$it")
        }
    }

    suite.test("注释与字符串里的内容不算违例（spec §5.2 的文本级语义）") {
        val text = """
            package demo
            // if (consentGranted) { OneSignal.init(null, null) }
            val doc = "System.currentTimeMillis()"
            val name = "consentGranted"
        """.trimIndent()
        val found = scanner.scanText(text, "demo/Sample.kt", fixtureScope)
        RoAssert.assertTrue(
            found.isEmpty(),
            "注释 / 字符串里的内容不应被判为违例，实际：$found",
        )
    }

    suite.test("真实适配器（全部被测的）都通过 C4/C5/C6 扫描") {
        // ⚠️ 模块清单 **从 conformance 套件借**，不在这里手写第二份 ——
        //    两份清单迟早会漂，而漂掉的那一份会让这条断言悄悄少扫一个模块。
        val modules = ConformanceSuite(layout).scannedModules
        RoAssert.assertTrue(modules.isNotEmpty(), "被测适配器清单是空的（空转不算通过）")
        modules.forEach { (module, sdkKey) ->
            val scope = ScanScope(module = module, sdkKey = sdkKey)
            val found = scanner.scanDirectory(
                File(layout.adapterModulesDir, "$module/src/main/kotlin"),
                layout.repoRoot,
                scope,
            )
            RoAssert.assertTrue(found.isEmpty(), "$module 出现扫描违例：$found")
        }
    }

    suite.test("适配器模板同样通过扫描") {
        val scope = ScanScope(module = "adapter-sdk", sdkKey = SdkSymbolTable.TEMPLATE)
        val found = scanner.scanDirectory(
            File(layout.adaptersDir, "adapter-sdk/src/main/kotlin"),
            layout.repoRoot,
            scope,
        )
        RoAssert.assertTrue(found.isEmpty(), "模板出现扫描违例：$found")
    }

    suite.test("camelCase 分段能识别 consent / granted / denied") {
        RoAssert.assertTrue(
            SourceRules.segments("onConsentGranted").contains("consent"),
            "onConsentGranted 应能分出 consent",
        )
        RoAssert.assertTrue(
            SourceRules.segments("RoConsentHook").contains("consent"),
            "RoConsentHook 应能分出 consent",
        )
        RoAssert.assertTrue(
            SourceRules.segments("AppsFlyerAndroidHostStateHook").none {
                it in SourceRules.CONSENT_SEGMENTS
            },
            "AppsFlyerAndroidHostStateHook 不应被当成同意相关",
        )
    }

    return suite.finish()
}
