@file:JvmName("ConformanceRunner")

package com.ro.conformance

import kotlin.system.exitProcess

/**
 * conformance 套件的命令行入口。
 *
 * 用法（在 `ro/adapters/` 下）：
 * ```
 * gradle :conformance:roTest
 * ```
 * 或直接运行本文件的 `main()`（需要 classpath 上有 adapter 模块与 stub）。
 *
 * 退出码：0 = 全过；1 = 有失败项或扫描违例。
 */
fun main(args: Array<String>) {
    val layout = RoRepoLayout.locate()
    println("仓库根目录：${layout.repoRoot}")
    val report = ConformanceSuite(layout).run()
    println(report.render())
    exitProcess(if (report.ok) 0 else 1)
}
