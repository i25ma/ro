package com.ro.testkit

import java.io.File

/**
 * **源码自检**的公共部件：定位被扫描的源码树。
 *
 * 这些测试把本工程自己的 `.kt` 源文件当 **被测输入** 读进来，
 * 从而把「Core 不许有 I/O / 线程 / 时钟」这类约束 **变成可执行的门禁**，
 * 而不是一句代码评审的承诺。
 */
object SourceScan {

    /** 主源码根目录（`src/main/kotlin`）。 */
    fun mainSourceRoot(): File {
        val fromProperty = System.getProperty("ro.test.sourceRoot")?.let { File(it) }
        if (fromProperty != null && fromProperty.isDirectory) return fromProperty
        var dir: File? = File(System.getProperty("user.dir")).absoluteFile
        while (dir != null) {
            val candidate = File(dir, "src/main/kotlin")
            if (candidate.isDirectory) return candidate
            dir = dir.parentFile
        }
        throw TestFailure("找不到 src/main/kotlin（user.dir=${System.getProperty("user.dir")}）")
    }

    /** 模块根目录（本工程）。 */
    fun moduleRoot(): File {
        val fromProperty = System.getProperty("ro.test.moduleRoot")?.let { File(it) }
        if (fromProperty != null && fromProperty.isDirectory) return fromProperty
        return mainSourceRoot().parentFile.parentFile.parentFile
    }

    /** 某个包目录下的 `.kt` 文件（**不含子包**，按文件名排序）。 */
    fun kotlinFiles(packageDir: File): List<File> {
        if (!packageDir.isDirectory) throw TestFailure("包目录不存在: ${packageDir.path}")
        val files = packageDir.listFiles { f -> f.isFile && f.name.endsWith(".kt") }
        return files?.sortedBy { it.name } ?: emptyList()
    }

    /** 某个包 **及其子包** 下的全部 `.kt` 文件。 */
    fun kotlinFilesRecursive(packageDir: File): List<File> {
        if (!packageDir.isDirectory) throw TestFailure("包目录不存在: ${packageDir.path}")
        val out = ArrayList<File>()
        for (f in packageDir.listFiles() ?: emptyArray()) {
            if (f.isFile && f.name.endsWith(".kt")) out.add(f)
            if (f.isDirectory) out.addAll(kotlinFilesRecursive(f))
        }
        return out.sortedBy { it.path }
    }

    /** `golden/core/vectors.json` 的位置。 */
    fun goldenVectorsFile(): File {
        val moduleRoot = moduleRoot()
        val candidates = listOf(
            File(moduleRoot, "../../golden/core/vectors.json"),
            File(moduleRoot, "../golden/core/vectors.json"),
            File(moduleRoot, "golden/core/vectors.json"),
            File("golden/core/vectors.json"),
            File("../golden/core/vectors.json"),
        )
        return candidates.firstOrNull { it.isFile }
            ?: throw TestFailure(
                "找不到 golden/core/vectors.json，试过：" + candidates.joinToString { it.path },
            )
    }

    /** `golden/plan/vectors.json` 的位置（`plan.bin` 的唯一行为契约）。 */
    fun planVectorsFile(): File {
        val moduleRoot = moduleRoot()
        val candidates = listOf(
            File(moduleRoot, "../../golden/plan/vectors.json"),
            File(moduleRoot, "../golden/plan/vectors.json"),
            File(moduleRoot, "golden/plan/vectors.json"),
            File("golden/plan/vectors.json"),
            File("../golden/plan/vectors.json"),
        )
        return candidates.firstOrNull { it.isFile }
            ?: throw TestFailure(
                "找不到 golden/plan/vectors.json，试过：" + candidates.joinToString { it.path },
            )
    }

    /** `golden/telemetry/event_id_vectors.txt` 的位置（遥测规范 §5.1 的冻结向量）。 */
    fun eventIdVectorsFile(): File {
        val moduleRoot = moduleRoot()
        val candidates = listOf(
            File(moduleRoot, "../../golden/telemetry/event_id_vectors.txt"),
            File(moduleRoot, "../golden/telemetry/event_id_vectors.txt"),
            File(moduleRoot, "golden/telemetry/event_id_vectors.txt"),
            File("golden/telemetry/event_id_vectors.txt"),
            File("../golden/telemetry/event_id_vectors.txt"),
        )
        return candidates.firstOrNull { it.isFile }
            ?: throw TestFailure(
                "找不到 golden/telemetry/event_id_vectors.txt，试过：" + candidates.joinToString { it.path },
            )
    }

    /** `golden/telemetry/wire_format_vectors.txt` 的位置（遥测规范 §6.5 的线格式冻结向量）。 */
    fun wireFormatVectorsFile(): File {
        val moduleRoot = moduleRoot()
        val candidates = listOf(
            File(moduleRoot, "../../golden/telemetry/wire_format_vectors.txt"),
            File(moduleRoot, "../golden/telemetry/wire_format_vectors.txt"),
            File(moduleRoot, "golden/telemetry/wire_format_vectors.txt"),
            File("golden/telemetry/wire_format_vectors.txt"),
            File("../golden/telemetry/wire_format_vectors.txt"),
        )
        return candidates.firstOrNull { it.isFile }
            ?: throw TestFailure(
                "找不到 golden/telemetry/wire_format_vectors.txt，试过：" + candidates.joinToString { it.path },
            )
    }

    /** `golden/crash/digest_vectors.txt` 的位置（遥测规范 §3.1 的摘要冻结向量）。 */
    fun crashDigestVectorsFile(): File {
        val moduleRoot = moduleRoot()
        val candidates = listOf(
            File(moduleRoot, "../../golden/crash/digest_vectors.txt"),
            File(moduleRoot, "../golden/crash/digest_vectors.txt"),
            File(moduleRoot, "golden/crash/digest_vectors.txt"),
            File("golden/crash/digest_vectors.txt"),
            File("../golden/crash/digest_vectors.txt"),
        )
        return candidates.firstOrNull { it.isFile }
            ?: throw TestFailure(
                "找不到 golden/crash/digest_vectors.txt，试过：" + candidates.joinToString { it.path },
            )
    }
}
