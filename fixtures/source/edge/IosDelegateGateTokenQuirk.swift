import Foundation
import OneSignal

/// 边界样本：**verdict 不得被降级**——`AppDelegate` / `UIApplicationDelegate` 里的
/// "gate" 子串**不是**门闩标识。
///
/// 历史：v1 的门闩标识判定是**裸子串匹配**，而 UIKit 的类型名
/// `AppDelegate` / `UIApplicationDelegate` 里恰好含有 "gate"。
/// 于是「上方 8 行内出现门闩标识」成立 → verdict 从 `bypass` 降级成 `suspect`，
/// 而默认 `--fail-on bypass` **不会**因此失败——一个真实的 iOS 绕过被放过了。
///
/// 现在：门闩标识按**整标识符**匹配（见 `spec/gate-whitelist.json` 的 R4 规则），
/// `AppDelegate` 不再命中，verdict 回到 **bypass**。
///
/// 期望：**flagged**，verdict = **bypass**。
///
/// 这条语料现在的作用是**回归护栏**：谁再把门闩标识改回子串匹配，
/// 它的 verdict 会被降级成 suspect，这条语料立刻失败。
final class AppDelegate: NSObject, UIApplicationDelegate {

    func application(
        _ application: UIApplication,
        didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]?
    ) -> Bool {
        OneSignal.initialize(self)
        return true
    }
}
