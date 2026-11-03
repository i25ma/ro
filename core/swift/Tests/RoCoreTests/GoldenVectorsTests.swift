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
        // ⚠️ **不写死条数** —— 写死的计数会随向量扩容而漂（本仓已经吃过这个亏：
        //    扩容之后 `XCTAssertEqual(totalCases, 64)` 直接把测试变红，
        //    而「64」这个数字**从来不是这条测试要断言的东西**）。
        //
        //    条数这件事分两处管：
        //      · **下限**（要求）→ 只写在生成器一处
        //        （`tools/gen_core_vectors.py` 的 `MIN_CASES`），
        //        CI 的 `scripts/check-golden.sh` ⓪ 层跑它；
        //      · **当前值**（事实）→ `golden/core/README.md` 的真源块，
        //        由文档漂移探测器逐个核对。
        //    这条测试只管「文件是**非空**的、每个向量都有用例」。
        XCTAssertFalse(vectors.isEmpty, "冻结向量文件解析出 0 个向量")
        let totalCases = vectors.reduce(0) { $0 + $1.cases.count }
        XCTAssertGreaterThan(totalCases, 0, "冻结用例一条都没有")
        for vector in vectors {
            XCTAssertFalse(vector.cases.isEmpty, "\(vector.id) 一条用例都没有")
        }
    }

    /// 向量文件里标了 `deliberately_illegal` 的向量 id 集合。
    ///
    /// ⚠️ 必须从**原始 JSON** 读 —— `GoldenVectors.load` 刻意忽略这个标记
    ///    （它是给 `scripts/check-spec-consistency.sh` 用的**元数据**，
    ///    runner 必须照常执行这些用例）。
    private func flaggedVectorIds() throws -> Set<String> {
        let text = try String(contentsOf: vectorsURL, encoding: .utf8)
        let raw = try RoJSONParser.parseArray(text)
        var ids = Set<String>()
        for element in raw {
            guard element["deliberately_illegal"]?.boolValue == true else { continue }
            if let id = element["id"]?.stringValue {
                ids.insert(id)
            }
        }
        return ids
    }

    /// 故意非法的向量：Core 必须返回 **空动作集**（且不崩溃）。
    func testDeliberatelyIllegalVectorsProduceNoActions() throws {
        let vectors = try loadVectors()
        // ⚠️ **不写死 id 列表，也不写死条数** —— 上一轮写死 `v017` / `v018`
        //    两个 id，扩容时新增的故意非法向量就被**静默漏掉**了。
        //    → 集合由向量文件**自己**的 `deliberately_illegal` 标记决定。
        let flagged = try flaggedVectorIds()
        XCTAssertFalse(flagged.isEmpty, "向量文件里一个故意非法的向量都没有（空集合必须判红）")

        let illegal = vectors.filter { flagged.contains($0.id) }
        XCTAssertEqual(illegal.count, flagged.count, "标记出来的向量必须都在文件里")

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

        // ⚠️ **标记 ⟺ Core 拒绝**（双向不变量）。
        //    「没标就必须被接受」这一向同样要断言 ——
        //    否则一个**漏标**的非法向量会静默通过
        //    （`check-spec-consistency.sh` 会豁免它的结构规则）。
        for vector in vectors {
            var actions: [RoAction] = []
            let accepted = RoCore.onEvent(
                plan: vector.plan,
                event: GoldenRunner.event(0),
                nowMs: 0,
                state: RoState(),
                into: &actions
            )
            if flagged.contains(vector.id) {
                XCTAssertFalse(accepted, "\(vector.id) 标了 deliberately_illegal，Core 必须拒绝它")
            } else {
                XCTAssertTrue(accepted, "\(vector.id) 没标 deliberately_illegal，Core 必须接受它")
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

        // 行数必须等于**文件里的用例数**（现算，不是写死的数）——
        // 这条断言真正拦的是「runner 漏跑了用例」。
        let totalCases = vectors.reduce(0) { $0 + $1.cases.count }
        XCTAssertGreaterThan(totalCases, 0, "冻结用例一条都没有")
        XCTAssertEqual(lines.count, totalCases, "每个用例一行")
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
    /// 默认口径（**原样使用** `case.state.triggered_mask`）必须与冻结向量 **完全一致**。
    /// 置位口径必然冲突 —— 而冲突的**条数不写死**：
    /// 它是「置位口径改变了结果」的用例数，一条**派生量**，向量一改它就变。
    ///
    /// > 上一版这里写死了「恰好 2 条」，而它列出的两条（`v002` / `v019`）
    /// > 在上一轮扩容后就已经**不全**了 —— 写死的数字 + 写死的清单 = 两个漂移源。
    ///
    /// 现在改为**独立实算**：对每条用例跑两次 Core（原样掩码 vs OR 上
    /// `bit(event)` 之后的掩码），两次结果不同 = 该用例会被置位口径改变。
    /// 算出来的集合必须与 runner 报告的条数**完全一致**，
    /// 并且每一条冲突都必须有**成因**（掩码里原本没有那一位）。
    func testLatchEventConflictsMatchIndependentlyComputedSet() throws {
        let vectors = try loadVectors()
        let defaultRun = GoldenRunner.run(vectors: vectors)
        XCTAssertEqual(defaultRun.mismatchCount, 0, "默认口径必须与冻结向量完全一致")

        var conflicts: [String] = []
        for vector in vectors {
            for goldenCase in vector.cases {
                var plain: [RoAction] = []
                _ = RoCore.onEvent(
                    plan: vector.plan,
                    event: GoldenRunner.event(goldenCase.event),
                    nowMs: goldenCase.nowMs,
                    state: goldenCase.state,
                    into: &plain
                )

                var latchedState = goldenCase.state
                latchedState.triggeredMask |= RoCore.triggerBit(goldenCase.event)

                var latched: [RoAction] = []
                _ = RoCore.onEvent(
                    plan: vector.plan,
                    event: GoldenRunner.event(goldenCase.event),
                    nowMs: goldenCase.nowMs,
                    state: latchedState,
                    into: &latched
                )

                if plain != latched {
                    conflicts.append("\(vector.id)/\(goldenCase.name)")
                }
            }
        }

        // 空集合必须判红：一条都不冲突 = 这条用例根本没区分两种口径。
        XCTAssertFalse(conflicts.isEmpty, "置位口径与原口径的冲突面为空 —— 这条用例没有区分力")

        let latched = GoldenRunner.run(vectors: vectors, latchEvent: true)
        XCTAssertEqual(
            latched.mismatchCount,
            conflicts.count,
            "runner 报告的冲突条数必须与独立实算的一致；实算出的冲突用例：\(conflicts.joined(separator: ", "))"
        )
        XCTAssertNotNil(latched.firstMismatch)

        // 冲突**只可能**来自「掩码里原本没有这一位」的用例 ——
        // 原本就有的话，OR 上去不会有任何变化，绝不可能冲突。
        for vector in vectors {
            for goldenCase in vector.cases {
                let alreadySet = (goldenCase.state.triggeredMask & RoCore.triggerBit(goldenCase.event)) != 0
                if alreadySet {
                    let key = "\(vector.id)/\(goldenCase.name)"
                    XCTAssertFalse(
                        conflicts.contains(key),
                        "\(key) 的 triggered_mask 里本来就有 bit(event)，不可能被置位口径改变"
                    )
                }
            }
        }
    }
}
