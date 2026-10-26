import Foundation
import AppsFlyerLib

/// 白名单样本（规则 **R3 · 同意状态白名单**，Swift 枚举写法）。
///
/// Swift 的同意状态是枚举 case，写作 `.granted`（前置点形式）。
/// 白名单的限定名匹配必须支持**前导点**：只匹配 `granted` 会漏掉 `.granted`
/// 前面紧跟标识符的情况（如 `status.granted`）。
///
/// 期望：verdict = **compliant**（命中 R3），不是 bypass。
final class WhitelistedSwiftGrantedInit {

    func onStatusChanged(status: ConsentStatus) {
        if status == .granted {
            AppsFlyerLib.start(with: options) { _ in }
        }
    }
}
