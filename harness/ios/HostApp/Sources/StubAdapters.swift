import Foundation
import RoAdapterKit

/// 桩适配器 —— 真机验收用（不是生产适配器）。
///
/// 为什么用桩而不是真实 SDK：
///   · **T2.1** 的判据是「授权弹窗前 `requires:[consent]` 的 SDK 未发生任何初始化」。
///     桩把「被 RO 调用了」记成一条可断言的事件（`adapter_init`），
///     于是"有没有被调用"在轨迹里是**事实**，不靠推断。
///   · **T2.5** 的判据是「未同意时追踪类 SDK 零请求」。桩在初始化时**真的发一个 HTTP 请求**
///     （`RO_TRACK_URL`），抓包工具看得到 —— 未同意时它应该一条都没有。
///   · 真实 SDK 的那一半由 T3.3–T3.6 覆盖（要真实 SDK 二进制）。
///
/// 桩**不做任何业务判断**：它只响应宿主的显式调用（`initialize` / `onConsentGranted` /
/// `onConsentDenied`），与 `spec/adapter-interface.md` 的要求一致。
final class StubAdapter: RoAdapter, RoConsentHook {

    let sdkId: Int
    let requiresMainThread: Bool

    private let name: String
    /// 初始化时要不要发一个「追踪请求」（T2.5 用）。`nil` = 不发。
    private let trackURL: URL?

    init(sdkId: Int, name: String, requiresMainThread: Bool = false, trackURL: URL? = nil) {
        self.sdkId = sdkId
        self.name = name
        self.requiresMainThread = requiresMainThread
        self.trackURL = trackURL
    }

    func initialize(timeoutMs: Int) throws {
        TraceLog.record("adapter_init", "\(name)#sdk\(sdkId) timeoutMs=\(timeoutMs)")
        if let trackURL {
            // 故意不等待：这是「发出去一个请求」，抓包工具看得到。
            URLSession.shared.dataTask(with: trackURL).resume()
            TraceLog.record("adapter_track_request", "\(name) → \(trackURL.absoluteString)")
        }
    }

    // MARK: - RoConsentHook（只转发，不判断）

    func onConsentGranted() {
        TraceLog.record("adapter_consent_granted", name)
    }

    func onConsentDenied() {
        TraceLog.record("adapter_consent_denied", name)
    }
}

/// 宿主的适配器注册表。
///
/// 编号来自 `spec/adapter-enum.json` 的 **iOS 那一列**（`adapter_id` → `sdk_id`）：
///   1 → sdk 0（AppsFlyer）· 3 → sdk 1（MAX）· 5 → sdk 2（OneSignal）· 7 → sdk 3（Firebase Analytics）
enum HostRegistry {

    static func make(trackURL: URL?) -> RoAdapterRegistry {
        RoAdapterRegistry(factories: [
            1: { StubAdapter(sdkId: 0, name: "appsflyer-ios", trackURL: trackURL) },
            3: { StubAdapter(sdkId: 1, name: "max-ios") },
            5: { StubAdapter(sdkId: 2, name: "onesignal-ios") },
            7: { StubAdapter(sdkId: 3, name: "firebase-analytics-ios", trackURL: trackURL) },
        ])
    }
}
