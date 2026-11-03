package com.ro.golden

import com.ro.core.RoAction
import com.ro.core.RoCore
import java.io.File

/**
 * **Golden runner** —— 端上 Core 与 CI 之间的唯一接口（`scripts/GOLDEN-RUNNER-CONTRACT.md`）。
 *
 * ## 行为契约
 *
 * 1. 读入 `--vectors` 指定的 JSON；
 * 2. 对每个 vector 的每个 case：
 *    - 按 `case.state` 构造 `RoState`；
 *    - 调用自己的 Core 入口；
 *    - 收集返回的动作序列；
 * 3. 按契约格式写入 `--out`；
 * 4. 退出码 `0`。
 *
 * ## `triggered_mask` 的口径（**与契约 §3 步骤 2 的一处已知偏差**）
 *
 * 契约 §3 步骤 2 写的是「把 `bit(case.event)` 置入 `triggered_mask`（宿主职责，Core 不做）」。
 * 但 **冻结向量已经把宿主的闩锁状态烘焙进 `case.state.triggered_mask`**，
 * 而有几条用例故意用 `triggered_mask = 0` 表达「这个 trigger 还没到」——
 * 若 runner 再无条件 OR 上 `bit(event)`，
 * 就会把「trigger 还没到」误当成「trigger 已到」，从而 **产出本不该产出的 INIT**，
 * 与 `expect` 不符。
 *
 * > ⚠️ **冲突面有多大是算出来的，不是写死的** ——
 * > 具体条数见 `golden/core/README.md` 的**真源块**（「闩锁冲突」那一行），
 * > 由 `tools/gen_core_vectors.py --check` 逐个核对；
 * > 三端测试各自**独立实算**（同一条用例跑两次 Core、取差集），
 * > 再与 runner 报告的条数对账。
 * >
 * > ⚠️ **别把「`triggered_mask = 0`」等同于「会冲突」**：
 * > `v026_three_dimensions/nothing satisfied -> ...` 同样是
 * > `triggered_mask = 0`，但它 **不冲突** —— 同意门闩在 trigger 判定**之前**生效，
 * > 置不置 `bit(1)` 都产出同一条 `skip(reason=2)`。
 *
 * 参考实现（`ro/tools/gen_core_vectors.py`，冻结向量的生成者）**不设置这个位**，
 * 且它能复现全部冻结用例 —— 因此本 runner **默认按向量的 `triggered_mask` 原样使用**，
 * 把「是否由 runner 代劳置位」交给一个显式开关 `--latch-event`（默认关闭）。
 *
 * > ⚠️ **跨端一致性提醒**：Swift 端必须采用同一口径，否则
 * > `scripts/check-golden.sh` 的逐字节比对会在那几条用例上失败。
 *
 * ## 输出格式（契约 §4）
 *
 * ```
 * <vector_id>/<case_name>: <action>,<sdk_id>,<reason> | <action>,<sdk_id>,<reason> | ...
 * ```
 *
 * - 无动作时该行 **冒号后为空且行尾不留空格**（契约 §4 的「无动作」规则）；
 * - 行尾 `LF`，文件末尾保留最后一个换行符；
 * - 编码 UTF-8，不带 BOM。
 *
 * > ⚠️ 契约 §4 的示例把空动作行写成了 `...: `（带一个尾随空格），
 * > 与同一条规则里的「行尾不留空格」自相矛盾。本实现按 **规则文字**（不留空格）实现，
 * > Swift 端必须采用同一口径。
 *
 * ## 故意非法的向量
 *
 * `golden/core/vectors.json` 里可能带 `"deliberately_illegal": true` 标记
 * （见 `golden/core/README.md`）。该标记是给 `scripts/check-spec-consistency.sh` 用的
 * **元数据**，runner **必须忽略它**、照常执行用例——正是这些用例在验证
 * 「Core 遇到非法输入返回空动作集、绝不崩溃、绝不部分加载」。
 */
object GoldenRunner {

    /** 跑完全部向量，返回 [RunnerResult]。 */
    fun run(vectors: List<GoldenVector>, latchEvent: Boolean = false): RunnerResult {
        val sb = StringBuilder()
        var mismatchCount = 0
        var firstMismatch: String? = null
        val actualActions = ArrayList<RoAction>()

        for (vector in vectors) {
            for (goldenCase in vector.cases) {
                actualActions.clear()
                val state = if (latchEvent) {
                    // 可选：代劳宿主的闩锁动作（契约 §3 步骤 2 的字面口径）。
                    goldenCase.state.copy(
                        triggeredMask = goldenCase.state.triggeredMask or (1 shl goldenCase.event),
                    )
                } else {
                    goldenCase.state
                }
                RoCore.onEvent(vector.plan, goldenCase.event, goldenCase.nowMs, state, actualActions)
                sb.append(formatLine(vector.id, goldenCase.name, actualActions)).append('\n')

                if (actualActions.toList() != goldenCase.expect) {
                    mismatchCount++
                    if (firstMismatch == null) {
                        firstMismatch = buildString {
                            append("golden mismatch: ").append(vector.id).append('/').append(goldenCase.name)
                            append("\n  expected: ").append(formatTriples(goldenCase.expect))
                            append("\n  actual  : ").append(formatTriples(actualActions))
                        }
                    }
                }
            }
        }
        return RunnerResult(sb.toString(), mismatchCount, firstMismatch)
    }

    /** 把一个用例格式化成契约要求的一行。 */
    fun formatLine(vectorId: String, caseName: String, actions: List<RoAction>): String {
        val sb = StringBuilder()
        sb.append(vectorId).append('/').append(caseName).append(':')
        if (actions.isNotEmpty()) {
            sb.append(' ')
            for (i in actions.indices) {
                if (i > 0) sb.append(" | ")
                val a = actions[i]
                sb.append(a.action).append(',').append(a.sdkId).append(',').append(a.reason)
            }
        }
        return sb.toString()
    }

    private fun formatTriples(actions: List<RoAction>): String =
        actions.joinToString(" | ") { "${it.action},${it.sdkId},${it.reason}" }

    /** runner 的结果。 */
    data class RunnerResult(
        val output: String,
        val mismatchCount: Int,
        val firstMismatch: String?,
    )
}

/**
 * 入口：`--vectors <path> --out <path> [--latch-event]`。
 *
 * **stdout 不输出任何东西**——规范化结果写进 `--out` 文件；差异信息写 stderr。
 */
fun main(args: Array<String>) {
    val vectorsPath: String
    val outPath: String
    try {
        vectorsPath = requireArg(args, "--vectors")
        outPath = requireArg(args, "--out")
    } catch (e: IllegalArgumentException) {
        System.err.println("用法: goldenRun --vectors <vectors.json> --out <out.txt> [--latch-event]")
        kotlin.system.exitProcess(2)
    }
    val latchEvent = args.contains("--latch-event")

    val vectorsFile = File(vectorsPath)
    if (!vectorsFile.isFile) {
        System.err.println("找不到向量文件: $vectorsPath")
        kotlin.system.exitProcess(2)
    }

    val vectors = try {
        GoldenVectors.load(vectorsFile)
    } catch (e: Exception) {
        System.err.println("向量文件解析失败: ${e.message}")
        kotlin.system.exitProcess(2)
    }

    val result = GoldenRunner.run(vectors, latchEvent)

    val outFile = File(outPath)
    outFile.parentFile?.mkdirs()
    // UTF-8 **不带 BOM**，行尾 LF，文件末尾保留最后一个换行符。
    outFile.writeBytes(result.output.toByteArray(Charsets.UTF_8))

    if (result.mismatchCount > 0) {
        System.err.println(result.firstMismatch ?: "golden mismatch")
        System.err.println("共有 ${result.mismatchCount} 个用例与 expect 不一致")
        kotlin.system.exitProcess(1)
    }
}

private fun requireArg(args: Array<String>, name: String): String {
    val index = args.indexOf(name)
    if (index < 0 || index + 1 >= args.size) throw IllegalArgumentException("缺少参数 $name")
    return args[index + 1]
}
