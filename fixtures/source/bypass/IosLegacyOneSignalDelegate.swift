import Foundation
import OneSignal

/// 绕过样本：iOS 侧在 didFinishLaunchingWithOptions 里直接初始化 OneSignal。
///
/// 期望：flagged（anchor = OneSignal#initialize）
final class AppDelegate: NSObject, UIApplicationDelegate {

    func application(
        _ application: UIApplication,
        didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]?
    ) -> Bool {
        OneSignal.initialize(self)
        return true
    }
}
