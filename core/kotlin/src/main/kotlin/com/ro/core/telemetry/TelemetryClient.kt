package com.ro.core.telemetry

/**
 * **遥测客户端** —— 遥测子系统的门面。
 *
 * 职责：
 *  - 分配 `seq`（**唯一序号空间**，宿主不得自行分配）；
 *  - 填充双时钟；
 *  - 生成确定性幂等键 `event_id`；
 *  - 携带 `variant_id`（**仅在客户注入了回调且返回非 null 时**）；
 *  - 落盘 → 分级入队 → 按规则发送 → 收到确认才清 outbox；
 *  - 下次启动补报未发事件（携带原 `session_id` 与原 `seq`）。
 *
 * @property session 会话上下文（`session_id` + `seq` + 双时钟）。
 * @property transport 传输层。
 * @property outbox 持久化 outbox；`null` 表示不落盘（纯内存模式）。
 * @property hostEngine 宿主引擎（`unity` / `cocos` / `native`）——遥测规范 §3 的 `host_engine`。
 *   **只有宿主知道**（绑定层的常量）；`null` = 宿主没声明 → 该字段**不存在**。
 * @property sdkVersions `sdk_id → 版本号` 对照——遥测规范 §3 的 `sdk_version`。
 *   宿主在接入时提供（一个 SDK 一个版本）；查不到 → 该字段**不存在**。
 */
class TelemetryClient(
    val session: SessionContext,
    private val transport: TelemetryTransport,
    private val outbox: Outbox? = null,
    private val queue: EventQueue = EventQueue(session.clock),
    variantProvider: VariantProvider? = null,
    hostEngine: String? = null,
    sdkVersions: Map<Int, String> = emptyMap(),
) {

    /**
     * 变体回调（只读、可选、惰性、**绝不缓存**）。
     *
     * 每次发事件时 **现问一次**客户，避免与客户实验平台的口径漂移。
     */
    @Volatile
    var variantProvider: VariantProvider? = variantProvider

    /**
     * 宿主引擎（遥测规范 §3 的 `host_engine`）。
     *
     * **由宿主注入**：Unity 绑定给 `unity`，原生给 `native`。
     * `null` = 宿主没声明 → 字段**不存在**（不是空串、不是 `"unknown"`）。
     *
     * 为什么可后设：宿主常常在**加载完配置之后**才知道宿主引擎
     * （例如按构建变体决定），而遥测客户端在更早的时候就已经建好了。
     */
    @Volatile
    var hostEngine: String? = hostEngine

    /**
     * `sdk_id → 版本号` 对照（遥测规范 §3 的 `sdk_version`）。
     *
     * **由宿主注入**：接入时客户提供「哪个 SDK 的哪个版本」。
     * 表里没有的 `sdk_id` → 字段**不存在**（不是空串、不是 `"unknown"`）。
     *
     * 为什么可后设：同上——版本表常常随计划配置一起到达。
     */
    @Volatile
    var sdkVersions: Map<Int, String> = sdkVersions

    /** `off` 模式下本客户端 **完全惰性**：不分配序号、不落盘、不发送。 */
    val isEnabled: Boolean get() = transport.mode != TelemetryMode.OFF

    // ------------------------------------------------------------------ 事件

    /** `ro.session.start`。 */
    fun sessionStart(
        platform: String,
        appVersion: String,
        coldStart: Boolean,
        deviceClass: String? = null,
    ): TelemetryEvent? = emit(TelemetryEventType.SESSION_START, null) {
        it.copy(
            platform = platform,
            appVersion = appVersion,
            coldStart = coldStart,
            deviceClass = deviceClass,
        )
    }

    /** `ro.sdk.init.begin`。 */
    fun sdkInitBegin(
        sdkId: Int,
        trigger: Int,
        priority: Int,
        requiresConsent: Boolean,
        attempt: Int = 1,
    ): TelemetryEvent? = emit(TelemetryEventType.SDK_INIT_BEGIN, sdkId) {
        it.copy(
            sdkVersion = this@TelemetryClient.sdkVersions[sdkId],
            hostEngine = this@TelemetryClient.hostEngine,
            trigger = TelemetryNames.trigger(trigger),
            priority = priority,
            requiresConsent = requiresConsent,
            attempt = attempt,
        )
    }

    /** `ro.sdk.init.end`。 */
    fun sdkInitEnd(
        sdkId: Int,
        durationMs: Int,
        result: String,
        resultDetail: String? = null,
    ): TelemetryEvent? = emit(TelemetryEventType.SDK_INIT_END, sdkId) {
        it.copy(
            sdkVersion = this@TelemetryClient.sdkVersions[sdkId],
            hostEngine = this@TelemetryClient.hostEngine,
            durationMs = durationMs,
            result = result,
            // `ok` 时不上报 result_detail（telemetry-spec.md §3）。
            resultDetail = if (result == TelemetryNames.RESULT_OK) null else resultDetail,
        )
    }

    /** `ro.sdk.init.skipped`。 */
    fun sdkInitSkipped(
        sdkId: Int,
        reason: Int,
        consentState: Int? = null,
    ): TelemetryEvent? = emit(TelemetryEventType.SDK_INIT_SKIPPED, sdkId) {
        it.copy(
            sdkVersion = this@TelemetryClient.sdkVersions[sdkId],
            hostEngine = this@TelemetryClient.hostEngine,
            reason = TelemetryNames.reason(reason),
            consentState = consentState?.let { state -> TelemetryNames.consentState(state) },
        )
    }

    /** `ro.sdk.circuit.open`。 */
    fun circuitOpen(
        sdkId: Int,
        consecutiveFailures: Int,
        faultDomain: String,
        stackDigest: String? = null,
    ): TelemetryEvent? = emit(TelemetryEventType.SDK_CIRCUIT_OPEN, sdkId) {
        it.copy(
            consecutiveFailures = consecutiveFailures,
            faultDomain = faultDomain,
            stackDigest = stackDigest,
        )
    }

    /** `ro.consent.state`。 */
    fun consentState(
        state: Int,
        source: Int,
        reason: String? = null,
    ): TelemetryEvent? = emit(TelemetryEventType.CONSENT_STATE, null) {
        it.copy(
            state = TelemetryNames.consentState(state),
            source = TelemetryNames.consentSource(source),
            reason = reason,
        )
    }

    /** `ro.budget.exceeded`。 */
    fun budgetExceeded(
        budgetKind: String,
        actual: Int,
        limit: Int,
        sdkId: Int? = null,
    ): TelemetryEvent? = emit(TelemetryEventType.BUDGET_EXCEEDED, sdkId) {
        it.copy(
            budgetKind = budgetKind,
            actual = actual,
            limit = limit,
        )
    }

    /** `ro.session.end`。 */
    fun sessionEnd(
        totalInitMs: Int,
        sdkCount: Int,
        deferredCount: Int,
        partial: Boolean,
    ): TelemetryEvent? = emit(TelemetryEventType.SESSION_END, null) {
        it.copy(
            totalInitMs = totalInitMs,
            sdkCount = sdkCount,
            deferredCount = deferredCount,
            partial = partial,
        )
    }

    // ------------------------------------------------------------------ 发送

    /**
     * 发送。
     *
     * - P0：**立即**；
     * - P1：攒够 5 条或 10 秒；
     * - P2：只在 [flush] 的 `force = true`（会话末）时发。
     *
     * @return 本次成功发送的事件数。
     */
    fun flush(force: Boolean = false): Int {
        if (!isEnabled) return 0
        var sent = 0
        sent += sendBatch(queue.takeImmediate())
        sent += sendBatch(queue.takeBatch())
        if (force) sent += sendBatch(queue.takeAll())
        return sent
    }

    /**
     * 补报上次会话未发出去的事件。
     *
     * 事件本体按行落盘，因此 **原 `session_id` 与原 `seq` 原样保留**——
     * 服务端看到的仍是一条连续的会话序号流，不会出现空洞。
     *
     * @return 成功补报的事件数。
     */
    fun replayPending(): Int {
        if (!isEnabled) return 0
        val records = outbox?.pending() ?: return 0
        if (records.isEmpty()) return 0
        val events = records.map { it.event }
        val ok = transport.send(events)
        if (ok) {
            outbox?.ackAll(records.map { it.eventId })
            return events.size
        }
        return 0
    }

    /** 会话结束：把 P2 一起发出去。 */
    fun close() {
        flush(force = true)
    }

    // ------------------------------------------------------------------ 内部

    private fun emit(
        type: TelemetryEventType,
        sdkId: Int?,
        fill: (TelemetryPayload) -> TelemetryPayload,
    ): TelemetryEvent? {
        if (!isEnabled) return null
        val seq = session.nextSeq()
        val now = session.now()
        // 变体：每次现问一次客户；返回 null → 字段 **不存在**（不是空串）。
        val variant = variantProvider?.currentVariant()
        val base = TelemetryPayload(
            sessionId = session.sessionId,
            seq = seq,
            tMono = now.monoMs,
            tWall = now.wallMs,
            sdkId = sdkId,
            variantId = variant,
        )
        val payload = fill(base)
        val eventId = EventId.compute(
            session.sessionId,
            sdkId ?: EventId.NO_SDK_ID,
            type.eventType,
            seq,
        )
        val event = TelemetryEvent(type, eventId, payload)
        // ① 先落盘
        outbox?.append(event)
        // ② 再入队
        queue.offer(event)
        // ③ P0 立即发
        if (type.priority == TelemetryPriority.P0) {
            sendBatch(queue.takeImmediate())
        }
        return event
    }

    private fun sendBatch(events: List<TelemetryEvent>): Int {
        if (events.isEmpty()) return 0
        val ok = transport.send(events)
        if (ok) {
            // ③ 收到确认才清
            outbox?.ackAll(events.map { it.eventId })
            return events.size
        }
        // 失败：放回队列（同一批 event_id 不变 → 重试幂等），并留在 outbox 里等下次补报。
        for (event in events) queue.offer(event)
        return 0
    }
}
