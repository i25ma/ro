package com.ro.conformance

/**
 * 极简 JSON 解析器。
 *
 * 为什么自己写：conformance 需要读 `spec/sdk-enum.json` / `spec/adapter-enum.json`
 * 来做 **自动** 交叉校验（C1），但本仓要求零第三方依赖（kotlin-test / JUnit 都解析不到）。
 *
 * 只支持 JSON 标准子集：对象、数组、字符串、数字、布尔、null。
 */
sealed interface Json {

    data class Obj(val fields: Map<String, Json>) : Json

    data class Arr(val items: List<Json>) : Json

    data class Str(val value: String) : Json

    data class Num(val value: Double) : Json

    data class Bool(val value: Boolean) : Json

    data object Null : Json
}

object MiniJson {

    fun parse(text: String): Json {
        val parser = Parser(text)
        val value = parser.readValue()
        parser.skipWhitespace()
        if (!parser.atEnd()) {
            throw IllegalArgumentException("JSON 结尾有多余内容，位置 ${parser.position}")
        }
        return value
    }

    fun parseFile(file: java.io.File): Json = parse(file.readText(Charsets.UTF_8))

    private class Parser(private val text: String) {

        var position: Int = 0

        fun atEnd(): Boolean = position >= text.length

        fun skipWhitespace() {
            while (position < text.length && text[position].isWhitespace()) position++
        }

        fun readValue(): Json {
            skipWhitespace()
            check(!atEnd()) { "JSON 意外结束" }
            return when (val c = text[position]) {
                '{' -> readObject()
                '[' -> readArray()
                '"' -> Json.Str(readString())
                't' -> readLiteral("true", Json.Bool(true))
                'f' -> readLiteral("false", Json.Bool(false))
                'n' -> readLiteral("null", Json.Null)
                else -> {
                    require(c == '-' || c.isDigit()) { "位置 $position 处出现非法字符 '$c'" }
                    readNumber()
                }
            }
        }

        private fun readLiteral(literal: String, value: Json): Json {
            require(text.startsWith(literal, position)) { "位置 $position 处期望 $literal" }
            position += literal.length
            return value
        }

        private fun readObject(): Json {
            position++ // {
            val fields = LinkedHashMap<String, Json>()
            skipWhitespace()
            if (position < text.length && text[position] == '}') {
                position++
                return Json.Obj(fields)
            }
            while (true) {
                skipWhitespace()
                val key = readString()
                skipWhitespace()
                require(position < text.length && text[position] == ':') { "位置 $position 处期望 ':'" }
                position++
                fields[key] = readValue()
                skipWhitespace()
                require(position < text.length) { "对象未闭合" }
                when (text[position]) {
                    ',' -> position++
                    '}' -> { position++; return Json.Obj(fields) }
                    else -> throw IllegalArgumentException("位置 $position 处期望 ',' 或 '}'")
                }
            }
        }

        private fun readArray(): Json {
            position++ // [
            val items = mutableListOf<Json>()
            skipWhitespace()
            if (position < text.length && text[position] == ']') {
                position++
                return Json.Arr(items)
            }
            while (true) {
                items += readValue()
                skipWhitespace()
                require(position < text.length) { "数组未闭合" }
                when (text[position]) {
                    ',' -> position++
                    ']' -> { position++; return Json.Arr(items) }
                    else -> throw IllegalArgumentException("位置 $position 处期望 ',' 或 ']'")
                }
            }
        }

        private fun readString(): String {
            require(position < text.length && text[position] == '"') { "位置 $position 处期望 '\"'" }
            position++
            val sb = StringBuilder()
            while (position < text.length) {
                val c = text[position]
                when {
                    c == '"' -> { position++; return sb.toString() }
                    c == '\\' -> {
                        position++
                        require(position < text.length) { "转义未完成" }
                        when (val esc = text[position]) {
                            '"' -> sb.append('"')
                            '\\' -> sb.append('\\')
                            '/' -> sb.append('/')
                            'b' -> sb.append('\b')
                            'f' -> sb.append('\u000C')
                            'n' -> sb.append('\n')
                            'r' -> sb.append('\r')
                            't' -> sb.append('\t')
                            'u' -> {
                                require(position + 4 < text.length) { "\\u 转义不完整" }
                                sb.append(text.substring(position + 1, position + 5).toInt(16).toChar())
                                position += 4
                            }
                            else -> throw IllegalArgumentException("位置 $position 处非法转义 \\$esc")
                        }
                        position++
                    }
                    else -> { sb.append(c); position++ }
                }
            }
            throw IllegalArgumentException("字符串未闭合")
        }

        private fun readNumber(): Json {
            val start = position
            if (position < text.length && text[position] == '-') position++
            while (position < text.length && (text[position].isDigit() || text[position] in ".eE+-")) position++
            return Json.Num(text.substring(start, position).toDouble())
        }
    }
}

/* ---------- 便捷访问器 ---------- */

fun Json.obj(key: String): Json? = (this as? Json.Obj)?.fields?.get(key)

fun Json.arr(key: String): List<Json> = (this as? Json.Obj)?.fields?.get(key).let { it as? Json.Arr }?.items ?: emptyList()

fun Json.str(key: String): String? = (this as? Json.Obj)?.fields?.get(key).let { it as? Json.Str }?.value

fun Json.int(key: String): Int? = (this as? Json.Obj)?.fields?.get(key).let { it as? Json.Num }?.value?.toInt()

fun Json.strValue(): String? = (this as? Json.Str)?.value

fun Json.intValue(): Int? = (this as? Json.Num)?.value?.toInt()
