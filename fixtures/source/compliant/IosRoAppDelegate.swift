import Foundation
import ROOrchestrator

/// 合规样本：iOS 宿主 AppDelegate 只负责"装一次"编排器。
///
/// 客户端**不出现任何第三方 SDK 的初始化调用**：
/// 何时初始化由 plan.bin（构建期编译产物）决定，门闩由 RO 统一把守。
final class AppDelegate: NSObject, UIApplicationDelegate {

    func application(
        _ application: UIApplication,
        didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]?
    ) -> Bool {
        // plan.bin 随包发布
        if let planURL = Bundle.main.url(forResource: "plan", withExtension: "bin"),
           let planData = try? Data(contentsOf: planURL) {
            ROOrchestrator.shared.install(plan: planData)
        }
        return true
    }
}
