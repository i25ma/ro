package com.ro.harness.android

import androidx.benchmark.macro.CompilationMode
import androidx.benchmark.macro.StartupMode
import androidx.benchmark.macro.StartupTimingMetric
import androidx.benchmark.macro.junit4.MacrobenchmarkRule
import androidx.test.ext.junit.runners.AndroidJUnit4
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import java.io.File

/**
 * RO 冷启动测量内核（Android）。
 *
 * 职责边界（主计划 T0.4 / T4.2）：
 *  - **本类只产出数据**：JSON 报告。
 *  - **阈值判定与 CI 门禁在 `ro-cli perf-gate`**（T4.2），与本类是同一份实现的两个入口。
 *  - 输出 schema 见 `harness/PERF-REPORT-SCHEMA.md`（schema_version = 1）。
 *
 * 依赖：
 *  - `androidx.benchmark:benchmark-macro-junit4:1.3.3`
 *  - 独立的 `benchmark` 模块（**不能**放进 app 模块——会被测应用的编译产物污染）
 */
@RunWith(AndroidJUnit4::class)
class ColdStartBenchmark {

    @get:Rule
    val benchmarkRule = MacrobenchmarkRule()

    /**
     * 被测应用包名。
     * CI 通过 `-Pandroid.testInstrumentationRunnerArguments.package=com.example.game` 覆盖。
     */
    private val targetPackage: String =
        System.getProperty("ro.perf.package") ?: "com.example.game"

    /** 报告落盘目录；CI 取走这个文件交给 `ro-cli perf-gate`。 */
    private val outputDir: File = File(System.getProperty("ro.perf.out") ?: "build/perf")

    /**
     * 冷启动：连续 30 次，产出 p50 / p95 / TTID。
     *
     * 口径说明：
     *  - `StartupMode.COLD` —— 每次迭代前强制停止进程并回到桌面（真正的冷启动）。
     *  - `CompilationMode.None()` —— 不施加额外编译优化，反映"用户装完第一次打开"的真实情况。
     *    **测 release 包的真实口径应改为** `CompilationMode.Partial(BaselineProfileMode.Require)`，
     *    否则测出来的数字会系统性偏高，无法与 release 基线比较。
     *  - 前 3 次结果丢弃（首次安装 / 磁盘缓存 / dex 优化噪声），**samples 仍为 30 条**。
     */
    @Test
    fun coldStart() {
        val startupMetric = StartupTimingMetric()

        val result = benchmarkRule.measureRepeated(
            packageName = targetPackage,
            metrics = listOf(startupMetric),
            iterations = ITERATIONS,
            startupMode = StartupMode.COLD,
            compilationMode = CompilationMode.None(),
            setupBlock = { pressHome() }
        ) {
            startActivityAndWait()
        }

        // per-iteration 原始值；MetricResult 的迭代访问器随 benchmark 库版本演进，
        // 因此模块里**钉死** benchmark-macro 版本，禁止用浮动版本。
        val raw = result.metrics[startupMetric]
            ?.iterations
            ?.map { it.startupTimeNs / 1_000_000.0 }
            ?.drop(DISCARD_FIRST)
            ?: error("StartupTimingMetric 未产出迭代结果")

        check(raw.size == ITERATIONS - DISCARD_FIRST) {
            "样本数应为 ${ITERATIONS - DISCARD_FIRST}，实际 ${raw.size}"
        }

        val report = PerfReportWriter(
            platform = "android",
            device = PerfReportWriter.DeviceInfo(
                model = BuildInfo.MODEL,
                osVersion = BuildInfo.ANDROID_RELEASE,
                ramClass = BuildInfo.RAM_CLASS
            ),
            metric = "cold_start_p95_ms",
            samples = raw
        ).write()

        outputDir.mkdirs()
        File(outputDir, "perf-android.json").writeText(report)
    }

    companion object {
        /** 主计划 T0.4：连续 30 次冷启动。 */
        const val ITERATIONS = 30

        /** 丢弃前 N 次（预热噪声）。 */
        const val DISCARD_FIRST = 3
    }
}

/**
 * 设备信息采集。
 *
 * 单独拆出来是为了让「设备维度」和「测量逻辑」解耦——
 * `device` 是看板横向比较的分桶键。
 */
internal object BuildInfo {

    val MODEL: String by lazy {
        // adb shell getprop ro.product.model
        System.getProperty("ro.product.model") ?: "unknown"
    }

    val ANDROID_RELEASE: String by lazy {
        // adb shell getprop ro.build.version.release
        System.getProperty("ro.build.version.release") ?: "unknown"
    }

    /**
     * 内存档位标签（"4gb" / "6gb" / "8gb" / "unknown"）。
     *
     * 说明：benchmark 进程读不到 `ActivityManager.MemoryInfo.totalMem`
     *（那是 app 进程内的 API），这里用运行时属性做粗粒度兜底。
     * **取不到就填 "unknown"，不要瞎猜**——假的设备维度比没有设备维度更糟
     *（会让基线对比失真）。
     */
    val RAM_CLASS: String by lazy {
        val hw = System.getProperty("ro.hardware")?.lowercase() ?: return@lazy "unknown"
        when {
            hw.contains("855") || hw.contains("8gen") -> "8gb"
            hw.contains("sm6") || hw.contains("778") -> "6gb"
            hw.contains("sm4") || hw.contains("732") -> "4gb"
            else -> "unknown"
        }
    }
}
