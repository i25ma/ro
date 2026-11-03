import XCTest
import RoCoreKit
import RoCoreHost
import RoDigest

/// `plan.bin` 的 **严格** 解码测试（`spec/plan-layout.md`）。
final class PlanLoaderTests: XCTestCase {

    // MARK: - 构造 plan.bin 的辅助

    private struct EntrySpec {
        var sdkId: UInt32 = 0
        var adapterId: UInt32 = 0
        var priority: UInt32 = 100
        var trigger: UInt32 = 1
        var requiresMask: UInt32 = 0
        var onMainThread: UInt32 = 0
        var timeoutMs: UInt32 = 200
        var conditionTimeoutMs: UInt32 = 0
        var onConditionTimeout: UInt32 = 0
        var depsMask: UInt32 = 0
        var flags: UInt32 = 1
    }

    private func u32Bytes(_ value: UInt32) -> [UInt8] {
        [
            UInt8(value & 0xFF),
            UInt8((value >> 8) & 0xFF),
            UInt8((value >> 16) & 0xFF),
            UInt8((value >> 24) & 0xFF),
        ]
    }

    private func u16Bytes(_ value: UInt16) -> [UInt8] {
        [UInt8(value & 0xFF), UInt8((value >> 8) & 0xFF)]
    }

    private func makePlanBin(
        entries: [EntrySpec] = [EntrySpec()],
        entryCountOverride: UInt32? = nil,
        formatVersion: UInt16 = 1,
        coreAbiVersion: UInt16 = 3,
        consentMode: UInt32 = 0,
        consentTimeoutMs: UInt32 = 800,
        onTimeoutDeny: UInt32 = 1,
        budgetInitMs: UInt32 = 350,
        budgetColdStartP95Ms: UInt32 = 1200,
        budgetSizeKb: UInt32 = 120,
        budgetInitTimeoutMs: UInt32 = 300,
        dynamicOverrides: [(sdkId: UInt32, fieldMask: UInt32, trigger: UInt32, priority: UInt32, enabled: UInt32, conditionTimeoutMs: UInt32)] = [],
        corruptStaticHash: Bool = false,
        magic: [UInt8] = [0x52, 0x4F, 0x50, 0x4C]
    ) -> Data {
        // ── 静态段 ──
        var staticSegment: [UInt8] = []
        staticSegment += u32Bytes(entryCountOverride ?? UInt32(entries.count))
        staticSegment += u32Bytes(consentMode)
        staticSegment += u32Bytes(consentTimeoutMs)
        staticSegment += u32Bytes(onTimeoutDeny)
        staticSegment += u32Bytes(0)   // on_deny
        staticSegment += u32Bytes(0)   // on_revoke
        staticSegment += u32Bytes(budgetColdStartP95Ms)
        staticSegment += u32Bytes(budgetInitMs)
        staticSegment += u32Bytes(budgetSizeKb)
        staticSegment += u32Bytes(budgetInitTimeoutMs)

        for entry in entries {
            staticSegment += u32Bytes(entry.sdkId)
            staticSegment += u32Bytes(entry.adapterId)
            staticSegment += u32Bytes(entry.priority)
            staticSegment += u32Bytes(entry.trigger)
            staticSegment += u32Bytes(entry.requiresMask)
            staticSegment += u32Bytes(entry.onMainThread)
            staticSegment += u32Bytes(entry.timeoutMs)
            staticSegment += u32Bytes(entry.conditionTimeoutMs)
            staticSegment += u32Bytes(entry.onConditionTimeout)
            staticSegment += u32Bytes(entry.depsMask)
            staticSegment += u32Bytes(entry.flags)
        }

        // ── 动态段 ──
        var dynamicSegment: [UInt8] = []
        dynamicSegment += u32Bytes(UInt32(dynamicOverrides.count))
        for override in dynamicOverrides {
            dynamicSegment += u32Bytes(override.sdkId)
            dynamicSegment += u32Bytes(override.fieldMask)
            dynamicSegment += u32Bytes(override.trigger)
            dynamicSegment += u32Bytes(override.priority)
            dynamicSegment += u32Bytes(override.enabled)
            dynamicSegment += u32Bytes(override.conditionTimeoutMs)
        }

        // ── header ──
        var header: [UInt8] = []
        header += magic
        header += u16Bytes(formatVersion)
        header += u16Bytes(coreAbiVersion)
        header += u32Bytes(0)                                   // flags
        header += u32Bytes(96)                                  // static_offset
        header += u32Bytes(UInt32(staticSegment.count))         // static_len
        header += u32Bytes(UInt32(96 + staticSegment.count))    // dynamic_offset
        header += u32Bytes(UInt32(dynamicSegment.count))        // dynamic_len
        header += [UInt8](repeating: 0xAB, count: 16)            // plan_id
        var hash = Sha256.hash(staticSegment)
        if corruptStaticHash { hash[0] = hash[0] ^ 0xFF }
        header += hash                                          // static_hash
        header += [UInt8](repeating: 0, count: 20)               // reserved

        XCTAssertEqual(header.count, 96, "header 必须是 96 字节")

        var bytes = header
        bytes += staticSegment
        bytes += dynamicSegment
        return Data(bytes)
    }

    // MARK: - 正常解码

    func testDecodesAValidPlan() throws {
        let data = makePlanBin(entries: [
            EntrySpec(sdkId: 0, adapterId: 1, priority: 10, trigger: 0, requiresMask: 0b1),
            EntrySpec(sdkId: 1, adapterId: 3, priority: 20, trigger: 1, depsMask: 0b1),
        ])
        let loaded = try PlanLoader.load(data: data)

        XCTAssertEqual(loaded.plan.entryCount, 2)
        XCTAssertEqual(loaded.plan.entries.count, 2)
        XCTAssertEqual(loaded.adapterIds, [1, 3])
        XCTAssertEqual(loaded.plan.entries[0].sdkId, 0)
        XCTAssertEqual(loaded.plan.entries[0].requiresConsent, 1, "requires_mask bit0 → requires_consent")
        XCTAssertEqual(loaded.plan.entries[0].requiresLogin, 0)
        XCTAssertEqual(loaded.plan.entries[1].depsMask, 0b1)
        XCTAssertEqual(loaded.plan.entries[1].enabled, 1, "flags bit0 → enabled")
        XCTAssertEqual(loaded.plan.initBudgetMs, 350)
        XCTAssertEqual(loaded.budgets.coldStartP95Ms, 1200)
        XCTAssertEqual(loaded.budgets.sizeKb, 120)
        XCTAssertEqual(loaded.planId.count, 16)
        XCTAssertFalse(loaded.dynamicSegmentApplied)
    }

    func testDecodesRequiresLoginFromRequiresMaskBit1() throws {
        let data = makePlanBin(entries: [EntrySpec(requiresMask: 0b10)])
        let loaded = try PlanLoader.load(data: data)
        XCTAssertEqual(loaded.plan.entries[0].requiresLogin, 1)
        XCTAssertEqual(loaded.plan.entries[0].requiresConsent, 0)
    }

    func testDecodesEmptyPlan() throws {
        let data = makePlanBin(entries: [])
        let loaded = try PlanLoader.load(data: data)
        XCTAssertEqual(loaded.plan.entryCount, 0)
        XCTAssertTrue(loaded.plan.entries.isEmpty)
    }

    // MARK: - 动态段

    func testDynamicSegmentOverridesAllowedFields() throws {
        let data = makePlanBin(
            entries: [EntrySpec(sdkId: 0, priority: 100, trigger: 1)],
            dynamicOverrides: [
                (sdkId: 0, fieldMask: 0b0001, trigger: 2, priority: 0, enabled: 0, conditionTimeoutMs: 0),
                (sdkId: 0, fieldMask: 0b0010, trigger: 0, priority: 55, enabled: 0, conditionTimeoutMs: 0),
                (sdkId: 0, fieldMask: 0b0100, trigger: 0, priority: 0, enabled: 0, conditionTimeoutMs: 0),
                (sdkId: 0, fieldMask: 0b1000, trigger: 0, priority: 0, enabled: 0, conditionTimeoutMs: 999),
            ]
        )
        let loaded = try PlanLoader.load(data: data)
        XCTAssertTrue(loaded.dynamicSegmentApplied)
        XCTAssertEqual(loaded.plan.entries[0].trigger, 2)
        XCTAssertEqual(loaded.plan.entries[0].priority, 55)
        XCTAssertEqual(loaded.plan.entries[0].enabled, 0)
        XCTAssertEqual(loaded.plan.entries[0].conditionTimeoutMs, 999)
    }

    /// 动态段试图覆盖 **静态段** 的字段 → **整段拒绝**（spec §4.3）。
    func testDynamicSegmentCannotOverrideForbiddenFields() {
        let data = makePlanBin(
            entries: [EntrySpec(sdkId: 0)],
            dynamicOverrides: [
                (sdkId: 0, fieldMask: 0b1_0000, trigger: 0, priority: 0, enabled: 0, conditionTimeoutMs: 0),
            ]
        )
        XCTAssertThrowsError(try PlanLoader.load(data: data)) { error in
            guard let planError = error as? PlanLoadError else {
                return XCTFail("期望 PlanLoadError，实际是 \(error)")
            }
            switch planError {
            case .forbiddenDynamicOverride(let mask):
                XCTAssertEqual(mask, 0b1_0000)
            default:
                XCTFail("期望 forbiddenDynamicOverride，实际是 \(planError)")
            }
        }
    }

    // MARK: - fail-safe

    func testRejectsBadMagic() {
        let data = makePlanBin(magic: [0x58, 0x58, 0x58, 0x58])
        XCTAssertThrowsError(try PlanLoader.load(data: data)) { error in
            XCTAssertEqual(error as? PlanLoadError, .badMagic)
        }
    }

    func testRejectsUnsupportedFormatVersion() {
        let data = makePlanBin(formatVersion: 2)
        XCTAssertThrowsError(try PlanLoader.load(data: data)) { error in
            XCTAssertEqual(error as? PlanLoadError, .unsupportedFormatVersion(2))
        }
    }

    func testRejectsUnsupportedCoreAbiVersion() {
        let data = makePlanBin(coreAbiVersion: 2)
        XCTAssertThrowsError(try PlanLoader.load(data: data)) { error in
            XCTAssertEqual(error as? PlanLoadError, .unsupportedCoreAbiVersion(2))
        }
    }

    func testRejectsCorruptedStaticHash() {
        let data = makePlanBin(corruptStaticHash: true)
        XCTAssertThrowsError(try PlanLoader.load(data: data)) { error in
            XCTAssertEqual(error as? PlanLoadError, .staticHashMismatch)
        }
    }

    func testRejectsTruncatedFile() {
        let data = makePlanBin()
        let truncated = data.prefix(40)
        XCTAssertThrowsError(try PlanLoader.load(data: Data(truncated))) { error in
            guard let planError = error as? PlanLoadError else {
                return XCTFail("期望 PlanLoadError，实际是 \(error)")
            }
            switch planError {
            case .fileTooShort:
                break
            default:
                XCTFail("期望 fileTooShort，实际是 \(planError)")
            }
        }
    }

    func testRejectsEntryCountAbove32() {
        let data = makePlanBin(entries: [EntrySpec()], entryCountOverride: 99)
        XCTAssertThrowsError(try PlanLoader.load(data: data)) { error in
            XCTAssertEqual(error as? PlanLoadError, .entryCountOutOfRange(99))
        }
    }

    /// 段长度与声明不一致 → 拒绝（**绝不部分加载**）。
    func testRejectsInconsistentSegmentLength() throws {
        var data = makePlanBin()
        // 把 static_len 改成比实际大 4 字节 → 校验和不匹配。
        var bytes = [UInt8](data)
        let inflated = UInt32(bytes.count) - 96 + 4
        bytes[16] = UInt8(inflated & 0xFF)
        bytes[17] = UInt8((inflated >> 8) & 0xFF)
        bytes[18] = UInt8((inflated >> 16) & 0xFF)
        bytes[19] = UInt8((inflated >> 24) & 0xFF)
        data = Data(bytes)
        XCTAssertThrowsError(try PlanLoader.load(data: data))
    }

    /// 解码出来的计划必须能直接喂给 Core（字段语义对齐）。
    func testDecodedPlanIsUsableByTheCore() throws {
        let data = makePlanBin(entries: [
            EntrySpec(sdkId: 0, trigger: 1, requiresMask: 0b1),
        ])
        let loaded = try PlanLoader.load(data: data)
        var actions: [RoAction] = []
        let state = RoState(consentState: RoConsentState.denied.rawValue, triggeredMask: 0b0010)
        let ok = RoCore.onEvent(
            plan: loaded.plan,
            event: .firstFrame,
            nowMs: 0,
            state: state,
            into: &actions
        )
        XCTAssertTrue(ok)
        XCTAssertEqual(actions.count, 1)
        XCTAssertEqual(actions[0].action, RoActionType.skipSdk.rawValue)
        XCTAssertEqual(actions[0].reason, RoReason.consentDenied.rawValue)
    }
}
