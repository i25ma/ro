package com.ro.golden

import com.ro.core.host.PlanLoader
import com.ro.json.MiniJson
import java.io.File

/**
 * **plan runner** —— Kotlin 端 `plan.bin` 解码器与 CI 之间的唯一接口
 * （契约：`scripts/PLAN-RUNNER-CONTRACT.md`）。
 *
 * ## 它是什么
 *
 * 一条**最小**的 CLI：读入 `golden/plan/vectors.json`，用**自己的**解码器
 * （`com.ro.core.host.PlanLoader`）把每条向量的字节解一遍，
 * 输出一份**规范化文本**（**每条向量一行 JSON**）。
 *
 * ## 为什么放在 `com.ro.golden`
 *
 * 本仓的约定是「**读冻结向量 + 跑自己的实现 + 输出规范化文本**」的 CLI 入口
 * 一律住在 `com.ro.golden`（`GoldenRunner` 对 `golden/core/vectors.json`、
 * `EventIdRunner` 对 `golden/telemetry/event_id_vectors.txt`）。
 * 本文件是同一族里的第三份 —— 对应 `golden/plan/vectors.json`。
 * → 放同一个包，门禁脚本就能用**同一种形状**去调它（`--vectors` / `--out`）。
 *
 * ⚠️ **它不在 `com.ro.core.host` 里**：宿主层被源码自检钉死「不许出现 JSON /
 *    文本解析器」（plan 是二进制格式）—— runner 是**开发期工具**，不属于端上运行时。
 *
 * ## ⚠️ 这里**不做**比较
 *
 * runner 只回答「**我解出来是什么**」。
 * 比较由 `tools/check_cocos_binding.py vectors` 拿 `--out` 与向量文件里的
 * `expect` 对账 —— 那份比较逻辑**独立于端上实现**（契约 §5）。
 *
 * 为什么不让 runner 自己比：
 * - 那样「比较逻辑」与「解码逻辑」住在同一处 → 一处写错 = 一起绿；
 * - 而且 `expect` 是 snake_case、端上是 camelCase → 映射表自己会漂，
 *   而且没人会发现（契约 §4 的原话）。
 *
 * → 所以本文件**不读** `expect` 里的任何字段：它只读 `id` 与 `plan_b64`。
 *
 * ## 输出格式（契约 §4）
 *
 * 每条向量一行 JSON（JSON Lines）：
 *
 * ```json
 * {"id": "p001_single_entry", "result": { ... }}
 * ```
 *
 * `result` 的两种形态：
 *
 * | `kind` | 字段 |
 * |---|---|
 * | `loaded` | `kind` / `plan`（snake_case 的逻辑计划）/ `adapter_ids` / `plan_id` / `static_hash` |
 * | `rejected` | `kind` / `reason`（人类可读的拒绝理由） |
 *
 * ⚠️ 字段名与取值形态与 `core/bindings/cocos/src/plan-vectors.ts`
 *    **逐字段一致**（包括字段顺序）→ 两端的报告可以直接互相对账。
 *
 * ⚠️ `reason` 的**全文不是契约** —— 各端自己的措辞不同；
 *    契约只是「它含某个关键词」，那个关键词在向量文件的 `reason_contains` 里。
 *    Kotlin 端给的是**中文理由串**（`PlanLoader.PlanLoadResult.Rejected.reason`）
 *    → 原样放进 `result.reason`，**不需要**映射层。
 *
 * ## 退出码
 *
 * | 码 | 含义 |
 * |---|---|
 * | `0` | 全部向量都解完，输出已写入 `--out` |
 * | `1` | **输入坏了**：向量文件读不到 / 不是合法 JSON / `vectors` 为空 / 某条向量缺 `id` 或 `plan_b64` / `plan_b64` 不是合法 base64（契约 §3.1） |
 * | `2` | **用法错**：缺 `--vectors` 或 `--out`（本仓 Kotlin runner 的既有约定，见 `GoldenRunner` / `EventIdRunner`） |
 *
 * ## ⚠️ stdout 契约
 *
 * **stdout 什么都不输出** —— 规范化结果写进 `--out`；错误信息写 **stderr**。
 * 这不是洁癖：CI 里「stdout 有内容」通常是**入口没触发**的信号，
 * 而「入口没触发」的退出码是 **0** —— 只看退出码会被骗过去（契约 §3.2）。
 */
object PlanRunner {

    /** 退出码：输入坏了（契约 §3.1）。 */
    const val EXIT_BAD_INPUT = 1

    /** 退出码：用法错（缺参数）。 */
    const val EXIT_USAGE = 2

    /**
     * 跑一遍向量，产出规范化结果（**每条向量一行 JSON**）。
     *
     * @param vectors 向量文件里的全部向量。
     * @return 规范化结果的各行（**不含**换行符）。
     */
    fun run(vectors: List<PlanVectors.Vector>): List<String> {
        val lines = ArrayList<String>(vectors.size)
        for (vector in vectors) {
            val bytes = PlanVectors.decodePlanB64(vector.planB64)
            val result = when (val loaded = PlanLoader.load(bytes)) {
                is PlanLoader.PlanLoadResult.Loaded -> canonicalLoaded(loaded)
                is PlanLoader.PlanLoadResult.Rejected -> canonicalRejected(loaded.reason)
            }
            val line = LinkedHashMap<String, Any?>()
            line["id"] = vector.id
            line["result"] = result
            lines.add(MiniJson.write(line))
        }
        return lines
    }

    /**
     * 「加载成功」的规范化结果（与 `expect.plan` 同形）。
     *
     * ⚠️ 字段名与顺序**必须**与 `plan-vectors.ts` 一致 ——
     *    两端的报告要能互相对账（契约 §4）。
     */
    fun canonicalLoaded(loaded: PlanLoader.PlanLoadResult.Loaded): Map<String, Any?> {
        val entries = ArrayList<Map<String, Any?>>(loaded.plan.entries.size)
        for (i in loaded.plan.entries.indices) {
            val entry = loaded.plan.entries[i]
            val m = LinkedHashMap<String, Any?>()
            m["sdk_id"] = entry.sdkId
            m["adapter_id"] = loaded.adapterIds.getOrElse(i) { 0 }
            m["priority"] = entry.priority
            m["trigger"] = entry.trigger
            m["requires_consent"] = entry.requiresConsent
            m["requires_login"] = entry.requiresLogin
            m["on_main_thread"] = entry.onMainThread
            m["timeout_ms"] = entry.timeoutMs
            m["condition_timeout_ms"] = entry.conditionTimeoutMs
            m["on_condition_timeout"] = entry.onConditionTimeout
            m["deps_mask"] = entry.depsMask
            m["enabled"] = entry.enabled
            entries.add(m)
        }

        val plan = LinkedHashMap<String, Any?>()
        plan["entry_count"] = loaded.plan.entryCount
        plan["consent_mode"] = loaded.plan.consentMode
        plan["consent_timeout_ms"] = loaded.plan.consentTimeoutMs
        plan["on_timeout_deny"] = loaded.plan.onTimeoutDeny
        plan["init_budget_ms"] = loaded.plan.initBudgetMs
        plan["entries"] = entries

        val result = LinkedHashMap<String, Any?>()
        result["kind"] = "loaded"
        result["plan"] = plan
        result["adapter_ids"] = loaded.adapterIds.toList()
        result["plan_id"] = loaded.planId
        result["static_hash"] = loaded.header.staticHash
        return result
    }

    /**
     * 「整份拒绝」的规范化结果。
     *
     * @property reason 人类可读的拒绝理由（**文本不是契约** —— 契约只是它含某个关键词）。
     */
    fun canonicalRejected(reason: String): Map<String, Any?> {
        val result = LinkedHashMap<String, Any?>()
        result["kind"] = "rejected"
        result["reason"] = reason
        return result
    }

    /**
     * 跑一遍并把结果写进 `outPath`。
     *
     * @return 退出码（`0` = 成功；`1` = 输入坏了）。
     */
    fun run(vectorsPath: String, outPath: String): Int {
        val vectors = try {
            PlanVectors.load(File(vectorsPath))
        } catch (e: PlanVectors.PlanVectorException) {
            System.err.println("PLAN-RUNNER: ${e.message}")
            return EXIT_BAD_INPUT
        }

        val lines = try {
            run(vectors)
        } catch (e: PlanVectors.PlanVectorException) {
            // ⚠️ base64 解不开 = **输入本身坏了** → 当场炸（契约 §3.1）。
            System.err.println("PLAN-RUNNER: ${e.message}")
            return EXIT_BAD_INPUT
        } catch (e: Throwable) {
            // ⚠️ 解码器**绝不允许抛异常**（fail-safe 的最后一道）——
            //    它抛了，说明端上实现有缺陷 → 必须报出来，不能当成「一条拒绝」。
            System.err.println("PLAN-RUNNER: 解码时抛了异常（解码器绝不允许抛异常）—— ${e::class.java.simpleName}: ${e.message}")
            return EXIT_BAD_INPUT
        }

        val outFile = File(outPath)
        outFile.parentFile?.mkdirs()
        // UTF-8 **不带 BOM**，行尾 LF，文件末尾保留最后一个换行符。
        outFile.writeBytes((lines.joinToString("\n") + "\n").toByteArray(Charsets.UTF_8))
        return 0
    }

    /**
     * 解析命令行并跑一遍。
     *
     * @return 退出码（`0` = 成功；`1` = 输入坏了；`2` = 用法错）。
     */
    fun runMain(args: Array<String>): Int {
        val vectorsPath: String
        val outPath: String
        try {
            vectorsPath = requireArg(args, "--vectors")
            outPath = requireArg(args, "--out")
        } catch (e: IllegalArgumentException) {
            System.err.println("用法: planRun --vectors <vectors.json> --out <out.jsonl>")
            return EXIT_USAGE
        }
        return run(vectorsPath, outPath)
    }
}

/**
 * 入口：`--vectors <path> --out <path>`。
 *
 * **stdout 不输出任何东西** —— 规范化结果写进 `--out` 文件；错误信息写 stderr。
 */
fun main(args: Array<String>) {
    val code = PlanRunner.runMain(args)
    if (code != 0) {
        kotlin.system.exitProcess(code)
    }
}

private fun requireArg(args: Array<String>, name: String): String {
    val index = args.indexOf(name)
    if (index < 0 || index + 1 >= args.size) throw IllegalArgumentException("缺少参数 $name")
    return args[index + 1]
}
