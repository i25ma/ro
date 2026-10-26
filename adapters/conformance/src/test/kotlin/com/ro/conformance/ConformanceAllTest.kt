@file:JvmName("ConformanceAllTest")

package com.ro.conformance

import kotlin.system.exitProcess

/**
 * conformance 模块的 **总入口**：把两个测试套件一起跑。
 *
 * - `runScannerTests()`：扫描器自身的测试（能抓违规、不误报）；
 * - `runConformanceSuiteTests()`：C1 / C2 / C3 / C7 + 注册表 + 静态扫描。
 */
fun main() {
    val scannerCode = runScannerTests()
    val suiteCode = runConformanceSuiteTests()
    val code = if (scannerCode == 0 && suiteCode == 0) 0 else 1
    exitProcess(code)
}
