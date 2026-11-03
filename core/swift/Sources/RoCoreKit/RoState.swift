/// 运行期状态（core-abi.md §2 的 `RoState`）。
///
/// **由宿主持有，Core 不持有、不修改**（core-abi.md §5.0 / §5.2）。
///
/// > **为什么 Core 改不了它**：Swift 的 struct 是 **值类型**——
/// > `RoState` 以 **值** 传进 `RoCore.onEvent`，函数拿到的是一份拷贝，
/// > 任何赋值都只影响那份拷贝。调用方的 `state` 天然不可被 Core 篡改，
/// > 不需要额外的防御性拷贝，也不会产生额外分配。
///
/// > **位数**：`sdk_id ∈ [0,31]`，两个掩码各需 32 位即可；ABI 用 64 位是给未来扩展留空间，
/// > **实现必须忽略高位**（core-abi.md §5.5）。Core 内部一律按 32 位处理。
public struct RoState: Sendable, Equatable {

    /// 同意状态：0=unknown 1=granted 2=denied。
    public var consentState: UInt32

    /// 登录状态：0=unknown 1=logged_in 2=logged_out。
    public var loginState: UInt32

    /// 已执行过的 sdk_id 位图（幂等去重）。
    public var executedMask: UInt64

    /// 已被跳过的 sdk_id 位图（跨事件的「连带跳过」语义）。
    public var skippedMask: UInt64

    /// 已到达的 trigger 位图：bit0=consent bit1=firstFrame bit2=idle bit3=manual。
    public var triggeredMask: UInt32

    /// 保留字段（恒为 0）。
    public var reserved: UInt32

    public init(
        consentState: UInt32 = RoConsentState.unknown.rawValue,
        loginState: UInt32 = RoLoginState.unknown.rawValue,
        executedMask: UInt64 = 0,
        skippedMask: UInt64 = 0,
        triggeredMask: UInt32 = 0,
        reserved: UInt32 = 0
    ) {
        self.consentState = consentState
        self.loginState = loginState
        self.executedMask = executedMask
        self.skippedMask = skippedMask
        self.triggeredMask = triggeredMask
        self.reserved = reserved
    }

    /// 该 sdk_id 是否已执行。
    public func isExecuted(sdkId: UInt32) -> Bool {
        (executedMask & UInt64(RoCore.maskBit(sdkId))) != 0
    }

    /// 该 sdk_id 是否已被跳过。
    public func isSkipped(sdkId: UInt32) -> Bool {
        (skippedMask & UInt64(RoCore.maskBit(sdkId))) != 0
    }

    /// 该 trigger 是否已到达（闩锁语义）。
    public func isTriggered(trigger: UInt32) -> Bool {
        (triggeredMask & RoCore.triggerBit(trigger)) != 0
    }
}
