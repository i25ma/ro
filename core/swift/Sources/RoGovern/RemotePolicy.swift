import Foundation

/// **一条远程覆盖**（动态段的一条 override）。
///
/// ## 只允许改动态段的四个字段
///
/// | 字段 | plan.bin 动态段 | 语义 |
/// |---|---|---|
/// | `trigger` | bit0 | 触发器（0=consent 1=firstFrame 2=idle 3=manual） |
/// | `priority` | bit1 | 优先级（0–999） |
/// | `enabled` | bit2 | 是否启用（kill-switch 走这里） |
/// | `condition_timeout_ms` | bit3 | 条件等待超时 |
///
/// **静态段的字段一个都不在这里**——`sdk_id` / `adapter_id` / `requires_mask` /
/// `deps_mask` / `consent_*` / `budget_*` 改了就要重新提审（`spec/plan-layout.md` §4.3）。
public struct RemoteOverride: Sendable, Equatable {

    /// 被覆盖的 SDK。
    public let sdkId: Int

    /// 新触发器（`nil` = 不改）。
    public let trigger: UInt32?

    /// 新优先级（`nil` = 不改）。
    public let priority: UInt32?

    /// 是否启用（`nil` = 不改）。
    public let enabled: Bool?

    /// 新条件超时（`nil` = 不改）。
    public let conditionTimeoutMs: UInt32?

    public init(
        sdkId: Int,
        trigger: UInt32? = nil,
        priority: UInt32? = nil,
        enabled: Bool? = nil,
        conditionTimeoutMs: UInt32? = nil
    ) {
        self.sdkId = sdkId
        self.trigger = trigger
        self.priority = priority
        self.enabled = enabled
        self.conditionTimeoutMs = conditionTimeoutMs
    }

    /// 是否什么都没改。
    public var isEmpty: Bool {
        trigger == nil && priority == nil && enabled == nil && conditionTimeoutMs == nil
    }
}

/// **一份远程策略**（= 动态段的完整快照）。
public struct RemotePolicy: Sendable, Equatable {

    /// 本地编译计划的 `plan_id`（必须一致，否则不是给这份计划的）。
    public let planId: String

    /// 本地编译计划的静态段 sha256（**静态段护栏**）。
    public let staticHash: String

    /// 覆盖表。
    public let overrides: [RemoteOverride]

    /// 全局急停（`true` = 全部 SDK 都不初始化）。
    public let killSwitch: Bool

    public init(
        planId: String,
        staticHash: String,
        overrides: [RemoteOverride],
        killSwitch: Bool = false
    ) {
        self.planId = planId
        self.staticHash = staticHash
        self.overrides = overrides
        self.killSwitch = killSwitch
    }
}
