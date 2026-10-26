package com.ro.golden

import com.ro.core.RoAction
import com.ro.core.RoPlan
import com.ro.core.RoSdkEntry
import com.ro.core.RoState
import com.ro.core.RoTrigger
import com.ro.json.MiniJson
import java.io.File

/**
 * 一个 golden 向量（`golden/core/vectors.json` 的一个元素）。
 *
 * @property id 向量编号（例如 `v001_consent_gate`）。
 * @property description 这组用例锁住的语义。
 * @property plan 逻辑 [RoPlan]（entries 顺序 = 拓扑序）。
 * @property cases 用例列表。
 */
data class GoldenVector(
    val id: String,
    val description: String,
    val plan: RoPlan,
    val cases: List<GoldenCase>,
)

/**
 * 一个 golden 用例。
 *
 * @property name 用例名（输出行的 `<vector_id>/<case_name>` 后半段）。
 * @property state 运行期状态（**已含** `bit(event)`，见 `golden/core/README.md`）。
 * @property event 事件编号。
 * @property nowMs 事件发生时刻（毫秒）。
 * @property expect 期望的动作序列（顺序必须与 Core 的输出 **完全一致**）。
 */
data class GoldenCase(
    val name: String,
    val state: RoState,
    val event: Int,
    val nowMs: Long,
    val expect: List<RoAction>,
)

/**
 * `golden/core/vectors.json` 的读取器。
 *
 * 字段名与 `spec/core-abi.md` 的 C 结构体 **同名（snake_case）**，
 * 缺省值与参考实现（`ro/tools/gen_core_vectors.py`）一致。
 */
object GoldenVectors {

    /** 从文件读取向量。 */
    fun load(file: File): List<GoldenVector> = loadText(file.readText(Charsets.UTF_8))

    /** 从文本读取向量。 */
    fun loadText(text: String): List<GoldenVector> {
        val root = MiniJson.parseArray(text)
        return root.map { element ->
            val v = element.asObject()
            GoldenVector(
                id = v.str("id"),
                description = v.str("description", ""),
                plan = parsePlan(v["plan"].asObject()),
                cases = (v["cases"] as? List<Any?>).orEmpty().map { caseElement ->
                    val c = caseElement.asObject()
                    GoldenCase(
                        name = c.str("name"),
                        state = parseState(c["state"].asObject()),
                        event = c.int("event"),
                        nowMs = c.long("now_ms"),
                        expect = (c["expect"] as? List<Any?>).orEmpty().map { actionElement ->
                            val a = actionElement.asObject()
                            RoAction(action = a.int("action"), sdkId = a.int("sdk_id"), reason = a.int("reason"))
                        },
                    )
                },
            )
        }
    }

    private fun parsePlan(p: Map<String, Any?>): RoPlan {
        val entries = (p["entries"] as? List<Any?>).orEmpty().map { element ->
            val e = element.asObject()
            RoSdkEntry(
                sdkId = e.int("sdk_id"),
                priority = e.int("priority", 0),
                trigger = e.int("trigger", RoTrigger.FIRST_FRAME),
                requiresConsent = e.int("requires_consent", 0),
                requiresLogin = e.int("requires_login", 0),
                onMainThread = e.int("on_main_thread", 0),
                timeoutMs = e.int("timeout_ms", 0),
                conditionTimeoutMs = e.int("condition_timeout_ms", 0),
                onConditionTimeout = e.int("on_condition_timeout", 0),
                depsMask = e.int("deps_mask", 0),
                enabled = e.int("enabled", 1),
            )
        }.toTypedArray()
        return RoPlan(
            entries = entries,
            // ⚠️ entry_count **必须取自 JSON**，不能用 entries.size 代替
            // （golden/core/README.md「故意非法的向量」）：
            // v017_illegal_entry_count 的 entry_count = 99 而 entries 只有 1 条，
            // Core 正是靠 entry_count > 32 判定非法输入。缺省值与参考实现一致（0）。
            entryCount = p.int("entry_count", 0),
            consentMode = p.int("consent_mode", 0),
            consentTimeoutMs = p.int("consent_timeout_ms", 0),
            onTimeoutDeny = p.int("on_timeout_deny", 1),
            initBudgetMs = p.int("init_budget_ms", 0),
        )
    }

    private fun parseState(s: Map<String, Any?>): RoState = RoState(
        consentState = s.int("consent_state", 0),
        loginState = s.int("login_state", 0),
        executedMask = s.long("executed_mask", 0L),
        skippedMask = s.long("skipped_mask", 0L),
        triggeredMask = s.int("triggered_mask", 0),
    )
}

private fun Any?.asObject(): Map<String, Any?> {
    @Suppress("UNCHECKED_CAST")
    return (this as? Map<String, Any?>) ?: throw IllegalArgumentException("期望 JSON 对象，实际是 ${this?.javaClass?.simpleName}")
}

private fun Map<String, Any?>.str(key: String, fallback: String = ""): String =
    (this[key] as? String) ?: fallback

private fun Map<String, Any?>.int(key: String, fallback: Int = 0): Int = when (val v = this[key]) {
    is Long -> v.toInt()
    is Int -> v
    is Double -> v.toInt()
    else -> fallback
}

private fun Map<String, Any?>.long(key: String, fallback: Long = 0L): Long = when (val v = this[key]) {
    is Long -> v
    is Int -> v.toLong()
    is Double -> v.toLong()
    else -> fallback
}
