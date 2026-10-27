package com.ro.test

import com.ro.core.telemetry.EventId
import com.ro.testkit.Check
import com.ro.testkit.SourceScan
import com.ro.testkit.TestRegistry
import java.io.File

/**
 * **`event_id` 冻结向量的断言**（遥测规范 §5.1）。
 *
 * ## 为什么必须有这一组断言
 *
 * v1.1 的规范只规定了输入 **顺序**，没规定 **字节编码**，于是三份实现各写各的：
 * Kotlin 端 `0x00` 分隔符、Swift 端 FNV-1a 64、服务端兜底第三种顺序。
 * 三份实现**各自自洽**、各自测试全绿，**却从不产生相同的 `event_id`**。
 *
 * 原因很简单：**原来的测试只断言「确定性」和「互异性」** ——
 * 「同样的输入给同样的输出」「不同的输入给不同的输出」，
 * **从来没断言过「两端对同一组输入给出同一个值」**。
 * 各自自洽的测试，证不了跨端一致。
 *
 * 这一组断言就是那根缺失的钉子：Kotlin 端、Swift 端、服务端兜底
 * **各自读同一份冻结向量**。任何一端改了算法，它这一侧立刻红。
 *
 * 向量文件：`golden/telemetry/event_id_vectors.txt`
 * （由 `scripts/lib/event_id.py` 从规范 §5.1 生成并核对）。
 */
fun eventIdVectorSuite(r: TestRegistry) {
    r.suite("EventIdVectors") {

        test("冻结向量的每一行都与本实现一致（遥测规范 §5.1）") {
            val file = SourceScan.eventIdVectorsFile()
            val rows = readEventIdVectors(file)
            Check.assertTrue(rows.isNotEmpty(), "冻结向量文件里没有任何用例：${file.path}")
            for ((id, sessionId, sdkId, eventType, seq, expected) in rows) {
                val actual = EventId.compute(sessionId, sdkId, eventType, seq)
                Check.assertEquals(
                    expected,
                    actual,
                    "向量 $id 的 event_id 不一致（session=$sessionId sdk=$sdkId type=$eventType seq=$seq）",
                )
            }
        }

        test("向量文件本身格式合法：6 列、expected 是 32 个小写十六进制字符") {
            val file = SourceScan.eventIdVectorsFile()
            var dataLines = 0
            file.readLines(Charsets.UTF_8).forEach { raw ->
                val line = raw.trim()
                if (line.isEmpty() || line.startsWith("#")) return@forEach
                dataLines++
                val cells = line.split("|").map { it.trim() }
                Check.assertEquals(6, cells.size, "向量文件第 ${dataLines} 行不是 6 列：$line")
                Check.assertTrue(
                    Regex("^[0-9a-f]{32}$").matches(cells[5]),
                    "向量文件第 ${dataLines} 行的 expected 不是 32 个小写十六进制字符：${cells[5]}",
                )
                Check.assertTrue(
                    cells[2].toInt() >= EventId.NO_SDK_ID,
                    "向量文件第 ${dataLines} 行的 sdk_id 小于 NO_SDK_ID：${cells[2]}",
                )
            }
            Check.assertTrue(dataLines > 0, "冻结向量文件里没有任何数据行：${file.path}")
        }

        test("规范编码是自定界的：session_id 的拼接歧义不会造成碰撞") {
            // 分隔符式编码在 "ab"+"c" 与 "a"+"bc" 上会撞；
            // 长度前缀式编码不会。这条断言把「必须自定界」钉死。
            val a = EventId.compute("ab", 0, "ro.sdk.init.end", 0)
            val b = EventId.compute("a", 0, "ro.sdk.init.end", 0)
            Check.assertNotEquals(a, b, "不同 session_id 必须得到不同的 event_id")
        }

        test("seq 越出 uint32 范围时必须显式失败（协议字段是 uint32，规范 §3）") {
            var threw = false
            try {
                EventId.compute("s-1", 0, "ro.sdk.init.end", 0x1_0000_0000L)
            } catch (e: IllegalArgumentException) {
                threw = true
            }
            Check.assertTrue(threw, "seq 超出 uint32 范围时必须抛 IllegalArgumentException，不能静默截断")
        }
    }
}

/**
 * 读冻结向量文件。
 *
 * 格式：`id | session_id | sdk_id | event_type | seq | expected`（6 列，`|` 分隔）。
 *
 * ⚠️ **未知形态不放过**：列数不对 / 数字不合法 / expected 不是 32 位小写十六进制，
 * 一律**判失败**并说明是哪一行 —— 绝不静默跳过。
 * 一个会静默放过新写法的解析器，和没有解析器一样危险。
 */
private data class EventIdVectorRow(
    val id: String,
    val sessionId: String,
    val sdkId: Int,
    val eventType: String,
    val seq: Long,
    val expected: String,
)

private fun readEventIdVectors(file: File): List<EventIdVectorRow> {
    val rows = mutableListOf<EventIdVectorRow>()
    file.readLines(Charsets.UTF_8).forEachIndexed { index, raw ->
        val line = raw.trim()
        if (line.isEmpty() || line.startsWith("#")) return@forEachIndexed
        val lineno = index + 1
        val cells = line.split("|").map { it.trim() }
        if (cells.size != 6) {
            throw IllegalStateException("冻结向量第 $lineno 行不是 6 列（实得 ${cells.size}）：$line")
        }
        val sdkId = cells[2].toIntOrNull()
            ?: throw IllegalStateException("冻结向量第 $lineno 行的 sdk_id 不是整数：${cells[2]}")
        val seq = cells[4].toLongOrNull()
            ?: throw IllegalStateException("冻结向量第 $lineno 行的 seq 不是整数：${cells[4]}")
        val expected = cells[5]
        if (!Regex("^[0-9a-f]{32}$").matches(expected)) {
            throw IllegalStateException("冻结向量第 $lineno 行的 expected 不是 32 个小写十六进制字符：$expected")
        }
        rows += EventIdVectorRow(cells[0], cells[1], sdkId, cells[3], seq, expected)
    }
    return rows
}
