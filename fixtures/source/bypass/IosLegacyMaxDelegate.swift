import Foundation
import AppLovinSDK

/// 绕过样本：iOS 侧直接启动 AppLovin MAX。
///
/// 注意这里用的是**带括号**的闭包写法：
/// v1 的锚点匹配要求方法名后面紧跟 `(`，因此尾随闭包写法
/// （`ALSdk.startWithCompletionHandler { ... }`）**不会**被命中——
/// 那是 v1 文本级扫描器的已知漏检来源，见
/// `edge/IosTrailingClosureMax.swift`。
///
/// 期望：flagged（anchor = ALSdk#startWithCompletionHandler）
final class AppDelegate: NSObject, UIApplicationDelegate {

    func application(
        _ application: UIApplication,
        didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]?
    ) -> Bool {
        ALSdk.startWithCompletionHandler({ initialized in
            guard initialized else { return }
            print("MAX ready")
        })
        return true
    }
}
