import XCTest

/// 真机验收的**应用侧**断言（T2.1 / T1.7 / T2.5）。
///
/// 判据与台账 §3 对齐：
///   · **T2.1**：授权弹窗**之前**，`requires:[consent]` 的 SDK 未发生任何初始化。
///   · **T1.7**：firstFrame 触发发生在**首帧渲染完成之后**；idle 触发不占主线程。
///   · **T2.5**：未同意时**零追踪请求**（应用侧先证明"没发过"；抓包那一半由 mitmproxy 核对）。
///
/// 真值来源：宿主 App 把每个关键事件记进 `ro.trace`（界面上的文本），测试直接读 —— 不靠推断。
///
/// ⚠️ **模拟器上的 ATT 永远返回 denied**（系统不支持）→ 只能验"未授权前不初始化"这一半；
/// "授权后放行"那一半必须真机。
final class RoAcceptanceTests: XCTestCase {

    /// 同意门闩覆盖的桩适配器（T2.1 的主角）。
    private let consentGated = ["appsflyer-ios", "max-ios", "firebase-analytics-ios"]
    /// 无门闩的对照组（首帧触发）—— 它的初始化**应该**发生。
    private let ungated = ["onesignal-ios"]

    // MARK: - 工具

    private func launch(_ env: [String: String] = [:]) -> XCUIApplication {
        let app = XCUIApplication()
        for (key, value) in env { app.launchEnvironment[key] = value }
        app.launch()
        return app
    }

    private func events(_ app: XCUIApplication) -> [[String: Any]] {
        let text = (app.textViews["ro.trace"].value as? String) ?? "[]"
        guard let data = text.data(using: .utf8),
              let array = try? JSONSerialization.jsonObject(with: data) as? [[String: Any]] else {
            return []
        }
        return array
    }

    /// 等某个事件出现（宿主每 0.5 秒刷新一次轨迹文本）。
    private func waitForEvent(
        _ app: XCUIApplication,
        kind: String,
        timeout: TimeInterval = 30
    ) -> [[String: Any]]? {
        let deadline = Date().addingTimeInterval(timeout)
        while Date() < deadline {
            let all = events(app)
            if all.contains(where: { ($0["kind"] as? String) == kind }) { return all }
            usleep(200_000)
        }
        return nil
    }

    private func inits(_ all: [[String: Any]]) -> [(detail: String, t: Double, main: Bool)] {
        all.compactMap { event in
            guard (event["kind"] as? String) == "adapter_init",
                  let detail = event["detail"] as? String else { return nil }
            return (detail, event["t"] as? Double ?? 0, event["main"] as? Bool ?? false)
        }
    }

    // MARK: - T2.1 / T2.5：授权前不得初始化、不得发请求

    func testConsentGatedSdksAreNotInitializedBeforeAuthorization() {
        let app = launch()
        guard let all = waitForEvent(app, kind: "first_frame_rendered") else {
            XCTFail("没等到首帧事件")
            return
        }

        // 对照组：无门闩的 SDK 应当已经初始化（证明链路是通的，不是全都没跑）
        let initialized = inits(all)
        XCTAssertTrue(
            initialized.contains { $0.detail.hasPrefix(ungated[0]) },
            "无门闩的 \(ungated[0]) 应当已经初始化，实际：\(initialized.map(\.detail))"
        )

        // 主角：同意门闩的 SDK 一个都不许初始化
        for entry in initialized {
            for name in consentGated where entry.detail.hasPrefix(name) {
                XCTFail("授权前不该初始化 \(name)：\(entry.detail)")
            }
        }

        // T2.5 的应用侧一半：一次追踪请求都不该发出去
        XCTAssertFalse(
            all.contains { ($0["kind"] as? String) == "adapter_track_request" },
            "未同意时不该发出任何追踪请求"
        )
    }

    /// 授权（或撤回）之后：门闩放开的行为在真机上验（模拟器的 ATT 恒为 denied）。
    func testConsentGrantUnblocksConsentGatedSdk() {
        let app = launch()
        guard waitForEvent(app, kind: "first_frame_rendered") != nil else {
            XCTFail("没等到首帧事件")
            return
        }

        // 系统 ATT 弹窗：UI 测试用 interruption monitor 处理。
        addUIInterruptionMonitor(withDescription: "ATT 授权弹窗") { alert in
            for label in ["Allow", "允许", "Allow While Using App", "允许 App 跟踪活动"] where alert.buttons[label].exists {
                alert.buttons[label].tap()
                return true
            }
            return false
        }
        app.buttons["ro.att"].tap()
        app.tap()

        let deadline = Date().addingTimeInterval(30)
        var all: [[String: Any]] = []
        while Date() < deadline {
            all = events(app)
            let gotResult = all.contains { ($0["kind"] as? String) == "att_result" }
            let gotInit = inits(all).contains { $0.detail.hasPrefix("appsflyer-ios") }
            if gotResult && (gotInit || Date() > deadline.addingTimeInterval(-25)) { break }
            usleep(200_000)
        }

        // ⚠️ **按轨迹里实际的同意态分支**，不按环境变量猜：
        //    模拟器上 ATT 弹窗可以被 interruption monitor 点成「允许」，
        //    真机上用户也可能点「不允许」—— 两种都要给出正确的期望。
        let consentDetail = all.last { ($0["kind"] as? String) == "att_result" }?["detail"] as? String ?? ""
        let granted = consentDetail.contains("state=1")
        if granted {
            XCTAssertTrue(
                inits(all).contains { $0.detail.hasPrefix("appsflyer-ios") },
                "授权后 appsflyer-ios 应当被初始化"
            )
        } else {
            // 未授权 / 未知：门闩必须继续拦着
            XCTAssertFalse(
                inits(all).contains { $0.detail.hasPrefix("appsflyer-ios") },
                "未授权时 appsflyer-ios 不该被初始化（att_result=\(consentDetail)）"
            )
        }
    }

    // MARK: - T1.7：firstFrame 触发必须在首帧渲染完成之后

    func testFirstFrameTriggeredInitHappensAfterFirstFrameRendered() {
        let iterations = Int(ProcessInfo.processInfo.environment["RO_T1_7_ITERATIONS"] ?? "") ?? 100
        for iteration in 1...iterations {
            let app = launch()
            guard let all = waitForEvent(app, kind: "first_frame_rendered", timeout: 40) else {
                XCTFail("第 \(iteration) 次启动没等到首帧事件")
                app.terminate()
                return
            }
            guard let frame = all.first(where: { ($0["kind"] as? String) == "first_frame_rendered" }),
                  let frameTime = frame["t"] as? Double else {
                XCTFail("第 \(iteration) 次启动的首帧事件缺时间戳")
                app.terminate()
                return
            }
            for entry in inits(all) {
                for name in ungated where entry.detail.hasPrefix(name) {
                    XCTAssertGreaterThanOrEqual(
                        entry.t, frameTime,
                        "第 \(iteration) 次：\(entry.detail) 发生在首帧渲染之前"
                    )
                }
            }
            app.terminate()
        }
    }
}
