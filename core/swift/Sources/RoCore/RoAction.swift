/// 一条编排动作（core-abi.md §2 的 `RoAction`）。
///
/// 字段与 C 结构体逐项对应：4 个 `uint32_t`。
///
/// > **为什么 `action` / `reason` 用裸 `UInt32` 而不是 enum**：
/// > ABI 里它们是 **裸数字**，而且 Core 在极端输入下可能算出枚举范围外的值
/// > （例如 trigger 越界时的 `8 + trigger`）。用裸数字 **不需要 force-unwrap，
/// > 也不可能 trap**——这正是 core-abi.md §1「不崩溃」的要求。
/// > 命名词汇表见 `RoEnums.swift`（`RoActionType` / `RoReason`）。
public struct RoAction: Sendable, Equatable {

    /// 动作：0=none 1=init_sdk 2=skip_sdk 3=report（Core 只产出 1 和 2）。
    public var action: UInt32

    /// 目标 SDK 编号。
    public var sdkId: UInt32

    /// 原因码（core-abi.md §4.3）。
    public var reason: UInt32

    /// 保留字段（恒为 0）。
    public var reserved: UInt32

    public init(action: UInt32, sdkId: UInt32, reason: UInt32, reserved: UInt32 = 0) {
        self.action = action
        self.sdkId = sdkId
        self.reason = reason
        self.reserved = reserved
    }

    /// 用枚举构造（便捷入口）。
    public init(action: RoActionType, sdkId: UInt32, reason: UInt32, reserved: UInt32 = 0) {
        self.init(action: action.rawValue, sdkId: sdkId, reason: reason, reserved: reserved)
    }

    /// 是否是「请宿主初始化」的动作。
    public var isInit: Bool { action == RoActionType.initSdk.rawValue }

    /// 是否是「决定不初始化」的动作。
    public var isSkip: Bool { action == RoActionType.skipSdk.rawValue }

    /// 动作的命名形式（未知值返回 `nil`，不 force-unwrap）。
    public var actionType: RoActionType? { RoActionType(rawValue: action) }

    /// 原因码的命名形式（未知值返回 `nil`，不 force-unwrap）。
    public var reasonCode: RoReason? { RoReason(rawValue: reason) }
}
