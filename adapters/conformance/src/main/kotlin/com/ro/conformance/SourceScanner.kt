package com.ro.conformance

import java.io.File

/**
 * 违例。
 *
 * @param rule    规则编号：C4 / C5 / C6
 * @param file    相对路径
 * @param line    行号（1 起）
 * @param message 人话描述
 * @param snippet 触发行（已剥离注释与字符串）
 */
data class Violation(
    val rule: String,
    val severity: RuleSeverity,
    val file: String,
    val line: Int,
    val message: String,
    val snippet: String,
) {
    override fun toString(): String = "[$rule/$severity] $file:$line  $message\n      ${snippet.trim()}"
}

enum class RuleSeverity { ERROR, WARN }

/**
 * 扫描范围：一个适配器模块属于哪个 SDK。
 *
 * @param module  模块名（artifact 名）
 * @param sdkKey  spec/sdk-enum.json 里的 SDK `id`
 */
data class ScanScope(
    val module: String,
    val sdkKey: String,
)

/**
 * 扫描规则定义。
 */
object SourceRules {

    /**
     * **C4 的「已记录豁免」**：RO 同意回调契约的符号。
     *
     * 这些符号声明在 `adapter-api` 的 `RoConsentHook` 里，允许出现在适配器中
     * （实现 `override fun onConsentGranted()`、把钩子作为字段持有）。
     *
     * 但 **即使在白名单里**，出现在条件分支里仍然是硬违规（见 [BRANCH_REGEX]）。
     *
     * 白名单必须保持最小，且每一条都要能在 `adapter-api` 里找到声明——
     * conformance 会自动校验这一点（白名单条目失效 = 失败）。
     */
    val CONSENT_CONTRACT_SYMBOLS: Set<String> = setOf(
        "RoConsentHook",
        "onConsentGranted",
        "onConsentDenied",
    )

    /** 标识符分段里出现这些词，就算「同意相关」。 */
    val CONSENT_SEGMENTS: Set<String> = setOf("consent", "granted", "denied")

    /** 条件分支特征：出现即认为「在条件里做判断」。 */
    val BRANCH_REGEX: Regex = Regex("""\b(if|when|while)\b|&&|\|\||\?:""")

    /** C5：读系统时钟的特征。 */
    val CLOCK_PATTERNS: List<Regex> = listOf(
        Regex("""\bSystem\s*\.\s*currentTimeMillis\b"""),
        Regex("""\bSystem\s*\.\s*nanoTime\b"""),
        Regex("""\bSystemClock\b"""),
        Regex("""\bjava\s*\.\s*util\s*\.\s*Date\b"""),
        Regex("""\bDate\s*\("""),
        Regex("""\bInstant\s*\.\s*now\b"""),
        Regex("""\bCalendar\s*\.\s*getInstance\b"""),
        Regex("""\bLocalDateTime\s*\.\s*now\b"""),
        Regex("""\bLocalDate\s*\.\s*now\b"""),
        Regex("""\belapsedRealtime\b"""),
        Regex("""\buptimeMillis\b"""),
    )

    private val IDENTIFIER_REGEX = Regex("""[A-Za-z_][A-Za-z0-9_]*""")

    /** 取出标识符的 camelCase 分段（用于识别 consent / granted / denied）。 */
    fun segments(identifier: String): List<String> {
        val parts = mutableListOf<StringBuilder>()
        var current = StringBuilder()
        for ((index, ch) in identifier.withIndex()) {
            val startsNewSegment = ch.isUpperCase() && current.isNotEmpty() && (
                !identifier[index - 1].isUpperCase() ||
                    (index + 1 < identifier.length && identifier[index + 1].isLowerCase())
                )
            if (startsNewSegment) {
                parts += current
                current = StringBuilder()
            }
            current.append(ch)
        }
        if (current.isNotEmpty()) parts += current
        return parts.map { it.toString().lowercase() }
    }

    fun identifiersIn(line: String): List<String> = IDENTIFIER_REGEX.findAll(line).map { it.value }.toList()
}

/**
 * 适配器源码 **静态扫描器**。
 *
 * 实现 spec §8 的 **C4 / C5 / C6** 三项「语义约束」的 **文本级近似**。
 *
 * ## 它做什么
 *
 * 1. 剥离注释与字符串字面量（与 spec §5.2 的「文本级扫描」语义一致：
 *    注释里、字符串里的 init 调用 **不算** 调用）。
 * 2. 逐行检查三条规则：
 *
 * | 规则 | 判据 |
 * |---|---|
 * | **C4** | 出现 `consent` / `granted` / `denied` 相关的标识符，且不在契约白名单里 → 违规；<br>若该行还含条件分支（`if` / `when` / `&&` / `\|\|` / `?:`）→ **无条件违规**（白名单也不豁免） |
 * | **C5** | 出现 `System.currentTimeMillis` / `SystemClock` / `Date(` / `Instant.now` 等 → 违规 |
 * | **C6** | 出现 **其它 SDK** 的符号（简单名整词匹配） → 违规 |
 *
 * ## 它 **不能** 做什么（必须写进客户交付物）
 *
 * - 它是 **文本级** 的（ADR-006：开源 CLI 里物理上不存在字节码解析器）；
 * - 反射、动态调用、字符串拼接出来的调用名都能骗过它；
 * - 字符串模板 `${...}` 里的代码会被当作字符串内容一并剥掉，扫不到；
 * - 同名符号无法区分包路径。
 *
 * **所以：通过 conformance ≠ 不存在门闩绕过。** C4/C5/C6 仍然需要人工评审
 * （见 `MANUAL-REVIEW.md`）。
 */
class SourceScanner(
    private val consentContractSymbols: Set<String> = SourceRules.CONSENT_CONTRACT_SYMBOLS,
) {

    /** 扫描单个文件。 */
    fun scanFile(file: File, root: File, scope: ScanScope): List<Violation> {
        val relative = file.relativeToOrSelf(root).path.replace('\\', '/')
        return scanText(file.readText(Charsets.UTF_8), relative, scope)
    }

    /** 扫描目录下所有 `.kt` 文件（递归）。 */
    fun scanDirectory(dir: File, root: File, scope: ScanScope): List<Violation> {
        if (!dir.exists()) return emptyList()
        val violations = mutableListOf<Violation>()
        dir.walkTopDown()
            .filter { it.isFile && it.extension == "kt" }
            .sortedBy { it.path }
            .forEach { violations += scanFile(it, root, scope) }
        return violations
    }

    /** 扫描一段源码文本（便于测试直接喂样本）。 */
    fun scanText(text: String, relativePath: String, scope: ScanScope): List<Violation> {
        val violations = mutableListOf<Violation>()
        val forbidden = SdkSymbolTable.forbiddenSymbols(scope.sdkKey)
        val lines = SourceStripper.strip(text)

        lines.forEachIndexed { index, line ->
            val lineNumber = index + 1
            val trimmed = line.trim()
            if (trimmed.isEmpty()) return@forEachIndexed

            // ---------------- C5：读系统时钟 ----------------
            for (pattern in SourceRules.CLOCK_PATTERNS) {
                if (pattern.containsMatchIn(line)) {
                    violations += Violation(
                        rule = "C5",
                        severity = RuleSeverity.ERROR,
                        file = relativePath,
                        line = lineNumber,
                        message = "适配器读取了系统时钟（${pattern.pattern}）——时间基准属于 RO，不属于适配器",
                        snippet = trimmed,
                    )
                    break
                }
            }

            // ---------------- C4：自行判断同意状态 ----------------
            val hasBranch = SourceRules.BRANCH_REGEX.containsMatchIn(line)
            for (identifier in SourceRules.identifiersIn(line)) {
                val segments = SourceRules.segments(identifier)
                if (segments.none { it in SourceRules.CONSENT_SEGMENTS }) continue

                if (hasBranch) {
                    violations += Violation(
                        rule = "C4",
                        severity = RuleSeverity.ERROR,
                        file = relativePath,
                        line = lineNumber,
                        message = "在条件分支里使用了同意状态相关标识符「$identifier」——" +
                            "门闩只能有一个，且必须由 RO Core 持有",
                        snippet = trimmed,
                    )
                } else if (identifier !in consentContractSymbols) {
                    violations += Violation(
                        rule = "C4",
                        severity = RuleSeverity.ERROR,
                        file = relativePath,
                        line = lineNumber,
                        message = "使用了同意状态相关标识符「$identifier」，但它不在 RO 同意回调契约白名单里——" +
                            "适配器不得自行读取同意状态",
                        snippet = trimmed,
                    )
                }
            }

            // ---------------- C6：调用了其它 SDK ----------------
            for (symbol in forbidden.sorted()) {
                val regex = Regex("""\b${Regex.escape(symbol)}\b""")
                if (regex.containsMatchIn(line)) {
                    violations += Violation(
                        rule = "C6",
                        severity = RuleSeverity.ERROR,
                        file = relativePath,
                        line = lineNumber,
                        message = "引用了其它 SDK 的符号「$symbol」——适配器之间没有依赖关系，" +
                            "顺序由 dependsOn 表达、由 RO Core 决定",
                        snippet = trimmed,
                    )
                }
            }
        }
        return violations
    }
}

/**
 * 注释 / 字符串剥离器。
 *
 * 保留行数与列位置（用空格替换），便于报告定位。
 */
internal object SourceStripper {

    fun strip(text: String): List<String> {
        val out = StringBuilder(text.length)
        var index = 0
        val length = text.length

        while (index < length) {
            val c = text[index]
            when {
                // 行注释
                c == '/' && index + 1 < length && text[index + 1] == '/' -> {
                    while (index < length && text[index] != '\n') {
                        out.append(' ')
                        index++
                    }
                }
                // 块注释
                c == '/' && index + 1 < length && text[index + 1] == '*' -> {
                    out.append("  ")
                    index += 2
                    while (index < length) {
                        if (text[index] == '*' && index + 1 < length && text[index + 1] == '/') {
                            out.append("  ")
                            index += 2
                            break
                        }
                        out.append(if (text[index] == '\n') '\n' else ' ')
                        index++
                    }
                }
                // 原始字符串
                c == '"' && text.startsWith("\"\"\"", index) -> {
                    out.append("   ")
                    index += 3
                    while (index < length) {
                        if (text.startsWith("\"\"\"", index)) {
                            out.append("   ")
                            index += 3
                            break
                        }
                        out.append(if (text[index] == '\n') '\n' else ' ')
                        index++
                    }
                }
                // 普通字符串
                c == '"' -> {
                    out.append(' ')
                    index++
                    while (index < length) {
                        val ch = text[index]
                        if (ch == '\\' && index + 1 < length) {
                            out.append("  ")
                            index += 2
                            continue
                        }
                        if (ch == '"') {
                            out.append(' ')
                            index++
                            break
                        }
                        out.append(if (ch == '\n') '\n' else ' ')
                        index++
                    }
                }
                // 字符字面量
                c == '\'' -> {
                    out.append(' ')
                    index++
                    while (index < length) {
                        val ch = text[index]
                        if (ch == '\\' && index + 1 < length) {
                            out.append("  ")
                            index += 2
                            continue
                        }
                        if (ch == '\'') {
                            out.append(' ')
                            index++
                            break
                        }
                        out.append(if (ch == '\n') '\n' else ' ')
                        index++
                    }
                }
                else -> {
                    out.append(c)
                    index++
                }
            }
        }
        return out.toString().split('\n')
    }
}
