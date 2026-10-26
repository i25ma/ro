import Foundation

/// **告警种类**（宿主回调用，**不是遥测事件**）。
///
/// > ⚠️ 遥测事件目录是 **闭集**（8 个，见 `spec/telemetry-spec.md` §2），
/// > 因此「熔断永久打开」「策略被拒」这类 **告警** 走 **宿主回调**，
/// > 由宿主决定接崩溃收集 SDK / 日志 / 工单系统。
/// > RO **不擅自新增遥测事件**（那要升规范版本）。
public enum RoAlertKind: String, Sendable {

    /// 崩溃熔断打开（该 SDK 下次启动被禁用）。
    case crashCircuitOpen = "crash_circuit_open"

    /// 崩溃熔断 **永久** 打开（连续失败达到阈值）。
    case crashPermanentTrip = "crash_permanent_trip"

    /// 远程策略已应用。
    case remotePolicyApplied = "remote_policy_applied"

    /// 远程策略被拒（静态段护栏 / 校验失败）。
    case remotePolicyRejected = "remote_policy_rejected"

    /// 远程策略不可用（离线），已回退到本地缓存。
    case remotePolicyOffline = "remote_policy_offline"
}

/// 一条告警。
public struct RoAlert: Sendable, Equatable {

    /// 告警种类。
    public let kind: RoAlertKind

    /// 相关 SDK（`nil` = 与具体 SDK 无关）。
    public let sdkId: Int?

    /// 人类可读的摘要（中文）。
    public let message: String

    /// 补充细节（**不含用户标识、不含原始堆栈**）。
    public let detail: String?

    public init(
        kind: RoAlertKind,
        sdkId: Int? = nil,
        message: String,
        detail: String? = nil
    ) {
        self.kind = kind
        self.sdkId = sdkId
        self.message = message
        self.detail = detail
    }
}

/// **告警出口**（宿主注入）。
///
/// RO **不决定** 告警发给谁：崩溃收集 SDK、日志、工单、客服弹窗……
/// 全部由宿主决定。
///
/// > Kotlin 端是 `fun interface`（SAM）；Swift 端用 **闭包类型别名** 表达同一件事。
public typealias RoAlertSink = (RoAlert) -> Void
