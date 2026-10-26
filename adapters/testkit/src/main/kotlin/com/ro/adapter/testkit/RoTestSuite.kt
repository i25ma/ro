package com.ro.adapter.testkit

/**
 * 极简测试运行器：一个 `main()` 跑一组 case，失败则 **以非 0 退出码结束**，
 * 于是 Gradle 的 `JavaExec` 任务会自然失败。
 */
class RoTestSuite(private val name: String) {

    private var passed = 0
    private var failed = 0
    private val failures = mutableListOf<String>()

    fun test(description: String, body: () -> Unit) {
        try {
            body()
            passed++
            println("  [PASS] $description")
        } catch (t: Throwable) {
            failed++
            val detail = "$description\n      ${t.message ?: t.toString()}"
            failures += detail
            println("  [FAIL] $description")
            println("      ${t.message ?: t.toString()}")
        }
    }

    /** 打印汇总；返回进程退出码（0 = 全过）。 */
    fun finish(): Int {
        println()
        println("=== $name: 通过 $passed / 失败 $failed ===")
        if (failed > 0) {
            println("失败明细：")
            failures.forEachIndexed { index, text -> println("  ${index + 1}. $text") }
            return 1
        }
        return 0
    }

    /** 打印汇总并直接结束进程（供 main() 调用）。 */
    fun exit(): Nothing {
        val code = finish()
        kotlin.system.exitProcess(code)
    }
}
