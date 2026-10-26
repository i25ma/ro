package com.ro.testkit

import kotlin.system.exitProcess

/**
 * **测试入口**。
 *
 * 由 Gradle 的 `roTest` 任务（JavaExec）拉起；任何用例失败 → 退出码非 0 → 构建失败。
 */
fun main() {
    val registry = TestRegistry()
    com.ro.test.registerAllSuites(registry)
    val failed = registry.run()
    if (failed > 0) {
        exitProcess(1)
    }
}
