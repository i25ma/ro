package com.ro.core.telemetry

import com.ro.core.RoConsentMode
import com.ro.core.RoConsentState
import com.ro.core.RoReason
import com.ro.core.RoTrigger
import com.ro.json.MiniJson

/**
 * 遥测事件的 **封闭目录**（telemetry-spec.md §2，共 8 个）。
 *
 * > **封闭集合** = 除这 8 个之外，RO 不得产生任何 `ro.*` 事件。
 * > 新增事件类型必须升规范版本号（telemetry-spec.md §9）。
 */
enum class TelemetryEventType(
    /** 事件名（`ro.<domain>.<name>`，全小写下划线）。 */
    val eventType: String,
    /** 严重级别。 */
    val severity: TelemetrySeverity,
    /** 队列优先级。 */
    val priority: TelemetryPriority,
) {
    /**
     * 会话上下文建立后。
     *
     * **v1.8：从 P2 升到 P1**（遥测规范 §6.1）——
     * 会话声明是会话上下文的**权威副本**（§2.4.3），
     * 而服务端归并会话时取的是**先到的那份**：
     * 留在 P2（会话末才 flush）就意味着 P1 的 init 事件先到、把会话维度先填掉了。
     * 升到 P1 后它与 init 事件**同批到达**，且因为 `seq` 最小、**最先入队**，
     * 在批次里排在**最前面** → 服务端先到的那份就是**声明**。
     */
    SESSION_START("ro.session.start", TelemetrySeverity.INFO, TelemetryPriority.P1),

    /** 调用 SDK init **之前**。 */
    SDK_INIT_BEGIN("ro.sdk.init.begin", TelemetrySeverity.INFO, TelemetryPriority.P1),

    /** SDK init **返回后**。 */
    SDK_INIT_END("ro.sdk.init.end", TelemetrySeverity.INFO, TelemetryPriority.P1),

    /** 决定不初始化。 */
    SDK_INIT_SKIPPED("ro.sdk.init.skipped", TelemetrySeverity.WARN, TelemetryPriority.P1),

    /** 熔断打开。 */
    SDK_CIRCUIT_OPEN("ro.sdk.circuit.open", TelemetrySeverity.ERROR, TelemetryPriority.P0),

    /** 同意状态变更。 */
    CONSENT_STATE("ro.consent.state", TelemetrySeverity.INFO, TelemetryPriority.P2),

    /** 预算超限。 */
    BUDGET_EXCEEDED("ro.budget.exceeded", TelemetrySeverity.WARN, TelemetryPriority.P2),

    /** 会话上下文销毁前。 */
    SESSION_END("ro.session.end", TelemetrySeverity.INFO, TelemetryPriority.P2),
    ;

    companion object {
        /** 目录里全部事件名（供测试断言「恰好 8 个」）。 */
        val ALL_EVENT_TYPES: List<String> = entries.map { it.eventType }

        /**
         * 必填字段（规范 §2 的「必填字段」列，**线上字段名**）。
         *
         * 这份声明是 **机器可读的合同副本**——
         * `scripts/lib/telemetry_wire.py` 的 `carriers` 子命令会把它与
         * **规范 §2 表格**、**Swift 侧同名声明**、**本实现的实际写入点**三方对账。
         *
         * > **为什么 Kotlin 也要声明**：Swift 侧早有这份声明，Kotlin 侧此前没有。
         * > 没有它，「端上到底会往这个事件上写哪些字段」就只能靠**读代码**——
         * > 而**声明**能被机器逐条核对。
         */
        fun requiredFields(type: TelemetryEventType): List<String> = when (type) {
            SESSION_START -> listOf(
                "session_id", "seq", "t_mono", "t_wall", "platform", "app_version",
            )
            SDK_INIT_BEGIN -> listOf(
                "session_id", "seq", "t_mono", "t_wall", "sdk_id", "trigger", "priority",
            )
            SDK_INIT_END -> listOf(
                "session_id", "seq", "t_mono", "t_wall", "sdk_id", "duration_ms", "result",
            )
            SDK_INIT_SKIPPED -> listOf(
                "session_id", "seq", "t_mono", "t_wall", "sdk_id", "reason",
            )
            SDK_CIRCUIT_OPEN -> listOf(
                "session_id", "seq", "t_mono", "t_wall", "sdk_id", "consecutive_failures", "fault_domain",
            )
            CONSENT_STATE -> listOf(
                "session_id", "seq", "t_mono", "t_wall", "state", "source",
            )
            BUDGET_EXCEEDED -> listOf(
                "session_id", "seq", "t_mono", "t_wall", "budget_kind", "actual", "limit",
            )
            SESSION_END -> listOf(
                "session_id", "seq", "t_mono", "t_wall", "total_init_ms", "sdk_count",
            )
        }

        /**
         * 可选字段（规范 §2 的「可选字段」列，**线上字段名**）。
         *
         * v1.6 起，`ro.sdk.init.*` 三族事件也携带会话上下文
         * （`platform` / `app_version` / `cold_start` / `device_class`）——
         * 原因见规范 §2.4.1：此前这 4 个字段**只有** `ro.session.start` 一个携带者，
         * 而 `ro.session.start` 是 P2（会话末才发）、且**在生产代码里根本没有调用点**。
         */
        fun optionalFields(type: TelemetryEventType): List<String> = when (type) {
            SESSION_START -> listOf(
                "cold_start", "device_class", "variant_id",
            )
            SDK_INIT_BEGIN -> listOf(
                "requires_consent", "attempt", "variant_id", "sdk_version", "host_engine",
                "platform", "app_version", "cold_start", "device_class",
            )
            SDK_INIT_END -> listOf(
                "result_detail", "variant_id", "sdk_version", "host_engine",
                "platform", "app_version", "cold_start", "device_class",
            )
            SDK_INIT_SKIPPED -> listOf(
                "consent_state", "variant_id", "sdk_version", "host_engine",
                "platform", "app_version", "cold_start", "device_class",
            )
            SDK_CIRCUIT_OPEN -> listOf(
                "stack_digest",
            )
            CONSENT_STATE -> listOf(
                "reason",
            )
            BUDGET_EXCEEDED -> listOf(
                "sdk_id",
            )
            SESSION_END -> listOf(
                "deferred_count", "partial",
            )
        }

        /**
         * 该事件是否允许携带 `variant_id`（规范 §2 的可选字段列里只有 4 个事件列了它）。
         *
         * **判定必须来自 [optionalFields]**（而不是另写一份名单）——
         * 那份声明会被 `telemetry_wire.py carriers` 与规范逐条对账，
         * 这里再从它派生，判定就与合同**同源**。
         */
        fun supportsVariantId(type: TelemetryEventType): Boolean =
            optionalFields(type).contains("variant_id")
    }
}

/** 严重级别（telemetry-spec.md §2.1）。 */
enum class TelemetrySeverity(val wireName: String) {
    /** 常规上报。 */
    INFO("info"),

    /** 常规上报 + 服务端计数告警。 */
    WARN("warn"),

    /** **P0 优先级，立即发送** + 服务端熔断告警流程。 */
    ERROR("error"),
}

/** 队列优先级（telemetry-spec.md §6.1）。 */
enum class TelemetryPriority {
    /** 立即发送，**永不丢弃**。 */
    P0,

    /** 攒够 5 条或 10 秒（先到者）发送。 */
    P1,

    /** 会话末 flush。 */
    P2,
}

/**
 * 遥测事件的 **负载**（telemetry-spec.md §3 的字段字典，**33 个字段的闭集**）。
 *
 * > ⚠️ **字段字典是闭集**：不允许出现字典之外的任何字段。
 * > 字段集合不闭合 = 合同条款缺失（telemetry-spec.md §7.1）。
 *
 * 四个必填字段（`session_id` / `seq` / `t_mono` / `t_wall`）由 [SessionContext] 填充；
 * 其余 29 个按事件类型可选，**为 null 时一律不出现在 JSON 里**——
 * 尤其是 `variant_id`：没有变体就 **完全不存在**，而不是空字符串。
 *
 * @property sessionId 会话唯一 ID（不跨会话复用）。
 * @property seq 会话内全局单调序号（严格连续，不跳号）。
 * @property tMono 单调时钟毫秒。
 * @property tWall UTC wall clock 毫秒。
 */
data class TelemetryPayload(
    val sessionId: String,
    val seq: Long,
    val tMono: Long,
    val tWall: Long,
    val sdkId: Int? = null,
    val sdkVersion: String? = null,
    val trigger: String? = null,
    val priority: Int? = null,
    val requiresConsent: Boolean? = null,
    val attempt: Int? = null,
    val durationMs: Int? = null,
    val result: String? = null,
    val resultDetail: String? = null,
    val reason: String? = null,
    val consentState: String? = null,
    val state: String? = null,
    val source: String? = null,
    val faultDomain: String? = null,
    val consecutiveFailures: Int? = null,
    val stackDigest: String? = null,
    val budgetKind: String? = null,
    val actual: Int? = null,
    val limit: Int? = null,
    val totalInitMs: Int? = null,
    val sdkCount: Int? = null,
    val deferredCount: Int? = null,
    val partial: Boolean? = null,
    val platform: String? = null,
    val hostEngine: String? = null,
    val appVersion: String? = null,
    val coldStart: Boolean? = null,
    val deviceClass: String? = null,
    val variantId: String? = null,
) {
    companion object {

        /**
         * 字段字典（telemetry-spec.md §3）——**线上的字段名**，顺序即输出顺序。
         *
         * ⚠️ **闭集**：这张表就是「允许出现在 payload 里的全部字段」。
         * 任何新增字段都必须先升规范版本（§9），否则测试会红。
         */
        val FIELD_NAMES: List<String> = listOf(
            "session_id",
            "seq",
            "t_mono",
            "t_wall",
            "sdk_id",
            "sdk_version",
            "trigger",
            "priority",
            "requires_consent",
            "attempt",
            "duration_ms",
            "result",
            "result_detail",
            "reason",
            "consent_state",
            "state",
            "source",
            "fault_domain",
            "consecutive_failures",
            "stack_digest",
            "budget_kind",
            "actual",
            "limit",
            "total_init_ms",
            "sdk_count",
            "deferred_count",
            "partial",
            "platform",
            "host_engine",
            "app_version",
            "cold_start",
            "device_class",
            "variant_id",
        )

        /**
         * Kotlin 属性名 ↔ 线上字段名 的对照（测试用它断言 1:1 对应）。
         */
        val PROPERTY_TO_FIELD: Map<String, String> = mapOf(
            "sessionId" to "session_id",
            "seq" to "seq",
            "tMono" to "t_mono",
            "tWall" to "t_wall",
            "sdkId" to "sdk_id",
            "sdkVersion" to "sdk_version",
            "trigger" to "trigger",
            "priority" to "priority",
            "requiresConsent" to "requires_consent",
            "attempt" to "attempt",
            "durationMs" to "duration_ms",
            "result" to "result",
            "resultDetail" to "result_detail",
            "reason" to "reason",
            "consentState" to "consent_state",
            "state" to "state",
            "source" to "source",
            "faultDomain" to "fault_domain",
            "consecutiveFailures" to "consecutive_failures",
            "stackDigest" to "stack_digest",
            "budgetKind" to "budget_kind",
            "actual" to "actual",
            "limit" to "limit",
            "totalInitMs" to "total_init_ms",
            "sdkCount" to "sdk_count",
            "deferredCount" to "deferred_count",
            "partial" to "partial",
            "platform" to "platform",
            "hostEngine" to "host_engine",
            "appVersion" to "app_version",
            "coldStart" to "cold_start",
            "deviceClass" to "device_class",
            "variantId" to "variant_id",
        )

        /**
         * 把负载的字段**追加**到 [sb]（**不包花括号**）。
         *
         * **只输出非 null 的字段**——可选字段没值就 **不存在**，
         * 不允许用空串冒充（否则会污染服务端的语义）。
         *
         * @param leadingComma 是否在**第一个**字段前补一个逗号
         *   （用于把负载平铺拼到已经写过别的键的对象后面）。
         */
        fun appendFields(sb: StringBuilder, payload: TelemetryPayload, leadingComma: Boolean) {
            var first = true
            fun put(name: String, value: Any?) {
                if (value == null) return
                if (!first || leadingComma) sb.append(',')
                first = false
                sb.append('"').append(name).append("\":")
                MiniJson.writeTo(sb, value)
            }
            put("session_id", payload.sessionId)
            put("seq", payload.seq)
            put("t_mono", payload.tMono)
            put("t_wall", payload.tWall)
            put("sdk_id", payload.sdkId)
            put("sdk_version", payload.sdkVersion)
            put("trigger", payload.trigger)
            put("priority", payload.priority)
            put("requires_consent", payload.requiresConsent)
            put("attempt", payload.attempt)
            put("duration_ms", payload.durationMs)
            put("result", payload.result)
            put("result_detail", payload.resultDetail)
            put("reason", payload.reason)
            put("consent_state", payload.consentState)
            put("state", payload.state)
            put("source", payload.source)
            put("fault_domain", payload.faultDomain)
            put("consecutive_failures", payload.consecutiveFailures)
            put("stack_digest", payload.stackDigest)
            put("budget_kind", payload.budgetKind)
            put("actual", payload.actual)
            put("limit", payload.limit)
            put("total_init_ms", payload.totalInitMs)
            put("sdk_count", payload.sdkCount)
            put("deferred_count", payload.deferredCount)
            put("partial", payload.partial)
            put("platform", payload.platform)
            put("host_engine", payload.hostEngine)
            put("app_version", payload.appVersion)
            put("cold_start", payload.coldStart)
            put("device_class", payload.deviceClass)
            put("variant_id", payload.variantId)
        }

        /**
         * 序列化成一个**独立的** JSON 对象（**只有负载**）。
         *
         * ⚠️ 这**不是线格式**：线上的一条事件是**平铺**的
         * （见 `spec/telemetry-spec.md` §6.5），由 [TelemetryEvent.toJson] 负责。
         * 本函数只给「断言字段闭集」这类测试用。
         */
        fun toJson(payload: TelemetryPayload): String {
            val sb = StringBuilder()
            sb.append('{')
            appendFields(sb, payload, leadingComma = false)
            sb.append('}')
            return sb.toString()
        }
    }
}

/**
 * 一条遥测事件 = **信封**（事件类型 / 幂等键 / 严重级别）+ **负载**（33 字段闭集）。
 *
 * @property type 事件类型（封闭目录里的 8 个之一）。
 * @property eventId 确定性幂等键（telemetry-spec.md §5 的 L2 协议层）。
 * @property payload 事件负载。
 */
data class TelemetryEvent(
    val type: TelemetryEventType,
    val eventId: String,
    val payload: TelemetryPayload,
) {
    /**
     * 序列化成**线格式**的一条事件（`telemetry-spec.md` §6.5）。
     *
     * **平铺**：顶层就是事件本体 —— **没有** `payload` / `fields` 之类的嵌套信封。
     * 顶层键 = 传输层字段（`event_id` / `spec_version` / `event_type`）
     * \+ 该事件实际携带的规范字段。
     *
     * ⚠️ `severity` **不上线**（§6.5.2）：它是 §2 事件目录的元数据，
     * 不在 §3 的 33 字段字典里，服务端也不接受 —— 写了会被**丢弃并点名**。
     */
    fun toJson(): String {
        val sb = StringBuilder()
        sb.append('{')
        sb.append("\"event_type\":\"").append(type.eventType).append("\",")
        sb.append("\"event_id\":\"").append(eventId).append("\",")
        // ⚠️ 这里**不写尾逗号**：后面的负载字段由 [TelemetryPayload.appendFields] 负责，
        //    它自己会在**第一个**字段前补逗号（leadingComma = true）。
        //    两边都写就会出现 `,,` —— 那不是合法 JSON，服务端会整批拒收。
        sb.append("\"spec_version\":\"").append(TELEMETRY_SPEC_VERSION).append("\"")
        TelemetryPayload.appendFields(sb, payload, leadingComma = true)
        sb.append('}')
        return sb.toString()
    }
}

/**
 * Core 的数值枚举 → 遥测的 **小写字符串枚举** 的映射（telemetry-spec.md §2.2 / §3）。
 *
 * - `reason` 是 **恒等映射**（数值 1 ↔ `consent_denied` …… 数值 7 ↔ `depend_blocked`）；
 * - `trigger` 的连字符风格由规范固定：`first_frame` / `firstFrame` **不是一回事**。
 */
object TelemetryNames {

    /** trigger 数值 → 字符串。 */
    fun trigger(trigger: Int): String = when (trigger) {
        RoTrigger.CONSENT -> "consent"
        RoTrigger.FIRST_FRAME -> "first_frame"
        RoTrigger.IDLE -> "idle"
        RoTrigger.MANUAL -> "manual"
        else -> "unknown"
    }

    /** reason 数值 → 字符串（恒等映射，1..7）。 */
    fun reason(reason: Int): String = when (reason) {
        RoReason.CONSENT_DENIED -> "consent_denied"
        RoReason.CONSENT_UNKNOWN -> "consent_unknown"
        RoReason.LOGIN_PENDING -> "login_pending"
        RoReason.BUDGET -> "budget"
        RoReason.CIRCUIT_OPEN -> "circuit_open"
        RoReason.DISABLED -> "disabled"
        RoReason.DEPEND_BLOCKED -> "depend_blocked"
        else -> "none"
    }

    /** 同意状态数值 → 字符串。 */
    fun consentState(state: Int): String = when (state) {
        RoConsentState.GRANTED -> "granted"
        RoConsentState.DENIED -> "denied"
        else -> "unknown"
    }

    /** 同意来源数值 → 字符串。 */
    fun consentSource(mode: Int): String = when (mode) {
        RoConsentMode.ATT -> "att"
        RoConsentMode.CMP -> "cmp"
        else -> "manual"
    }

    /** init 结果字符串（规范固定枚举）。 */
    const val RESULT_OK = "ok"
    const val RESULT_TIMEOUT = "timeout"
    const val RESULT_EXCEPTION = "exception"
    const val RESULT_NATIVE_CRASH = "native_crash"
}
