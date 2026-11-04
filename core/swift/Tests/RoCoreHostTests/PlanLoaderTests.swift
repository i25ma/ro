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
        dynamicOverrideCountOverride: UInt32? = nil,
        staticLenOverride: UInt32? = nil,
        dynamicOffsetOverride: UInt32? = nil,
        dynamicLenOverride: UInt32? = nil,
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
        dynamicSegment += u32Bytes(dynamicOverrideCountOverride ?? UInt32(dynamicOverrides.count))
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
        header += u32Bytes(staticLenOverride ?? UInt32(staticSegment.count))
        header += u32Bytes(dynamicOffsetOverride ?? UInt32(96 + staticSegment.count))
        header += u32Bytes(dynamicLenOverride ?? UInt32(dynamicSegment.count))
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

    /// 断言「加载失败，且失败原因是指定的那一条分支」。
    private func assertRejected(
        _ data: Data,
        _ expected: PlanLoadError,
        file: StaticString = #filePath,
        line: UInt = #line
    ) {
        XCTAssertThrowsError(try PlanLoader.load(data: data), file: file, line: line) { error in
            guard let planError = error as? PlanLoadError else {
                return XCTFail("期望 PlanLoadError，实际是 \(error)", file: file, line: line)
            }
            XCTAssertEqual(planError, expected, file: file, line: line)
            XCTAssertFalse(planError.reason.isEmpty, "拒绝理由不能为空", file: file, line: line)
        }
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

    /// 断言「加载失败，且失败落在指定的那一条分支上」。
    private func assertRejectedBranch(
        _ data: Data,
        _ branchId: String,
        file: StaticString = #filePath,
        line: UInt = #line
    ) {
        XCTAssertThrowsError(try PlanLoader.load(data: data), file: file, line: line) { error in
            guard let planError = error as? PlanLoadError else {
                return XCTFail("期望 PlanLoadError，实际是 \(error)", file: file, line: line)
            }
            XCTAssertEqual(planError.branchId, branchId, file: file, line: line)
        }
    }

    // MARK: - 拒绝分支（逐条；与 `golden/plan/vectors.json` 同口径）

    /// 拒绝分支的 **逐条**用例。
    ///
    /// > ⚠️ **分支数不写死**：契约分支的镜像在 `PlanLoaderVectorTests` 里
    /// > （与 `tools/gen_plan_vectors.py` 的 `REJECTION_BRANCHES` 同序同字）→
    /// > 那边保证「每一条分支都被向量覆盖过」。
    /// > 本节补的是「解码器行为」这一层（一条分支一个专属 case + 确切取值）。

    /// `static_len` < 40（装不下静态段头）→ **专属**分支。
    func testRejectsStaticLenTooSmall() {
        let data = makePlanBin(staticLenOverride: 36)
        assertRejected(data, .staticLenTooSmall(36))
    }

    /// 静态段越界（文件比 header 声称的短）→ **专属**分支。
    func testRejectsStaticSegmentOverflow() {
        // header 96 + 静态段 84 + 动态段头 4 = 184 字节；声明 92 → 96 + 92 = 188 > 184。
        let data = makePlanBin(staticLenOverride: 92)
        assertRejected(data, .staticSegmentOverflow(expected: 188, actual: 184))
    }

    /// `dynamic_offset` 不等于 `96 + static_len` → **专属**分支（不再与别的分支共用）。
    func testRejectsBadDynamicOffset() {
        let data = makePlanBin(dynamicOffsetOverride: 100)
        assertRejected(data, .badDynamicOffset(expected: 180, actual: 100))
    }

    /// 动态段越界（文件比 header 声称的短）→ **专属**分支。
    func testRejectsDynamicSegmentOverflow() {
        let data = makePlanBin(
            entries: [EntrySpec()],
            dynamicOverrides: [(sdkId: 0, fieldMask: 0b0001, trigger: 2, priority: 0, enabled: 0, conditionTimeoutMs: 0)],
            dynamicLenOverride: 32
        )
        // 动态段起点 180，声明 32 → 212；文件只有 96 + 84 + 28 = 208 字节。
        assertRejected(data, .dynamicSegmentOverflow(expected: 212, actual: 208))
    }

    /// `static_len` 与 `entry_count` 不自洽 → **专属**分支。
    func testRejectsStaticLenMismatch() {
        let data = makePlanBin(entries: [EntrySpec()], entryCountOverride: 2)
        assertRejected(data, .staticLenMismatch(expected: 40 + 44 * 2, actual: 84))
    }

    /// `consent_mode` 不在枚举里 → **专属**分支。
    func testRejectsInvalidConsentMode() {
        let data = makePlanBin(consentMode: 3)
        assertRejected(data, .invalidConsentMode(3))
    }

    /// `sdk_id` 越界（掩码宽度是 32）→ **专属**分支。
    func testRejectsSdkIdOutOfRange() {
        let data = makePlanBin(entries: [EntrySpec(sdkId: 32)])
        assertRejected(data, .sdkIdOutOfRange(32))
    }

    /// `adapter_id` 越界 → **专属**分支。
    func testRejectsAdapterIdOutOfRange() {
        let data = makePlanBin(entries: [EntrySpec(adapterId: 32)])
        assertRejected(data, .adapterIdOutOfRange(32))
    }

    /// `trigger` 不在枚举里 → **专属**分支。
    func testRejectsInvalidTrigger() {
        let data = makePlanBin(entries: [EntrySpec(trigger: 4)])
        assertRejected(data, .invalidTrigger(4))
    }

    /// `requires_mask` 含未知位（bit3）→ **专属**分支。
    func testRejectsUnknownRequiresMaskBits() {
        let data = makePlanBin(entries: [EntrySpec(requiresMask: 0b1000)])
        assertRejected(data, .unknownRequiresMaskBits(0b1000))
    }

    /// `on_condition_timeout` 不在枚举里 → **专属**分支。
    func testRejectsInvalidConditionTimeout() {
        let data = makePlanBin(entries: [EntrySpec(onConditionTimeout: 2)])
        assertRejected(data, .invalidConditionTimeout(2))
    }

    /// 动态段长度 > 0 但 < 4（装不下 `override_count`）→ **专属**分支。
    func testRejectsDynamicSegmentTooShort() {
        let data = makePlanBin(dynamicLenOverride: 2)
        assertRejected(data, .dynamicSegmentTooShort(2))
    }

    /// `dynamic_len` 与 `override_count` 不自洽 → **专属**分支。
    func testRejectsDynamicLenMismatch() {
        let data = makePlanBin(
            entries: [EntrySpec()],
            dynamicOverrides: [(sdkId: 0, fieldMask: 0b0001, trigger: 2, priority: 0, enabled: 0, conditionTimeoutMs: 0)],
            dynamicOverrideCountOverride: 2
        )
        assertRejected(data, .dynamicLenMismatch(expected: 4 + 24 * 2, actual: 28))
    }

    /// 动态段覆盖了不存在的 `sdk_id` → **整份拒绝**（Kotlin / TypeScript 同口径）。
    ///
    /// ⚠️ 旧实现是「静默忽略并计数」→ 半份计划比没有计划更危险。
    func testRejectsDynamicOverrideForUnknownSdk() {
        let data = makePlanBin(
            entries: [EntrySpec(sdkId: 0)],
            dynamicOverrides: [(sdkId: 7, fieldMask: 0b0001, trigger: 2, priority: 0, enabled: 0, conditionTimeoutMs: 0)]
        )
        assertRejected(data, .dynamicOverrideUnknownSdk(7))
    }

    // MARK: - 取值域这一族（spec §3.3）

    /// `consent_timeout_ms` 超过毫秒上界（静态段头 slot 2）→ **专属**分支。
    func testRejectsConsentTimeoutMsOutOfRange() {
        let data = makePlanBin(consentTimeoutMs: PlanLoader.msMax + 1)
        assertRejected(data, .consentTimeoutMsOutOfRange(PlanLoader.msMax + 1))
    }

    /// `budget_init_ms` 超过毫秒上界（静态段头 slot 7）→ **专属**分支。
    func testRejectsInitBudgetMsOutOfRange() {
        let data = makePlanBin(budgetInitMs: PlanLoader.msMax + 1)
        assertRejected(data, .initBudgetMsOutOfRange(PlanLoader.msMax + 1))
    }

    /// entry 的 `priority` 不在 `[0, 999]`（entry slot 2）→ **专属**分支。
    func testRejectsPriorityOutOfRange() {
        let data = makePlanBin(entries: [EntrySpec(priority: PlanLoader.priorityMax + 1)])
        assertRejected(data, .priorityOutOfRange(PlanLoader.priorityMax + 1))
    }

    /// entry 的 `timeout_ms` 超过毫秒上界（entry slot 6）→ **专属**分支。
    func testRejectsTimeoutMsOutOfRange() {
        let data = makePlanBin(entries: [EntrySpec(timeoutMs: PlanLoader.msMax + 1)])
        assertRejected(data, .timeoutMsOutOfRange(PlanLoader.msMax + 1))
    }

    /// entry 的 `condition_timeout_ms` 超过毫秒上界（entry slot 7）→ **专属**分支。
    func testRejectsConditionTimeoutMsOutOfRange() {
        let data = makePlanBin(entries: [EntrySpec(conditionTimeoutMs: PlanLoader.msMax + 1)])
        assertRejected(data, .conditionTimeoutMsOutOfRange(PlanLoader.msMax + 1))
    }

    /// 动态段覆盖的 `priority` 不在 `[0, 999]`（**field_mask bit1 置位**）→ **专属**分支。
    func testRejectsOverridePriorityOutOfRange() {
        let data = makePlanBin(
            entries: [EntrySpec(sdkId: 0)],
            dynamicOverrides: [
                (sdkId: 0, fieldMask: 0b0010, trigger: 0, priority: PlanLoader.priorityMax + 1, enabled: 0, conditionTimeoutMs: 0),
            ]
        )
        assertRejected(data, .overridePriorityOutOfRange(PlanLoader.priorityMax + 1))
    }

    /// 动态段覆盖的 `condition_timeout_ms` 超过毫秒上界（**field_mask bit3 置位**）→ **专属**分支。
    func testRejectsOverrideConditionTimeoutMsOutOfRange() {
        let data = makePlanBin(
            entries: [EntrySpec(sdkId: 0)],
            dynamicOverrides: [
                (sdkId: 0, fieldMask: 0b1000, trigger: 0, priority: 0, enabled: 0, conditionTimeoutMs: PlanLoader.msMax + 1),
            ]
        )
        assertRejected(data, .overrideConditionTimeoutMsOutOfRange(PlanLoader.msMax + 1))
    }

    /// ⚠️ **mask 门控**（spec §3.3.3）：动态段里 **未置位** 的槽位放越界值 → **不判**。
    ///
    /// 未置位的槽位 **不生效**（端上根本不会读它）→ 判它的取值域
    /// 会凭空造出一条「拒绝」分支（与服务端口径也不一致）。
    func testUnmaskedDynamicOverrideSlotsAreNotRangeChecked() throws {
        let data = makePlanBin(
            entries: [EntrySpec(sdkId: 0)],
            dynamicOverrides: [
                (sdkId: 0, fieldMask: 0b0001, trigger: 2, priority: UInt32.max, enabled: 0, conditionTimeoutMs: UInt32.max),
            ]
        )
        // field_mask 只有 bit0（trigger）置位 → priority / condition_timeout_ms 不生效 → 放行。
        XCTAssertNoThrow(try PlanLoader.load(data: data))
    }

    /// **上界本身仍然合法**（闭区间）→ 放行。
    ///
    /// ⚠️ 只配「越界就拒绝」的向量的话，把上界写成 `998` 或 `2^31-2` 也会全绿
    /// → **上界本身从没被验过**。
    func testRangeUpperBoundsAreStillAccepted() throws {
        let data = makePlanBin(
            entries: [EntrySpec(priority: PlanLoader.priorityMax, timeoutMs: PlanLoader.msMax, conditionTimeoutMs: PlanLoader.msMax)],
            consentTimeoutMs: PlanLoader.msMax,
            budgetInitMs: PlanLoader.msMax
        )
        XCTAssertNoThrow(try PlanLoader.load(data: data))
    }

    /// 不进 ABI 的三个槽位 **不判** 取值域（spec §3.3.4）。
    ///
    /// ⚠️ 判了也没有判定方（没有消费方的东西，判它的取值域只会凭空造出一条
    /// 「拒绝」分支）。
    func testBudgetSlotsOutsideTheAbiAreNotRangeChecked() throws {
        let data = makePlanBin(
            budgetColdStartP95Ms: UInt32.max,
            budgetSizeKb: UInt32.max,
            budgetInitTimeoutMs: UInt32.max
        )
        XCTAssertNoThrow(try PlanLoader.load(data: data))
    }

    /// `entry_count` 的口径 = **解析出的条目数**（Kotlin / TypeScript 同口径）。
    func testEntryCountIsTheParsedEntryCount() throws {
        let data = makePlanBin(entries: [EntrySpec(sdkId: 0), EntrySpec(sdkId: 1), EntrySpec(sdkId: 2)])
        let loaded = try PlanLoader.load(data: data)
        XCTAssertEqual(loaded.plan.entryCount, 3)
        XCTAssertEqual(loaded.plan.entryCount, UInt32(loaded.plan.entries.count))
    }

    // MARK: - 绝不崩溃（spec §2.1）

    /// 截断输入 → **抛 `PlanLoadError`**，绝不崩溃。
    ///
    /// ⚠️ 数组切片越界在 Swift 里是 **precondition failure**（直接 trap），
    /// 所以这条用例是「解码器不会崩」的机械证据。
    func testTruncatedInputsThrowInsteadOfCrashing() {
        let data = makePlanBin(entries: [EntrySpec(), EntrySpec(sdkId: 1)])
        let bytes = [UInt8](data)
        for length in 0...bytes.count {
            let truncated = Data(bytes[0..<length])
            do {
                _ = try PlanLoader.load(data: truncated)
            } catch let error as PlanLoadError {
                XCTAssertFalse(error.branchId.isEmpty, "拒绝理由必须可识别（截断到 \(length) 字节）")
            } catch {
                XCTFail("截断到 \(length) 字节时抛出了非 PlanLoadError 的错误：\(error)")
            }
        }
    }

    /// 极端段长（u32 上限）→ 抛错，**绝不**因为算术溢出而 trap。
    func testExtremeSegmentLengthsThrowInsteadOfTrapping() {
        // 合法文件是 96 + 84 + 4 = 184 字节；声明更大的 static_len → 静态段越界。
        for staticLen in [UInt32.max, UInt32.max - 1, 1 << 31, 100, 200] {
            let data = makePlanBin(staticLenOverride: staticLen)
            assertRejectedBranch(data, "static_segment_overflow")
        }
    }

    /// 动态段长度极端 → 抛错，**绝不** trap。
    func testExtremeDynamicLengthsThrowInsteadOfTrapping() {
        // 声明得比文件还长 → 动态段越界。
        for dynamicLen in [UInt32.max, 1 << 31, 100] {
            let data = makePlanBin(dynamicLenOverride: dynamicLen)
            assertRejectedBranch(data, "dynamic_segment_overflow")
        }
        // 声明 > 0 但 < 4 → 装不下 override_count。
        for dynamicLen in [UInt32(1), 2, 3] {
            let data = makePlanBin(dynamicLenOverride: dynamicLen)
            assertRejectedBranch(data, "dynamic_too_short")
        }
        // 声明恰好 4 → 合法（override_count = 0）→ 必须能加载。
        let legal = makePlanBin(dynamicLenOverride: 4)
        XCTAssertNoThrow(try PlanLoader.load(data: legal))
    }
}

