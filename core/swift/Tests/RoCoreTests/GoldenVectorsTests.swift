import XCTest
import RoCoreKit
import RoGoldenSupport

/// **冻结向量** 的回归测试：Swift Core 必须逐条复现 `golden/core/vectors.json`。
///
/// 这是跨端行为契约的 **唯一** 判据（core-abi.md §6）。
/// 同样的向量在 Kotlin / Swift / TS 三端必须产出 **逐字节相同** 的动作序列。
final class GoldenVectorsTests: XCTestCase {

    /// 仓库根目录（由 `#filePath` 定位，**不依赖工作目录**）。
    private var repositoryRoot: URL {
        URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()   // RoCoreTests
            .deletingLastPathComponent()   // Tests
            .deletingLastPathComponent()   // swift
            .deletingLastPathComponent()   // core
            .deletingLastPathComponent()   // <repo root>
    }

    private var vectorsURL: URL {
        repositoryRoot.appendingPathComponent("golden").appendingPathComponent("core").appendingPathComponent("vectors.json")
    }

    private func loadVectors() throws -> [GoldenVector] {
        try GoldenVectors.load(contentsOf: vectorsURL)
    }

    // MARK: - 行为

    func testEveryFrozenCaseIsReproduced() throws {
        let vectors = try loadVectors()
        var totalCases = 0
        var failures: [String] = []

        for vector in vectors {
            for goldenCase in vector.cases {
                totalCases += 1
                var actions: [RoAction] = []
                RoCore.onEvent(
                    plan: vector.plan,
                    event: GoldenRunner.event(goldenCase.event),
                    nowMs: goldenCase.nowMs,
                    state: goldenCase.state,
                    into: &actions
                )
                if actions != goldenCase.expect {
                    failures.append(
                        "\(vector.id)/\(goldenCase.name)\n"
                            + "  expected: \(GoldenFormatter.triples(goldenCase.expect))\n"
                            + "  actual  : \(GoldenFormatter.triples(actions))"
                    )
                }
            }
        }

        XCTAssertTrue(
            failures.isEmpty,
            "有 \(failures.count)/\(totalCases) 条用例与冻结向量不符：\n" + failures.joined(separator: "\n")
        )
    }

    func testFrozenVectorShape() throws {
        let vectors = try loadVectors()
        XCTAssertEqual(vectors.count, 26, "冻结向量应为 26 个")
        let totalCases = vectors.reduce(0) { $0 + $1.cases.count }
        XCTAssertEqual(totalCases, 64, "冻结用例应为 64 条")
    }

    /// 故意非法的向量：Core 必须返回 **空动作集**（且不崩溃）。
    func testDeliberatelyIllegalVectorsProduceNoActions() throws {
        let vectors = try loadVectors()
        let illegal = vectors.filter { $0.id == "v017_illegal_entry_count" || $0.id == "v018_too_many_entries" }
        XCTAssertEqual(illegal.count, 2, "应当有两个故意非法的向量")
        for vector in illegal {
            XCTAssertFalse(vector.cases.isEmpty, "\(vector.id) 必须至少有一条用例")
            for goldenCase in vector.cases {
                var actions: [RoAction] = []
                let ok = RoCore.onEvent(
                    plan: vector.plan,
                    event: GoldenRunner.event(goldenCase.event),
                    nowMs: goldenCase.nowMs,
                    state: goldenCase.state,
                    into: &actions
                )
                XCTAssertFalse(ok, "\(vector.id)/\(goldenCase.name) 必须被判定为非法输入")
                XCTAssertTrue(actions.isEmpty, "\(vector.id)/\(goldenCase.name) 必须产出空动作集")
            }
        }
    }

    /// `plan.entry_count` 必须 **原样取自 JSON**：
    /// `v017_illegal_entry_count` 的 `entry_count = 99` 而 `entries` 只有 1 条，
    /// Core 正是靠它判定非法输入。**若用 `entries.count` 代替，这条用例会静默失效。**
    func testEntryCountComesFromJsonNotFromEntriesCount() throws {
        let vectors = try loadVectors()
        guard let vector = vectors.first(where: { $0.id == "v017_illegal_entry_count" }) else {
            return XCTFail("找不到 v017_illegal_entry_count")
        }
        XCTAssertEqual(vector.plan.entryCount, 99, "entry_count 必须原样透传 JSON 的值")
        XCTAssertEqual(vector.plan.entries.count, 1, "该向量故意让 entry_count 与 entries.count 不一致")
        XCTAssertFalse(RoCore.isLegal(vector.plan), "entry_count = 99 必须被判为非法")
    }

    // MARK: - runner 输出格式（跨端逐字节比对的契约）

    func testRunnerOutputMatchesTheContractFormat() throws {
        let vectors = try loadVectors()
        let result = GoldenRunner.run(vectors: vectors)
        XCTAssertEqual(result.mismatchCount, 0, result.firstMismatch ?? "")

        var lines = result.output.split(separator: "\n", omittingEmptySubsequences: false).map(String.init)
        // 末尾的换行符会产生一个空串，去掉它。
        if lines.last == "" { lines.removeLast() }

        XCTAssertEqual(lines.count, 64, "每个用例一行")
        XCTAssertTrue(result.output.hasSuffix("\n"), "文件末尾必须保留最后一个换行符")

        for line in lines {
            XCTAssertFalse(line.hasSuffix(" "), "行尾不得留空格：\(line)")
            // ⚠️ **用最后一个冒号**分开「用例名」与「动作」——
            // 用例名里 **可能含冒号**（例如
            // `v019_.../logged out -> pending (a logout must not skip it either: the user may log in later)`），
            // 而动作部分（`a,s,r | a,s,r`）**永远不含冒号**。
            //
            // 契约（scripts/GOLDEN-RUNNER-CONTRACT.md）只要求「冒号后是动作」，
            // **没有**要求「整行只有一个冒号」——所以这里不能按「恰好一个冒号」断言。
            guard let colonIndex = line.lastIndex(of: ":") else {
                XCTFail("每行必须有一个冒号：\(line)")
                continue
            }
            let body = String(line[line.index(after: colonIndex)...])
            if !body.isEmpty {
                for triple in body.split(separator: "|") {
                    let fields = triple.split(separator: ",").map { $0.trimmingCharacters(in: .whitespaces) }
                    XCTAssertEqual(fields.count, 3, "每个动作必须是 action,sdk_id,reason：\(triple)")
                    for field in fields {
                        XCTAssertNotNil(UInt32(field), "字段值必须是数值：\(field)")
                    }
                }
            }
        }
    }

    /// 契约 §4 给出的示例行必须逐字节一致。
    func testRunnerOutputReproducesTheContractExamples() throws {
        let vectors = try loadVectors()
        let result = GoldenRunner.run(vectors: vectors)
        let lines = result.output.split(separator: "\n").map(String.init)
        XCTAssertEqual(lines[0], "v001_consent_gate/consent granted -> init appsflyer: 1,0,8")
        XCTAssertEqual(lines[1], "v001_consent_gate/consent denied -> skip with reason consent_denied: 2,0,1")
    }

    /// 无动作的行：冒号后为空，**行尾不留空格**。
    func testEmptyActionLineHasNoTrailingSpace() throws {
        let vectors = try loadVectors()
        let result = GoldenRunner.run(vectors: vectors)
        let emptyLines = result.output
            .split(separator: "\n")
            .map(String.init)
            .filter { $0.hasSuffix(":") }
        XCTAssertFalse(emptyLines.isEmpty, "应当存在无动作的用例")
        for line in emptyLines {
            XCTAssertTrue(line.hasSuffix(":"), "无动作的行必须以冒号结尾且没有尾随空格：\(line)")
        }
    }

    /// `--latch-event`（契约 §3 步骤 2 的字面口径）会与冻结向量冲突。
    ///
    /// 默认口径（**原样使用** `case.state.triggered_mask`）必须与冻结向量 **完全一致**；
    /// 置位口径必然冲突，且冲突的用例 **恰好是 2 条**——它们故意用
    /// `triggered_mask = 0` 表达「这个 trigger 还没到」：
    ///
    /// - `v002_first_frame_and_idle/firstFrame before firstFrame trigger latched -> nothing yet`
    /// - `v019_trigger_latch/before the first frame -> pending`
    ///
    /// > 注：Kotlin runner 的注释里写的是「3 条」，实测是 **2 条**
    /// > （`v026_three_dimensions/nothing satisfied -> sdk 0 is skipped (consent unknown), sdk 1 waits for login, sdk 2 waits for its dependency` 的冻结 expect
    /// > 是 `[{skip,0,2}]`——同意门闩先于 trigger 判定，置不置位都产出同一条 skip）。
    /// > 这只影响注释，不影响行为：两端都用「原样使用」的口径。
    func testLatchEventFlagConflictsWithExactlyTwoFrozenCases() throws {
        let vectors = try loadVectors()
        let defaultRun = GoldenRunner.run(vectors: vectors)
        XCTAssertEqual(defaultRun.mismatchCount, 0, "默认口径必须与冻结向量完全一致")

        let latched = GoldenRunner.run(vectors: vectors, latchEvent: true)
        XCTAssertEqual(
            latched.mismatchCount, 2,
            "置位口径必须恰好与 2 条冻结用例冲突（它们故意表达「trigger 还没到」）"
        )
        XCTAssertNotNil(latched.firstMismatch)
    }
}
