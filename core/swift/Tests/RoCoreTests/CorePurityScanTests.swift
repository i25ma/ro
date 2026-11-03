import Foundation
import XCTest

/// **Core 纯净性**的机械保证（core-abi.md §1）。
///
/// 这些约束不能只靠代码评审 —— 本测试 **扫描 Core target 的源码**，
/// 任何人在 Core 里引入 I/O / 线程 / 时钟 / 强解包，CI 立刻红。
///
/// > 与 Kotlin 端 `CorePurityScanTest.kt` 是同一思路的两种语言实现。
///
/// 扫描前会 **去掉注释与字符串字面量**：否则文档里提到一个符号名就会误报。
/// 为了防止「去掉注释后源码变空 → 扫描空过」，另有一条测试断言扫描 **不是空转**。
final class CorePurityScanTests: XCTestCase {

    /// Core target 的源码目录（由 `#filePath` 定位，**不依赖工作目录**）。
    private var coreSourceDirectory: URL {
        URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()   // RoCoreTests
            .deletingLastPathComponent()   // Tests
            .deletingLastPathComponent()   // swift
            .appendingPathComponent("Sources")
            .appendingPathComponent("RoCoreKit")
    }

    /// Core target 的所有 `.swift` 文件。
    private func coreSourceFiles() -> [URL] {
        let files = (try? FileManager.default.contentsOfDirectory(
            at: coreSourceDirectory,
            includingPropertiesForKeys: nil
        )) ?? []
        return files
            .filter { $0.pathExtension == "swift" }
            .sorted { $0.path < $1.path }
    }

    /// 去掉注释与字符串字面量，只留 **真正的代码**。
    private func stripCommentsAndStrings(_ source: String) -> String {
        let characters = Array(source)
        var result = ""
        var index = 0
        while index < characters.count {
            let character = characters[index]
            // 行注释
            if character == "/", index + 1 < characters.count, characters[index + 1] == "/" {
                while index < characters.count && characters[index] != "\n" { index += 1 }
                continue
            }
            // 块注释
            if character == "/", index + 1 < characters.count, characters[index + 1] == "*" {
                index += 2
                while index + 1 < characters.count
                    && !(characters[index] == "*" && characters[index + 1] == "/") {
                    index += 1
                }
                index = min(index + 2, characters.count)
                continue
            }
            // 字符串字面量
            if character == "\"" {
                index += 1
                while index < characters.count {
                    if characters[index] == "\\" {
                        index += 2
                        continue
                    }
                    if characters[index] == "\"" {
                        index += 1
                        break
                    }
                    index += 1
                }
                continue
            }
            result.append(character)
            index += 1
        }
        return result
    }

    /// 禁止出现在 Core 里的符号（core-abi.md §1：零 I/O / 零线程 / 零时钟 / 零分配）。
    ///
    /// - **标识符类**用 **词边界** 匹配：否则 `isMainThread` 会被误判成用了 `Thread`。
    /// - **调用/字面量类**（带 `(`、`!` 或含空格）用 **子串** 匹配。
    private let forbiddenTokens: [String] = [
        // 零 I/O
        "FileHandle", "FileManager", "URLSession", "URLRequest", "NSLog", "os_log",
        "print(", "String(", "Data(", "readLine",
        // 零线程
        "DispatchQueue", "DispatchTime", "DispatchSemaphore", "DispatchSource",
        "Thread", "Task", "async", "await", "NSLock", "NSRecursiveLock", "OperationQueue",
        // 零时钟
        "Date(", "CFAbsoluteTime", "mach_absolute_time", "clock_gettime", "Timer", "DateFormatter",
        // 随机
        "UUID", "arc4random",
        // 通知 / 其它全局副作用
        "NotificationCenter", "UserDefaults", "Bundle",
        // 显式内存管理
        "malloc", "calloc", "realloc", "free(",
        // 崩溃
        "fatalError", "precondition", "assert(", "abort(",
        // 强解包 / 强转（Core 里一律不用）
        "try!", "as!",
        // 依赖
        "import Foundation", "import Dispatch", "import FoundationNetworking",
    ]

    /// 把一个禁用符号变成匹配用的正则：
    /// 带 `(`、`!` 或含空格的按 **子串** 匹配，其余按 **词边界** 匹配。
    private func pattern(for token: String) throws -> NSRegularExpression {
        let escaped = NSRegularExpression.escapedPattern(for: token)
        let isCallLike = token.hasSuffix("(") || token.hasSuffix("!") || token.contains(" ")
        let body = isCallLike ? escaped : "\\b\(escaped)\\b"
        return try NSRegularExpression(pattern: body, options: [])
    }

    // MARK: - 测试

    func testCoreTargetContainsNoForbiddenAPIs() throws {
        let files = coreSourceFiles()
        XCTAssertFalse(files.isEmpty, "找不到 Core target 的源码，扫描会空过")

        for file in files {
            let source = try String(contentsOf: file, encoding: .utf8)
            let code = stripCommentsAndStrings(source)
            let range = NSRange(code.startIndex..<code.endIndex, in: code)
            for token in forbiddenTokens {
                let matches = try pattern(for: token).matches(in: code, options: [], range: range)
                XCTAssertEqual(
                    matches.count, 0,
                    "\(file.lastPathComponent) 的代码里出现了禁用符号 `\(token)`"
                        + "（Core 必须零 I/O / 零线程 / 零时钟 / 零分配）"
                )
            }
        }
    }

    /// Core 里 **不允许任何强解包**（`!` 只能作为 `!=` 的一部分出现）。
    func testCoreTargetHasNoForceUnwraps() throws {
        for file in coreSourceFiles() {
            let source = try String(contentsOf: file, encoding: .utf8)
            let code = stripCommentsAndStrings(source)
            var index = code.startIndex
            while index < code.endIndex {
                if code[index] == "!" {
                    let next = code.index(after: index)
                    if next >= code.endIndex || code[next] != "=" {
                        let line = code.prefix(upTo: index).split(separator: "\n").count
                        XCTFail("\(file.lastPathComponent) 第 \(line) 行附近出现了强解包（Core 绝不 trap）")
                    }
                    index = code.index(after: next)
                    continue
                }
                index = code.index(after: index)
            }
        }
    }

    /// Core target **不 import** 任何带副作用的模块。
    func testCoreTargetImportsNothing() throws {
        for file in coreSourceFiles() {
            let source = try String(contentsOf: file, encoding: .utf8)
            let code = stripCommentsAndStrings(source)
            XCTAssertFalse(
                code.contains("import "),
                "\(file.lastPathComponent) 引入了模块；Core 必须零依赖（连 Foundation 都不用）"
            )
        }
    }

    /// 扫描 **不是空转**：去注释后仍有实质代码，且 **入口函数 somewhere 存在**。
    func testScanIsNotVacuous() throws {
        var totalCodeLength = 0
        var entryFound = false
        for file in coreSourceFiles() {
            let source = try String(contentsOf: file, encoding: .utf8)
            let code = stripCommentsAndStrings(source)
            totalCodeLength += code.count
            if code.contains("func onEvent") {
                entryFound = true
            }
        }
        XCTAssertTrue(entryFound, "所有文件里都找不到入口 `func onEvent`——扫描路径可能写错了")
        XCTAssertGreaterThan(totalCodeLength, 1000, "去掉注释后代码过短，扫描可能空过")
    }
}
