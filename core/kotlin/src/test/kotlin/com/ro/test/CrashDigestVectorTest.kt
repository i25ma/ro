package com.ro.test

import com.ro.core.govern.RoStackDigest
import com.ro.testkit.Check
import com.ro.testkit.SourceScan
import com.ro.testkit.TestRegistry
import java.io.File

/**
 * **崩溃栈摘要的冻结向量断言**（遥测规范 §3.1）。
 *
 * ## 为什么必须有这一组断言
 * ----------------------
 * `stack_digest` 是遥测里 **唯一** 允许承载崩溃信息的字段（原始堆栈绝不上报），
 * 而它的 **全部价值** 在于「同一个崩溃在不同运行、不同设备上摘要相同」。
 *
 * 端上现在有 **三份** 摘要实现：
 *   · Kotlin 端 `com.ro.core.govern.RoStackDigest`；
 *   · C 端 `ro_crash_digest`（`core/android-native/`，随 native 库进包体）；
 *   · Python 端 `hashlib`（规范的可执行形态）。
 *
 * 三份实现如果各写各的，就会出现「各自自洽、彼此不一致」——
 * 那正是本项目已经吃过亏的形状（`event_id` 三种算法）。
 *
 * 这一组断言让三份实现 **各读同一份冻结向量**：
 * `golden/crash/digest_vectors.txt`（真源）。
 * 任何一端改了算法，它这一侧立刻红。
 *
 * 向量文件：`golden/crash/digest_vectors.txt`
 * （格式与生成方式见该文件的头部注释；规范侧引用见遥测规范 §3.1）。
 */
fun crashDigestVectorSuite(r: TestRegistry) {
    r.suite("CrashDigestVectors") {

        test("冻结向量的每一行都与本实现一致（遥测规范 §3.1）") {
            val file = SourceScan.crashDigestVectorsFile()
            val rows = readCrashDigestVectors(file)
            Check.assertTrue(rows.isNotEmpty(), "冻结向量文件里没有任何用例：${file.path}")
            for ((id, input, expected) in rows) {
                val actual = RoStackDigest.of(input)
                Check.assertEquals(
                    expected,
                    actual,
                    "向量 $id 的 stack_digest 不一致（期望 $expected，实得 $actual）",
                )
            }
        }

        test("向量文件本身格式合法：3 列、expected 是 64 个小写十六进制字符") {
            val file = SourceScan.crashDigestVectorsFile()
            var dataLines = 0
            file.readLines(Charsets.UTF_8).forEach { raw ->
                val line = raw.trim()
                if (line.isEmpty() || line.startsWith("#")) return@forEach
                dataLines++
                val cells = line.split("|").map { it.trim() }
                Check.assertEquals(3, cells.size, "向量文件第 ${dataLines} 行不是 3 列：$line")
                Check.assertTrue(
                    Regex("^[0-9a-f]{64}$").matches(cells[2]),
                    "向量文件第 ${dataLines} 行的 expected 不是 64 个小写十六进制字符：${cells[2]}",
                )
                Check.assertTrue(
                    cells[1].isNotEmpty(),
                    "向量文件第 ${dataLines} 行的输入是空的",
                )
            }
            Check.assertTrue(dataLines > 0, "冻结向量文件里没有任何数据行：${file.path}")
        }

        test("空栈必须返回 null，而不是空串或 64 个 0") {
            // 空串会污染服务端的语义：
            // 「没有崩溃」与「崩溃了但摘要算不出来」是两件不同的事。
            Check.assertEquals(null, RoStackDigest.of(null), "null 栈应返回 null")
            Check.assertEquals(null, RoStackDigest.of(""), "空栈应返回 null")
        }

        test("摘要长度恰好 64（与遥测字段的 string(64) 对齐）") {
            val digest = RoStackDigest.of("ro-crash-stack 1 sdk_id=7 signal=11")
            Check.assertTrue(digest != null, "摘要不应为 null")
            Check.assertEquals(64, digest!!.length, "摘要长度不是 64：$digest")
            Check.assertTrue(
                Regex("^[0-9a-f]{64}$").matches(digest),
                "摘要不是 64 个小写十六进制字符：$digest",
            )
        }

        test("摘要只与字节有关：同样的输入必得同样的摘要，不同的输入必得不同的摘要") {
            val a = RoStackDigest.of("ro-crash-stack 1\nsdk_id 7\n")
            val b = RoStackDigest.of("ro-crash-stack 1\nsdk_id 7\n")
            val c = RoStackDigest.of("ro-crash-stack 1\nsdk_id 8\n")
            Check.assertEquals(a, b, "同样的输入得到了不同的摘要")
            Check.assertTrue(a != c, "不同的输入得到了相同的摘要")
        }
    }
}

/**
 * 读冻结向量文件。
 *
 * 格式：`id | 输入 | expected`（3 列，`|` 分隔；输入里的 `\n` 表示换行）。
 *
 * ⚠️ **未知形态不放过**：列数不对 / expected 不是 64 位小写十六进制，
 * 一律**判失败**并说明是哪一行 —— 绝不静默跳过。
 * 一个会静默放过新写法的解析器，和没有解析器一样危险。
 */
private data class CrashDigestVectorRow(
    val id: String,
    val input: String,
    val expected: String,
)

private fun readCrashDigestVectors(file: File): List<CrashDigestVectorRow> {
    val rows = mutableListOf<CrashDigestVectorRow>()
    file.readLines(Charsets.UTF_8).forEachIndexed { index, raw ->
        val line = raw.trim()
        if (line.isEmpty() || line.startsWith("#")) return@forEachIndexed
        val lineno = index + 1
        val cells = line.split("|").map { it.trim() }
        if (cells.size != 3) {
            throw IllegalStateException("冻结向量第 $lineno 行不是 3 列（实得 ${cells.size}）：$line")
        }
        val expected = cells[2]
        if (!Regex("^[0-9a-f]{64}$").matches(expected)) {
            throw IllegalStateException("冻结向量第 $lineno 行的 expected 不是 64 个小写十六进制字符：$expected")
        }
        rows += CrashDigestVectorRow(
            cells[0],
            cells[1].replace("\\n", "\n").replace("\\\\", "\\"),
            expected,
        )
    }
    return rows
}
