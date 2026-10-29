package com.ro.test

import com.ro.core.telemetry.TelemetryEventType
import com.ro.core.telemetry.TelemetryPayload
import com.ro.json.MiniJson
import com.ro.testkit.Check
import com.ro.testkit.SourceScan
import com.ro.testkit.TestRegistry
import java.io.File

/**
 * **源码自检** —— 把「不许写什么」变成可执行的门禁。
 *
 * 这些用例把本工程自己的 `.kt` 源文件当 **被测输入** 读进来：
 * 比代码评审的注释可靠得多——因为它 **每次构建都会跑**。
 */
fun sourceScanSuite(r: TestRegistry) {

    /** Core 包里绝对不许出现的 token（按字面量匹配）。 */
    val forbiddenInCore = listOf(
        "java.io",
        "java.net",
        "java.util.concurrent",
        "kotlin.system",
        "System.currentTimeMillis",
        "SystemClock",
        "println(",
        "System.out",
        "System.err",
        "android.util.Log",
        "java.util.logging",
    )

    /**
     * Core 包里绝对不许出现的 **标识符**（按词边界匹配）。
     *
     * 用词边界是为了不误伤 `isMainThread` 这类合法字段名——
     * 它含有 "Thread" 但不是线程。
     */
    val forbiddenIdentifiersInCore = listOf(
        "Thread",
        "Executor",
        "Coroutine",
        "Random",
        "synchronized",
    )

    /** Core 的算法文件里不许出现的分配助手。 */
    val allocationHelpers = listOf(
        "mutableListOf(",
        "arrayOf(",
        "IntArray(",
        "LongArray(",
        "HashMap(",
        "listOf(",
        "StringBuilder(",
        "buildList",
        ".map {",
        ".filter {",
        ".sortedBy",
    )

    /** 宿主层里不许出现的文本解析器（plan 是二进制格式）。 */
    val forbiddenInHost = listOf(
        "org.yaml",
        "Yaml",
        "YAML",
        "yaml",
        "Json",
        "JSON",
        "json",
        "gson",
        "Gson",
        "jackson",
        "Jackson",
        "serialization",
        "Serialization",
        "com.ro.json",
    )

    r.suite("SourceScan") {

        test("Core 包（com.ro.core）里没有 I/O / 线程 / 时钟 / 日志 / 并发的引用") {
            val files = SourceScan.kotlinFiles(File(SourceScan.mainSourceRoot(), "com/ro/core"))
            Check.assertTrue(files.isNotEmpty(), "Core 包里应当有源文件")
            for (file in files) {
                val text = file.readText()
                for (token in forbiddenInCore) {
                    Check.assertFalse(
                        text.contains(token),
                        "Core 文件 ${file.name} 里出现了被禁用的 token '$token'",
                    )
                }
                for (identifier in forbiddenIdentifiersInCore) {
                    val pattern = Regex("(?<![A-Za-z0-9_])${Regex.escape(identifier)}(?![A-Za-z0-9_])")
                    Check.assertFalse(
                        pattern.containsMatchIn(text),
                        "Core 文件 ${file.name} 里出现了被禁用的标识符 '$identifier'",
                    )
                }
            }
        }

        test("Core 包不 import 任何外部类型（只用 Kotlin 内建）") {
            val files = SourceScan.kotlinFiles(File(SourceScan.mainSourceRoot(), "com/ro/core"))
            for (file in files) {
                val imports = file.readLines().filter { it.trimStart().startsWith("import ") }
                Check.assertEquals(
                    emptyList<String>(),
                    imports,
                    "Core 文件 ${file.name} 不允许有 import（只允许 Kotlin 内建类型）",
                )
            }
        }

        test("Core 的算法文件（RoCore.kt）里没有任何分配助手") {
            val file = File(SourceScan.mainSourceRoot(), "com/ro/core/RoCore.kt")
            val text = file.readText()
            for (token in allocationHelpers) {
                Check.assertFalse(
                    text.contains(token),
                    "RoCore.kt 里出现了分配助手 '$token'（Core 必须零分配）",
                )
            }
        }

        test("RoActionBuffer 的数组只在构造期分配（函数体内不允许再分配）") {
            val file = File(SourceScan.mainSourceRoot(), "com/ro/core/RoActionBuffer.kt")
            val text = file.readText()
            val firstFun = text.indexOf("fun ")
            Check.assertTrue(firstFun > 0, "RoActionBuffer.kt 里应当有函数")
            var index = text.indexOf("IntArray(")
            while (index >= 0) {
                Check.assertTrue(
                    index < firstFun,
                    "RoActionBuffer.kt 里函数体之后出现了 IntArray( —— 那是运行期分配",
                )
                index = text.indexOf("IntArray(", index + 1)
            }
        }

        test("宿主层（com.ro.core.host）里没有文本解析器（plan 是二进制）") {
            val files = SourceScan.kotlinFiles(File(SourceScan.mainSourceRoot(), "com/ro/core/host"))
            Check.assertTrue(files.isNotEmpty(), "宿主层里应当有源文件")
            for (file in files) {
                val text = file.readText()
                for (token in forbiddenInHost) {
                    Check.assertFalse(
                        text.contains(token),
                        "宿主文件 ${file.name} 里出现了被禁用的 token '$token'（plan 是二进制，不需要文本解析器）",
                    )
                }
            }
        }

        test("遥测事件目录是封闭集合：恰好 8 个事件") {
            Check.assertEquals(8, TelemetryEventType.entries.size, "遥测事件目录必须恰好 8 个")
            val names = TelemetryEventType.entries.map { it.eventType }.toSet()
            Check.assertEquals(8, names.size, "事件名不许重复")
            val expected = setOf(
                "ro.session.start",
                "ro.sdk.init.begin",
                "ro.sdk.init.end",
                "ro.sdk.init.skipped",
                "ro.sdk.circuit.open",
                "ro.consent.state",
                "ro.budget.exceeded",
                "ro.session.end",
            )
            Check.assertEquals(expected, names, "遥测事件目录与规范不一致")
        }

        test("遥测字段字典是闭集：恰好 33 个字段，且与负载类型一一对应") {
            Check.assertEquals(33, TelemetryPayload.FIELD_NAMES.size, "字段字典必须是 33 个字段")
            Check.assertEquals(33, TelemetryPayload.FIELD_NAMES.toSet().size, "字段名不许重复")

            // 用 JDK 反射列出负载类型的全部 **实例字段**（kotlin-reflect 不在离线缓存里，用不上）；
            // 静态字段（Companion / FIELD_NAMES / PROPERTY_TO_FIELD）不算 payload 字段。
            val properties = TelemetryPayload::class.java.declaredFields
                .filter { !java.lang.reflect.Modifier.isStatic(it.modifiers) }
                .map { it.name }
                .toSet()
            Check.assertEquals(
                TelemetryPayload.PROPERTY_TO_FIELD.keys.toSet(),
                properties,
                "负载类型的属性集合必须与字典一一对应",
            )
            Check.assertEquals(
                TelemetryPayload.FIELD_NAMES.toSet(),
                TelemetryPayload.PROPERTY_TO_FIELD.values.toSet(),
                "属性名与线上字段名必须一一对应",
            )
        }

        test("负载序列化后不会出现字典之外的字段") {
            val full = TelemetryPayload(
                sessionId = "session",
                seq = 1,
                tMono = 2,
                tWall = 3,
                sdkId = 0,
                sdkVersion = "8.2.1",
                trigger = "consent",
                priority = 10,
                requiresConsent = true,
                attempt = 1,
                durationMs = 5,
                result = "ok",
                resultDetail = "detail",
                reason = "none",
                consentState = "granted",
                state = "granted",
                source = "att",
                faultDomain = "java",
                consecutiveFailures = 2,
                stackDigest = "abc",
                budgetKind = "init_total",
                actual = 10,
                limit = 20,
                totalInitMs = 30,
                sdkCount = 4,
                deferredCount = 5,
                partial = false,
                platform = "android",
                hostEngine = "unity",
                appVersion = "1.0.0",
                coldStart = true,
                deviceClass = "high",
                variantId = "exp_2026q3_sku_b",
            )
            val json = TelemetryPayload.toJson(full)
            @Suppress("UNCHECKED_CAST")
            val parsed = MiniJson.parseObject(json) as Map<String, Any?>
            Check.assertEquals(
                TelemetryPayload.FIELD_NAMES.toSet(),
                parsed.keys.toSet(),
                "序列化出来的字段集合必须正好是字段字典",
            )

            // 可选字段为 null 时 **完全不存在**（不是空串）
            val minimal = TelemetryPayload(sessionId = "s", seq = 0, tMono = 0, tWall = 0)
            @Suppress("UNCHECKED_CAST")
            val minimalParsed = MiniJson.parseObject(TelemetryPayload.toJson(minimal)) as Map<String, Any?>
            Check.assertEquals(
                setOf("session_id", "seq", "t_mono", "t_wall"),
                minimalParsed.keys.toSet(),
                "没值的可选字段必须不存在",
            )
        }

        test("端上模块 **不依赖 Android SDK**：没有任何 android.* / androidx.* 引用") {
            // 触发源（T1.7）必须能在 **没有 Android SDK** 的环境下编译与单测——
            // Choreographer 的胶水由宿主工程提供（见 FirstFrameHook）。
            val files = SourceScan.kotlinFilesRecursive(File(SourceScan.mainSourceRoot(), "com/ro"))
            Check.assertTrue(files.isNotEmpty(), "应当有源文件")
            for (file in files) {
                // 只看 **代码**：注释里出现 `android.view.Choreographer` 是正常的（那是胶水示例）。
                val code = stripComments(file.readText())
                for (token in listOf("import android.", "import androidx.", "android.view.Choreographer")) {
                    Check.assertFalse(
                        code.contains(token),
                        "${file.name} 里出现了 Android SDK 依赖 '$token'（本模块必须无 SDK 可编译）",
                    )
                }
            }
        }

        test("全仓只有 **一处** `com.ro.adapter` 包定义（重复定义 → JVM NoSuchMethodError）") {
            // 适配器 SPI 的唯一真源在 `ro/adapters/adapter-api`；本模块 **依赖** 那个 artifact，
            // 绝不能自己再定义一份（两份同包同名类进同一 classpath → 报错点离原因极远）。
            val files = SourceScan.kotlinFilesRecursive(File(SourceScan.mainSourceRoot(), "com"))
            for (file in files) {
                val code = stripComments(file.readText())
                Check.assertFalse(
                    Regex("(?m)^package\\s+com\\.ro\\.adapter\\b").containsMatchIn(code),
                    "${file.name} 定义了 com.ro.adapter 包（SPI 的唯一真源在 adapters/adapter-api）",
                )
            }
        }
    }
}

/**
 * 去掉源码里的注释（只留代码）。
 *
 * 扫描类断言必须 **只看代码**：注释里出现 `android.view.Choreographer`、
 * `com.ro.adapter` 这些字样是正常的（那是给宿主看的说明）。
 */
private fun stripComments(text: String): String {
    val sb = StringBuilder(text.length)
    var i = 0
    var inBlock = false
    while (i < text.length) {
        val c = text[i]
        if (inBlock) {
            if (c == '*' && i + 1 < text.length && text[i + 1] == '/') {
                inBlock = false
                i += 2
            } else {
                i++
            }
            continue
        }
        if (c == '/' && i + 1 < text.length && text[i + 1] == '*') {
            inBlock = true
            i += 2
            continue
        }
        if (c == '/' && i + 1 < text.length && text[i + 1] == '/') {
            while (i < text.length && text[i] != '\n') i++
            continue
        }
        sb.append(c)
        i++
    }
    return sb.toString()
}
