import UIKit

@main
final class AppDelegate: UIResponder, UIApplicationDelegate {

    var window: UIWindow?

    func application(
        _ application: UIApplication,
        didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]?
    ) -> Bool {
        let window = UIWindow(frame: UIScreen.main.bounds)
        window.rootViewController = RootViewController()
        window.makeKeyAndVisible()
        self.window = window

        RoHost.shared.start()

        // 测试用：启动后立刻请求 ATT（UI 测试也可以点界面上的按钮）。
        if ProcessInfo.processInfo.environment["RO_AUTO_ATT"] == "1" {
            RoHost.shared.requestTrackingAuthorization()
        }
        return true
    }

    func applicationWillTerminate(_ application: UIApplication) {
        RoHost.shared.stop()
    }
}
