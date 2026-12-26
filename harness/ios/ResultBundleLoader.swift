import Foundation

/// 逐次冷启动耗时（秒）的读取器。
///
/// ⚠️ **先说清楚一个链路事实**：`measure(metrics:iterations:)` 的逐次值**只存在于 result bundle 里**，
/// 而 result bundle 要等这次测试**跑完**才存在 —— 测试进程内读不到它（真机上连路径都不在设备上）。
/// 所以「在测试里从 `.xcresult` 取样本」这条路**走不通**，
/// `ColdStartLaunchTests.loadSamplesFromResultBundle()` 需要的样本只能由**宿主机侧**先导出。
///
/// 本类型因此只做一件事：**读宿主机预先导出的样本 JSON**：
///
/// ```json
/// { "samples_seconds": [1.234, 0.987, ...] }
/// ```
///
/// 导出方式（宿主机侧，测试跑完之后）：
/// `xcrun xcresulttool get test-results metrics --path <result.xcresult> --format json`，
/// 从 `XCTApplicationLaunchMetric` 的逐次 measurement 里取秒值写进上面这个文件，
/// 再把它作为 `RO_XCRESULT_PATH` 传进来。
///
/// 文件不存在 / 解析失败 → **返回空数组**：调用方会看到「样本数不足」而失败，
/// 不会悄悄退化成「用一条样本凑数」。
enum ResultBundleLoader {

    private struct Payload: Decodable {
        let samples_seconds: [Double]
    }

    static func launchSamplesSeconds(xcresultPath: String) throws -> [Double] {
        let url = URL(fileURLWithPath: xcresultPath)
        guard FileManager.default.fileExists(atPath: url.path) else { return [] }
        let data = try Data(contentsOf: url)
        return try JSONDecoder().decode(Payload.self, from: data).samples_seconds
    }
}
