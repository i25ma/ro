import Foundation

/// 定位仓库里的 **冻结向量** 文件（`golden/**`）。
///
/// ## 为什么不用「按 `#filePath` 往上数几层」
///
/// 冻结向量在 **仓库根** 的 `golden/` 下，而 Swift 包在 `core/swift/`——
/// 两者之间的层数会随目录结构调整而变。把层数 **写死** 的话，
/// 目录一挪，测试就找不到文件；而且是 **静默地** 找不到：
/// 报错只说「文件不存在」，看起来像 **数据缺失**，不像 **路径写错**——
/// 这两种情况的排查方向完全相反。
///
/// 所以这里 **按候选列表逐个试**，第一个存在的就用；一个都找不到时，
/// **把试过的路径全列出来** —— 让「路径写错」和「数据缺失」在报错里就能分开。
///
/// > 与 Kotlin 侧 `com/ro/testkit/SourceScan.kt` 的做法 **同构**：
/// > 两端读 **同一份** 冻结向量，定位方式也用同一套思路。
enum GoldenVectorLocator {

    /// 仓库根目录（由本文件的位置推导：`core/swift/Tests/<target>/`）。
    static var repoRoot: URL {
        URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()   // <target> 目录
            .deletingLastPathComponent()   // Tests
            .deletingLastPathComponent()   // swift
            .deletingLastPathComponent()   // core
            .deletingLastPathComponent()   // 仓库根
    }

    /// `golden/` 下的相对路径的全部候选位置。
    ///
    /// - Parameter relativePath: 相对 `golden/` 的路径，例如 `telemetry/event_id_vectors.txt`。
    static func candidates(_ relativePath: String) -> [URL] {
        let cwd = URL(fileURLWithPath: FileManager.default.currentDirectoryPath)
        return [
            // ① 仓库根的 golden/（**当前布局**）
            repoRoot.appendingPathComponent("golden").appendingPathComponent(relativePath),
            // ② golden/ 挪进 core/ 时的布局
            repoRoot
                .appendingPathComponent("core")
                .appendingPathComponent("golden")
                .appendingPathComponent(relativePath),
            // ③ golden/ 挪进包目录时的布局
            repoRoot
                .appendingPathComponent("core")
                .appendingPathComponent("swift")
                .appendingPathComponent("golden")
                .appendingPathComponent(relativePath),
            // ④ 以 **工作目录** 为基准（与 Kotlin 侧同样的兜底）
            cwd.appendingPathComponent("golden").appendingPathComponent(relativePath),
            cwd
                .deletingLastPathComponent()
                .appendingPathComponent("golden")
                .appendingPathComponent(relativePath),
            cwd
                .deletingLastPathComponent()
                .deletingLastPathComponent()
                .appendingPathComponent("golden")
                .appendingPathComponent(relativePath),
        ]
    }

    /// 找到第一个存在的候选文件；都不存在则返回 `nil`。
    static func url(_ relativePath: String) -> URL? {
        candidates(relativePath).first { FileManager.default.fileExists(atPath: $0.path) }
    }

    /// 「没找到」时的报错文案 —— **必须列出试过的全部路径**。
    static func describeMiss(_ relativePath: String) -> String {
        "找不到冻结向量文件 golden/\(relativePath)，试过："
            + candidates(relativePath).map(\.path).joined(separator: " | ")
    }
}
