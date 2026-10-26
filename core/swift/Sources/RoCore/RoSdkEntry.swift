/// 一条 SDK 编排条目（core-abi.md §2 的 `RoSdkEntry`）。
///
/// 字段语义与 ABI **逐项对齐**；物理内存布局不要求一致（core-abi.md §2 开头）。
///
/// 所有枚举型字段都用 **裸 `UInt32`** 存，与 C 结构体的 `uint32_t` 和 Kotlin 的 `Int`
/// 一一对应；命名词汇表见 `RoEnums.swift`。
public struct RoSdkEntry: Sendable, Equatable {

    /// 预定义枚举编号（`spec/sdk-enum.json`），取值 ∈ [0,31]。
    public var sdkId: UInt32

    /// 调度优先级（0–999）。**只解释排序，不表示执行时刻**。
    public var priority: UInt32

    /// 触发器：0=consent 1=firstFrame 2=idle 3=manual。
    public var trigger: UInt32

    /// 是否要求已同意（0/1）。
    public var requiresConsent: UInt32

    /// 是否要求已登录（0/1）。
    public var requiresLogin: UInt32

    /// 是否必须在主线程初始化（0/1）。
    public var onMainThread: UInt32

    /// 单次 init 的超时预算（毫秒）。
    public var timeoutMs: UInt32

    /// 条件等待超时（0 = 不等待）。
    public var conditionTimeoutMs: UInt32

    /// 条件超时策略：0=skip 1=init_anyway。
    public var onConditionTimeout: UInt32

    /// 依赖的其它 sdk_id 位图（bit N = 依赖 sdk_id N）。
    public var depsMask: UInt32

    /// 是否启用（0/1）。
    public var enabled: UInt32

    public init(
        sdkId: UInt32,
        priority: UInt32 = 0,
        trigger: UInt32 = RoTrigger.firstFrame.rawValue,
        requiresConsent: UInt32 = 0,
        requiresLogin: UInt32 = 0,
        onMainThread: UInt32 = 0,
        timeoutMs: UInt32 = 0,
        conditionTimeoutMs: UInt32 = 0,
        onConditionTimeout: UInt32 = RoConditionTimeout.skip.rawValue,
        depsMask: UInt32 = 0,
        enabled: UInt32 = 1
    ) {
        self.sdkId = sdkId
        self.priority = priority
        self.trigger = trigger
        self.requiresConsent = requiresConsent
        self.requiresLogin = requiresLogin
        self.onMainThread = onMainThread
        self.timeoutMs = timeoutMs
        self.conditionTimeoutMs = conditionTimeoutMs
        self.onConditionTimeout = onConditionTimeout
        self.depsMask = depsMask
        self.enabled = enabled
    }

    /// 是否启用（便捷访问器，语义与 `enabled` 一致）。
    public var isEnabled: Bool { enabled != 0 }

    /// 是否必须落在主线程初始化（便捷访问器）。
    public var isMainThread: Bool { onMainThread != 0 }
}
