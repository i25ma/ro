import Foundation
import RoCoreKit

/// **运行期 SDK 禁用登记表** —— 远程策略（kill-switch / `enabled = 0`）的落地点。
///
/// 实现 `SdkDisableGate`，因此可以被执行层直接消费：
/// 命中闸门的 SDK **不会** 被初始化，并上报一条
/// `ro.sdk.init.skipped`（reason = `disabled(6)`）。
///
/// ## 两种禁用
///
/// | 方式 | 作用范围 | reason |
/// |---|---|---|
/// | `disable(_:reason:)` | 单个 SDK | `disabled(6)` |
/// | `setKillSwitch(_:)` | **全部** SDK（全局急停） | `disabled(6)` |
///
/// - Parameter sdkIds: 计划里的全部 SDK（全局急停时用来逐个落闸，诊断用）。
public final class SdkDisableRegistry: SdkDisableGate {

    private let lock = NSLock()
    private var disabledReasons: [Int: UInt32] = [:]

    /// 被禁用的 SDK（保持插入顺序，便于诊断输出稳定）。
    private var disabledOrder: [Int] = []

    private var storedKillSwitch = false

    private let sdkIds: [Int]

    public init(sdkIds: [Int] = []) {
        self.sdkIds = sdkIds
    }

    /// 全局急停（kill-switch）。
    public var killSwitch: Bool {
        lock.lock()
        defer { lock.unlock() }
        return storedKillSwitch
    }

    /// 禁用某个 SDK。
    public func disable(_ sdkId: Int, reason: UInt32 = RoReason.disabled.rawValue) {
        lock.lock()
        if disabledReasons[sdkId] == nil {
            disabledOrder.append(sdkId)
        }
        disabledReasons[sdkId] = reason
        lock.unlock()
    }

    /// 重新启用某个 SDK。
    public func enable(_ sdkId: Int) {
        lock.lock()
        disabledReasons.removeValue(forKey: sdkId)
        disabledOrder.removeAll { $0 == sdkId }
        lock.unlock()
    }

    /// 打开 / 关闭全局急停。
    public func setKillSwitch(_ on: Bool) {
        lock.lock()
        storedKillSwitch = on
        lock.unlock()
    }

    /// 该 SDK 是否被禁用（`SdkDisableGate`）。
    public func isDisabled(sdkId: Int) -> Bool {
        lock.lock()
        defer { lock.unlock() }
        return storedKillSwitch || disabledReasons[sdkId] != nil
    }

    /// 该 SDK 的禁用原因（`SdkDisableGate`）。
    public func reasonOf(sdkId: Int) -> UInt32 {
        lock.lock()
        defer { lock.unlock() }
        if let reason = disabledReasons[sdkId] {
            return reason
        }
        if storedKillSwitch {
            return RoReason.disabled.rawValue
        }
        return RoReason.none.rawValue
    }

    /// 当前被禁用的 SDK（`sdk_id` → reason）。
    public func snapshot() -> [Int: UInt32] {
        lock.lock()
        defer { lock.unlock() }
        return disabledReasons
    }

    /// 当前被禁用的 SDK（保持插入顺序）。
    public func disabledSdkIds() -> [Int] {
        lock.lock()
        defer { lock.unlock() }
        return disabledOrder
    }

    /// 计划里的全部 SDK（全局急停时逐个落闸用）。
    public func planSdkIds() -> [Int] {
        sdkIds
    }

    /// 清空（急停解除 / 重新初始化时用）。
    public func clear() {
        lock.lock()
        disabledReasons.removeAll()
        disabledOrder.removeAll()
        storedKillSwitch = false
        lock.unlock()
    }
}
