/// RO 遥测的 **封闭事件目录**（`spec/telemetry-spec.md` §2）。
///
/// **封闭集合 = 8 个**：除这 8 个之外，RO 不得产生任何 `ro.*` 事件。
/// 新增事件类型必须升规范版本号（spec §9）。
public enum RoTelemetryEventType: String, CaseIterable, Sendable {

    /// 会话上下文建立后。
    case sessionStart = "ro.session.start"
    /// 调用 SDK init **之前**。
    case sdkInitBegin = "ro.sdk.init.begin"
    /// SDK init **返回后**。
    case sdkInitEnd = "ro.sdk.init.end"
    /// 决定不初始化。
    case sdkInitSkipped = "ro.sdk.init.skipped"
    /// 熔断打开。
    case sdkCircuitOpen = "ro.sdk.circuit.open"
    /// 同意状态变更。
    case consentState = "ro.consent.state"
    /// 预算超限。
    case budgetExceeded = "ro.budget.exceeded"
    /// 会话上下文销毁前。
    case sessionEnd = "ro.session.end"

    /// 严重级别（spec §2.1）。
    public var severity: RoTelemetrySeverity {
        switch self {
        case .sessionStart, .sdkInitBegin, .sdkInitEnd, .consentState, .sessionEnd:
            return .info
        case .sdkInitSkipped, .budgetExceeded:
            return .warn
        case .sdkCircuitOpen:
            return .error
        }
    }

    /// 传输分级（spec §6.1）。
    ///
    /// - P0 = `ro.sdk.circuit.open`：**立即**发送，**永不丢弃**；
    /// - P1 = `ro.sdk.init.*` / `ro.session.start`：攒够 5 条或 10 秒；
    /// - P2 = 会话级事件：会话末 flush。
    public var tier: RoTelemetryTier {
        switch self {
        case .sdkCircuitOpen:
            return .p0
        // v1.8：`ro.session.start` 从 **P2 升到 P1** ——
        // 服务端按 `session_id` 归并会话时取的是 **先到的那份**，
        // 会话声明必须与 init 事件 **同批到达**（它 `seq` 最小 → 排在批次最前面），
        // 否则先到的 init 副本把会话维度填掉，后到的声明反而填不进去。
        // 详见 spec §6.1 与 §3.2.1。
        case .sdkInitBegin, .sdkInitEnd, .sdkInitSkipped, .sessionStart:
            return .p1
        case .sessionEnd, .consentState, .budgetExceeded:
            return .p2
        }
    }

    /// 必填字段（spec §2 的「必填字段」列）。
    public var requiredFields: [RoTelemetryField] {
        switch self {
        case .sessionStart:
            return [.sessionId, .seq, .tMono, .tWall, .platform, .appVersion]
        case .sdkInitBegin:
            return [.sessionId, .seq, .tMono, .tWall, .sdkId, .trigger, .priority]
        case .sdkInitEnd:
            return [.sessionId, .seq, .tMono, .tWall, .sdkId, .durationMs, .result]
        case .sdkInitSkipped:
            return [.sessionId, .seq, .tMono, .tWall, .sdkId, .reason]
        case .sdkCircuitOpen:
            return [.sessionId, .seq, .tMono, .tWall, .sdkId, .consecutiveFailures, .faultDomain]
        case .consentState:
            return [.sessionId, .seq, .tMono, .tWall, .state, .source]
        case .budgetExceeded:
            return [.sessionId, .seq, .tMono, .tWall, .budgetKind, .actual, .limit]
        case .sessionEnd:
            return [.sessionId, .seq, .tMono, .tWall, .totalInitMs, .sdkCount]
        }
    }

    /// 可选字段（spec §2 的「可选字段」列）。
    ///
    /// v1.6 起，`ro.sdk.init.*` 三族事件也携带**会话上下文**
    /// （`platform` / `app_version` / `cold_start` / `device_class`）——
    /// 原因见 spec §2.4.1：此前这 4 个字段**只有** `ro.session.start` 一个携带者，
    /// 而 `ro.session.start` 是 P2（会话末才发）、且**在生产代码里根本没有调用点**。
    public var optionalFields: [RoTelemetryField] {
        switch self {
        case .sessionStart:
            return [.coldStart, .deviceClass, .variantId]
        case .sdkInitBegin:
            return [.requiresConsent, .attempt, .variantId, .sdkVersion, .hostEngine,
                    .platform, .appVersion, .coldStart, .deviceClass]
        case .sdkInitEnd:
            return [.resultDetail, .variantId, .sdkVersion, .hostEngine,
                    .platform, .appVersion, .coldStart, .deviceClass]
        case .sdkInitSkipped:
            return [.consentState, .variantId, .sdkVersion, .hostEngine,
                    .platform, .appVersion, .coldStart, .deviceClass]
        case .sdkCircuitOpen:
            return [.stackDigest]
        case .consentState:
            return [.reason]
        case .budgetExceeded:
            return [.sdkId]
        case .sessionEnd:
            return [.deferredCount, .partial]
        }
    }

    /// 该事件是否允许携带 `variant_id`（只有 4 个事件在 spec §2 里列了它）。
    public var supportsVariantId: Bool {
        optionalFields.contains(.variantId)
    }
}

/// 严重级别（spec §2.1）。
public enum RoTelemetrySeverity: String, Sendable {
    case info
    case warn
    case error
}

/// 传输分级（spec §6.1）。
public enum RoTelemetryTier: Int, Sendable, Comparable {
    /// 立即发送，永不丢弃。
    case p0 = 0
    /// 攒够 5 条或 10 秒。
    case p1 = 1
    /// 会话末 flush。
    case p2 = 2

    public static func < (lhs: RoTelemetryTier, rhs: RoTelemetryTier) -> Bool {
        lhs.rawValue < rhs.rawValue
    }
}

/// 遥测字段字典（`spec/telemetry-spec.md` §3，**33 个字段的闭集**）。
///
/// > ⚠️ **字段集合是闭合的**：payload 的写入接口 **只接受 `RoTelemetryField`**，
/// > 因此「字典里有、采集清单里没有」的字段 **在类型层面就写不进去**。
/// > 这比运行期检查更可靠——它不可能被绕过。
public enum RoTelemetryField: String, CaseIterable, Sendable {

    // 会话
    case sessionId = "session_id"
    case seq = "seq"

    // 时间
    case tMono = "t_mono"
    case tWall = "t_wall"

    // 编排
    case sdkId = "sdk_id"
    case sdkVersion = "sdk_version"
    case trigger = "trigger"
    case priority = "priority"
    case requiresConsent = "requires_consent"
    case attempt = "attempt"
    case durationMs = "duration_ms"
    case result = "result"
    case resultDetail = "result_detail"
    case reason = "reason"
    case consentState = "consent_state"
    case budgetKind = "budget_kind"
    case actual = "actual"
    case limit = "limit"
    case totalInitMs = "total_init_ms"
    case sdkCount = "sdk_count"
    case deferredCount = "deferred_count"
    case partial = "partial"

    // 上下文
    case platform = "platform"
    case hostEngine = "host_engine"
    case appVersion = "app_version"
    case coldStart = "cold_start"
    case deviceClass = "device_class"
    case state = "state"
    case source = "source"

    // 故障
    case faultDomain = "fault_domain"
    case consecutiveFailures = "consecutive_failures"
    case stackDigest = "stack_digest"

    // 实验
    case variantId = "variant_id"
}

/// 字段值的三种类型。
public enum RoTelemetryValue: Equatable, Sendable {
    case string(String)
    case uint(UInt64)
    case bool(Bool)
}

/// 遥测 payload —— **字段集合受 `RoTelemetryField` 约束**。
public struct RoTelemetryPayload: Sendable, Equatable {

    /// 已写入的字段（键一定是 `RoTelemetryField.rawValue`）。
    public private(set) var fields: [String: RoTelemetryValue]

    public init() {
        self.fields = [:]
    }

    /// 写入一个字段。**只接受闭集里的字段**——这是「字段闭集」的结构性保证。
    public mutating func set(_ field: RoTelemetryField, _ value: RoTelemetryValue) {
        fields[field.rawValue] = value
    }

    /// 写入一个字符串字段。
    public mutating func set(_ field: RoTelemetryField, _ value: String) {
        fields[field.rawValue] = .string(value)
    }

    /// 写入一个整数字段。
    public mutating func set(_ field: RoTelemetryField, _ value: UInt64) {
        fields[field.rawValue] = .uint(value)
    }

    /// 写入一个布尔字段。
    public mutating func set(_ field: RoTelemetryField, _ value: Bool) {
        fields[field.rawValue] = .bool(value)
    }

    /// 读取一个字段。
    public subscript(field: RoTelemetryField) -> RoTelemetryValue? {
        fields[field.rawValue]
    }

    /// payload 里的全部键（排序后）。
    public var keys: [String] { fields.keys.sorted() }

    /// payload 里是否出现了闭集之外的键（**恒为 false**，因为写入口只有闭集）。
    public var hasUnknownField: Bool {
        for key in fields.keys where RoTelemetryField(rawValue: key) == nil {
            return true
        }
        return false
    }
}
