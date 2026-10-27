package com.ro.golden

import com.ro.core.telemetry.EventId
import java.io.File

/**
 * **`event_id` runner** —— 端上实现与 CI 之间的接口（遥测规范 §5.1）。
 *
 * ## 行为契约
 *
 * 1. 读入 `--vectors` 指定的冻结向量文件
 *    （`golden/telemetry/event_id_vectors.txt`，格式见该文件的头部注释）；
 * 2. 对每个向量用**自己的** `EventId` 实现算一遍 `event_id`；
 * 3. 按契约格式写入 `--out`；
 * 4. 退出码 `0`。
 *
 * ## 输出格式
 *
 * ```
 * <vector_id> | <event_id>
 * ```
 *
 * - `<event_id>` 是 32 个小写十六进制字符；
 * - 行尾 `LF`，文件末尾保留最后一个换行符；
 * - 编码 UTF-8，不带 BOM。
 *
 * 这个格式与向量文件里的 `id | expected` 两列**逐字节可比**，
 * 所以 `scripts/check-event-id.sh` 可以直接 `cmp`。
 *
 * ## 为什么需要它
 *
 * Kotlin 端、Swift 端、服务端兜底三份实现必须对同一组输入给出**同一个** `event_id`。
 * 冻结向量把三端钉在一起；这个 runner 是让 **Kotlin 侧**能参与逐字节比对的那一端。
 *
 * > ⚠️ **它不能证明 Swift 代码能编译** —— 那一环只能由 macOS CI 的 `swift test` 闭合。
 */
object EventIdRunner {

    /** 一条冻结向量。 */
    data class Vector(
        val id: String,
        val sessionId: String,
        val sdkId: Int,
        val eventType: String,
        val seq: Long,
        val expected: String,
    )

    /** 读冻结向量文件。 */
    fun load(file: File): List<Vector> {
        val vectors = mutableListOf<Vector>()
        file.readLines(Charsets.UTF_8).forEachIndexed { index, raw ->
            val line = raw.trim()
            if (line.isEmpty() || line.startsWith("#")) return@forEachIndexed
            val cells = line.split("|").map { it.trim() }
            if (cells.size != 6) {
                throw IllegalStateException(
                    "冻结向量第 ${index + 1} 行不是 6 列（实得 ${cells.size}）：$line",
                )
            }
            vectors += Vector(
                id = cells[0],
                sessionId = cells[1],
                sdkId = cells[2].toIntOrNull()
                    ?: throw IllegalStateException("冻结向量第 ${index + 1} 行的 sdk_id 不是整数：${cells[2]}"),
                eventType = cells[3],
                seq = cells[4].toLongOrNull()
                    ?: throw IllegalStateException("冻结向量第 ${index + 1} 行的 seq 不是整数：${cells[4]}"),
                expected = cells[5],
            )
        }
        if (vectors.isEmpty()) throw IllegalStateException("冻结向量文件里没有任何用例：${file.path}")
        return vectors
    }

    /** 跑完全部向量，返回 [RunnerResult]。 */
    fun run(vectors: List<Vector>): RunnerResult {
        val sb = StringBuilder()
        var mismatchCount = 0
        var firstMismatch: String? = null
        for (vector in vectors) {
            val actual = EventId.compute(
                vector.sessionId,
                vector.sdkId,
                vector.eventType,
                vector.seq,
            )
            if (actual != vector.expected) {
                mismatchCount++
                if (firstMismatch == null) {
                    firstMismatch = "向量 ${vector.id} 不一致：期望 ${vector.expected}，实际 $actual"
                }
            }
            sb.append(vector.id).append(" | ").append(actual).append("\n")
        }
        return RunnerResult(sb.toString(), mismatchCount, firstMismatch)
    }

    /** runner 的结果。 */
    data class RunnerResult(
        val output: String,
        val mismatchCount: Int,
        val firstMismatch: String?,
    )
}

/**
 * 入口：`--vectors <path> --out <path>`。
 *
 * **stdout 不输出任何东西** —— 规范化结果写进 `--out` 文件；差异信息写 stderr。
 */
fun main(args: Array<String>) {
    val vectorsPath: String
    val outPath: String
    try {
        vectorsPath = requireArg(args, "--vectors")
        outPath = requireArg(args, "--out")
    } catch (e: IllegalArgumentException) {
        System.err.println("用法: eventIdRun --vectors <event_id_vectors.txt> --out <out.txt>")
        kotlin.system.exitProcess(2)
    }

    val vectorsFile = File(vectorsPath)
    if (!vectorsFile.isFile) {
        System.err.println("找不到向量文件: $vectorsPath")
        kotlin.system.exitProcess(2)
    }

    val vectors = try {
        EventIdRunner.load(vectorsFile)
    } catch (e: Exception) {
        System.err.println("向量文件解析失败: ${e.message}")
        kotlin.system.exitProcess(2)
    }

    val result = EventIdRunner.run(vectors)

    val outFile = File(outPath)
    outFile.parentFile?.mkdirs()
    // UTF-8 **不带 BOM**，行尾 LF，文件末尾保留最后一个换行符。
    outFile.writeBytes(result.output.toByteArray(Charsets.UTF_8))

    if (result.mismatchCount > 0) {
        System.err.println(result.firstMismatch ?: "event_id mismatch")
        System.err.println("共有 ${result.mismatchCount} 个向量与冻结值不一致")
        kotlin.system.exitProcess(1)
    }
}

private fun requireArg(args: Array<String>, name: String): String {
    val index = args.indexOf(name)
    if (index < 0 || index + 1 >= args.size) throw IllegalArgumentException("缺少参数 $name")
    return args[index + 1]
}
