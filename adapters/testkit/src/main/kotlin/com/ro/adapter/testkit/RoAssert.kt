package com.ro.adapter.testkit

/**
 * 零依赖断言工具。
 *
 * 为什么不引 JUnit / kotlin-test：那两个都需要从远端解析，
 * 而本仓要求 **离线可构建**（见 `adapters/build.gradle.kts` 的说明）。
 */
object RoAssert {

    fun fail(message: String): Nothing = throw RoAssertionError(message)

    fun assertTrue(condition: Boolean, message: String) {
        if (!condition) fail(message)
    }

    fun assertFalse(condition: Boolean, message: String) {
        if (condition) fail(message)
    }

    fun assertEquals(expected: Any?, actual: Any?, message: String) {
        if (expected != actual) {
            fail("$message\n  期望: $expected\n  实际: $actual")
        }
    }

    fun assertNotNull(value: Any?, message: String) {
        if (value == null) fail(message)
    }

    fun assertNull(value: Any?, message: String) {
        if (value != null) fail("$message\n  期望 null，实际: $value")
    }

    /**
     * 断言 [block] 抛出异常，并返回该异常。
     */
    fun assertThrows(message: String, block: () -> Unit): Throwable {
        try {
            block()
        } catch (t: Throwable) {
            return t
        }
        fail("$message\n  期望抛出异常，实际正常返回")
    }

    /**
     * 断言异常链里能找到 [type]（沿 `cause` 链向上找）。
     */
    fun assertCauseChainContains(type: Class<*>, thrown: Throwable, message: String) {
        var current: Throwable? = thrown
        while (current != null) {
            if (type.isInstance(current)) return
            current = current.cause
        }
        fail("$message\n  异常链里没有 ${type.simpleName}：$thrown")
    }
}

class RoAssertionError(message: String) : AssertionError(message)
