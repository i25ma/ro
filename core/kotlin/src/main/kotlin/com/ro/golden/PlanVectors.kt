package com.ro.golden

import com.ro.json.MiniJson
import java.io.File
import java.util.Base64

/**
 * **`plan.bin` 冻结向量**（`golden/plan/vectors.json`）的读取与解码。
 *
 * ## 为什么单独一个文件
 *
 * 本仓把「读冻结向量」与「跑自己的实现」拆开（`GoldenVectors.kt` / `GoldenRunner.kt`
 * 是同一个形状）：
 *
 * - **读取**（本文件）与**比较**（Python 侧的 `tools/check_cocos_binding.py`）
 *   是两件独立的事 → 拆开才不会让「比较逻辑」偷偷住进解码器旁边；
 * - 端上的解码器（`com.ro.core.host.PlanLoader`）**不知道**向量文件的存在
 *   → 它只认字节。这正是「各端各写各的解码器」的前提。
 *
 * ## ⚠️ 输入坏了必须**当场炸**
 *
 * 向量文件读不到 / 不是合法 JSON / `vectors` 数组为空 / 某条向量缺 `id` 或
 * `plan_b64` / `plan_b64` 不是合法 base64 —— 这些都属于
 * **「输入本身坏了」**，必须抛出去（调用方据此退出码 1），
 * **绝不能**变成「一条拒绝」：
 *
 * > 期望值可能**恰好**也是「拒绝」→ 缺陷被静默放过。
 * > → 「输入本身坏了」与「解码器判它非法」必须**分得开**。
 *
 * （契约见 `scripts/PLAN-RUNNER-CONTRACT.md` §3.1。）
 */
object PlanVectors {

    /** 向量文件里的一条向量。 */
    data class Vector(
        /** 向量 id（与 `expect` 对齐的锚点）。 */
        val id: String,
        /** 人类可读的描述（只用于日志，不参与比对）。 */
        val description: String,
        /** `plan.bin` 的 base64 文本。 */
        val planB64: String,
    )

    /** 向量文件坏了（读不到 / 结构不对 / base64 不合法）。 */
    class PlanVectorException(message: String) : RuntimeException(message)

    /** 从文件读向量。 */
    fun load(file: File): List<Vector> {
        if (!file.isFile) {
            throw PlanVectorException("读不到向量文件: ${file.path}")
        }
        val text = try {
            file.readText(Charsets.UTF_8)
        } catch (e: Exception) {
            throw PlanVectorException("读不到向量文件 ${file.path}: ${e.message}")
        }
        return parse(text)
    }

    /**
     * 解析向量文件的内容。
     *
     * ⚠️ 向量文件的顶层是**对象**（`{"version":1, ..., "vectors":[...]}`），
     *    不是数组 → 必须先 `parseObject` 再取 `vectors`。
     */
    fun parse(text: String): List<Vector> {
        val doc = try {
            MiniJson.parseObject(text)
        } catch (e: Exception) {
            throw PlanVectorException("向量文件不是合法 JSON: ${e.message}")
        }
        val raw = doc["vectors"]
        if (raw !is List<*>) {
            throw PlanVectorException("向量文件里没有 vectors 数组")
        }
        if (raw.isEmpty()) {
            throw PlanVectorException(
                "向量文件里一条向量都没有（空集合必须判红 —— " +
                    "「扫了 0 条」和「全部通过」在结果上长得一模一样）",
            )
        }
        val out = ArrayList<Vector>(raw.size)
        for ((index, item) in raw.withIndex()) {
            if (item !is Map<*, *>) {
                throw PlanVectorException("第 ${index + 1} 条向量不是 JSON 对象")
            }
            val id = item["id"]
            if (id !is String || id.isEmpty()) {
                throw PlanVectorException("第 ${index + 1} 条向量缺 id")
            }
            val planB64 = item["plan_b64"]
            if (planB64 !is String || planB64.isEmpty()) {
                throw PlanVectorException("向量 $id 缺 plan_b64")
            }
            out.add(
                Vector(
                    id = id,
                    description = item["description"] as? String ?: "",
                    planB64 = planB64,
                ),
            )
        }
        return out
    }

    /**
     * 把 base64 的 `plan_b64` 解成字节。
     *
     * ⚠️ **解码失败必须抛出去** —— 不能吞成空字节：
     *    空字节会被解码器判成「太短」→ 变成一条「拒绝」→
     *    而期望值可能碰巧也是「拒绝」→ **静默放过**。
     *
     * 用的是**严格** base64 解码器（RFC 4648 标准字母表，不忽略非法字符）：
     * 宽松解码器会把「坏输入」悄悄吞掉 → 那正是契约 §3.1 要炸掉的情形。
     */
    fun decodePlanB64(planB64: String): ByteArray =
        try {
            Base64.getDecoder().decode(planB64)
        } catch (e: IllegalArgumentException) {
            throw PlanVectorException("plan_b64 不是合法 base64: ${e.message}")
        }
}
