package com.ro.json

/**
 * **极简 JSON**（零第三方依赖）。
 *
 * 为什么手写：本仓要求 **离线可构建**，而 kotlin-stdlib 不含 JSON；
 * 本机 Gradle 缓存里也没有任何 JSON 库可离线解析。遥测只需要写/读
 * **约 30 个已知字段**，手写一个几百行的读写器远比引入依赖更可控。
 *
 * 能力边界（刻意做小）：
 *  - 解析：对象 / 数组 / 字符串（含 `\uXXXX` 转义）/ 整数（Long）/ 小数（Double）/
 *    布尔 / null；
 *  - 序列化：对象（保持插入顺序）/ 数组 / 字符串 / 数字 / 布尔 / null；
 *  - 不支持：注释、尾随逗号、流式解析。
 *
 * 数字策略：整数一律解析为 [Long]（`executed_mask` 是 u64，用 Double 会有精度风险）。
 */
object MiniJson {

    // ------------------------------------------------------------------ 解析

    /** 解析一段 JSON 文本，返回 `Map` / `List` / `String` / `Long` / `Double` / `Boolean` / `null`。 */
    fun parse(text: String): Any? {
        val parser = Parser(text)
        val value = parser.parseValue()
        parser.skipWhitespace()
        if (!parser.atEnd()) throw JsonException("JSON 结尾有多余内容，位置 ${parser.position}")
        return value
    }

    /** 解析一段 JSON 文本并要求它是对象。 */
    @Suppress("UNCHECKED_CAST")
    fun parseObject(text: String): Map<String, Any?> {
        val value = parse(text)
        if (value !is Map<*, *>) throw JsonException("期望一个 JSON 对象，实际是 ${value?.javaClass?.simpleName}")
        return value as Map<String, Any?>
    }

    /** 解析一段 JSON 文本并要求它是数组。 */
    @Suppress("UNCHECKED_CAST")
    fun parseArray(text: String): List<Any?> {
        val value = parse(text)
        if (value !is List<*>) throw JsonException("期望一个 JSON 数组，实际是 ${value?.javaClass?.simpleName}")
        return value as List<Any?>
    }

    /** JSON 解析失败。 */
    class JsonException(message: String) : RuntimeException(message)

    private class Parser(private val text: String) {
        var position: Int = 0
            private set

        fun atEnd(): Boolean = position >= text.length

        fun skipWhitespace() {
            while (position < text.length) {
                val c = text[position]
                if (c == ' ' || c == '\t' || c == '\n' || c == '\r') position++ else break
            }
        }

        fun parseValue(): Any? {
            skipWhitespace()
            if (atEnd()) throw JsonException("JSON 内容为空")
            return when (val c = text[position]) {
                '{' -> parseObjectValue()
                '[' -> parseArrayValue()
                '"' -> parseString()
                't' -> parseLiteral("true", true)
                'f' -> parseLiteral("false", false)
                'n' -> parseLiteral("null", null)
                else -> {
                    if (c == '-' || c in '0'..'9') parseNumber()
                    else throw JsonException("无法解析的字符 '$c'，位置 $position")
                }
            }
        }

        private fun parseObjectValue(): Map<String, Any?> {
            expect('{')
            val result = LinkedHashMap<String, Any?>()
            skipWhitespace()
            if (peek() == '}') {
                position++
                return result
            }
            while (true) {
                skipWhitespace()
                val key = parseString()
                skipWhitespace()
                expect(':')
                result[key] = parseValue()
                skipWhitespace()
                when (val c = next()) {
                    ',' -> continue
                    '}' -> return result
                    else -> throw JsonException("对象里出现意外字符 '$c'，位置 ${position - 1}")
                }
            }
        }

        private fun parseArrayValue(): List<Any?> {
            expect('[')
            val result = ArrayList<Any?>()
            skipWhitespace()
            if (peek() == ']') {
                position++
                return result
            }
            while (true) {
                result.add(parseValue())
                skipWhitespace()
                when (val c = next()) {
                    ',' -> continue
                    ']' -> return result
                    else -> throw JsonException("数组里出现意外字符 '$c'，位置 ${position - 1}")
                }
            }
        }

        private fun parseString(): String {
            expect('"')
            val sb = StringBuilder()
            while (true) {
                if (atEnd()) throw JsonException("字符串没有闭合")
                when (val c = text[position++]) {
                    '"' -> return sb.toString()
                    '\\' -> {
                        if (atEnd()) throw JsonException("转义符后面没有内容")
                        when (val esc = text[position++]) {
                            '"' -> sb.append('"')
                            '\\' -> sb.append('\\')
                            '/' -> sb.append('/')
                            'b' -> sb.append('\b')
                            'f' -> sb.append('\u000C')
                            'n' -> sb.append('\n')
                            'r' -> sb.append('\r')
                            't' -> sb.append('\t')
                            'u' -> {
                                if (position + 4 > text.length) throw JsonException("\\u 转义不完整")
                                val hex = text.substring(position, position + 4)
                                position += 4
                                sb.append(hex.toInt(16).toChar())
                            }
                            else -> throw JsonException("未知转义 '\\$esc'，位置 ${position - 1}")
                        }
                    }
                    else -> sb.append(c)
                }
            }
        }

        private fun parseNumber(): Any {
            val start = position
            if (peek() == '-') position++
            var isFloat = false
            while (!atEnd()) {
                val c = text[position]
                if (c in '0'..'9') {
                    position++
                } else if (c == '.' || c == 'e' || c == 'E' || c == '+' || c == '-') {
                    isFloat = true
                    position++
                } else {
                    break
                }
            }
            val raw = text.substring(start, position)
            return if (isFloat) {
                raw.toDoubleOrNull() ?: throw JsonException("非法数字 '$raw'")
            } else {
                raw.toLongOrNull() ?: throw JsonException("非法整数 '$raw'")
            }
        }

        private fun <T> parseLiteral(literal: String, value: T): T {
            if (!text.startsWith(literal, position)) throw JsonException("期望 '$literal'，位置 $position")
            position += literal.length
            return value
        }

        private fun peek(): Char {
            if (atEnd()) throw JsonException("JSON 意外结束")
            return text[position]
        }

        private fun next(): Char {
            if (atEnd()) throw JsonException("JSON 意外结束")
            return text[position++]
        }

        private fun expect(c: Char) {
            if (atEnd() || text[position] != c) throw JsonException("期望 '$c'，位置 $position")
            position++
        }
    }

    // ------------------------------------------------------------------ 序列化

    /**
     * 把值序列化成 JSON 文本。
     *
     * 对象用 [LinkedHashMap] 保持 **插入顺序**（遥测字段顺序必须稳定）。
     */
    fun write(value: Any?): String {
        val sb = StringBuilder()
        writeTo(sb, value)
        return sb.toString()
    }

    /** 把值追加到已有的 [StringBuilder]（避免额外拷贝）。 */
    fun writeTo(sb: StringBuilder, value: Any?) {
        when (value) {
            null -> sb.append("null")
            is String -> writeString(sb, value)
            is Boolean -> sb.append(if (value) "true" else "false")
            is Int, is Long, is Short, is Byte -> sb.append(value.toString())
            is Double -> {
                if (value == Math.floor(value) && !value.isInfinite()) {
                    sb.append(value.toLong().toString())
                } else {
                    sb.append(value.toString())
                }
            }
            is Float -> writeTo(sb, value.toDouble())
            is Map<*, *> -> {
                sb.append('{')
                var first = true
                for ((k, v) in value) {
                    if (!first) sb.append(',')
                    first = false
                    writeString(sb, k.toString())
                    sb.append(':')
                    writeTo(sb, v)
                }
                sb.append('}')
            }
            is Iterable<*> -> {
                sb.append('[')
                var first = true
                for (v in value) {
                    if (!first) sb.append(',')
                    first = false
                    writeTo(sb, v)
                }
                sb.append(']')
            }
            is Array<*> -> writeTo(sb, value.asList())
            else -> writeString(sb, value.toString())
        }
    }

    /** 把字符串写成合法的 JSON 字符串字面量（含引号）。 */
    fun writeString(sb: StringBuilder, value: String) {
        sb.append('"')
        for (c in value) {
            when (c) {
                '"' -> sb.append("\\\"")
                '\\' -> sb.append("\\\\")
                '\n' -> sb.append("\\n")
                '\r' -> sb.append("\\r")
                '\t' -> sb.append("\\t")
                '\b' -> sb.append("\\b")
                '\u000C' -> sb.append("\\f")
                else -> if (c < ' ') {
                    sb.append("\\u")
                    val hex = Integer.toHexString(c.code)
                    for (i in hex.length until 4) sb.append('0')
                    sb.append(hex)
                } else {
                    sb.append(c)
                }
            }
        }
        sb.append('"')
    }

    /** 转义一个字符串（不含外层引号）。 */
    fun escape(value: String): String {
        val sb = StringBuilder()
        writeString(sb, value)
        return sb.substring(1, sb.length - 1)
    }
}
