import Foundation

/// **崩溃熔断状态的持久化**（宿主注入文件实现）。
///
/// 熔断状态 **必须跨会话**：只有在「上次启动崩了」这件事被记住，
/// 「下次启动禁用该 SDK」才成立（主计划 T4.4）。
///
/// 本接口把「存哪儿」交给宿主：
/// Android 存 `context.filesDir`，iOS 存 `Library/Caches`，
/// 测试用内存实现。
public protocol CrashStateStore: AnyObject {

    /// 读取状态文本；没有状态时返回 `nil`。
    func read() -> String?

    /// 写入状态文本。
    func write(_ text: String)
}

/// **内存实现**（测试 / 不落盘场景）。
///
/// - Parameter initial: 初始状态文本。
public final class InMemoryCrashStateStore: CrashStateStore {

    private var text: String?

    /// 累计写入次数（测试用来断言「状态确实落盘了」）。
    public private(set) var writeCount = 0

    public init(initial: String? = nil) {
        self.text = initial
    }

    public func read() -> String? {
        text
    }

    public func write(_ text: String) {
        self.text = text
        writeCount += 1
    }
}

/// **文件实现**（真机）。
///
/// 写入 **原子**（`Data.write(options: .atomic)`：先写临时文件再改名），
/// 避免进程在写一半被杀时留下半个文件。
///
/// - Parameter url: 状态文件（宿主给绝对路径）。
public final class FileCrashStateStore: CrashStateStore {

    /// 状态文件。
    public let url: URL

    public init(url: URL) {
        self.url = url
    }

    public func read() -> String? {
        guard FileManager.default.fileExists(atPath: url.path) else { return nil }
        guard let data = try? Data(contentsOf: url) else { return nil }
        return String(data: data, encoding: .utf8)
    }

    public func write(_ text: String) {
        let directory = url.deletingLastPathComponent()
        if !directory.path.isEmpty {
            try? FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        }
        guard let data = text.data(using: .utf8) else { return }
        try? data.write(to: url, options: .atomic)
    }
}
