import AppTrackingTransparency
import RoCoreKit

/// ATT 授权结果 → RO 的同意状态。
///
/// `ATTrackingManager.requestTrackingAuthorization` 是系统 API，**无法被 hook**，
/// 所以必须由宿主把结果喂进 RO；在结果回来之前，RO 会阻塞所有 `requires:[consent]` 的 SDK。
/// 这里**只喂状态**，不初始化任何 SDK。
enum ConsentBridge {

    static func request(_ onState: @escaping (RoConsentState) -> Void) {
        TraceLog.record("att_request")
        ATTrackingManager.requestTrackingAuthorization { status in
            let state: RoConsentState
            switch status {
            case .authorized:
                state = .granted
            case .denied, .restricted:
                state = .denied
            case .notDetermined:
                state = .unknown
            @unknown default:
                state = .unknown
            }
            TraceLog.record("att_result", "status=\(status.rawValue) state=\(state.rawValue)")
            onState(state)
        }
    }
}
