import Foundation
import AppsFlyerFramework

/// 绕过样本：iOS 侧在 didFinishLaunchingWithOptions 里直接启动 AppsFlyer。
///
/// 这是 iOS 上最典型的绕过形态：ATT 弹窗还没出，归因 SDK 已经跑完了启动流程。
///
/// 期望：flagged（anchor = AppsFlyerLib#start）
final class AppDelegate: NSObject, UIApplicationDelegate {

    func application(
        _ application: UIApplication,
        didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]?
    ) -> Bool {
        let options = AppsFlyerOptions(
            appId: "REPLACE_ME",
            devKey: "REPLACE_ME"
        )

        AppsFlyerLib.start(with: options) { _, error in
            if let error = error {
                print("attribution failed: \(error)")
            }
        }
        return true
    }
}
