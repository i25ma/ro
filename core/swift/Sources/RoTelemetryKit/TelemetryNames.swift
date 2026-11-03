import Foundation
import RoCoreKit

/// Core 的数值枚举 → 遥测的 **小写字符串枚举** 的映射（telemetry-spec.md §2.2 / §3）。
///
/// 与 Kotlin 端的 `TelemetryNames` **逐条对应**——这不是「风格一致」，而是**线格式一致**：
///
/// | 字段 | 规范类型 | 服务端类型（服务端 Collector 的事件模型） |
/// |---|---|---|
/// | `trigger` | `enum`（字符串） | `Trigger string` |
/// | `reason` | `enum`（字符串） | `Reason string` |
///
/// Go 的 `encoding/json` **不会**把 JSON 数字解进 `string` 字段——它会报
/// `cannot unmarshal number into Go struct field ... of type string`，
/// **整条事件（乃至整批）被拒收**。所以「把枚举写成数字」不是「格式差异」，
/// 是「iOS 的遥测事件在服务端一条都进不去」。
///
/// - `reason` 是 **恒等映射**（数值 1 ↔ `consent_denied` …… 数值 7 ↔ `depend_blocked`）；
/// - `trigger` 的连字符风格由规范固定：`first_frame` / `firstFrame` **不是一回事**。
public enum RoTelemetryNames {

    /// trigger 数值 → 字符串。
    ///
    /// 未知的 trigger 值映射为 `"unknown"`——**不 trap、不省略**：
    /// `trigger` 是 `ro.sdk.init.begin` 的必填字段，省略它会让整条事件被服务端拒收。
    public static func trigger(_ trigger: UInt32) -> String {
        switch RoTrigger(rawValue: trigger) {
        case .some(.consent): return "consent"
        case .some(.firstFrame): return "first_frame"
        case .some(.idle): return "idle"
        case .some(.manual): return "manual"
        default: return "unknown"
        }
    }

    /// reason 数值 → 字符串（恒等映射，1..7）。
    ///
    /// 未知值映射为 `"none"`——同样**不 trap、不省略**：
    /// `reason` 是 `ro.sdk.init.skipped` 的必填字段。
    public static func reason(_ reason: UInt32) -> String {
        switch RoReason(rawValue: reason) {
        case .some(.consentDenied): return "consent_denied"
        case .some(.consentUnknown): return "consent_unknown"
        case .some(.loginPending): return "login_pending"
        case .some(.budget): return "budget"
        case .some(.circuitOpen): return "circuit_open"
        case .some(.disabled): return "disabled"
        case .some(.dependBlocked): return "depend_blocked"
        default: return "none"
        }
    }
}
