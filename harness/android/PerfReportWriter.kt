package com.ro.harness.android

import java.io.File
import java.time.Instant
import java.util.Locale

/**
 * 把测量样本写成 [`harness/PERF-REPORT-SCHEMA.md`](../PERF-REPORT-SCHEMA.md) 定义的 JSON。
 *
 * 为什么手写而不是用 JSON 库：
 *  - benchmark 模块在设备上跑，**依赖越少越好**（多一个依赖就多一份体积与崩溃面）；
 *  - 输出的**字节形态必须稳定**（同一批样本 → 同一份 JSON），手写最容易保证这一点；
 *  - schema 是冻结的，字段固定，没有用通用库的必要。
 *
 * 统计口径**必须**与 iOS 侧逐字一致（schema §3）：
 *  - p95 = nearest-rank：`sorted[ceil(0.95 * n) - 1]`
 *  - p50 = 偶数个样本时取中间两个的算术平均
 *  - variance_pct = 样本标准差(n-1) / 均值 × 100
 */
internal class PerfReportWriter(
    private val platform: String,
    private val device: DeviceInfo,
    private val metric: String,
    private val samples: List<Double>,
    private val baseline: BaselineInfo? = null
) {

    data class DeviceInfo(
        val model: String,
        val osVersion: String,
        val ramClass: String
    )

    data class BaselineInfo(
        val p50: Double,
        val p95: Double,
        /** 包体基线（KB）——`metric = package_size_kb` 时使用。 */
        val kb: Double? = null,
        /** 内存基线（MB）——`metric = memory_peak_kb` 时使用。 */
        val mb: Double? = null
    )

    fun write(): String {
        val stats = Stats.of(samples)
        val sb = StringBuilder()

        sb.append("{\n")
        sb.append("  \"schema_version\": 1,\n")
        sb.append("  \"platform\": \"").append(platform).append("\",\n")
        sb.append("  \"device\": {\n")
        sb.append("    \"model\": \"").append(escape(device.model)).append("\",\n")
        sb.append("    \"os_version\": \"").append(escape(device.osVersion)).append("\",\n")
        sb.append("    \"ram_class\": \"").append(escape(device.ramClass)).append("\"\n")
        sb.append("  },\n")
        sb.append("  \"metric\": \"").append(metric).append("\",\n")

        sb.append("  \"samples\": [\n")
        samples.forEachIndexed { index, value ->
            sb.append("    { \"iteration\": ").append(index + 1)
                .append(", \"value_ms\": ").append(format(value)).append(" }")
            if (index != samples.lastIndex) sb.append(",")
            sb.append("\n")
        }
        sb.append("  ],\n")

        sb.append("  \"stats\": {\n")
        sb.append("    \"count\": ").append(stats.count).append(",\n")
        sb.append("    \"p50\": ").append(format(stats.p50)).append(",\n")
        sb.append("    \"p95\": ").append(format(stats.p95)).append(",\n")
        sb.append("    \"mean\": ").append(format(stats.mean)).append(",\n")
        sb.append("    \"variance_pct\": ").append(format(stats.variancePct)).append("\n")
        sb.append("  }")

        // baseline 与 delta 同进同出：schema §2.6 规则 3
        // delta / baseline 的键名随 metric 变化：schema §2.6 的映射表
        baseline?.let { base ->
            sb.append(",\n")
            when (metric) {
                "package_size_kb" -> {
                    val kb = base.kb ?: base.p50
                    sb.append("  \"baseline\": {\n")
                    sb.append("    \"kb\": ").append(format(kb)).append("\n")
                    sb.append("  },\n")
                    sb.append("  \"delta\": {\n")
                    sb.append("    \"kb\": ").append(format(stats.p50 - kb)).append("\n")
                    sb.append("  }")
                }
                "memory_peak_kb" -> {
                    val mb = base.mb ?: base.p50
                    sb.append("  \"baseline\": {\n")
                    sb.append("    \"mb\": ").append(format(mb)).append("\n")
                    sb.append("  },\n")
                    sb.append("  \"delta\": {\n")
                    sb.append("    \"mb\": ").append(format(stats.p50 - mb)).append("\n")
                    sb.append("  }")
                }
                else -> {
                    sb.append("  \"baseline\": {\n")
                    sb.append("    \"p50\": ").append(format(base.p50)).append(",\n")
                    sb.append("    \"p95\": ").append(format(base.p95)).append("\n")
                    sb.append("  },\n")
                    sb.append("  \"delta\": {\n")
                    sb.append("    \"p50_ms\": ").append(format(stats.p50 - base.p50)).append(",\n")
                    sb.append("    \"p95_ms\": ").append(format(stats.p95 - base.p95)).append("\n")
                    sb.append("  }")
                }
            }
        }

        sb.append(",\n")
        sb.append("  \"generated_at\": \"").append(Instant.now().toString().substringBefore(".")).append("Z\"\n")
        sb.append("}\n")
        return sb.toString()
    }

    private fun format(value: Double): String =
        String.format(Locale.ROOT, "%.1f", value)

    private fun escape(raw: String): String = buildString {
        raw.forEach { c ->
            when (c) {
                '"' -> append("\\\"")
                '\\' -> append("\\\\")
                '\n' -> append("\\n")
                '\r' -> append("\\r")
                '\t' -> append("\\t")
                else -> if (c < ' ') append("\\u%04x".format(c.code)) else append(c)
            }
        }
    }
}

/**
 * 统计量计算。
 *
 * 与 iOS 侧 `PerfReportWriter.swift` 的实现**必须逐字一致**——
 * schema §3 规定：p95 用 nearest-rank，不用线性插值。
 */
internal object Stats {

    data class Result(
        val count: Int,
        val p50: Double,
        val p95: Double,
        val mean: Double,
        val variancePct: Double
    )

    fun of(samples: List<Double>): Result {
        require(samples.isNotEmpty()) { "样本不能为空" }
        val sorted = samples.sorted()
        val n = sorted.size
        val mean = sorted.sum() / n

        // 样本标准差（n - 1）
        val sumSq = sorted.sumOf { (it - mean) * (it - mean) }
        val stdev = if (n > 1) kotlin.math.sqrt(sumSq / (n - 1)) else 0.0

        // p50：偶数个样本取中间两个的平均
        val p50 = if (n % 2 == 0) {
            (sorted[n / 2 - 1] + sorted[n / 2]) / 2.0
        } else {
            sorted[n / 2]
        }

        // p95：nearest-rank —— sorted[ceil(0.95 * n) - 1]
        val rank = kotlin.math.ceil(0.95 * n).toInt().coerceIn(1, n)
        val p95 = sorted[rank - 1]

        return Result(
            count = n,
            p50 = p50,
            p95 = p95,
            mean = mean,
            variancePct = if (mean > 0.0) stdev / mean * 100.0 else 0.0
        )
    }
}

/** 便于 CI 收集：把报告写到约定路径。 */
internal fun writeReport(file: File, content: String) {
    file.parentFile?.mkdirs()
    file.writeText(content)
}
