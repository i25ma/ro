@file:JvmName("ConformanceSuiteTest")

package com.ro.conformance

import com.ro.adapter.testkit.RoAssert
import com.ro.adapter.testkit.RoTestSuite

/**
 * conformance 套件的整体测试：C1 / C2 / C3 / C7 + 注册表 + C4/C5/C6 扫描。
 *
 * 跑完会打印完整报告。
 *
 * @return 退出码（0 = 全过）
 */
fun runConformanceSuiteTests(): Int {
    val suite = RoTestSuite("conformance · C1/C2/C3/C7 + 注册表 + 静态扫描")
    val layout = RoRepoLayout.locate()

    suite.test("能定位到 ro/ 根目录") {
        RoAssert.assertTrue(layout.sdkEnumFile.isFile, "找不到 spec/sdk-enum.json：${layout.sdkEnumFile}")
        RoAssert.assertTrue(layout.adapterEnumFile.isFile, "找不到 spec/adapter-enum.json：${layout.adapterEnumFile}")
    }

    val report = ConformanceSuite(layout).run()
    println(report.render())

    suite.test("所有自动化检查项（C1/C2/C3/C7/REG/SCAN）全部通过") {
        RoAssert.assertTrue(
            report.failed.isEmpty(),
            "有失败项：\n" + report.failed.joinToString("\n") { "  [${it.rule}] ${it.subject}：${it.detail}" },
        )
    }

    suite.test("静态扫描没有发现任何违例") {
        RoAssert.assertTrue(
            report.violations.isEmpty(),
            "扫描违例：\n" + report.violations.joinToString("\n"),
        )
    }

    suite.test("C1 覆盖了全部 8 个适配器") {
        val c1 = report.results.filter { it.rule == "C1" }
        RoAssert.assertEquals(8, c1.size, "C1 应覆盖 8 个适配器")
        RoAssert.assertTrue(c1.all { it.passed }, "C1 有未通过项")
    }

    suite.test("C2 / C3 / C7 各自覆盖了全部 8 个适配器") {
        listOf("C2", "C3", "C7").forEach { rule ->
            val items = report.results.filter { it.rule == rule }
            RoAssert.assertEquals(8, items.size, "$rule 应覆盖 8 个适配器")
            RoAssert.assertTrue(items.all { it.passed }, "$rule 有未通过项")
        }
    }

    return suite.finish()
}
