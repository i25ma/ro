import Foundation
import OneSignal

/// 白名单样本（规则 **R2 · 编排器白名单**，iOS 拼写）。
///
/// `ROOrchestrator` 是 Swift 侧的编排器入口（Kotlin 侧是 `RoOrchestrator`）。
/// 两者的大小写不同，而门闩标识是**整标识符、区分大小写**匹配的——
/// 只登记 `RoOrchestrator` 会让 iOS 的合规写法被误判成 bypass。
///
/// 期望：verdict = **compliant**（命中 R2），不是 bypass。
final class WhitelistedIosOrchestratorInit {

    func start() {
        ROOrchestrator.shared.init(sdkId: 2) {
            OneSignal.initialize(self)
        }
    }
}
