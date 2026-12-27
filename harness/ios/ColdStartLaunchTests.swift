import XCTest

/// RO 冷启动测量内核（iOS）。
///
/// 职责边界（主计划 T0.5 / T4.2）：
///  - **本 target 只产出数据**：JSON 报告。
///  - **阈值判定与 CI 门禁在 `ro-cli perf-gate`**（T4.2），与本 target 是同一份实现的两个入口。
///  - 输出 schema 见 `harness/PERF-REPORT-SCHEMA.md`（schema_version = 1)。
///
/// 前置条件：macOS + Xcode ≥ 14（`measure(metrics:iterations:)` 自 Xcode 13 起可用）。
/// 真机与模拟器的口径差异见 README §4。

final class ColdStartLaunchTests: XCTestCase {

    /// 主计划 T0.5：与 Android 侧同为 30 次。
    private static let iterations = 30

    /// 丢弃前 N 次（首次安装 / dyld 缓存 / 预热噪声）；samples 仍为 30 条。
    private static let discardFirst = 3

    /// 被测 App 的 bundle identifier；CI 通过环境变量 `RO_APP_BUNDLE_ID` 覆盖。
    private var bundleId: String {
        ProcessInfo.processInfo.environment["RO_APP_BUNDLE_ID"] ?? "com.example.game"
    }

    /// 报告落盘目录；CI 取走这个文件交给 `ro-cli perf-gate`。
    private var outputDirectory: URL {
        let env = ProcessInfo.processInfo.environment["RO_PERF_OUT"]
        return URL(fileURLWithPath: env ?? NSTemporaryDirectory(), isDirectory: true)
    }

    /// 冷启动：连续 30 次。
    ///
    /// - `XCTApplicationLaunchMetric` 记录从进程创建到应用变为可交互的时间，
    ///   是 iOS 侧唯一能与 Android `StartupTimingMetric` 对齐的指标。
    /// - `XCTMeasureOptions.iterationCount` 给出固定次数，与 Android 侧严格对齐。
    func testColdStartLaunchPerformance() throws {
        let app = XCUIApplication()
        app.launchArguments += ["-RO_PERF_RUN", "1"]

        let metric = XCTApplicationLaunchMetric()

        // 逐次值通过 .xcresult 取回：CI 用 `xcodebuild test -resultBundlePath ...`
        // 产出 result bundle，再由 `xcrun xcresulttool` 导出逐次 measurement（单位：秒），
        // 这里统一换算成毫秒，与 Android 侧口径一致。
        //
        // ⚠️ **只能换算一次**：`loadSamplesFromResultBundle()` 返回的**已经是毫秒**
        //    （它内部把秒 ×1000）。这里再乘一次 → 报告里的值是正确值的 **1000 倍**
        //    （951ms 写成 951663ms ≈ 15.8 分钟的「冷启动」）。
        //    2026-12-27 实测：perf-gate 的绝对预算（≤2000ms）本来会拦下它，
        //    但因为阈值键名写错 + CLI 的「未设上限」哨兵失效，那道检查**恒过**
        //    → 错误数字一路畅通无阻。三个问题一起修（见 cmd_perf.rs 与 thresholds.yaml）。
        let samples = try loadSamplesFromResultBundle()

        // 启动计数：用来证明「这一趟真的测了」，而不是「空跑一趟也算过」。
        var launches = 0

        // 每次迭代前杀掉 App → 回到「冷启动」状态
        //
        // ⚠️ **Xcode 16+ 改了 API**：旧的 `measure(metrics:iterations:)` 没有了，现在是
        //    `measure(metrics:options:)`，迭代次数走 `XCTMeasureOptions.iterationCount`
        //    （2026-12-26 本机 Xcode 26.3 实测：旧写法直接编译不过）。
        var options = XCTMeasureOptions()
        options.iterationCount = Self.iterations
        measure(metrics: [metric], options: options) {
            launches += 1
            app.terminate()
            app.launch()
        }

        if samples.isEmpty {
            // ---- 第一趟：只测量，**必须通过** ----------------------------------
            //
            // ⚠️ **这一趟不能「失败」** —— XCTest 会把**失败**用例的逐次测量**丢掉**
            //    （2026-12-27 本机实测：失败 → result bundle 里 **0** 条 metric；
            //    通过 → **30** 条；而**崩溃** → 居然也留着 —— 旧实现正是靠这个
            //    「崩溃」把样本传下去的，那是**意外**，不是设计，而且每次都在
            //    `~/Library/Logs/DiagnosticReports/` 留下 .ips 崩溃报告）。
            //
            //    逐次值只存在于 result bundle 里，而 result bundle 要等这趟跑完
            //    才存在 → 第一趟**只能**先把测量做完、由宿主机导出后再喂回来
            //    （两段式，见 harness/ios/README.md）。
            // ⚠️ XCTest 的 `measure` 会**多跑一次**（热身），闭包实际执行
            //    `iterationCount + 1` 次，而**记进 metric 的只有 30 条**
            //    （2026-12-27 本机实测：闭包 31 次 / metric 30 条）。
            //    所以这里断言「**至少**跑了 30 次」，不去写死那个 +1 ——
            //    那是 XCTest 的实现细节，不是我们的口径。
            //    真正的「样本够不够」由宿主机侧导出时核对（30 条）✓。
            XCTAssertGreaterThanOrEqual(
                launches,
                Self.iterations,
                "第一趟应当真的跑了至少 \(Self.iterations) 次冷启动（实际 \(launches) 次）"
            )
            print("第一趟：已测完 \(launches) 次冷启动（记进 metric 的是 \(Self.iterations) 条）；"
                + "逐次值在 result bundle 里，等宿主机导出后回喂")
            return
        }

        // ---- 第二趟：样本已回喂 → 写报告 --------------------------------------
        XCTAssertGreaterThanOrEqual(
            samples.count,
            Self.iterations - Self.discardFirst,
            "样本数不足：\(samples.count)"
        )
        // ⚠️ 断言**不会中断**测试 → 样本不足时仍会往下走 →
        //    `PerfReportWriter.write()` 里的 `precondition(!samples.isEmpty)`
        //    会**直接崩掉测试进程**（SIGTRAP / EXC_BREAKPOINT）。
        //    所以这里要**干净地失败**，而不是把进程带走。
        guard samples.count >= Self.iterations - Self.discardFirst else {
            XCTFail("样本数不足：\(samples.count)")
            return
        }

        let report = PerfReportWriter(
            platform: "ios",
            device: PerfReportWriter.DeviceInfo(
                model: DeviceInfo.modelName(),
                osVersion: UIDevice.current.systemVersion,
                ramClass: DeviceInfo.ramClass()
            ),
            metric: "cold_start_p95_ms",
            samples: samples
        ).write()

        let out = outputDirectory.appendingPathComponent("perf-ios.json")
        try FileManager.default.createDirectory(
            at: outputDirectory,
            withIntermediateDirectories: true
        )
        try report.write(to: out, atomically: true, encoding: .utf8)
    }

    /// 从 `.xcresult` 包里取出逐次启动耗时（毫秒）。
    ///
    /// 没有 result bundle 时返回空数组——此时说明测量链路没接好，
    /// **不应该**悄悄退化成"用一条样本凑数"，而应该让调用方看到样本不足。
    private func loadSamplesFromResultBundle() throws -> [Double] {
        guard let path = ProcessInfo.processInfo.environment["RO_XCRESULT_PATH"] else {
            return []
        }
        return try ResultBundleLoader.launchSamplesSeconds(xcresultPath: path)
            .map { $0 * 1000.0 }
    }
}

/// 设备信息采集（与 Android 侧 `BuildInfo` 对齐）。
///
/// `device` 是看板横向比较的分桶键，**取不到就填 "unknown"，不要瞎猜**——
/// 假的设备维度比没有设备维度更糟（会让基线对比失真）。
enum DeviceInfo {

    static func modelName() -> String {
        var systemInfo = utsname()
        uname(&systemInfo)
        let machine = withUnsafePointer(to: &systemInfo.machine) { ptr in
            String(cString: UnsafeRawPointer(ptr).assumingMemoryBound(to: CChar.self))
        }
        return machine.isEmpty ? "unknown" : machine
    }

    static func ramClass() -> String {
        let bytes = ProcessInfo.processInfo.physicalMemory
        switch bytes {
        case 6_000_000_000...: return "8gb"
        case 4_000_000_000..<6_000_000_000: return "6gb"
        case 2_000_000_000..<4_000_000_000: return "4gb"
        default: return "unknown"
        }
    }
}
