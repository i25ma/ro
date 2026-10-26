package com.ro.core.govern

import com.ro.core.RoPlan
import com.ro.core.RoTrigger
import com.ro.json.MiniJson

/**
 * **一条远程覆盖**（动态段的一条 override）。
 *
 * ## 只允许改动态段的四个字段
 *
 * | 字段 | plan.bin 动态段 | 语义 |
 * |---|---|---|
 * | `trigger` | bit0 | 触发器（0=consent 1=firstFrame 2=idle 3=manual） |
 * | `priority` | bit1 | 优先级（0–999） |
 * | `enabled` | bit2 | 是否启用（kill-switch 走这里） |
 * | `condition_timeout_ms` | bit3 | 条件等待超时 |
 *
 * **静态段的字段一个都不在这里**——`sdk_id` / `adapter_id` / `requires_mask` /
 * `deps_mask` / `consent_*` / `budget_*` 改了就要重新提审（`spec/plan-layout.md` §4.3）。
 *
 * @property sdkId 被覆盖的 SDK。
 * @property trigger 新触发器（`null` = 不改）。
 * @property priority 新优先级（`null` = 不改）。
 * @property enabled 是否启用（`null` = 不改）。
 * @property conditionTimeoutMs 新条件超时（`null` = 不改）。
 */
data class RemoteOverride(
    val sdkId: Int,
    val trigger: Int? = null,
    val priority: Int? = null,
    val enabled: Boolean? = null,
    val conditionTimeoutMs: Int? = null,
) {
    /** 是否什么都没改。 */
    val isEmpty: Boolean
        get() = trigger == null && priority == null && enabled == null && conditionTimeoutMs == null
}

/**
 * **一份远程策略**（= 动态段的完整快照）。
 *
 * @property planId 本地编译计划的 `plan_id`（必须一致，否则不是给这份计划的）。
 * @property staticHash 本地编译计划的静态段 sha256（**静态段护栏**）。
 * @property overrides 覆盖表。
 * @property killSwitch 全局急停（`true` = 全部 SDK 都不初始化）。
 */
data class RemotePolicy(
    val planId: String,
    val staticHash: String,
    val overrides: List<RemoteOverride>,
    val killSwitch: Boolean = false,
)

/**
 * **远程策略的线格式**（设备端协议 v1）。
 *
 * ```json
 * {
 *   "protocol_version": 1,
 *   "plan_id": "6f2c…",           // 本地 plan_id（必须一致）
 *   "static_hash": "9ab1…",       // 本地静态段 sha256（必须一致）
 *   "kill_switch": false,
 *   "overrides": [
 *     { "sdk_id": 3, "trigger": 2, "priority": 50, "enabled": 0, "condition_timeout_ms": 1500 }
 *   ]
 * }
 * ```
 *
 * - `null` / 缺省 = 该字段 **不改**；
 * - `enabled` 用 `0` / `1`（与动态段一致），不是 `true` / `false`。
 *
 * > 服务端（dispatch 服务）在私有仓；本仓 **只实现设备端客户端**。
 * > 协议本身是公开的：任何人都可以按这份格式实现自己的服务端（与
 * > `spec/upload-protocol.md` 的立场一致）。
 */
object RemotePolicyCodec {

    /** 协议版本。 */
    const val PROTOCOL_VERSION = 1

    /** 允许出现的顶层键（**白名单**）。出现其它键 → 整份拒绝。 */
    private val ALLOWED_TOP_KEYS = setOf(
        "protocol_version",
        "plan_id",
        "static_hash",
        "kill_switch",
        "overrides",
    )

    /** 允许出现的 override 键（**白名单**）。 */
    private val ALLOWED_OVERRIDE_KEYS = setOf(
        "sdk_id",
        "trigger",
        "priority",
        "enabled",
        "condition_timeout_ms",
    )

    /** 解析结果。 */
    sealed class ParseResult {
        /** 解析成功。 */
        class Ok(val policy: RemotePolicy) : ParseResult()

        /** 解析 / 校验失败（**整份拒绝**）。 */
        class Rejected(val reason: String) : ParseResult()
    }

    /**
     * 解析一份策略文本。
     *
     * **任何一处对不上 → 整份拒绝**（不部分加载）：
     * 半份策略比没有策略更危险——它会让一部分 SDK 被改、另一部分没被改，
     * 而客户完全看不出发生了什么。
     */
    fun parse(text: String): ParseResult {
        val root = try {
            MiniJson.parseObject(text)
        } catch (t: Throwable) {
            return ParseResult.Rejected("策略不是合法 JSON: ${t.message}")
        }

        // ① 顶层键白名单：**静态段护栏的第一道闸**。
        for (key in root.keys) {
            if (key !in ALLOWED_TOP_KEYS) {
                return ParseResult.Rejected("出现不允许的字段 '$key'（只允许改动态段）")
            }
        }

        // ② 协议版本。
        val version = (root["protocol_version"] as? Long)?.toInt()
            ?: return ParseResult.Rejected("缺少 protocol_version")
        if (version != PROTOCOL_VERSION) {
            return ParseResult.Rejected("protocol_version 不支持: $version != $PROTOCOL_VERSION")
        }

        val planId = root["plan_id"] as? String
            ?: return ParseResult.Rejected("缺少 plan_id")
        val staticHash = root["static_hash"] as? String
            ?: return ParseResult.Rejected("缺少 static_hash")

        // ③ 覆盖表。
        val overrides = ArrayList<RemoteOverride>()
        val rawOverrides = root["overrides"]
        if (rawOverrides != null) {
            val list = rawOverrides as? List<*>
                ?: return ParseResult.Rejected("overrides 必须是数组")
            for (item in list) {
                val m = item as? Map<*, *>
                    ?: return ParseResult.Rejected("overrides 里的元素必须是对象")
                for (key in m.keys) {
                    val name = key.toString()
                    if (name !in ALLOWED_OVERRIDE_KEYS) {
                        return ParseResult.Rejected("override 里出现不允许的字段 '$name'（只允许改动态段）")
                    }
                }
                val sdkId = (m["sdk_id"] as? Long)?.toInt()
                    ?: return ParseResult.Rejected("override 缺少 sdk_id")
                if (sdkId < 0 || sdkId > 31) {
                    return ParseResult.Rejected("sdk_id 越界: $sdkId")
                }
                val trigger = (m["trigger"] as? Long)?.toInt()
                if (trigger != null && trigger !in 0 until RoTrigger.COUNT) {
                    return ParseResult.Rejected("trigger 非法: $trigger")
                }
                val priority = (m["priority"] as? Long)?.toInt()
                if (priority != null && priority !in 0..999) {
                    return ParseResult.Rejected("priority 越界: $priority")
                }
                val enabled = when (val raw = m["enabled"]) {
                    null -> null
                    is Boolean -> raw
                    is Long -> when (raw.toInt()) {
                        0 -> false
                        1 -> true
                        else -> return ParseResult.Rejected("enabled 只能是 0/1，实际 ${raw.toInt()}")
                    }
                    else -> return ParseResult.Rejected("enabled 只能是 0/1")
                }
                val conditionTimeoutMs = (m["condition_timeout_ms"] as? Long)?.toInt()
                if (conditionTimeoutMs != null && conditionTimeoutMs < 0) {
                    return ParseResult.Rejected("condition_timeout_ms 不能为负: $conditionTimeoutMs")
                }
                overrides.add(
                    RemoteOverride(
                        sdkId = sdkId,
                        trigger = trigger,
                        priority = priority,
                        enabled = enabled,
                        conditionTimeoutMs = conditionTimeoutMs,
                    ),
                )
            }
        }

        val killSwitch = when (val raw = root["kill_switch"]) {
            null -> false
            is Boolean -> raw
            is Long -> when (raw.toInt()) {
                0 -> false
                1 -> true
                else -> return ParseResult.Rejected("kill_switch 只能是 0/1")
            }
            else -> return ParseResult.Rejected("kill_switch 只能是 0/1")
        }

        return ParseResult.Ok(
            RemotePolicy(
                planId = planId,
                staticHash = staticHash,
                overrides = overrides,
                killSwitch = killSwitch,
            ),
        )
    }

    /**
     * 序列化成线格式（服务端与设备端共用同一份实现，避免两边口径漂移）。
     */
    fun encode(policy: RemotePolicy): String {
        val root = LinkedHashMap<String, Any?>()
        root["protocol_version"] = PROTOCOL_VERSION
        root["plan_id"] = policy.planId
        root["static_hash"] = policy.staticHash
        root["kill_switch"] = if (policy.killSwitch) 1 else 0
        val list = ArrayList<Any?>()
        for (ov in policy.overrides) {
            val m = LinkedHashMap<String, Any?>()
            m["sdk_id"] = ov.sdkId
            ov.trigger?.let { m["trigger"] = it }
            ov.priority?.let { m["priority"] = it }
            ov.enabled?.let { m["enabled"] = if (it) 1 else 0 }
            ov.conditionTimeoutMs?.let { m["condition_timeout_ms"] = it }
            list.add(m)
        }
        root["overrides"] = list
        return MiniJson.write(root)
    }
}

/**
 * **动态覆盖 → 计划** 的应用器（与 `plan.bin` 动态段语义一致）。
 *
 * 只改 `trigger` / `priority` / `enabled` / `condition_timeout_ms`，
 * **绝不碰静态段**；返回 **新计划**，不修改入参。
 */
object RemotePlanOverlay {

    /** 把覆盖表应用到计划上，返回新计划。 */
    fun apply(plan: RoPlan, overrides: List<RemoteOverride>): RoPlan {
        if (overrides.isEmpty()) return plan
        val bySdk = HashMap<Int, RemoteOverride>()
        for (ov in overrides) bySdk[ov.sdkId] = ov
        val entries = ArrayList<com.ro.core.RoSdkEntry>(plan.entries.size)
        for (entry in plan.entries) {
            val ov = bySdk[entry.sdkId]
            if (ov == null) {
                entries.add(entry)
                continue
            }
            entries.add(
                entry.copy(
                    trigger = ov.trigger ?: entry.trigger,
                    priority = ov.priority ?: entry.priority,
                    enabled = if (ov.enabled == null) entry.enabled else if (ov.enabled) 1 else 0,
                    conditionTimeoutMs = ov.conditionTimeoutMs ?: entry.conditionTimeoutMs,
                ),
            )
        }
        return RoPlan(
            entries = entries.toTypedArray(),
            entryCount = plan.entryCount,
            consentMode = plan.consentMode,
            consentTimeoutMs = plan.consentTimeoutMs,
            onTimeoutDeny = plan.onTimeoutDeny,
            initBudgetMs = plan.initBudgetMs,
        )
    }
}
