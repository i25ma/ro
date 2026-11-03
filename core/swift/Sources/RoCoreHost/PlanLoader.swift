import Foundation
import RoCoreKit
import RoDigest

/// `plan.bin` 的解码错误（`spec/plan-layout.md` §2.1）。
///
/// **端上加载规则是 fail-safe 的**：任何一种错误都意味着 **整个 plan 被拒绝**，
/// 宿主据此降级为「全部手动初始化」，**绝不允许崩溃，也绝不允许部分加载**。
public enum PlanLoadError: Error, Equatable {
    /// 文件短于 header（96 字节）。
    case fileTooShort(expected: Int, actual: Int)
    /// magic 不是 `"ROPL"`。
    case badMagic
    /// `format_version` 不受支持（端上行为：拒绝整个 plan → fail-safe 降级）。
    case unsupportedFormatVersion(UInt16)
    /// `core_abi_version` 不受支持（端上行为：拒绝整个 plan → fail-safe 降级）。
    case unsupportedCoreAbiVersion(UInt16)
    /// `static_offset` 不是 96。
    case badStaticOffset(UInt32)
    /// 段的长度 / 偏移自相矛盾，或段没有正好被读完。
    case badSegmentLayout
    /// 静态段的 sha256 与 header 里的 `static_hash` 不一致。
    case staticHashMismatch
    /// `entry_count` 超过 32。
    case entryCountOutOfRange(UInt32)
    /// 动态段的 `field_mask` 里出现了不允许覆盖的位。
    case forbiddenDynamicOverride(UInt32)
}

/// 一次成功解码的结果。
public struct LoadedPlan {

    /// 逻辑计划（entries 顺序 = 拓扑序）。
    public let plan: RoPlan

    /// 与 `plan.entries` **同序**的 `adapter_id`（逻辑结构里没有这个字段，
    /// 物理编码里有——见 `spec/plan-layout.md` §5）。
    public let adapterIds: [UInt32]

    /// `plan_id`（16 字节原始值）。
    public let planId: [UInt8]

    /// 预算（物理段比逻辑结构多 4 个 u32）。
    public let budgets: PlanBudgets

    /// 动态段里 **真的有 override 生效**了吗。
    ///
    /// ⚠️ **不是「动态段存在」**：段存在但 `override_count == 0`，
    /// 与「动态段缺省」（`dynamic_len == 0`）在语义上 **完全等价** ——
    /// 都按静态段正常工作（`spec/plan-layout.md` §4.3「动态段可缺省」）。
    /// 把两者混为一谈，会让「这份计划带了云端热更」这个判断说谎。
    public let dynamicSegmentApplied: Bool

    /// 动态段里指向未知 sdk_id、因此被忽略的 override 条数。
    public let ignoredOverrideCount: Int

    /// 预算（`spec/plan-layout.md` §3.1 的段头后 4 个 u32）。
    public struct PlanBudgets: Equatable {
        /// 冷启动 p95 预算（毫秒）。
        public let coldStartP95Ms: UInt32
        /// init 总预算（毫秒）——对应逻辑结构的 `init_budget_ms`。
        public let initMs: UInt32
        /// 包体预算（KB）。
        public let sizeKb: UInt32
        /// 单次 init 超时（毫秒）。
        public let initTimeoutMs: UInt32

        public init(coldStartP95Ms: UInt32, initMs: UInt32, sizeKb: UInt32, initTimeoutMs: UInt32) {
            self.coldStartP95Ms = coldStartP95Ms
            self.initMs = initMs
            self.sizeKb = sizeKb
            self.initTimeoutMs = initTimeoutMs
        }
    }
}

/// `plan.bin` 的 **严格** 解码器（`spec/plan-layout.md`）。
///
/// ## 两条总原则（spec §1）
///
/// 1. **统一小端**；
/// 2. **HEADER 定长定偏移，段用紧凑 u32 流**——段里 **不使用 C struct 内存布局**。
///
/// > ⚠️ 因此这里 **绝不** `unsafeBitCast` 一个 C 结构体：
/// > 段是紧凑的 u32 流，按字节偏移读是唯一正确的做法。
/// > 读入的 `Data` 会先转成 `[UInt8]`——这样偏移量是 **绝对的**，
/// > 不会踩到 `Data` 切片保留原始索引的坑。
public enum PlanLoader {

    /// header 长度（字节）。
    public static let headerSize = 96

    /// 文件 magic：`"ROPL"`。
    public static let magic: [UInt8] = [0x52, 0x4F, 0x50, 0x4C]

    /// 支持的 `format_version`（plan.bin 物理格式版本）。
    public static let supportedFormatVersion: UInt16 = 1

    /// 支持的 `core_abi_version`（Core 逻辑契约版本）。
    public static let supportedCoreAbiVersion: UInt16 = 3

    /// entries 条数上限。
    public static let maxEntries = 32

    /// 动态段允许覆盖的字段位（bit0=trigger bit1=priority bit2=enabled bit3=condition_timeout_ms）。
    public static let dynamicAllowedFieldMask: UInt32 = 0b1111

    /// 解码一份 plan。
    ///
    /// - Throws: 任何结构性问题都 **抛错**（绝不部分加载）。
    public static func load(data: Data) throws -> LoadedPlan {
        let bytes = [UInt8](data)

        guard bytes.count >= headerSize else {
            throw PlanLoadError.fileTooShort(expected: headerSize, actual: bytes.count)
        }

        // ── header ────────────────────────────────────────────────────────────
        guard Array(bytes[0..<4]) == magic else { throw PlanLoadError.badMagic }

        let formatVersion = try readU16(bytes, at: 4)
        guard formatVersion == supportedFormatVersion else {
            throw PlanLoadError.unsupportedFormatVersion(formatVersion)
        }

        let coreAbiVersion = try readU16(bytes, at: 6)
        guard coreAbiVersion == supportedCoreAbiVersion else {
            throw PlanLoadError.unsupportedCoreAbiVersion(coreAbiVersion)
        }

        let staticOffset = try readU32(bytes, at: 12)
        guard staticOffset == UInt32(headerSize) else {
            throw PlanLoadError.badStaticOffset(staticOffset)
        }

        let staticLen = Int(try readU32(bytes, at: 16))
        let dynamicOffset = Int(try readU32(bytes, at: 20))
        let dynamicLen = Int(try readU32(bytes, at: 24))

        guard dynamicOffset == Int(staticOffset) + staticLen else {
            throw PlanLoadError.badSegmentLayout
        }
        guard bytes.count >= dynamicOffset + dynamicLen else {
            throw PlanLoadError.fileTooShort(expected: dynamicOffset + dynamicLen, actual: bytes.count)
        }

        let planId = Array(bytes[28..<44])
        let staticHash = Array(bytes[44..<76])

        // ── 静态段的完整性校验（spec §2.1 规则 2）────────────────────────────
        let staticBytes = Array(bytes[Int(staticOffset)..<(Int(staticOffset) + staticLen)])
        guard Sha256.hash(staticBytes) == staticHash else {
            throw PlanLoadError.staticHashMismatch
        }

        // ── 静态段 ────────────────────────────────────────────────────────────
        var cursor = ByteCursor(bytes: bytes, offset: Int(staticOffset))

        let entryCount = try cursor.readU32()
        guard entryCount <= UInt32(maxEntries) else {
            throw PlanLoadError.entryCountOutOfRange(entryCount)
        }

        let consentMode = try cursor.readU32()
        let consentTimeoutMs = try cursor.readU32()
        let onTimeoutDeny = try cursor.readU32()
        let onDeny = try cursor.readU32()
        let onRevoke = try cursor.readU32()
        let budgetColdStartP95 = try cursor.readU32()
        let budgetInitMs = try cursor.readU32()
        let budgetSizeKb = try cursor.readU32()
        let budgetInitTimeoutMs = try cursor.readU32()

        var entries: [RoSdkEntry] = []
        var adapterIds: [UInt32] = []
        entries.reserveCapacity(Int(entryCount))
        adapterIds.reserveCapacity(Int(entryCount))

        for _ in 0..<Int(entryCount) {
            let sdkId = try cursor.readU32()
            let adapterId = try cursor.readU32()
            let priority = try cursor.readU32()
            let trigger = try cursor.readU32()
            let requiresMask = try cursor.readU32()
            let onMainThread = try cursor.readU32()
            let timeoutMs = try cursor.readU32()
            let conditionTimeoutMs = try cursor.readU32()
            let onConditionTimeout = try cursor.readU32()
            let depsMask = try cursor.readU32()
            let flags = try cursor.readU32()

            // 物理 → 逻辑的映射（spec §5）：
            //  - `requires_mask` bit0=consent bit1=login → 两个 0/1 字段；
            //  - `flags` bit0 → `enabled`。
            entries.append(
                RoSdkEntry(
                    sdkId: sdkId,
                    priority: priority,
                    trigger: trigger,
                    requiresConsent: requiresMask & 0b1,
                    requiresLogin: (requiresMask >> 1) & 0b1,
                    onMainThread: onMainThread,
                    timeoutMs: timeoutMs,
                    conditionTimeoutMs: conditionTimeoutMs,
                    onConditionTimeout: onConditionTimeout,
                    depsMask: depsMask,
                    enabled: flags & 0b1
                )
            )
            adapterIds.append(adapterId)
        }

        // 静态段必须被 **正好** 读完（严格解码：不多不少）。
        guard cursor.offset == Int(staticOffset) + staticLen else {
            throw PlanLoadError.badSegmentLayout
        }

        // ── 动态段（可缺省）──────────────────────────────────────────────────
        // `applied` = 动态段里 **至少有一条 override 真的改了字段**。
        //
        // ⚠️ **为什么不是「动态段存在」**：段存在但 `override_count == 0`，
        // 与「动态段缺省」（`dynamic_len == 0`）语义等价 —— 都按静态段正常工作
        // （`spec/plan-layout.md` §4.3「动态段可缺省」）。
        var applied = false
        var ignored = 0
        if dynamicLen > 0 {
            var dyn = ByteCursor(bytes: bytes, offset: dynamicOffset)
            let overrideCount = try dyn.readU32()

            for _ in 0..<Int(overrideCount) {
                let sdkId = try dyn.readU32()
                let fieldMask = try dyn.readU32()
                guard fieldMask & ~dynamicAllowedFieldMask == 0 else {
                    // 试图覆盖 trigger / priority / enabled / condition_timeout_ms
                    // 之外的字段 → **整段拒绝**（spec §4.3）。
                    throw PlanLoadError.forbiddenDynamicOverride(fieldMask)
                }
                let trigger = try dyn.readU32()
                let priority = try dyn.readU32()
                let enabled = try dyn.readU32()
                let conditionTimeoutMs = try dyn.readU32()

                guard let index = entries.firstIndex(where: { $0.sdkId == sdkId }) else {
                    // 指向未知 sdk_id 的 override：忽略（热更段可能比静态段新）。
                    ignored += 1
                    continue
                }
                // `field_mask` 里 **置位** 的字段才覆盖（spec §4.3）。
                // 没有任何字段被置位 → 这条 override **没有改任何东西** → 不算 applied。
                var changed = false
                if fieldMask & 0b0001 != 0 { entries[index].trigger = trigger; changed = true }
                if fieldMask & 0b0010 != 0 { entries[index].priority = priority; changed = true }
                if fieldMask & 0b0100 != 0 { entries[index].enabled = enabled & 0b1; changed = true }
                if fieldMask & 0b1000 != 0 { entries[index].conditionTimeoutMs = conditionTimeoutMs; changed = true }
                if changed { applied = true }
            }

            guard dyn.offset == dynamicOffset + dynamicLen else {
                throw PlanLoadError.badSegmentLayout
            }
        }

        let plan = RoPlan(
            entries: entries,
            // ⚠️ `entry_count` 原样取自静态段，**不** 用 `entries.count` 代替。
            entryCount: entryCount,
            consentMode: consentMode,
            consentTimeoutMs: consentTimeoutMs,
            onTimeoutDeny: onTimeoutDeny,
            initBudgetMs: budgetInitMs
        )

        return LoadedPlan(
            plan: plan,
            adapterIds: adapterIds,
            planId: planId,
            budgets: LoadedPlan.PlanBudgets(
                coldStartP95Ms: budgetColdStartP95,
                initMs: budgetInitMs,
                sizeKb: budgetSizeKb,
                initTimeoutMs: budgetInitTimeoutMs
            ),
            dynamicSegmentApplied: applied,
            ignoredOverrideCount: ignored
        )
    }

    /// 从文件读取并解码。
    public static func load(contentsOf url: URL) throws -> LoadedPlan {
        let data = try Data(contentsOf: url)
        return try load(data: data)
    }

    // MARK: - 内部

    /// 字节游标：按 **小端** 顺序读 u16 / u32。
    private struct ByteCursor {
        let bytes: [UInt8]
        var offset: Int

        mutating func readU32() throws -> UInt32 {
            guard offset >= 0, offset + 4 <= bytes.count else {
                throw PlanLoadError.fileTooShort(expected: offset + 4, actual: bytes.count)
            }
            let value = UInt32(bytes[offset])
                | (UInt32(bytes[offset + 1]) << 8)
                | (UInt32(bytes[offset + 2]) << 16)
                | (UInt32(bytes[offset + 3]) << 24)
            offset += 4
            return value
        }
    }

    private static func readU16(_ bytes: [UInt8], at offset: Int) throws -> UInt16 {
        guard offset >= 0, offset + 2 <= bytes.count else {
            throw PlanLoadError.fileTooShort(expected: offset + 2, actual: bytes.count)
        }
        return UInt16(bytes[offset]) | (UInt16(bytes[offset + 1]) << 8)
    }

    private static func readU32(_ bytes: [UInt8], at offset: Int) throws -> UInt32 {
        guard offset >= 0, offset + 4 <= bytes.count else {
            throw PlanLoadError.fileTooShort(expected: offset + 4, actual: bytes.count)
        }
        return UInt32(bytes[offset])
            | (UInt32(bytes[offset + 1]) << 8)
            | (UInt32(bytes[offset + 2]) << 16)
            | (UInt32(bytes[offset + 3]) << 24)
    }
}
