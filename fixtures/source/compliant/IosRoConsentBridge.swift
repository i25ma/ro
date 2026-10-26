import Foundation
import ROOrchestrator

/// 合规样本：ATT 授权结果 → 门闩。
///
/// iOS 的 `ATTrackingManager.requestTrackingAuthorization` 是系统 API，无法被 hook，
/// 因此**必须由宿主把结果喂进来**；RO 在收到结果前阻塞所有 `requires:[consent]` 的 SDK。
/// 注意这里只喂状态，**不自己初始化任何 SDK**。
final class TrackingAuthorizationBridge {

    func onAuthorizationStatus(_ status: RoConsentState) {
        ROOrchestrator.shared.onConsent(status)
    }
}
