import XCTest
import Foundation
import RoCoreKit
import RoCoreHost
import RoDigest
import RoGoldenSupport

/// `plan.bin` 解码器与 **冻结向量**（`golden/plan/vectors.json`）的 **逐条对齐**。
///
/// 向量文件里的 **每一条** 向量都要对上：
/// - 「加载成功」→ 逐字段与 `expect.plan` 相等；
/// - 「整份拒绝」→ 整份拒绝，且 **分支** 与 **理由关键词** 都要对得上。
///
/// 每一条拒绝分支 **都至少有一条向量**
/// （`tools/gen_plan_vectors.py` 的 `REJECTION_BRANCHES`；分支总数见
/// `golden/plan/README.md` 的**真源块** —— 本文件不复述那个数字）。
///
/// > ⚠️ **为什么必须读同一份文件**：向量文件是 **唯一契约**。
/// > 把 base64 抄进测试里 → 契约漂移时测试仍然绿 → 白测。
/// > 所以这里 **现场读** `golden/plan/vectors.json`。
///
/// > ⚠️ **向量条数一律不写死**：写死的计数必然漂移（向量文件一改就红，
/// > 而且红得没有信息量）→ 条数要么 **从文件算出来**，要么 **由契约分支集合** 推导。
final class PlanLoaderVectorTests: XCTestCase {

    // MARK: - 契约

    /// 契约里的每一条拒绝分支（与 `tools/gen_plan_vectors.py` 的 `REJECTION_BRANCHES` 同序同字）。
    ///
    /// > ⚠️ **顺序也是契约**：校验顺序决定「哪一条分支先命中」→
    /// > 同一条畸形输入命中哪条分支，决定端上给出的拒绝理由。
    private static let contractBranches = [
        "too_short",
        "magic",
        "format_version",
        "core_abi_version",
        "static_offset",
        "static_len_too_small",
        "static_segment_overflow",
        "dynamic_offset",
        "dynamic_segment_overflow",
        "static_hash",
        "entry_count",
        "static_len_mismatch",
        "consent_mode",
        "consent_timeout_ms_range",
        "init_budget_ms_range",
        "sdk_id",
        "adapter_id",
        "priority_range",
        "trigger",
        "requires_mask",
        "timeout_ms_range",
        "condition_timeout_ms_range",
        "on_condition_timeout",
        "deps_mask_range",
        "dynamic_too_short",
        "dynamic_len_mismatch",
        "field_mask",
        "dynamic_unknown_sdk",
        "override_priority_range",
        "override_condition_timeout_ms_range",
    ]

    /// 冻结向量里的一条。
    private struct PlanVector {
        let id: String
        let planBytes: [UInt8]
        let expect: RoJSONValue
    }

    // MARK: - 用例

    /// 「加载成功」向量 → 逐字段与 `expect` 相等。
    func testEveryLoadedVectorLoadsExactlyAsExpected() throws {
        let vectors = try loadVectors()
        let loaded = vectors.filter { $0.expect["kind"]?.stringValue == "loaded" }
        let rejected = vectors.filter { $0.expect["kind"]?.stringValue == "rejected" }
        // ⚠️ **条数不写死**（写死的计数必然漂移）→ 只钉「两类向量把文件分完了」。
        XCTAssertEqual(
            loaded.count + rejected.count,
            vectors.count,
            "每条向量的 kind 只能是 loaded 或 rejected"
        )
        XCTAssertFalse(loaded.isEmpty, "向量文件里应当有「加载成功」向量")

        for vector in loaded {
            let expected = try XCTUnwrap(vector.expect["plan"], "\(vector.id)：缺少 expect.plan")
            let result = try PlanLoader.load(data: Data(vector.planBytes))

            XCTAssertEqual(UInt64(result.plan.entryCount), expected["entry_count"]?.uintValue ?? 0, "\(vector.id)：entry_count")
            XCTAssertEqual(UInt64(result.plan.consentMode), expected["consent_mode"]?.uintValue ?? 0, "\(vector.id)：consent_mode")
            XCTAssertEqual(UInt64(result.plan.consentTimeoutMs), expected["consent_timeout_ms"]?.uintValue ?? 0, "\(vector.id)：consent_timeout_ms")
            XCTAssertEqual(UInt64(result.plan.onTimeoutDeny), expected["on_timeout_deny"]?.uintValue ?? 0, "\(vector.id)：on_timeout_deny")
            XCTAssertEqual(UInt64(result.plan.initBudgetMs), expected["init_budget_ms"]?.uintValue ?? 0, "\(vector.id)：init_budget_ms")

            let expectedEntries = expected["entries"]?.arrayValue ?? []
            XCTAssertEqual(result.plan.entries.count, expectedEntries.count, "\(vector.id)：entries 条数")
            for (index, entry) in result.plan.entries.enumerated() where index < expectedEntries.count {
                let e = expectedEntries[index]
                XCTAssertEqual(UInt64(entry.sdkId), e["sdk_id"]?.uintValue ?? 0, "\(vector.id)：entry[\(index)].sdk_id")
                XCTAssertEqual(UInt64(entry.priority), e["priority"]?.uintValue ?? 0, "\(vector.id)：entry[\(index)].priority")
                XCTAssertEqual(UInt64(entry.trigger), e["trigger"]?.uintValue ?? 0, "\(vector.id)：entry[\(index)].trigger")
                XCTAssertEqual(UInt64(entry.requiresConsent), e["requires_consent"]?.uintValue ?? 0, "\(vector.id)：entry[\(index)].requires_consent")
                XCTAssertEqual(UInt64(entry.requiresLogin), e["requires_login"]?.uintValue ?? 0, "\(vector.id)：entry[\(index)].requires_login")
                XCTAssertEqual(UInt64(entry.onMainThread), e["on_main_thread"]?.uintValue ?? 0, "\(vector.id)：entry[\(index)].on_main_thread")
                XCTAssertEqual(UInt64(entry.timeoutMs), e["timeout_ms"]?.uintValue ?? 0, "\(vector.id)：entry[\(index)].timeout_ms")
                XCTAssertEqual(UInt64(entry.conditionTimeoutMs), e["condition_timeout_ms"]?.uintValue ?? 0, "\(vector.id)：entry[\(index)].condition_timeout_ms")
                XCTAssertEqual(UInt64(entry.onConditionTimeout), e["on_condition_timeout"]?.uintValue ?? 0, "\(vector.id)：entry[\(index)].on_condition_timeout")
                XCTAssertEqual(UInt64(entry.depsMask), e["deps_mask"]?.uintValue ?? 0, "\(vector.id)：entry[\(index)].deps_mask")
                XCTAssertEqual(UInt64(entry.enabled), e["enabled"]?.uintValue ?? 0, "\(vector.id)：entry[\(index)].enabled")
            }

            let expectedAdapterIds = (vector.expect["adapter_ids"]?.arrayValue ?? []).map { $0.uintValue ?? 0 }
            XCTAssertEqual(result.adapterIds.map { UInt64($0) }, expectedAdapterIds, "\(vector.id)：adapter_ids")

            XCTAssertEqual(hex(result.planId), vector.expect["plan_id"]?.stringValue, "\(vector.id)：plan_id")
            // static_hash：**独立重算一遍**（不信任解码器自己的结论）。
            XCTAssertEqual(hex(Sha256.hash(staticSegment(of: vector.planBytes))), vector.expect["static_hash"]?.stringValue, "\(vector.id)：static_hash")
        }
    }

    /// 「整份拒绝」向量 → 拒绝，且 **分支** 与 **理由关键词** 都要对得上。
    func testEveryRejectedVectorIsRejectedWithItsContractBranch() throws {
        let vectors = try loadVectors()
        let rejected = vectors.filter { $0.expect["kind"]?.stringValue == "rejected" }
        // ⚠️ **条数不写死**（写死的计数必然漂移）→ 从 **向量文件** 算：
        // 「整份拒绝」的向量条数 == 它覆盖的 **不同分支数**，
        // 而那个分支集合必须 **恰好** 等于契约分支集合。
        let branchesInFile = Set(rejected.compactMap { $0.expect["branch"]?.stringValue })
        XCTAssertEqual(
            rejected.count,
            branchesInFile.count,
            "每条拒绝分支应当恰好有一条向量（向量条数与它覆盖的分支数不相等）"
        )
        XCTAssertEqual(
            branchesInFile,
            Set(Self.contractBranches),
            "向量文件里的拒绝分支集合与契约集合不相等"
        )

        for vector in rejected {
            let branch = try XCTUnwrap(vector.expect["branch"]?.stringValue, "\(vector.id)：缺少 expect.branch")
            let keyword = try XCTUnwrap(vector.expect["reason_contains"]?.stringValue, "\(vector.id)：缺少 expect.reason_contains")
            do {
                _ = try PlanLoader.load(data: Data(vector.planBytes))
                XCTFail("\(vector.id)：期望整份拒绝（分支「\(branch)」），实际加载成功")
            } catch let error as PlanLoadError {
                XCTAssertEqual(error.branchId, branch, "\(vector.id)：拒绝分支对不上")
                XCTAssertTrue(
                    error.reason.contains(keyword),
                    "\(vector.id)：拒绝理由「\(error.reason)」不含关键词「\(keyword)」"
                )
            } catch {
                XCTFail("\(vector.id)：抛出了非 PlanLoadError 的错误：\(error)")
            }
        }
    }

    /// 契约里的每一条拒绝分支 **都被覆盖过**，且覆盖到的分支集合 **恰好** 等于契约集合。
    func testEveryContractRejectionBranchIsCovered() throws {
        let vectors = try loadVectors()
        var covered: Set<String> = []
        for vector in vectors where vector.expect["kind"]?.stringValue == "rejected" {
            do {
                _ = try PlanLoader.load(data: Data(vector.planBytes))
            } catch let error as PlanLoadError {
                covered.insert(error.branchId)
            } catch {
                XCTFail("\(vector.id)：抛出了非 PlanLoadError 的错误：\(error)")
            }
        }
        XCTAssertEqual(covered.count, Self.contractBranches.count, "实际覆盖到的拒绝分支数不对")
        for branch in Self.contractBranches {
            XCTAssertTrue(covered.contains(branch), "拒绝分支「\(branch)」没有被任何向量覆盖")
        }
        XCTAssertEqual(Set(Self.contractBranches), covered, "覆盖到的分支集合与契约集合不相等")
    }

    /// 每个错误 case 都有 **唯一** 的分支标识与非空的拒绝理由。
    ///
    /// ⚠️ case 清单是 **穷举** 的：新增/删除 case 时这条用例会红 → 逼着同步更新。
    func testEveryErrorCaseHasAUniqueBranchIdAndNonEmptyReason() {
        let cases: [PlanLoadError] = [
            .fileTooShort(expected: 96, actual: 0),
            .badMagic,
            .unsupportedFormatVersion(2),
            .unsupportedCoreAbiVersion(2),
            .badStaticOffset(100),
            .badSegmentLayout,
            .staticHashMismatch,
            .entryCountOutOfRange(33),
            .forbiddenDynamicOverride(16),
            .staticLenTooSmall(36),
            .staticSegmentOverflow(expected: 184, actual: 180),
            .badDynamicOffset(expected: 180, actual: 100),
            .dynamicSegmentOverflow(expected: 212, actual: 208),
            .staticLenMismatch(expected: 128, actual: 84),
            .invalidConsentMode(3),
            .sdkIdOutOfRange(32),
            .adapterIdOutOfRange(32),
            .invalidTrigger(4),
            .unknownRequiresMaskBits(8),
            .invalidConditionTimeout(2),
            .dynamicSegmentTooShort(2),
            .dynamicLenMismatch(expected: 52, actual: 28),
            .dynamicOverrideUnknownSdk(7),
            .consentTimeoutMsOutOfRange(2_147_483_648),
            .initBudgetMsOutOfRange(2_147_483_648),
            .priorityOutOfRange(1000),
            .timeoutMsOutOfRange(2_147_483_648),
            .conditionTimeoutMsOutOfRange(2_147_483_648),
            .depsMaskOutOfRange(2_147_483_648),
            .overridePriorityOutOfRange(1000),
            .overrideConditionTimeoutMsOutOfRange(2_147_483_648),
        ]
        // ⚠️ **条数不写死**：= 契约分支数（每条分支一个专属 case）
        // **+ 1**（`badSegmentLayout` —— 已退役的历史 case，没有契约分支，
        // 保留它只是为了编译期兼容）→ 契约一改，这里当场报红。
        XCTAssertEqual(cases.count, Self.contractBranches.count + 1, "错误 case 的数量变了 —— 记得同步这份清单")

        let ids = cases.map { $0.branchId }
        XCTAssertEqual(Set(ids).count, ids.count, "两个 case 用了同一个 branchId")
        for error in cases {
            XCTAssertFalse(error.reason.isEmpty, "\(error.branchId)：拒绝理由不能为空")
            XCTAssertTrue(
                error.reason.hasPrefix(error.branchId),
                "\(error.branchId)：拒绝理由必须以分支标识开头（实际「\(error.reason)」）"
            )
        }
        for branch in Self.contractBranches {
            XCTAssertTrue(ids.contains(branch), "契约分支「\(branch)」没有对应的错误 case")
        }
    }

    // MARK: - 内部

    private func loadVectors() throws -> [PlanVector] {
        let relativePath = "plan/vectors.json"
        let url = try XCTUnwrap(
            PlanVectorLocator.url(relativePath),
            PlanVectorLocator.describeMiss(relativePath)
        )
        let text = try String(contentsOf: url, encoding: .utf8)
        let root = try RoJSONParser.parse(text)
        let items = try XCTUnwrap(root["vectors"]?.arrayValue, "向量文件里没有 vectors 数组")

        var vectors: [PlanVector] = []
        vectors.reserveCapacity(items.count)
        for element in items {
            let id = try XCTUnwrap(element["id"]?.stringValue, "向量缺少 id")
            let b64 = try XCTUnwrap(element["plan_b64"]?.stringValue, "向量 \(id) 缺少 plan_b64")
            let data = try XCTUnwrap(Data(base64Encoded: b64), "向量 \(id) 的 plan_b64 不是合法 base64")
            let expect = try XCTUnwrap(element["expect"], "向量 \(id) 缺少 expect")
            vectors.append(PlanVector(id: id, planBytes: [UInt8](data), expect: expect))
        }
        return vectors
    }

    /// 静态段字节（独立于解码器再算一遍 hash）。
    private func staticSegment(of bytes: [UInt8]) -> [UInt8] {
        let offset = Int(readU32(bytes, at: 12))
        let length = Int(readU32(bytes, at: 16))
        guard offset >= 0, length >= 0, offset + length <= bytes.count else { return [] }
        return Array(bytes[offset..<(offset + length)])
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

/// 定位仓库里的 **冻结向量** 文件（`golden/plan/vectors.json`）。
///
/// 与 `Tests/RoTelemetryTests/GoldenVectorLocator.swift` **同思路**：
/// 按候选列表逐个试，一个都找不到时 **把试过的路径全列出来**——
/// 让「路径写错」和「数据缺失」在报错里就能分开。
private enum PlanVectorLocator {

    /// 仓库根目录（由本文件的位置推导：`core/swift/Tests/<target>/`）。
    private static var repoRoot: URL {
        URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()   // <target> 目录
            .deletingLastPathComponent()   // Tests
            .deletingLastPathComponent()   // swift
            .deletingLastPathComponent()   // core
            .deletingLastPathComponent()   // 仓库根
    }

    /// `golden/` 下的相对路径的全部候选位置。
    private static func candidates(_ relativePath: String) -> [URL] {
        let cwd = URL(fileURLWithPath: FileManager.default.currentDirectoryPath)
        return [
            repoRoot.appendingPathComponent("golden").appendingPathComponent(relativePath),
            repoRoot
                .appendingPathComponent("core")
                .appendingPathComponent("golden")
                .appendingPathComponent(relativePath),
            repoRoot
                .appendingPathComponent("core")
                .appendingPathComponent("swift")
                .appendingPathComponent("golden")
                .appendingPathComponent(relativePath),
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
