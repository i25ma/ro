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
        // 追踪地址：**环境变量到不了被测 App**，只有 `launchEnvironment` 才到得了。
        // 测试进程自己从环境里拿到（宿主机侧注入），再转给 App。
        if let trackURL = ProcessInfo.processInfo.environment["RO_TRACK_URL"], !trackURL.isEmpty {
            app.launchEnvironment["RO_TRACK_URL"] = trackURL
        }
        // 每次 launch 都是**新进程** → 旧的元素对象作废，必须重新拿。
        cachedTrace = nil
        app.launch()
        return app
    }

    /// 轨迹文本框（**缓存**）。
    ///
    /// ## 为什么缓存
    ///
    /// 每次写 `app.textViews["ro.trace"]` 都会触发一次**无障碍查询**。
    /// 在等待循环里每 0.2–0.3 秒查一次，等于把 XCUITest 的快照队列打满 →
    /// 元素解析卡住不动（2026-12-27 本机实测：偶发卡 906 秒，
    /// 表现为「Find the "ro.att" Button (retry 1)」之后长时间无输出）。
    /// 缓存元素对象后，每次轮询只是**读一次值**。
    private var cachedTrace: XCUIElement?

    private func traceView(_ app: XCUIApplication) -> XCUIElement {
        if let cached = cachedTrace { return cached }
        let element = app.textViews["ro.trace"]
        cachedTrace = element
        return element
    }

    private func events(_ app: XCUIApplication) -> [[String: Any]] {
        let text = (traceView(app).value as? String) ?? "[]"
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

    // MARK: - T4.5：远程禁用 / kill-switch 生效

    /// 急停打开后：**不得**再初始化任何 SDK。
    ///
    /// 判据（台账 §3.4 T4.5 / 主计划 H10）：云端下发 → 设备端 ≤60s 生效。
    /// 这一条测的是**端上那一半**：策略落到禁用登记表之后，SDK 不再被初始化。
    ///
    /// ## 为什么断言要写成「没初始化 **且** 确实被尝试过」
    ///
    /// 只断言「没有 `adapter_init`」是**空转**的 —— 「压根没触发初始化」也会同样通过。
    /// 所以同时断言 `gate_blocked`：它证明 SDK **确实被尝试创建**了、
    /// 是**被闸门挡下来的**。没有急停时它本该被初始化。
    ///
    /// ## 顺序为什么是「先等策略生效、再开同意」
    ///
    /// Core 的判定是「**幂等** + trigger 闩锁」：SDK 一旦执行过或跳过，
    /// 本会话内就不再产出动作 → 急停生效后想看到一次**新的**初始化尝试，
    /// 必须有一件**还没发生过**的事。同意回升正好是这件：
    /// `onConsentChanged(granted)` 会清空整个 `skippedMask`（core-abi §5.2.1），
    /// 于是 appsflyer（trigger=consent · requires=[consent]）重新变成可初始化。
    ///
    /// 反过来（先开同意、后翻急停）就**测不到**了：那一轮初始化会成功，
    /// 测试变成在测「同意门闩」而不是「远程禁用」。
    func testKillSwitchStopsSdkInitialization() throws {
        let policyURL = ProcessInfo.processInfo.environment["RO_POLICY_URL"] ?? ""
        guard !policyURL.isEmpty else {
            throw XCTSkip("没给 RO_POLICY_URL —— 远程禁用这一项需要策略服务端（run-acceptance.sh 会起）")
        }
        guard let base = URL(string: policyURL)?.deletingLastPathComponent() else {
            XCTFail("RO_POLICY_URL 不是合法 URL：\(policyURL)")
            return
        }

        let app = launch(["RO_POLICY_URL": policyURL])

        // ① 策略管道通了：先应用一次（此时急停仍为关）
        guard waitForEvent(app, kind: "policy_applied", timeout: 30) != nil else {
            XCTFail("没等到策略应用（服务端没起来？plan_id / static_hash 对不上？）")
            return
        }

        // ② 翻转急停 → 等它被应用下来（判据 ≤60s；客户端轮询间隔 5s）
        XCTAssertTrue(postKillSwitch(base: base, on: true), "翻转急停失败：\(base)")
        let deadline = Date().addingTimeInterval(60)
        var applied = false
        while Date() < deadline {
            let all = events(app)
            let hit = all.contains { event in
                guard (event["kind"] as? String) == "policy_applied" else { return false }
                let detail = (event["detail"] as? String) ?? ""
                return detail.contains("killSwitch=true") && detail.contains("gateKillSwitch=true")
            }
            if hit {
                applied = true
                break
            }
            // ⚠️ 轮询间隔**别太密**：每次读轨迹都是一次**无障碍快照**，
            //    密到一定程度会把 XCUITest 的快照队列打满 → 快照活锁
            //    （卡到 XCUITest 自己的超时，实测 486 s / 906 s）。
            //    策略轮询间隔是 5 s → 这里 2 s 一次足够，既不漏也不密。
            usleep(2_000_000)
        }
        XCTAssertTrue(
            applied,
            "60 秒内急停没有生效（轨迹里看不到 policy_applied killSwitch=true / gateKillSwitch=true）"
        )
        guard applied else { return }

        // ③ 同意回升 → 触发**新一轮**初始化尝试（本该由 appsflyer 接手）
        addUIInterruptionMonitor(withDescription: "ATT 授权弹窗") { alert in
            for label in ["Allow", "允许", "Allow While Using App", "允许 App 跟踪活动"]
            where alert.buttons[label].exists {
                alert.buttons[label].tap()
                return true
            }
            return false
        }
        app.buttons["ro.att"].tap()
        app.tap()

        let consentDeadline = Date().addingTimeInterval(30)
        var granted = false
        while Date() < consentDeadline {
            let all = events(app)
            if let detail = all.last(where: { ($0["kind"] as? String) == "att_result" })?["detail"] as? String {
                if detail.contains("state=1") {
                    granted = true
                    break
                }
            }
            usleep(1_000_000)
        }
        guard granted else {
            throw XCTSkip("这一轮没拿到 ATT 授权（模拟器上 ATT 给不出 granted）—— 远程禁用的**行为**那一半需要真机")
        }

        // ④ 断言：这一轮初始化**被闸门挡下来了**
        let settle = Date().addingTimeInterval(8)
        while Date() < settle { usleep(300_000) }
        let all = events(app)

        let initialized = inits(all).map(\.detail)
        XCTAssertFalse(
            initialized.contains { $0.hasPrefix("appsflyer-ios") },
            "急停打开后 appsflyer-ios 不该被初始化：\(initialized)"
        )

        let blocked = all.filter { ($0["kind"] as? String) == "gate_blocked" }
        let blockedAppsflyer = blocked.contains {
            ($0["detail"] as? String)?.contains("sdk=0") == true
        }
        XCTAssertTrue(
            blockedAppsflyer,
            "应当是 appsflyer（sdk=0）被闸门挡下来 —— 一条都没有说明这条断言是空的："
                + "\(blocked.map { ($0["detail"] as? String) ?? "" })"
        )
    }

    /// 翻转服务端急停（用**同一个基址** → 模拟器与真机都够得着）。
    private func postKillSwitch(base: URL, on: Bool) -> Bool {
        let url = base.appendingPathComponent("admin").appendingPathComponent("kill-switch")
        var request = URLRequest(url: url)
        request.httpMethod = "POST"
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.timeoutInterval = 10
        request.httpBody = try? JSONSerialization.data(withJSONObject: ["on": on])

        let semaphore = DispatchSemaphore(value: 0)
        var ok = false
        URLSession.shared.dataTask(with: request) { _, response, _ in
            if let http = response as? HTTPURLResponse {
                ok = (http.statusCode == 200)
            }
            semaphore.signal()
        }.resume()
        _ = semaphore.wait(timeout: .now() + 15)
        return ok
    }

    // MARK: - T2.5 的另一半：同意之后，追踪请求**必须**真的发出去

    /// 同意之后必须**真的**发出追踪请求。
    ///
    /// ## 为什么这条不能省
    ///
    /// T2.5 的抓包那一半，证据是「服务端收到 **0** 个请求」。
    /// 只断言「0 个」的话，**抓包根本没接上**也会同样通过 —— 那是**空转**。
    /// 所以必须同时证明：同意之后**确实**有请求打出去。
    /// 这一条断言的是**App 侧**（轨迹里有 `adapter_track_request`）；
    /// **服务端侧**的计数由 `run-acceptance.sh` 查 `/__count` 核对。
    func testTrackingRequestIsSentAfterConsent() throws {
        let app = launch()

        guard waitForEvent(app, kind: "first_frame_rendered", timeout: 40) != nil else {
            XCTFail("没等到首帧事件")
            return
        }

        // 授权（模拟器上 ATT 能被 interruption monitor 点成「允许」）
        addUIInterruptionMonitor(withDescription: "ATT 授权弹窗") { alert in
            for label in ["Allow", "允许", "Allow While Using App", "允许 App 跟踪活动"]
            where alert.buttons[label].exists {
                alert.buttons[label].tap()
                return true
            }
            return false
        }
        app.buttons["ro.att"].tap()
        app.tap()

        // 等同意 + 等请求发出（桩适配器初始化时会真的打一次 HTTP）
        let deadline = Date().addingTimeInterval(40)
        var sent: [[String: Any]] = []
        while Date() < deadline {
            let all = events(app)
            let requests = all.filter { ($0["kind"] as? String) == "adapter_track_request" }
            if !requests.isEmpty {
                sent = requests
                break
            }
            usleep(300_000)
        }

        XCTAssertFalse(
            sent.isEmpty,
            "同意之后应当**真的**发出追踪请求 —— 一条都没有的话，"
                + "「未同意时零请求」这条判据就没有意义了（抓包可能压根没接上）"
        )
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
