import XCTest
import Foundation
import RoCoreKit
import RoCoreHost
import RoDigest
import RoGoldenSupport
import RoPlanSupport

/// plan **runner**（`scripts/PLAN-RUNNER-CONTRACT.md`）的单测。
///
/// ## 它守的是什么
///
/// runner 的产物是 **一份报告**（JSON Lines）——
/// 门禁拿它与冻结 `expect` 对账。所以这里断言的是 **报告**，
/// 而不是解码器本身（解码器由 `RoCoreHostTests.PlanLoaderVectorTests` 逐条断言）。
///
/// > ⚠️ **为什么这里还要再对一次账**：
/// > 解码器对了 ≠ **规范化**对了（camelCase → snake_case 的映射、
/// > `adapter_id` 与 `adapter_ids` 的对应、十六进制的大小写……）。
/// > 规范化错了，门禁照样会红 —— 但那时红的理由会指向「跨端不一致」，
/// > 而不是「Swift 端自己写错了字段名」→ 定位成本差很多。
final class PlanRunnerTests: XCTestCase {

    // MARK: - 报告与冻结向量

    /// 跑一遍真实的冻结向量 → 报告的每一行（已解析成 JSON）。
    func testReportHasOneLinePerVectorInFileOrder() throws {
        let vectors = try loadFrozenVectors()
        let report = try PlanRunner.report(vectors: vectors.map { $0.plan })
        let lines = report.split(separator: "\n", omittingEmptySubsequences: true).map(String.init)

        XCTAssertEqual(lines.count, vectors.count, "报告的行数必须与向量条数相等")
        XCTAssertTrue(report.hasSuffix("\n"), "报告末尾必须保留一个换行符")

        for (index, line) in lines.enumerated() {
            let object = try RoJSONParser.parse(line)
            let id = try XCTUnwrap(object["id"]?.stringValue, "第 \(index + 1) 行没有 id")
            XCTAssertEqual(id, vectors[index].plan.id, "第 \(index + 1) 行的 id 与向量文件里的顺序不一致")
            XCTAssertNotNil(object["result"], "第 \(index + 1) 行缺 result")
        }
    }

    /// 「加载成功」向量 → 报告里的 plan **逐字段**等于 `expect.plan`。
    func testLoadedLinesMatchTheFrozenExpectFieldByField() throws {
        let vectors = try loadFrozenVectors()
        let report = try PlanRunner.report(vectors: vectors.map { $0.plan })
        let results = try parseResults(report)

        var loadedCount = 0
        for vector in vectors {
            let expect = vector.expect
            guard expect["kind"]?.stringValue == "loaded" else { continue }
            loadedCount += 1
            let id = vector.plan.id

            let result = try XCTUnwrap(results[id], "报告里没有向量 \(id)")
            let kind = try XCTUnwrap(result["kind"]?.stringValue, "\(id)：缺 kind")
            XCTAssertEqual(kind, "loaded", "\(id)：kind")

            let plan = try XCTUnwrap(result["plan"], "\(id)：缺 plan")
            let expectedPlan = try XCTUnwrap(expect["plan"], "\(id)：缺 expect.plan")

            XCTAssertEqual(plan["entry_count"]?.uintValue, expectedPlan["entry_count"]?.uintValue, "\(id)：entry_count")
            XCTAssertEqual(plan["consent_mode"]?.uintValue, expectedPlan["consent_mode"]?.uintValue, "\(id)：consent_mode")
            XCTAssertEqual(plan["consent_timeout_ms"]?.uintValue, expectedPlan["consent_timeout_ms"]?.uintValue, "\(id)：consent_timeout_ms")
            XCTAssertEqual(plan["on_timeout_deny"]?.uintValue, expectedPlan["on_timeout_deny"]?.uintValue, "\(id)：on_timeout_deny")
            XCTAssertEqual(plan["init_budget_ms"]?.uintValue, expectedPlan["init_budget_ms"]?.uintValue, "\(id)：init_budget_ms")

            let entries = plan["entries"]?.arrayValue ?? []
            let expectedEntries = expectedPlan["entries"]?.arrayValue ?? []
            XCTAssertEqual(entries.count, expectedEntries.count, "\(id)：entries 条数")
            for (index, entry) in entries.enumerated() where index < expectedEntries.count {
                let expectedEntry = expectedEntries[index]
                for key in Self.entryFieldNames {
                    XCTAssertEqual(
                        entry[key]?.uintValue,
                        expectedEntry[key]?.uintValue,
                        "\(id)：entries[\(index)].\(key)"
                    )
                }
            }

            let actualAdapterIds: [UInt64?] = (result["adapter_ids"]?.arrayValue ?? []).map { $0.uintValue }
            let expectedAdapterIds: [UInt64?] = (expect["adapter_ids"]?.arrayValue ?? []).map { $0.uintValue }
            XCTAssertEqual(actualAdapterIds, expectedAdapterIds, "\(id)：adapter_ids")

            XCTAssertEqual(result["plan_id"]?.stringValue, expect["plan_id"]?.stringValue, "\(id)：plan_id")
            XCTAssertEqual(result["static_hash"]?.stringValue, expect["static_hash"]?.stringValue, "\(id)：static_hash")
        }
        // ⚠️ **条数不写死**（写死的计数必然漂移）→ 只钉「两类向量把文件分完了」。
        XCTAssertEqual(
            loadedCount + rejectedVectorCount(vectors),
            vectors.count,
            "向量文件的 kind 只能是 loaded 或 rejected"
        )
        XCTAssertGreaterThan(loadedCount, 0, "向量文件里应当有「加载成功」向量")
    }

    /// 「整份拒绝」向量 → 报告里的理由 **含** 契约要求的关键词。
    func testRejectedLinesContainTheContractKeyword() throws {
        let vectors = try loadFrozenVectors()
        let report = try PlanRunner.report(vectors: vectors.map { $0.plan })
        let results = try parseResults(report)

        var rejectedCount = 0
        var rejectedBranches: Set<String> = []
        for vector in vectors {
            let expect = vector.expect
            guard expect["kind"]?.stringValue == "rejected" else { continue }
            rejectedCount += 1
            let id = vector.plan.id

            let branch = try XCTUnwrap(expect["branch"]?.stringValue, "\(id)：缺 expect.branch")
            rejectedBranches.insert(branch)
            let keyword = try XCTUnwrap(expect["reason_contains"]?.stringValue, "\(id)：缺 expect.reason_contains")
            let result = try XCTUnwrap(results[id], "报告里没有向量 \(id)")
            let kind = try XCTUnwrap(result["kind"]?.stringValue, "\(id)：缺 kind")
            XCTAssertEqual(kind, "rejected", "\(id)：kind")
            let reason = result["reason"]?.stringValue ?? ""
            XCTAssertTrue(
                reason.contains(keyword),
                "\(id)：拒绝理由「\(reason)」不含关键词「\(keyword)」"
            )
            XCTAssertTrue(
                reason.hasPrefix(branch),
                "\(id)：拒绝理由必须以分支标识「\(branch)」开头（实际「\(reason)」）"
            )
        }
        // ⚠️ **条数不写死**（写死的计数必然漂移）→ 从 **向量文件** 算：
        // 「整份拒绝」的向量条数 == 它覆盖的 **不同分支数**。
        XCTAssertEqual(
            rejectedCount,
            rejectedBranches.count,
            "每条拒绝分支应当恰好有一条向量（向量条数与它覆盖的分支数不相等）"
        )
    }

    /// `static_hash` **独立重算一遍**（不信任解码器自己的结论）。
    func testStaticHashIsIndependentlyRecomputed() throws {
        let vectors = try loadFrozenVectors()
        let report = try PlanRunner.report(vectors: vectors.map { $0.plan })
        let results = try parseResults(report)

        for vector in vectors where vector.expect["kind"]?.stringValue == "loaded" {
            let id = vector.plan.id
            let result = try XCTUnwrap(results[id], "报告里没有向量 \(id)")
            let reported = try XCTUnwrap(result["static_hash"]?.stringValue, "\(id)：缺 static_hash")

            let bytes = vector.plan.planBytes
            let staticOffset = Int(readU32(bytes, at: 12))
            let staticLength = Int(readU32(bytes, at: 16))
            let segment = Array(bytes[staticOffset..<(staticOffset + staticLength)])
            XCTAssertEqual(reported, hex(Sha256.hash(segment)), "\(id)：static_hash 与独立重算的不一致")
        }
    }

    // MARK: - 坏输入必须 **当场炸**

    /// 坏输入 → `PlanRunnerError`（**不是**「一条拒绝」）。
    func testCorruptVectorFilesAreRejectedInsteadOfBecomingRejections() throws {
        let cases: [(name: String, text: String)] = [
            ("不是 JSON", "{ 这不是 JSON"),
            ("没有 vectors 数组", "{\"version\":1}"),
            ("vectors 是空的", "{\"version\":1,\"vectors\":[]}"),
            ("缺 id", "{\"vectors\":[{\"plan_b64\":\"Uk9QTA==\"}]}"),
            ("缺 plan_b64", "{\"vectors\":[{\"id\":\"x\"}]}"),
            ("plan_b64 不是合法 base64", "{\"vectors\":[{\"id\":\"x\",\"plan_b64\":\"!!!not base64!!!\"}]}"),
        ]
        for testCase in cases {
            XCTAssertThrowsError(
                try PlanRunner.loadVectors(text: testCase.text),
                "「\(testCase.name)」必须当场炸"
            ) { error in
                XCTAssertTrue(
                    error is PlanRunnerError,
                    "「\(testCase.name)」抛出的不是 PlanRunnerError：\(error)"
                )
            }
        }
    }

    /// 读到 **不存在的文件** → 也是「输入坏了」（退出码 1 那条路）。
    func testMissingVectorFileIsABadInput() {
        let url = URL(fileURLWithPath: "D:/ro-plan-runner-does-not-exist/vectors.json")
        XCTAssertThrowsError(try PlanRunner.report(contentsOf: url)) { error in
            XCTAssertTrue(error is PlanRunnerError, "抛出的不是 PlanRunnerError：\(error)")
        }
    }

    // MARK: - 命令行

    /// 用法错 → **退出码 2**。
    func testUsageErrorHasExitCodeTwo() {
        XCTAssertEqual(PlanRunnerCLI.usageExitCode, 2, "用法错的退出码必须是 2")
        XCTAssertEqual(PlanRunnerCLI.badInputExitCode, 1, "输入坏了的退出码必须是 1")

        for arguments in [[], ["--vectors"], ["--out"], ["--vectors", "a"], ["--out", "b"]] {
            switch PlanRunnerCLI.parse(arguments: arguments) {
            case .usageError:
                break
            case .run:
                XCTFail("参数 \(arguments) 应当判成用法错")
            }
        }
    }

    /// 参数齐了 → 正常调用（**不许**把参数顺序写死）。
    func testCompleteArgumentsAreAccepted() {
        switch PlanRunnerCLI.parse(arguments: ["--vectors", "/tmp/v.json", "--out", "/tmp/o.jsonl"]) {
        case .usageError:
            XCTFail("参数齐了却判成用法错")
        case .run(let vectorsPath, let outPath):
            XCTAssertEqual(vectorsPath, "/tmp/v.json")
            XCTAssertEqual(outPath, "/tmp/o.jsonl")
        }
    }

    // MARK: - 内部

    /// 一条 entry 的 **规范化** 字段名（与 `plan-vectors.ts` 同形）。
    private static let entryFieldNames = [
        "sdk_id",
        "adapter_id",
        "priority",
        "trigger",
        "requires_consent",
        "requires_login",
        "on_main_thread",
        "timeout_ms",
        "condition_timeout_ms",
        "on_condition_timeout",
        "deps_mask",
        "enabled",
    ]

    /// 冻结向量文件里的一条（解码后的向量 + 它自己的 `expect`）。
    private struct FrozenVector {
        let plan: PlanVector
        let expect: RoJSONValue
    }

    /// 现场读 `golden/plan/vectors.json`（**不复制一份** → 契约漂移时测试会红）。
    private func loadFrozenVectors() throws -> [FrozenVector] {
        let url = try XCTUnwrap(
            FrozenVectorLocator.url(),
            FrozenVectorLocator.describeMiss()
        )
        let text = try String(contentsOf: url, encoding: .utf8)
        let root = try RoJSONParser.parse(text)
        let items = try XCTUnwrap(root["vectors"]?.arrayValue, "向量文件里没有 vectors 数组")

        // ⚠️ 向量本体交给 **runner 自己的读取器** 解析 ——
        // 这样测的确实是「runner 读文件 → 解码」这条路径，而不是另一条解析路径。
        let plans = try PlanRunner.loadVectors(text: text)
        XCTAssertEqual(plans.count, items.count, "两条读取路径给出的向量条数不一样")

        var vectors: [FrozenVector] = []
        vectors.reserveCapacity(items.count)
        for (index, element) in items.enumerated() {
            let id = try XCTUnwrap(element["id"]?.stringValue, "向量缺少 id")
            let expect = try XCTUnwrap(element["expect"], "向量 \(id) 缺少 expect")
            vectors.append(FrozenVector(plan: plans[index], expect: expect))
        }
        return vectors
    }

    /// 向量文件里「整份拒绝」的向量条数（**从文件算** → 不写死计数）。
    private func rejectedVectorCount(_ vectors: [FrozenVector]) -> Int {
        vectors.filter { $0.expect["kind"]?.stringValue == "rejected" }.count
    }

    /// 报告 → `{向量 id: result}`。
    private func parseResults(_ report: String) throws -> [String: RoJSONValue] {
        var results: [String: RoJSONValue] = [:]
        for line in report.split(separator: "\n", omittingEmptySubsequences: true) {
            let object = try RoJSONParser.parse(String(line))
            let id = try XCTUnwrap(object["id"]?.stringValue, "报告里有一行没有 id")
            let result = try XCTUnwrap(object["result"], "向量 \(id) 的报告行里没有 result")
            results[id] = result
        }
        return results
    }

    private func readU32(_ bytes: [UInt8], at offset: Int) -> UInt32 {
        guard offset >= 0, offset + 4 <= bytes.count else { return 0 }
        return UInt32(bytes[offset])
            | (UInt32(bytes[offset + 1]) << 8)
            | (UInt32(bytes[offset + 2]) << 16)
            | (UInt32(bytes[offset + 3]) << 24)
    }

    private func hex(_ bytes: [UInt8]) -> String {
        bytes.map { String(format: "%02x", $0) }.joined()
    }
}

/// 定位仓库里的 **冻结 plan 向量** 文件（`golden/plan/vectors.json`）。
///
/// 与 `RoCoreHostTests` 里的同名工具 **同思路**（按候选列表逐个试）——
/// 但它是那个文件里的 `private` 工具，**跨 target 不可见**。
private enum FrozenVectorLocator {

    /// 仓库根目录（由本文件的位置推导：`core/swift/Tests/<target>/`）。
    private static var repoRoot: URL {
        URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()   // <target> 目录
            .deletingLastPathComponent()   // Tests
            .deletingLastPathComponent()   // swift
            .deletingLastPathComponent()   // core
            .deletingLastPathComponent()   // 仓库根
    }

    private static var candidates: [URL] {
        let cwd = URL(fileURLWithPath: FileManager.default.currentDirectoryPath)
        return [
            repoRoot.appendingPathComponent("golden").appendingPathComponent("plan").appendingPathComponent("vectors.json"),
            cwd.appendingPathComponent("golden").appendingPathComponent("plan").appendingPathComponent("vectors.json"),
            cwd.deletingLastPathComponent()
                .appendingPathComponent("golden").appendingPathComponent("plan").appendingPathComponent("vectors.json"),
        ]
    }

    static func url() -> URL? {
        candidates.first { FileManager.default.fileExists(atPath: $0.path) }
    }

    static func describeMiss() -> String {
        "找不到冻结向量文件 golden/plan/vectors.json，试过："
            + candidates.map(\.path).joined(separator: " | ")
    }
}
