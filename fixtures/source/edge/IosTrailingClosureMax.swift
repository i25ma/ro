import Foundation
import AppLovinSDK

/// 边界样本：**Swift 尾随闭包**写法（方法名后面没有括号）。
///
/// 期望：**clean** —— v1 的锚点匹配要求方法名后紧跟 `(`，
/// 因此 `ALSdk.startWithCompletionHandler { ... }` **不会**产生 finding。
///
/// ⚠️ **这是一条已知漏检（假阴性）来源，不是合规结论。**
/// 它记录的是 v1 文本级扫描器的能力边界（ADR-006：v1 只有文本级、
/// 且是"发现明显的直连调用"，不是完备性证明）。
///
/// 处置：
///  - 文本级扫描器**不能**证明门闩不可被绕过（动态调用、反射、间接封装都可规避）；
///  - 真正要兜住这一类，需要字节码级扫描——那是**服务端**能力（ADR-006）；
///  - 因此客户端 CI 的门禁语义是「明显绕过 = 失败」，
///    而不是「没有绕过 = 通过」。
///
/// 配套：带括号写法见 `bypass/IosLegacyMaxDelegate.swift`（那条会被命中）。
final class AppDelegate: NSObject, UIApplicationDelegate {

    func application(
        _ application: UIApplication,
        didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]?
    ) -> Bool {
        ALSdk.startWithCompletionHandler { initialized in
            guard initialized else { return }
            print("MAX ready")
        }
        return true
    }
}
