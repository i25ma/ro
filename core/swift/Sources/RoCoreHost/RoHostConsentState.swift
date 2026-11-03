import Foundation
import RoCoreKit

/// 宿主级同意**业务态**（`spec/gate-semantics.md` §2.1）。
///
/// ## 为什么 Core 侧的三值不够用
/// ---------------------------
/// Core 的 `state.consent_state` 只有**三值**（unknown / granted / denied）——
/// 因为 Core 只关心「能不能初始化」，不关心「为什么不能」。
/// 但业务上有**四态**（unknown / granted / denied / **revoked**），
/// 而「revoked」与「denied」的差别**只存在于宿主这一层**：
///
///   · **Core 侧两者同义**：都是 `denied(2)` → `ACTION_SKIP_SDK`，reason = 1；
///   · **遥测侧必须区分**：`state` 字段的值域是
///     `granted` / `denied` / `revoked` / `unknown`（`telemetry-spec.md` §3）
///     ——「用户撤回」和「用户拒绝」是**两件不同的事**，归因上不能混；
///   · **宿主还得停用已初始化的 SDK**（§5.4）：拒绝时没什么可停的（本来就没初始化），
///     撤回时**有** —— 这是「撤回」比「拒绝」严格的地方。
///
/// → 所以这个枚举住在**宿主层**，不在 Core 层。
///
/// ## 它是那一处映射的**唯一真源**
/// ------------------------------
/// §2.3 的映射（业务态 → Core 值 / 遥测字符串）**只在这里写一次**，
/// Kotlin 端（`com.ro.core.host.RoHostConsentState`）**逐条对应**。
/// 两端各写各的 → 迟早漂 → 「同一个业务态在 Android 上报 denied、在 iOS 上报 revoked」
/// 这种差异**没有任何机制会发现**。
public enum RoHostConsentState: UInt32, Sendable, CaseIterable {

    /// 还没表态（**含超时** —— 超时是 unknown 的一种成因，§2.2）。
    case unknown = 0

    /// 用户明确同意。
    case granted = 1

    /// 用户明确拒绝。
    case denied = 2

    /// **曾经同意，之后撤回**（§5.4）。
    ///
    /// Core 侧同 denied，但：遥测要记 `revoked`，且宿主要**停用已初始化的 SDK**。
    case revoked = 3

    /// 写进 `state.consent_state` 的 **Core 值**。
    ///
    /// ⚠️ **revoked ≡ denied(2)**（§2.3）——Core 侧**测不出**两者的区别。
    public var coreValue: UInt32 {
        switch self {
        case .granted: return RoConsentState.granted.rawValue
        case .denied, .revoked: return RoConsentState.denied.rawValue
        case .unknown: return RoConsentState.unknown.rawValue
        }
    }

    /// 遥测 `state` / `consent_state` 字段的**字符串**（`telemetry-spec.md` §3）。
    public var telemetryName: String {
        switch self {
        case .unknown: return "unknown"
        case .granted: return "granted"
        case .denied: return "denied"
        case .revoked: return "revoked"
        }
    }

    /// 由 Core 值反推业务态。
    ///
    /// ⚠️ `denied(2)` 只能反推成 **denied** —— Core 侧**测不出** revoked 与 denied
    /// 的区别（§7 的说明：「那是宿主的账」）。
    /// 要报 revoked，宿主必须**显式**调 `RoOrchestrator.onConsentRevoked()`。
    public static func fromCoreValue(_ value: UInt32) -> RoHostConsentState {
        switch value {
        case RoConsentState.granted.rawValue: return .granted
        case RoConsentState.denied.rawValue: return .denied
        default: return .unknown
        }
    }
}
