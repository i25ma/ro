import Foundation

/// RO 遥测子系统（`spec/telemetry-spec.md`）。
///
/// ## 职责边界
///
/// - **会话上下文**（`session_id` + 全局 `seq`）与 **双时钟** 的唯一归属在这里
///   （spec §4.1 / §4.4）——宿主执行层 **不得** 再实现一套；
/// - 事件目录是 **封闭的 8 个**（spec §2），字段字典是 **封闭的 33 个**（spec §3）；
/// - 幂等键是 **确定性** 的（spec §5 L2）：`hash(session_id ∥ sdk_id ∥ event_type ∥ seq)`，
///   **绝不** 用随机 UUID；
/// - 发送顺序恒为 **先落盘 → 满足条件才发 → 收到确认才清**（spec §6.2），
///   下次启动先补报未发事件，**携带原 `session_id` 与原 `seq`**。
///
/// ## 分级
///
/// | 级别 | 事件 | 发送时机 |
/// |---|---|---|
/// | P0 | `ro.sdk.circuit.open` | **立即**，**永不丢弃** |
/// | P1 | `ro.sdk.init.*` / `ro.session.start` | 攒够 5 条 或 10 秒 |
/// | P2 | 会话级事件 | 会话末 flush |
public final class RoTelemetry {

    // MARK: - 规则常量

    /// P1 的攒批条数（spec §6.1）。
    public static let p1BatchSize = 5

    /// P1 的最长攒批时间（毫秒，spec §6.1）。
    public static let p1MaxDelayMs: UInt64 = 10_000

    /// outbox 的字节上限（环形缓冲，spec §6.2 建议 4KB）。
    public static let defaultOutboxByteBudget = 4096

    // MARK: - 依赖

    private let clock: RoClock
    private let store: RoTelemetryStore
    private let transport: RoTelemetryTransport
    private let session: SessionContext
    private let outboxByteBudget: Int

    // MARK: - 状态

    private let lock = NSLock()

    /// 会话声明的 **一次性** 保护锁。
    ///
    /// > ⚠️ **它不能是 `lock`**：`lock` 是 `NSLock`（**不可重入**），
    /// > 而补发 `ro.session.start` 本身要走一遍 `emit`（它会去拿 `lock`）——
    /// > 持着 `lock` 再去拿它就是 **死锁**。
    /// > 所以「本会话只会有一条会话声明」这条不变式用 **另一把锁** 保证：
    /// > 显式发与自动补发 **共用** 它，两条路径 **只会产生一条**。
    private let sessionStartLock = NSLock()

    /// 本会话是否已经发过 `ro.session.start`（规范 §3.2.1）。
    ///
    /// **不变式**：`ro.session.start` 必须是 **本会话的第一条事件** ——
    /// 服务端以它上的会话上下文为准（§2.4.3）。
    ///
    /// > 只在 `sessionStartLock` 保护下读写。
    private var sessionStarted = false

    /// 待发送（尚未确认）的事件信封。
    private var pending: [RoTelemetryEnvelope] = []

    /// 当前 P1 批次里的条数。
    private var p1Count = 0

    /// 当前 P1 批次的第一条事件的时间（用于 10 秒规则）。
    private var p1FirstAtMs: UInt64?

    /// 被丢弃的事件数。
    ///
    /// > ⚠️ `dropped_count` 是 spec v1.1 的 **已知缺口**：它出现在 §6.4 的行为描述里，
    /// > 但 **不在** §3 的 33 字段字典中，因此端上 **不得** 上报该字段。
    /// > 规范升版前，这里只做内部计数，**绝不** 写进 payload。
    private var droppedCount: UInt32 = 0

    /// 客户注入的实验变体提供器（只读、可选、惰性调用、**不缓存**）。
    private var variantProvider: (() -> String?)?

    /// 宿主引擎（spec §3 的 `host_engine`）：`unity` / `cocos` / `native`。
    ///
    /// **只有宿主知道**（绑定层的常量）；`nil` = 宿主没声明 → 字段**不存在**。
    private let hostEngine: String?

    /// `sdk_id → 版本号` 对照（spec §3 的 `sdk_version`）。
    ///
    /// 宿主在接入时提供；表里没有的 `sdk_id` → 字段**不存在**。
    private let sdkVersions: [UInt32: String]

    /// 宿主会话上下文（spec §2.4）：`platform` / `app_version` / `cold_start` / `device_class`。
    ///
    /// **由宿主注入一次，全会话复用**（spec §2.4.2）。
    /// 这 4 个字段挂在 **两族事件** 上（`ro.session.start` 与 `ro.sdk.init.*`），
    /// 如果每个发事件的调用点各传一份，就出现了**两个真源**，迟早漂移。
    ///
    /// `nil` = 宿主没注入 → 这 4 个字段**不存在**（不是空串、不是 `"unknown"`）。
    private let hostSessionContext: RoHostSessionContext?

    /// 累计被丢弃的事件数（**仅供调试**，不会出现在任何 payload 里）。
    public var droppedEventCount: UInt32 {
        lock.lock()
        defer { lock.unlock() }
        return droppedCount
    }

    // MARK: - 构造

    /// - Parameters:
    ///   - clock: 双时钟（**唯一归属**）。
    ///   - store: 持久化 outbox 后端。
    ///   - transport: 传输层。
    ///   - session: 会话上下文（缺省新建一个）。
    ///   - outboxByteBudget: outbox 字节上限。
    ///   - hostEngine: 宿主引擎（spec §3 的 `host_engine`）；`nil` = 不上报该字段。
    ///   - sdkVersions: `sdk_id → 版本号` 对照（spec §3 的 `sdk_version`）；空表 = 不上报该字段。
    ///   - hostSessionContext: 宿主会话上下文（spec §2.4）；`nil` = 不上报这 4 个字段。
    public init(
        clock: RoClock,
        store: RoTelemetryStore,
        transport: RoTelemetryTransport,
        session: SessionContext = SessionContext(),
        outboxByteBudget: Int = RoTelemetry.defaultOutboxByteBudget,
        hostEngine: String? = nil,
        sdkVersions: [UInt32: String] = [:],
        hostSessionContext: RoHostSessionContext? = nil
    ) {
        self.clock = clock
        self.store = store
        self.transport = transport
        self.session = session
        self.outboxByteBudget = outboxByteBudget
        self.hostEngine = hostEngine
        self.sdkVersions = sdkVersions
        self.hostSessionContext = hostSessionContext

        // 下次启动先补报未发事件（携带原 session_id 与原 seq）。
        // off 模式下什么都不做 —— **零副作用**。
        if transport.mode != .off {
            replayUnsent()
        }
    }

    // MARK: - 开关

    /// 遥测是否启用（`off` 模式下 **SDK 功能完全不受影响**）。
    public var isEnabled: Bool { transport.mode != .off }

    /// 注入实验变体提供器（spec §8.2）。
    ///
    /// - 回调 **只读、可选、惰性调用**；
    /// - 未设置或返回 `nil` → **不** 上报 `variant_id`（**不是**上报空串）；
    /// - RO **不做分桶**，也 **不缓存** 分桶结果——每次需要时问客户。
    public func setVariantProvider(_ provider: @escaping () -> String?) {
        lock.lock()
        variantProvider = provider
        lock.unlock()
    }

    /// 当前会话上下文。
    public var sessionContext: SessionContext { session }

    // MARK: - 事件发射

    /// `ro.session.start`（会话上下文建立后）。
    ///
    /// **会话上下文由宿主在构造期注入一次**（spec §2.4.2）——
    /// 本方法**不再接受**平台 / 版本等参数：那 4 个字段同时挂在 `ro.sdk.init.*` 上，
    /// 每个发事件的调用点各传一份就会出现**两个真源**，迟早漂移。
    ///
    /// 宿主**没注入**会话上下文时 → **不产生事件**——
    /// `ro.session.start` 的 `platform` / `app_version` 是**必填**，
    /// 缺了就产不出合法事件（服务端按必填校验拒收，见 spec §2.4.2）。
    ///
    /// **本会话只会有一条**（规范 §3.2.1）：重复调用不会产生第二条 ——
    /// 会话声明必须是本会话的**第一条**事件，重复声明会破坏 §2.4.3 的对账前提。
    /// （「自动补发」那条路径与本方法**共用**同一把锁，两条路径合起来也只有一条。）
    ///
    /// - Returns: 是否真的产出了 `ro.session.start`。
    @discardableResult
    public func emitSessionStart() -> Bool {
        // off 模式：**零副作用**——不产生事件。
        guard transport.mode != .off else { return false }
        guard let context = hostSessionContext else { return false }

        // 一次性保护：显式发与自动补发 **共用** 这把锁 → 本会话只会有一条。
        sessionStartLock.lock()
        defer { sessionStartLock.unlock() }
        if sessionStarted { return false }
        sessionStarted = true

        // 类型标注是必需的：线格式检查器（scripts/lib/telemetry_wire.py）靠它静态判定
        // 这几个字段是**字符串**还是**布尔**。
        let platform: String = context.platform
        let appVersion: String = context.appVersion
        var payload = basePayload(for: .sessionStart)
        payload.set(.platform, platform)
        payload.set(.appVersion, appVersion)
        if let coldStart: Bool = context.coldStart {
            payload.set(.coldStart, coldStart)
        }
        if let deviceClass: String = context.deviceClass {
            payload.set(.deviceClass, deviceClass)
        }
        emit(.sessionStart, sdkId: RoEventId.noSdkId, payload: payload)
        return true
    }

    /// `ro.sdk.init.begin`（调用 SDK init **之前**）。
    public func emitSdkInitBegin(
        sdkId: UInt32,
        trigger: UInt32,
        priority: UInt32,
        requiresConsent: Bool,
        attempt: UInt32 = 1
    ) {
        var payload = basePayload(for: .sdkInitBegin)
        payload.set(.sdkId, UInt64(sdkId))
        // `trigger` 是 **字符串枚举**（telemetry-spec §3）——写成数字会被服务端整条拒收。
        payload.set(.trigger, RoTelemetryNames.trigger(trigger))
        payload.set(.priority, UInt64(priority))
        payload.set(.requiresConsent, requiresConsent)
        payload.set(.attempt, UInt64(attempt))
        applyHostContext(&payload, sdkId: sdkId)
        emit(.sdkInitBegin, sdkId: sdkId, payload: payload)
    }

    /// `ro.sdk.init.end`（SDK init **返回后**）。
    public func emitSdkInitEnd(
        sdkId: UInt32,
        durationMs: UInt32,
        result: String,
        resultDetail: String?
    ) {
        var payload = basePayload(for: .sdkInitEnd)
        payload.set(.sdkId, UInt64(sdkId))
        payload.set(.durationMs, UInt64(durationMs))
        payload.set(.result, result)
        if let resultDetail = resultDetail {
            payload.set(.resultDetail, resultDetail)
        }
        applyHostContext(&payload, sdkId: sdkId)
        emit(.sdkInitEnd, sdkId: sdkId, payload: payload)
    }

    /// `ro.sdk.init.skipped`（决定不初始化）。
    public func emitSdkInitSkipped(
        sdkId: UInt32,
        reason: UInt32,
        consentState: String?
    ) {
        var payload = basePayload(for: .sdkInitSkipped)
        payload.set(.sdkId, UInt64(sdkId))
        // `reason` 是 **字符串枚举**（telemetry-spec §3）——写成数字会被服务端整条拒收。
        payload.set(.reason, RoTelemetryNames.reason(reason))
        if let consentState = consentState {
            payload.set(.consentState, consentState)
        }
        applyHostContext(&payload, sdkId: sdkId)
        emit(.sdkInitSkipped, sdkId: sdkId, payload: payload)
    }

    /// `ro.sdk.circuit.open`（熔断打开）。
    public func emitCircuitOpen(
        sdkId: UInt32,
        consecutiveFailures: UInt32,
        faultDomain: String,
        stackDigest: String?
    ) {
        var payload = basePayload(for: .sdkCircuitOpen)
        payload.set(.sdkId, UInt64(sdkId))
        payload.set(.consecutiveFailures, UInt64(consecutiveFailures))
        payload.set(.faultDomain, faultDomain)
        if let stackDigest = stackDigest {
            payload.set(.stackDigest, stackDigest)
        }
        emit(.sdkCircuitOpen, sdkId: sdkId, payload: payload)
    }

    /// `ro.consent.state`（同意状态变更）。
    public func emitConsentState(state: String, source: String, reason: String?) {
        var payload = basePayload(for: .consentState)
        payload.set(.state, state)
        payload.set(.source, source)
        if let reason = reason {
            payload.set(.reason, reason)
        }
        emit(.consentState, sdkId: RoEventId.noSdkId, payload: payload)
    }

    /// `ro.budget.exceeded`（预算超限）。
    public func emitBudgetExceeded(budgetKind: String, actual: UInt32, limit: UInt32, sdkId: UInt32?) {
        var payload = basePayload(for: .budgetExceeded)
        payload.set(.budgetKind, budgetKind)
        payload.set(.actual, UInt64(actual))
        payload.set(.limit, UInt64(limit))
        if let sdkId = sdkId {
            payload.set(.sdkId, UInt64(sdkId))
        }
        emit(.budgetExceeded, sdkId: sdkId ?? RoEventId.noSdkId, payload: payload)
    }

    /// `ro.session.end`（会话上下文销毁前）。
    public func emitSessionEnd(
        totalInitMs: UInt32,
        sdkCount: UInt32,
        deferredCount: UInt32,
        partial: Bool
    ) {
        var payload = basePayload(for: .sessionEnd)
        payload.set(.totalInitMs, UInt64(totalInitMs))
        payload.set(.sdkCount, UInt64(sdkCount))
        payload.set(.deferredCount, UInt64(deferredCount))
        payload.set(.partial, partial)
        emit(.sessionEnd, sdkId: RoEventId.noSdkId, payload: payload)
    }

    // MARK: - 发送

    /// 发送待发事件。
    ///
    /// - Parameter force: `true` = 连 P2 一起发（会话末）；`false` = 只发 P0 / P1。
    public func flush(force: Bool = false) {
        lock.lock()
        let selected = pending.filter { envelope in
            force || envelope.record.tier <= RoTelemetryTier.p1.rawValue
        }
        let selectedIds = Set(selected.map { $0.eventId })
        pending.removeAll { selectedIds.contains($0.eventId) }
        // P1 批次已经发出 → 计数器归零，下一批重新从 0 数
        // （否则每来一条 P1 就会立刻触发一次 flush）。
        if selected.contains(where: { $0.record.tier == RoTelemetryTier.p1.rawValue }) {
            p1Count = 0
            p1FirstAtMs = nil
        }
        if force {
            p1Count = 0
            p1FirstAtMs = nil
        }
        lock.unlock()

        guard !selected.isEmpty else { return }
        transport.send(selected) { [weak self] acknowledged in
            self?.handleAck(selected, acknowledged: acknowledged)
        }
    }

    /// 心跳：由宿主周期调用，检查 P1 的 **10 秒** 规则（spec §6.1）。
    public func tick() {
        lock.lock()
        let deadlineReached: Bool
        if let firstAt = p1FirstAtMs {
            deadlineReached = clock.monotonicMs >= firstAt && (clock.monotonicMs - firstAt) >= RoTelemetry.p1MaxDelayMs
        } else {
            deadlineReached = false
        }
        lock.unlock()

        if deadlineReached {
            flush(force: false)
        }
    }

    /// 会话结束：上报 `ro.session.end` 并把 P2 一起冲掉。
    ///
    /// **顺序不能反**（规范 §3.2.2）：
    /// ① 先把本次会话的其它事件发出去（`flush(force: true)`）；
    /// ② 再判 `partial` —— 「有事件未能补报」这个结论**只有在试发之后**才知道；
    /// ③ 最后发 `ro.session.end`；
    /// ④ 再把它送出去。
    ///
    /// > `partial` **由遥测子系统自己判**（见 `isSessionDataIncomplete()`）——
    /// > 宿主**不得**自己传：它判不出来（顺序 ② 在试发之后）。
    ///
    /// - Parameters:
    ///   - totalInitMs: ≡ **Σ 同会话全部 `ro.sdk.init.end.duration_ms`**（**含**失败与超时）。
    ///   - sdkCount: `ro.sdk.init.end` 且 `result = ok` 的 SDK 个数。
    ///   - deferredCount: **从未被调度**的 enabled SDK 个数（**被跳过的不算**）。
    /// - Returns: 是否真的产出了 `ro.session.end`。
    @discardableResult
    public func endSession(
        totalInitMs: UInt32,
        sdkCount: UInt32,
        deferredCount: UInt32
    ) -> Bool {
        // off 模式：**零副作用**——不产生事件。
        guard transport.mode != .off else { return false }

        // ① 先结清其余事件（会话末 flush，P2 一起发）
        flush(force: true)
        // ② 此刻才能判断「有事件未能补报」
        let incomplete = isSessionDataIncomplete()
        // ③ 再发会话结束事件（口径见规范 §3.2.3）
        emitSessionEnd(
            totalInitMs: totalInitMs,
            sdkCount: sdkCount,
            deferredCount: deferredCount,
            partial: incomplete
        )
        // ④ 把它送出去
        flush(force: true)
        return true
    }

    /// 本次会话数据是否 **不完整**（规范 §3.2.3 的 `partial`）。
    ///
    /// **端上只判两种**：
    /// ① **有事件被丢弃**（分级队列容量不足）→ 本会话 `seq` 出现空洞；
    /// ② **有事件未能发出**（仍在 outbox 里未确认）→ 要等下次会话补报。
    ///
    /// **不判服务端侧的不完整**（已发出但被服务端拒收）—— 端上不知道，那是服务端的事。
    ///
    /// ⚠️ **调用时机**：只能在**试发之后**判 —— 「有事件未能补报」这个结论
    /// 在试发之前是拿不到的（见规范 §3.2.2 的顺序）。
    public func isSessionDataIncomplete() -> Bool {
        lock.lock()
        let dropped = droppedCount > 0
        let hasPending = !pending.isEmpty
        lock.unlock()

        // ① 有事件被丢弃 → 本会话 `seq` 出现空洞
        if dropped { return true }
        // ② 队列里还有事件 → 它们**没能发出去**（发送失败的事件会被放回 pending）
        if hasPending { return true }
        // ③ outbox 里还有未确认的记录 → 要等下次会话补报。
        //    （文件 I/O **不得**在持锁状态下做 —— 落盘可能很慢。）
        let records = (try? store.all()) ?? []
        return !records.isEmpty
    }

    // MARK: - 内部

    /// 构造带公共字段（session_id / 双时钟）的 payload。
    ///
    /// > `seq` **不在这里分配**——它必须在 `off` 短路之后才分配，
    /// > 否则 `off` 模式也会消耗序号（spec §6.3 要求 off 模式零副作用）。
    private func basePayload(for type: RoTelemetryEventType) -> RoTelemetryPayload {
        var payload = RoTelemetryPayload()
        payload.set(.sessionId, session.sessionId)
        payload.set(.tMono, clock.monotonicMs)
        payload.set(.tWall, clock.wallMs)
        return payload
    }

    /// 把宿主上下文写进 payload。
    ///
    /// 写两组字段：
    /// - **宿主上下文**（`host_engine` / `sdk_version`）—— 按 `sdk_id` 查表；
    /// - **会话上下文**（`platform` / `app_version` / `cold_start` / `device_class`）——
    ///   构造期注入一次，全会话复用（spec §2.4）。
    ///
    /// **查不到就不写** —— 字段**不存在**，不是空串、不是 `"unknown"`
    /// （与 `variant_id` / `device_class` 同一套规矩，见 spec §3）。
    ///
    /// 类型标注是必需的：线格式检查器（`scripts/lib/telemetry_wire.py`）靠它静态判定
    /// 这几个字段是**字符串**还是**布尔**。
    private func applyHostContext(_ payload: inout RoTelemetryPayload, sdkId: UInt32) {
        if let hostEngine: String = hostEngine {
            payload.set(.hostEngine, hostEngine)
        }
        if let version: String = sdkVersions[sdkId] {
            payload.set(.sdkVersion, version)
        }
        if let context = hostSessionContext {
            let platform: String = context.platform
            let appVersion: String = context.appVersion
            payload.set(.platform, platform)
            payload.set(.appVersion, appVersion)
            if let coldStart: Bool = context.coldStart {
                payload.set(.coldStart, coldStart)
            }
            if let deviceClass: String = context.deviceClass {
                payload.set(.deviceClass, deviceClass)
            }
        }
    }

    /// 确保 `ro.session.start` 已发出（规范 §3.2.1）。
    ///
    /// **为什么遥测子系统自己兜底**：宿主忘了调 `beginSession` 时，
    /// 第一条 init 事件会先于会话声明到达 —— 服务端按「以声明为准」处理，
    /// 会把 init 事件上的那份当**副本**丢弃，而它其实是**唯一的一份**。
    ///
    /// **宿主没注入会话上下文时产不出来**（`platform` / `app_version` 是必填）——
    /// 这时本会话没有会话声明，服务端按 §2.4.3 用 init 副本兜底。
    ///
    /// ⚠️ **调用时机**：必须在**持有 `lock` 之前**调用 ——
    /// `lock` 是 `NSLock`（**不可重入**），而补发本身要走一遍 `emit`。
    private func ensureSessionStarted() {
        // 与显式发共用 `sessionStartLock` → 两条路径**只会产生一条**。
        _ = emitSessionStart()
    }

    /// 发射一条事件：落盘 → 入队 → 按分级决定何时发。
    private func emit(_ type: RoTelemetryEventType, sdkId: UInt32, payload: RoTelemetryPayload) {
        // off 模式：**零副作用**——不分配 seq、不落盘、不发送。
        guard transport.mode != .off else { return }

        // 规范 §3.2.1：`ro.session.start` 必须是本会话的**第一条**事件（`seq` 最小）。
        // 宿主没显式调 `beginSession` 时在这里**自动补发** ——
        // 遥测子系统是**唯一能保证这条不变式**的人。
        //
        // ⚠️ **必须在加锁之前补发**：`lock` 是 `NSLock`（**不可重入**），
        // 而补发本身要走一遍 `emit`（它会去拿 `lock`）→ 持锁再进 `emit` 就是**死锁**。
        if type != .sessionStart {
            ensureSessionStarted()
        }

        lock.lock()
        defer { lock.unlock() }

        var finalPayload = payload
        // `seq` 在这里分配：会话内 **严格连续**，从 0 开始（spec §4.2）。
        let seq = session.allocateSeq()
        finalPayload.set(.seq, UInt64(seq))
        // `variant_id` 只在 **提供器返回非 nil** 时出现；否则 **字段缺席**（不是空串）。
        // 类型标注是必需的：线格式检查器（scripts/lib/telemetry_wire.py）靠它静态判定
        // `variant_id` 是字符串而不是数字。
        if type.supportsVariantId, let provider = variantProvider, let variant: String = provider() {
            finalPayload.set(.variantId, variant)
        }

        let eventId = RoEventId.make(
            sessionId: session.sessionId,
            sdkId: sdkId,
            eventType: type,
            seq: seq
        )

        let record = RoTelemetryRecord(
            eventId: eventId,
            sessionId: session.sessionId,
            seq: seq,
            eventType: type.rawValue,
            tier: type.tier.rawValue,
            fields: finalPayload.fields
        )

        // ① 落盘（**先落盘**，spec §6.2）。
        guard makeRoom(for: record) else {
            // 缓冲满且无法腾挪 → 丢弃这条（**P0 永不丢**，见 makeRoom）。
            droppedCount &+= 1
            return
        }
        try? store.append(record)

        let envelope = RoTelemetryEnvelope(eventId: eventId, record: record)
        pending.append(envelope)

        switch type.tier {
        case .p0:
            // ② P0 立即发送。
            lock.unlock()
            transport.send([envelope]) { [weak self] acknowledged in
                self?.handleAck([envelope], acknowledged: acknowledged)
            }
            lock.lock()
        case .p1:
            p1Count += 1
            if p1FirstAtMs == nil {
                p1FirstAtMs = clock.monotonicMs
            }
            if p1Count >= RoTelemetry.p1BatchSize {
                lock.unlock()
                flush(force: false)
                lock.lock()
            }
        case .p2:
            break
        }
    }

    /// 腾出空间：缓冲满时 **先丢 P2，再丢 P1，P0 永不丢**（spec §6.4）。
    ///
    /// - Returns: 这条记录是否可以落盘（P0 永远返回 `true`）。
    private func makeRoom(for record: RoTelemetryRecord) -> Bool {
        let incoming = estimateSize(record)
        var total = (try? store.totalBytes()) ?? 0
        guard total + incoming > outboxByteBudget else { return true }

        let victims = (try? store.all()) ?? []
        // 先丢 P2（最旧优先），再丢 P1（最旧优先）。**P0 永不被丢**。
        for tier in [RoTelemetryTier.p2.rawValue, RoTelemetryTier.p1.rawValue] {
            for victim in victims where victim.tier == tier {
                if total + incoming <= outboxByteBudget { break }
                try? store.remove(eventIds: [victim.eventId])
                pending.removeAll { $0.eventId == victim.eventId }
                // 用 max 夹住：估算口径不同可能导致减成负数（负数不会让 Int 溢出，但语义要清楚）。
                total = max(0, total - estimateSize(victim))
                droppedCount &+= 1
            }
            if total + incoming <= outboxByteBudget { break }
        }

        if total + incoming <= outboxByteBudget { return true }
        // 只剩 P0 了：P0 **永不丢**（允许缓冲短暂超限），
        // 而 P1 / P2 在缓冲满时被丢弃。
        return record.tier == RoTelemetryTier.p0.rawValue
    }

    /// 记录大小的粗略估算（用于环形缓冲的容量判断）。
    private func estimateSize(_ record: RoTelemetryRecord) -> Int {
        var total = record.eventId.utf8.count + record.sessionId.utf8.count
        total += record.eventType.utf8.count + 24
        for (key, value) in record.fields {
            total += key.utf8.count + 8
            if case .string(let text) = value {
                total += text.utf8.count
            }
        }
        return total
    }

    /// 收到确认：清掉 outbox 里对应的记录；失败则放回 pending 等下次重试
    /// （**重试用的是同一个 `event_id`**，spec §5.1）。
    private func handleAck(_ batch: [RoTelemetryEnvelope], acknowledged: Bool) {
        if acknowledged {
            try? store.remove(eventIds: batch.map { $0.eventId })
            lock.lock()
            let acked = Set(batch.map { $0.eventId })
            pending.removeAll { acked.contains($0.eventId) }
            lock.unlock()
        } else {
            lock.lock()
            pending.insert(contentsOf: batch, at: 0)
            lock.unlock()
        }
    }

    /// 补报：把 outbox 里已落盘但未确认的记录重新放进待发队列
    /// （**携带原 `session_id` 与原 `seq`**，spec §6.2）。
    private func replayUnsent() {
        let records = (try? store.all()) ?? []
        guard !records.isEmpty else { return }
        lock.lock()
        for record in records {
            pending.append(RoTelemetryEnvelope(eventId: record.eventId, record: record))
        }
        lock.unlock()
    }
}
