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
 * @property hostSessionContext 宿主会话上下文——遥测规范 §2.4 的
 *   `platform` / `app_version` / `cold_start` / `device_class`。
 *   **宿主注入一次，全会话复用**；`null` = 宿主没注入 → 这 4 个字段**不存在**。
 */
class TelemetryClient(
    val session: SessionContext,
    private val transport: TelemetryTransport,
    private val outbox: Outbox? = null,
    private val queue: EventQueue = EventQueue(session.clock),
    variantProvider: VariantProvider? = null,
    hostEngine: String? = null,
    sdkVersions: Map<Int, String> = emptyMap(),
    hostSessionContext: HostSessionContext? = null,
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

    /**
     * 宿主会话上下文（遥测规范 §2.4）——
     * `platform` / `app_version` / `cold_start` / `device_class`。
     *
     * **由宿主注入一次，全会话复用**（规范 §2.4.2）。
     * 这 4 个字段挂在 **两族事件** 上（`ro.session.start` 与 `ro.sdk.init.*`），
     * 如果每个发事件的调用点各传一份，就出现了**两个真源**，迟早漂移。
     *
     * `null` = 宿主没注入 → 这 4 个字段**不存在**（不是空串、不是 `"unknown"`）。
     *
     * 为什么可后设：App 版本号常常随配置一起到达，
     * 而遥测客户端在更早的时候就已经建好了（与 [hostEngine] 同理）。
     */
    @Volatile
    var hostSessionContext: HostSessionContext? = hostSessionContext

    /**
     * 本会话是否已经发过 `ro.session.start`（规范 §3.2.1）。
     *
     * **不变式**：`ro.session.start` 必须是**本会话的第一条事件** ——
     * 服务端以它上的会话上下文为准（§2.4.3）。
     */
    private var sessionStarted = false

    /** `off` 模式下本客户端 **完全惰性**：不分配序号、不落盘、不发送。 */
    val isEnabled: Boolean get() = transport.mode != TelemetryMode.OFF

    // ------------------------------------------------------------------ 事件

    /**
     * `ro.session.start`。
     *
     * **会话上下文由宿主在构造期注入一次**（规范 §2.4.2）——
     * 本方法**不再接受**平台 / 版本等参数：那 4 个字段同时挂在 `ro.sdk.init.*` 上，
     * 每个发事件的调用点各传一份就会出现**两个真源**，迟早漂移。
     *
     * @return 产生的事件；宿主**没注入**会话上下文时返回 `null` 且**不产生事件**
     *   —— `ro.session.start` 的 `platform` / `app_version` 是**必填**，
     *   缺了就产不出合法事件（服务端按必填校验拒收，见规范 §2.4.2）。
     *
     * **本会话只会有一条**（规范 §3.2.1）：重复调用不会产生第二条 ——
     * 会话声明必须是本会话的**第一条**事件，重复声明会破坏 §2.4.3 的对账前提。
     */
    fun sessionStart(): TelemetryEvent? {
        if (sessionStarted) return null
        val ctx = hostSessionContext ?: return null
        val event = emit(TelemetryEventType.SESSION_START, null) {
            it.copy(
                platform = ctx.platform,
                appVersion = ctx.appVersion,
                coldStart = ctx.coldStart,
                deviceClass = ctx.deviceClass,
            )
        }
        if (event != null) sessionStarted = true
        return event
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
        ).withHostSessionContext()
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
        ).withHostSessionContext()
    }

    /**
     * `ro.sdk.init.skipped`。
     *
     * @param businessState 宿主级同意**业务态**（`granted` / `denied` / `revoked` / `unknown`）。
     *   给它时**优先于** [consentState] 派生的名字 —— 因为 Core 的三值**测不出**
     *   「撤回」（`spec/gate-semantics.md` §7：那是宿主的账）。
     */
    fun sdkInitSkipped(
        sdkId: Int,
        reason: Int,
        consentState: Int? = null,
        businessState: String? = null,
    ): TelemetryEvent? = emit(TelemetryEventType.SDK_INIT_SKIPPED, sdkId) {
        it.copy(
            sdkVersion = this@TelemetryClient.sdkVersions[sdkId],
            hostEngine = this@TelemetryClient.hostEngine,
            reason = TelemetryNames.reason(reason),
            consentState = businessState
                ?: consentState?.let { state -> TelemetryNames.consentState(state) },
        ).withHostSessionContext()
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

    /**
     * `ro.consent.state`。
     *
     * @param businessState 宿主级同意**业务态**（`granted` / `denied` / `revoked` / `unknown`）。
     *   给它时**优先于** [state] 派生的名字 —— 「拒绝」与「撤回」在 Core 侧同义，
     *   但在遥测里**必须区分**（`telemetry-spec.md` §3 的值域含 `revoked`；
     *   不变量 G-7）。
     */
    fun consentState(
        state: Int,
        source: Int,
        reason: String? = null,
        businessState: String? = null,
    ): TelemetryEvent? = emit(TelemetryEventType.CONSENT_STATE, null) {
        it.copy(
            state = businessState ?: TelemetryNames.consentState(state),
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

    /**
     * `ro.session.end`（规范 §3.2.2 / §3.2.3）。
     *
     * @param totalInitMs ≡ **Σ 同会话全部 `ro.sdk.init.end.duration_ms`**（**含**失败与超时）。
     * @param sdkCount `ro.sdk.init.end` 且 `result = ok` 的 SDK 个数。
     * @param deferredCount **从未被调度**的 enabled SDK 个数（**被跳过的不算**）。
     * @param partial 端上可判定的两种不完整（见 [isSessionDataIncomplete]）。
     */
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

    /**
     * 把宿主会话上下文（规范 §2.4）写进 payload。
     *
     * **宿主没注入就不写** —— 字段**不存在**，不是空串、不是 `"unknown"`
     * （与 `variant_id` / `device_class` / `sdk_version` 同一套规矩，见规范 §3）。
     */
    private fun TelemetryPayload.withHostSessionContext(): TelemetryPayload {
        val ctx = this@TelemetryClient.hostSessionContext ?: return this
        return copy(
            platform = ctx.platform,
            appVersion = ctx.appVersion,
            coldStart = ctx.coldStart,
            deviceClass = ctx.deviceClass,
        )
    }

    /**
     * 确保 `ro.session.start` 已发出（规范 §3.2.1）。
     *
     * **为什么遥测子系统自己兜底**：宿主忘了调 `beginSession` 时，
     * 第一条 init 事件会先于会话声明到达 —— 服务端按「以声明为准」处理，
     * 会把 init 事件上的那份当**副本**丢弃，而它其实是**唯一的一份**。
     *
     * **宿主没注入会话上下文时产不出来**（`platform` / `app_version` 是必填）——
     * 这时本会话没有会话声明，服务端按 §2.4.3 用 init 副本兜底。
     */
    private fun ensureSessionStarted() {
        if (sessionStarted) return
        sessionStart()
    }

    /**
     * 本次会话数据是否**不完整**（规范 §3.2.3 的 `partial`）。
     *
     * **端上只判两种**：
     * ① **有事件被丢弃**（分级队列容量不足）→ 本会话 `seq` 出现空洞；
     * ② **有事件未能发出**（仍在 outbox 里未确认）→ 要等下次会话补报。
     *
     * **不判服务端侧的不完整**（已发出但被服务端拒收）—— 端上不知道，那是服务端的事。
     *
     * ⚠️ **调用时机**：只能在**试发之后**判 —— 「有事件未能补报」这个结论
     * 在试发之前是拿不到的（见规范 §3.2.2 的顺序）。
     */
    fun isSessionDataIncomplete(): Boolean {
        // ① 有事件被丢弃 → 本会话 `seq` 出现空洞
        if (queue.droppedCount > 0) return true
        // ② 队列里还有事件 → 它们**没能发出去**（发送失败的事件会被放回队列）
        if (!queue.isEmpty()) return true
        // ③ outbox 里还有未确认的事件 → 要等下次会话补报
        val pending = outbox?.pending() ?: return false
        return pending.isNotEmpty()
    }

    private fun emit(
        type: TelemetryEventType,
        sdkId: Int?,
        fill: (TelemetryPayload) -> TelemetryPayload,
    ): TelemetryEvent? {
        if (!isEnabled) return null
        // 规范 §3.2.1：`ro.session.start` 必须是本会话的**第一条**事件。
        // 宿主没显式调 `beginSession` 时在这里自动补发 ——
        // 遥测子系统是**唯一能保证这条不变式**的人。
        if (type != TelemetryEventType.SESSION_START) ensureSessionStarted()
        val seq = session.nextSeq()
        val now = session.now()
        // 变体：每次现问一次客户；返回 null → 字段 **不存在**（不是空串）。
        //
        // ⚠️ **只有规范 §2 的可选字段列里列了 `variant_id` 的事件才准带它**
        // （`ro.session.start` + `ro.sdk.init.*` 共 4 个）。
        // 判定来自 `optionalFields` 声明（与规范同源，`telemetry_wire.py carriers` 会对账），
        // **不在这里硬写名单**——否则又是一份会与规范悄悄分叉的副本。
        val variant = if (TelemetryEventType.supportsVariantId(type)) {
            variantProvider?.currentVariant()
        } else {
            null
        }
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
