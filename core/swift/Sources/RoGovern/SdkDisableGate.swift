import Foundation
import RoCoreKit

/// **SDK 禁用闸门**（宿主注入）。
///
/// ## 为什么需要它
///
/// 有两条路径会让某个 SDK **本次不被初始化**，而它们都 **不属于调度算法**：
///
/// | 路径 | 归属 | reason |
/// |---|---|---|
/// | 崩溃熔断（native crash 连续失败） | 宿主（T4.4） | `circuit_open(5)` |
/// | 远程 kill-switch / 动态段 `enabled = 0` | 宿主（T4.5） | `disabled(6)` |
///
/// 两者都是 **宿主产出** 的 reason（core-abi.md §5.4）——
/// Core 不认识「熔断」也不认识「远程开关」，它只认识 `enabled` 字段。
///
/// > **位置说明**：Kotlin 端这个接口在 `com.ro.core.host` 包里；
/// > Swift 端放在 `RoGovern`——因为它的 **两个实现**（崩溃熔断闸门与
/// > 远程策略闸门）都属于治理层，且本轮不改动 `RoCoreHost` 的既有 API。
public protocol SdkDisableGate: AnyObject {

    /// 该 SDK 当前是否被禁用。
    func isDisabled(sdkId: Int) -> Bool

    /// 禁用原因（`RoReason.*`）；未禁用时返回 `RoReason.none`。
    func reasonOf(sdkId: Int) -> UInt32
}

/// **组合闸门** —— 任一子闸门命中即视为禁用。
///
/// 典型用法：崩溃熔断闸门 + 远程策略闸门，两个都要生效。
public final class CompositeSdkDisableGate: SdkDisableGate {

    private let gates: [SdkDisableGate]

    public init(gates: [SdkDisableGate]) {
        self.gates = gates
    }

    public func isDisabled(sdkId: Int) -> Bool {
        for gate in gates where gate.isDisabled(sdkId: sdkId) {
            return true
        }
        return false
    }

    public func reasonOf(sdkId: Int) -> UInt32 {
        for gate in gates where gate.isDisabled(sdkId: sdkId) {
            return gate.reasonOf(sdkId: sdkId)
        }
        return RoReason.none.rawValue
    }
}
