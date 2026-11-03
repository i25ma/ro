/// RO Core 的 **冻结枚举**（数值即 ABI，见 `spec/core-abi.md` §4）。
///
/// 为什么用 `enum` + `UInt32` raw value（而不是 `Int`）：
///  - ABI 里枚举是 **裸数字**，三端（Kotlin / Swift / TS）必须逐字节一致；
///  - `UInt32` 与 ABI 的 `uint32_t` 一一对应，位运算不需要任何转换；
///  - raw value 是 **编译期常量**：零分配、零装箱，符合 Core 的「零分配」约束。
///
/// ⚠️ **既有数值不得改动**（core-abi.md §7）：改动必须同时升 `core_abi_version`
/// 并更新 `golden/core/vectors.json`。
///
/// > **ABI 结构体里的枚举字段用裸 `UInt32` 存**（见 `RoSdkEntry` / `RoState` / `RoPlan`），
/// > 与 C 结构体和 Kotlin 的 `Int` 字段完全对齐；这里的 enum 提供 **命名词汇表**，
/// > 两者通过 `rawValue` 互转，既不丢失「未知值」的可表示性，也不会 force-unwrap。

/// 事件（core-abi.md §4.1）。
public enum RoEvent: UInt32, Sendable {
    /// 同意状态变化（`state.consent_state` 已更新）。
    case consentChanged = 0
    /// 首帧渲染完成。
    case firstFrame = 1
    /// 主机空闲。
    case idle = 2
    /// 业务手动触发。
    case manual = 3
    /// 登录态变化（`state.login_state` 已更新）。
    case loginChanged = 4
}

/// 动作（core-abi.md §4.2）。
public enum RoActionType: UInt32, Sendable {
    /// 无动作。
    case none = 0
    /// 请宿主初始化该 SDK。
    case initSdk = 1
    /// 决定不初始化该 SDK。
    case skipSdk = 2
    /// 上报一条编排元数据。**Core 不产出该动作**（core-abi.md §5.4）。
    case report = 3
}

/// 原因码（core-abi.md §4.3）。
///
/// 与遥测规范的 `reason` 枚举 **一一对应**（数值 1 ↔ `consent_denied` ……）。
public enum RoReason: UInt32, Sendable {
    /// 无具体原因（`ACTION_INIT_SDK` 时用触发原因代替）。
    case none = 0
    /// 用户明确拒绝同意。
    case consentDenied = 1
    /// 同意状态未知或超时（安全默认按拒绝处理）。
    case consentUnknown = 2
    /// 等待登录态。**宿主产出，Core 不产出**（core-abi.md §5.4）。
    case loginPending = 3
    /// 预算耗尽。**宿主产出，Core 不产出**（core-abi.md §5.4）。
    case budget = 4
    /// 该 SDK 已被熔断。**宿主产出，Core 不产出**（core-abi.md §5.4）。
    case circuitOpen = 5
    /// 该 SDK 被禁用（`enabled: false`）。
    case disabled = 6
    /// 被依赖方被跳过 → 连带跳过。
    case dependBlocked = 7
    /// 因 `trigger: consent` 触发。
    case triggerConsent = 8
    /// 因 `trigger: firstFrame` 触发。
    case triggerFirstFrame = 9
    /// 因 `trigger: idle` 触发。
    case triggerIdle = 10
    /// 因 `trigger: manual` 触发。
    case triggerManual = 11

    /// 触发类原因码的基址：`TRIGGER_BASE + trigger`。
    public static let triggerBase: UInt32 = 8

    /// 由 trigger 取对应的触发原因码。
    ///
    /// `trigger` 与 `triggered_mask` 的位序 **同序**（core-abi.md §5.0）：
    /// trigger 0/1/2/3 → 原因码 8/9/10/11。
    ///
    /// > 用 `&+` 而不是 `+`：**Core 绝不 trap**。合法的 trigger 只可能是 0...3，
    /// > 越界值只可能在「非法计划」里出现，而非法计划在进入算法体之前就被整体拒绝了。
    public static func triggerReason(_ trigger: UInt32) -> UInt32 {
        triggerBase &+ trigger
    }
}

/// 触发器（core-abi.md §5.0 的位序定义）。
public enum RoTrigger: UInt32, Sendable {
    /// 同意。
    case consent = 0
    /// 首帧。
    case firstFrame = 1
    /// 空闲。
    case idle = 2
    /// 手动。
    case manual = 3
}

/// 同意模式（core-abi.md §4.4）。
public enum RoConsentMode: UInt32, Sendable {
    /// ATT（App Tracking Transparency）。
    case att = 0
    /// CMP（同意管理平台）。
    case cmp = 1
    /// 手动。
    case manual = 2
}

/// 条件超时策略（core-abi.md §4.5）。
public enum RoConditionTimeout: UInt32, Sendable {
    /// 跳过（保持 pending，不产出动作）。
    case skip = 0
    /// 超时也初始化（**`requires` 含 `consent` 时禁止使用**）。
    case initAnyway = 1
}

/// 同意状态（`RoState.consent_state`）。
public enum RoConsentState: UInt32, Sendable {
    /// 未知（安全默认按拒绝处理）。
    case unknown = 0
    /// 已同意。
    case granted = 1
    /// 已拒绝。
    case denied = 2
}

/// 登录状态（`RoState.login_state`）。
public enum RoLoginState: UInt32, Sendable {
    /// 未知（还在等）。
    case unknown = 0
    /// 已登录。
    case loggedIn = 1
    /// 已登出（宿主给出的「等不到了」信号）。
    case loggedOut = 2
}
