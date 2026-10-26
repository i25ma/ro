package com.ro.testkit

/**
 * **零依赖的测试骨架**。
 *
 * 为什么不用 kotlin("test") / JUnit：本机 Gradle 缓存里只有 `kotlin-stdlib`，
 * 没有 `kotlin-test`、也没有 `junit-platform-engine`——**离线解析不了**。
 * 为了保住「离线可构建」这条硬约束，测试改用纯 `main()` 运行器：
 * 断言失败 → 抛 [AssertionError] → 进程退出码非 0 → Gradle 构建失败。
 */

/** 断言失败。 */
class TestFailure(message: String) : AssertionError(message)

/** 一组测试用例。 */
class TestSuite(val name: String) {

    /** 用例名 → 用例体（保持插入顺序）。 */
    val cases = LinkedHashMap<String, () -> Unit>()

    /** 注册一个用例。 */
    fun test(name: String, body: () -> Unit) {
        cases[name] = body
    }
}

/** 测试注册表（一次运行全部用例）。 */
class TestRegistry {

    private val suites = LinkedHashMap<String, TestSuite>()

    /** 注册一组用例。 */
    fun suite(name: String, block: TestSuite.() -> Unit): TestSuite {
        val suite = TestSuite(name)
        suite.block()
        suites[name] = suite
        return suite
    }

    /**
     * 跑全部用例。
     *
     * @return 失败的用例数。
     */
    fun run(): Int {
        var passed = 0
        var failed = 0
        for (suite in suites.values) {
            for ((caseName, body) in suite.cases) {
                try {
                    body()
                    passed++
                    println("[PASS] ${suite.name} :: $caseName")
                } catch (t: Throwable) {
                    failed++
                    println("[FAIL] ${suite.name} :: $caseName")
                    println("       ${t::class.java.simpleName}: ${t.message}")
                    if (t !is AssertionError) {
                        t.stackTrace.take(4).forEach { println("       at $it") }
                    }
                }
            }
        }
        println("--------------------------------------------------------------")
        println("suites=${suites.size} tests=${passed + failed} passed=$passed failed=$failed")
        return failed
    }
}

/** 断言工具。 */
object Check {

    /** 断言为真。 */
    fun assertTrue(condition: Boolean, message: String) {
        if (!condition) throw TestFailure(message)
    }

    /** 断言为假。 */
    fun assertFalse(condition: Boolean, message: String) {
        if (condition) throw TestFailure(message)
    }

    /** 断言相等。 */
    fun assertEquals(expected: Any?, actual: Any?, message: String) {
        if (expected != actual) {
            throw TestFailure("$message\n       期望: $expected\n       实际: $actual")
        }
    }

    /** 断言不相等。 */
    fun assertNotEquals(unexpected: Any?, actual: Any?, message: String) {
        if (unexpected == actual) throw TestFailure("$message\n       不该等于: $unexpected")
    }

    /** 断言非 null。 */
    fun <T : Any> assertNotNull(value: T?, message: String): T {
        if (value == null) throw TestFailure(message)
        return value
    }

    /** 断言为 null。 */
    fun assertNull(value: Any?, message: String) {
        if (value != null) throw TestFailure("$message\n       期望 null，实际: $value")
    }

    /** 无条件失败。 */
    fun fail(message: String): Nothing = throw TestFailure(message)
}
