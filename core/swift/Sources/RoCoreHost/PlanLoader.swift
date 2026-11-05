import Foundation
import RoCoreKit
import RoDigest

/// `plan.bin` 的解码错误（`spec/plan-layout.md` §2.1）。
///
/// **端上加载规则是 fail-safe 的**：任何一种错误都意味着 **整个 plan 被拒绝**，
/// 宿主据此降级为「全部手动初始化」，**绝不允许崩溃，也绝不允许部分加载**。
///
/// ## 分支标识与拒绝理由（`golden/plan/vectors.json` 是唯一契约）
///
/// - `branchId`：**每条拒绝分支的稳定标识**，与向量里的 `expect.branch` **逐字相同**
///   （`tools/gen_plan_vectors.py` 的 `REJECTION_BRANCHES`；分支总数见
///   `golden/plan/README.md` 的**真源块** —— 本文件不复述那个数字）。
///   它是「端上的错误类型」↔「向量分支」之间 **唯一的锚点**。
/// - `reason`：**人类可读的拒绝理由**。文本本身不是契约，契约只是
///   「它含某个关键词」（关键词在向量的 `expect.reason_contains` 里）——
///   所以 `reason` 一律以 `branchId` 开头，后半段含向量要求的那个关键词。
///
/// 两者都由 **穷举 `switch`** 得出 → 以后新增 case 时编译器会强制补齐，
/// 「契约分支 ↔ case 一一对应」这条不变量 **不会漂**。
///
/// > ⚠️ **取值域那一族的理由关键词带「字段路径」前缀是故意的**
/// > （`entry.priority` 而不是 `priority`）：关键词是 **子串** 匹配 →
/// > 裸字段名会被同族字段 **顺带满足**（`timeout_ms` 是
/// > `condition_timeout_ms` 的子串；`priority` 是 `override.priority` 的子串）
/// > → **判错字段也会显示通过**。带上前缀后两条理由互不含对方的关键词。
///
/// > ⚠️ **既有的 9 个 case 一律不改名、不改签名**（避免破坏既有调用方），
/// > 但它们 **不再覆盖新分支**：新增的分支用 **专属 case**，
/// > 一个分支一个错误类型 → 端上给出的理由 **可唯一识别**。
public enum PlanLoadError: Error, Equatable {

    // MARK: - 既有的 9 个 case（名字 / 签名一律不动）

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
    ///
    /// ⚠️ **历史 case：现已不再产生** —— 它原来的两个用法
    /// （`dynamic_offset` 不对、段没被正好读完）都换成了 **专属 case**
    /// （`badDynamicOffset` / `staticLenMismatch` / `dynamicLenMismatch`）。
    /// 保留它只是为了 **不破坏既有调用方**（编译期兼容）。
    case badSegmentLayout
    /// 静态段的 sha256 与 header 里的 `static_hash` 不一致。
    case staticHashMismatch
    /// `entry_count` 超过 32。
    case entryCountOutOfRange(UInt32)
    /// 动态段的 `field_mask` 里出现了不允许覆盖的位。
    case forbiddenDynamicOverride(UInt32)

    // MARK: - 新增：每条拒绝分支一个专属 case

    /// `static_len` 小于静态段头长度（40 字节）—— 装不下段头。
    case staticLenTooSmall(UInt32)
    /// 静态段越界：文件比 header 声称的短。
    case staticSegmentOverflow(expected: Int, actual: Int)
    /// `dynamic_offset` 不等于 `96 + static_len`（段与段之间没有对齐填充）。
    case badDynamicOffset(expected: Int, actual: Int)
    /// 动态段越界：文件比 header 声称的短。
    case dynamicSegmentOverflow(expected: Int, actual: Int)
    /// `static_len` 与 `entry_count` 不自洽（`static_len != 40 + 44 * entry_count`）。
    case staticLenMismatch(expected: Int, actual: Int)
    /// `consent_mode` 不在枚举里（合法值 0...2）。
    case invalidConsentMode(UInt32)
    /// `sdk_id` 越界（合法值 0...31 —— 掩码宽度是 32）。
    case sdkIdOutOfRange(UInt32)
    /// `adapter_id` 越界（合法值 0...31）。
    case adapterIdOutOfRange(UInt32)
    /// `trigger` 不在枚举里（合法值 0...3）。
    case invalidTrigger(UInt32)
    /// `requires_mask` 含未知位（合法位只有 bit0 / bit1）。
    case unknownRequiresMaskBits(UInt32)
    /// `on_condition_timeout` 不在枚举里（合法值 0...1）。
    case invalidConditionTimeout(UInt32)
    /// 动态段长度 > 0 但 < 4（装不下 `override_count`）。
    case dynamicSegmentTooShort(UInt32)
    /// `dynamic_len` 与 `override_count` 不自洽（`dynamic_len != 4 + 24 * override_count`）。
    case dynamicLenMismatch(expected: Int, actual: Int)
    /// 动态段覆盖了计划里 **不存在** 的 `sdk_id` → **整份拒绝**（不再静默忽略）。
    case dynamicOverrideUnknownSdk(UInt32)

    // MARK: - 新增：取值域这一族（spec §3.3）

    /// `consent_timeout_ms` 超过毫秒上界（静态段头 slot 2）。
    case consentTimeoutMsOutOfRange(UInt32)
    /// `budget_init_ms` 超过毫秒上界（静态段头 slot 7）。
    case initBudgetMsOutOfRange(UInt32)
    /// entry 的 `priority` 不在 `[0, 999]`（entry slot 2）。
    case priorityOutOfRange(UInt32)
    /// entry 的 `timeout_ms` 超过毫秒上界（entry slot 6）。
    case timeoutMsOutOfRange(UInt32)
    /// entry 的 `condition_timeout_ms` 超过毫秒上界（entry slot 7）。
    case conditionTimeoutMsOutOfRange(UInt32)
    /// entry 的 `deps_mask` 超过上界（2^31-1 ⇒ bit31 必须为 0；entry slot 9）。
    case depsMaskOutOfRange(UInt32)
    /// 动态段覆盖的 `priority` 不在 `[0, 999]`（**仅当 `field_mask` bit1 置位**）。
    case overridePriorityOutOfRange(UInt32)
    /// 动态段覆盖的 `condition_timeout_ms` 超过毫秒上界（**仅当 `field_mask` bit3 置位**）。
    case overrideConditionTimeoutMsOutOfRange(UInt32)

    // MARK: - 分支标识 / 拒绝理由

    /// 拒绝分支的 **稳定标识**（== 向量文件里的 `expect.branch`）。
    ///
    /// > ⚠️ `badSegmentLayout` 对应的 `bad_segment_layout` **不在契约分支里**
    /// > （它已不再产生）—— 保留它只是为了 **编译期兼容**。
    public var branchId: String {
        switch self {
        case .fileTooShort: return "too_short"
        case .badMagic: return "magic"
        case .unsupportedFormatVersion: return "format_version"
        case .unsupportedCoreAbiVersion: return "core_abi_version"
        case .badStaticOffset: return "static_offset"
        case .staticLenTooSmall: return "static_len_too_small"
        case .staticSegmentOverflow: return "static_segment_overflow"
        case .badDynamicOffset: return "dynamic_offset"
        case .dynamicSegmentOverflow: return "dynamic_segment_overflow"
        case .staticHashMismatch: return "static_hash"
        case .entryCountOutOfRange: return "entry_count"
        case .staticLenMismatch: return "static_len_mismatch"
        case .invalidConsentMode: return "consent_mode"
        case .sdkIdOutOfRange: return "sdk_id"
        case .adapterIdOutOfRange: return "adapter_id"
        case .invalidTrigger: return "trigger"
        case .unknownRequiresMaskBits: return "requires_mask"
        case .invalidConditionTimeout: return "on_condition_timeout"
        case .dynamicSegmentTooShort: return "dynamic_too_short"
        case .dynamicLenMismatch: return "dynamic_len_mismatch"
        case .forbiddenDynamicOverride: return "field_mask"
        case .dynamicOverrideUnknownSdk: return "dynamic_unknown_sdk"
        case .consentTimeoutMsOutOfRange: return "consent_timeout_ms_range"
        case .initBudgetMsOutOfRange: return "init_budget_ms_range"
        case .priorityOutOfRange: return "priority_range"
        case .timeoutMsOutOfRange: return "timeout_ms_range"
        case .conditionTimeoutMsOutOfRange: return "condition_timeout_ms_range"
        case .depsMaskOutOfRange: return "deps_mask_range"
        case .overridePriorityOutOfRange: return "override_priority_range"
        case .overrideConditionTimeoutMsOutOfRange: return "override_condition_timeout_ms_range"
        case .badSegmentLayout: return "bad_segment_layout"
        }
    }

    /// 人类可读的拒绝理由（**文本不是契约** —— 契约只是「它含某个关键词」）。
    ///
    /// 格式固定为 **`<branchId>: <中文理由>`**：
    /// 前缀是机器可读的分支标识，后半段含 `golden/plan/vectors.json`
    /// 里那条向量的 `expect.reason_contains` 关键词。
    public var reason: String {
        switch self {
        case .fileTooShort(let expected, let actual):
            return "\(branchId): plan 太短: 实际 \(actual) 字节 < \(expected) 字节"
        case .badMagic:
            return "\(branchId): magic 不匹配"
        case .unsupportedFormatVersion(let version):
            return "\(branchId): format_version 不支持: \(version) != \(PlanLoader.supportedFormatVersion)"
        case .unsupportedCoreAbiVersion(let version):
            return "\(branchId): core_abi_version 不支持: \(version) != \(PlanLoader.supportedCoreAbiVersion)"
        case .badStaticOffset(let offset):
            return "\(branchId): static_offset 必须是 \(PlanLoader.headerSize)，实际 \(offset)"
        case .staticLenTooSmall(let length):
            return "\(branchId): static_len 太小: \(length) < \(PlanLoader.staticHeaderSize)"
        case .staticSegmentOverflow(let expected, let actual):
            return "\(branchId): 静态段越界: \(expected) > \(actual)"
        case .badDynamicOffset(let expected, let actual):
            return "\(branchId): dynamic_offset 必须是 \(expected)，实际 \(actual)"
        case .dynamicSegmentOverflow(let expected, let actual):
            return "\(branchId): 动态段越界: \(expected) > \(actual)"
        case .staticHashMismatch:
            return "\(branchId): static_hash 不匹配"
        case .entryCountOutOfRange(let count):
            return "\(branchId): entry_count 越界: \(count) > \(PlanLoader.maxEntries)"
        case .staticLenMismatch(let expected, let actual):
            return "\(branchId): static_len 与 entry_count 不匹配: \(actual) != \(expected)"
        case .invalidConsentMode(let mode):
            return "\(branchId): consent_mode 非法: \(mode)"
        case .sdkIdOutOfRange(let sdkId):
            return "\(branchId): sdk_id 越界: \(sdkId)"
        case .adapterIdOutOfRange(let adapterId):
            return "\(branchId): adapter_id 越界: \(adapterId)"
        case .invalidTrigger(let trigger):
            return "\(branchId): trigger 非法: \(trigger)"
        case .unknownRequiresMaskBits(let mask):
            return "\(branchId): requires_mask 含未知位: \(mask)"
        case .invalidConditionTimeout(let timeout):
            return "\(branchId): on_condition_timeout 非法: \(timeout)"
        case .dynamicSegmentTooShort(let length):
            return "\(branchId): 动态段太短: \(length) < \(PlanLoader.dynamicHeaderSize)"
        case .dynamicLenMismatch(let expected, let actual):
            return "\(branchId): dynamic_len 与 override_count 不匹配: \(actual) != \(expected)"
        case .forbiddenDynamicOverride(let mask):
            return "\(branchId): 动态段试图覆盖静态字段（field_mask=\(mask)）"
        case .dynamicOverrideUnknownSdk(let sdkId):
            return "\(branchId): 动态段覆盖了不存在的 sdk_id: \(sdkId)"
        case .consentTimeoutMsOutOfRange(let value):
            return "\(branchId): consent.timeout_ms 越界: \(value)"
        case .initBudgetMsOutOfRange(let value):
            return "\(branchId): budget.init_budget_ms 越界: \(value)"
        case .priorityOutOfRange(let value):
            return "\(branchId): entry.priority 越界: \(value)"
        case .timeoutMsOutOfRange(let value):
            return "\(branchId): entry.timeout_ms 越界: \(value)"
        case .conditionTimeoutMsOutOfRange(let value):
            return "\(branchId): entry.condition_timeout_ms 越界: \(value)"
        case .depsMaskOutOfRange(let value):
            return "\(branchId): entry.deps_mask 越界: \(value)"
        case .overridePriorityOutOfRange(let value):
            return "\(branchId): override.priority 越界: \(value)"
        case .overrideConditionTimeoutMsOutOfRange(let value):
            return "\(branchId): override.condition_timeout_ms 越界: \(value)"
        case .badSegmentLayout:
            return "\(branchId): 段的长度 / 偏移自相矛盾（历史 case：已不再产生）"
        }
    }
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

    /// ⚠️ **已废弃**：动态段里指向未知 `sdk_id`、因此被忽略的 override 条数。
    ///
    /// **恒为 0** —— 指向未知 `sdk_id` 的 override 现在会让 **整份计划被拒绝**
    /// （`PlanLoadError.dynamicOverrideUnknownSdk`），**不再静默忽略**；
    /// 所以「能加载成功的计划」里被忽略的 override 必然是 0 条。
    ///
    /// > **为什么不删**：它是 `LoadedPlan` 的 **公开** 结构体字段，
    /// > 宿主侧（Unity / Cocos 的 iOS 壳层）可能读它 → 删掉是 **编译期破坏**。
    /// > 而一个恒为 0 的字段 **不是谎报**（值是真的），只是没有信息量了 → 标注废弃即可。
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
///
/// ## 校验顺序 = **契约**（拒绝分支的顺序以 `golden/plan/README.md` 的真源块为准）
///
/// 顺序与 Kotlin（`com.ro.core.host.PlanLoader`）/ TypeScript（`core/bindings/cocos/src/plan.ts`）
/// **逐条一致**，也与 `tools/gen_plan_vectors.py` 的 `REJECTION_BRANCHES` 一致。
///
/// > ⚠️ **为什么顺序是契约**：同一条畸形输入可能 **同时命中多个分支**，
/// > 「哪一条先命中」决定端上给出的拒绝理由 → 顺序一变，向量就对不上。
/// > 每条检查后面都标了它对应的 **分支序号**（①...㉙）。
public enum PlanLoader {

    /// header 长度（字节）。
    public static let headerSize = 96

    /// 静态段头长度（10 个 u32 = 40 字节）。
    ///
    /// > ⚠️ **显式声明**，不内联推导：Kotlin / TypeScript / Python 参考实现
    /// > 都有同名常量，跨端对账（`tools/check_cocos_binding.py` 的 constants 轮）
    /// > 要的是 **同一个数字写在一个地方**。
    public static let staticHeaderSize = 40

    /// 单条 entry 的长度（11 个 u32 = 44 字节）。
    public static let entrySize = 44

    /// 单条 override 的长度（6 个 u32 = 24 字节）。
    public static let overrideSize = 24

    /// 动态段头长度（1 个 u32 = `override_count` = 4 字节）。
    public static let dynamicHeaderSize = 4

    /// 文件 magic：`"ROPL"`。
    public static let magic: [UInt8] = [0x52, 0x4F, 0x50, 0x4C]

    /// 支持的 `format_version`（plan.bin 物理格式版本）。
    public static let supportedFormatVersion: UInt16 = 1

    /// 支持的 `core_abi_version`（Core 逻辑契约版本）。
    public static let supportedCoreAbiVersion: UInt16 = 3

    /// entries 条数上限。
    public static let maxEntries = 32

    /// `sdk_id` 取值上限（掩码宽度是 32 → 合法值 0...31）。
    public static let maxSdkId: UInt32 = 31

    /// `adapter_id` 取值上限（与 `spec/adapter-enum.json` 一致）。
    public static let maxAdapterId: UInt32 = 31

    /// `priority` 取值上限（真源：`spec/orchestrator.schema.json` 的 `priority.maximum`）。
    ///
    /// > ⚠️ **显式声明，不内联推导**：Kotlin / TypeScript / Python 参考实现
    /// > 都有同名常量（`PRIORITY_MAX` / `PLAN_PRIORITY_MAX`），
    /// > 跨端对账要的是 **同一个数字写在一个地方**。
    public static let priorityMax: UInt32 = 999

    /// 毫秒类字段的取值上限（`2^31 - 1` = 有符号 32 位能承载的最大值）。
    ///
    /// > ⚠️ **为什么是 `2^31-1` 而不是「一个业务上界」**：物理字段是 u32，
    /// > 而 Kotlin 端用 **有符号 Int** 承载它 → u32 ≥ 2^31 时
    /// > **Kotlin 读成负数、另两端读成正数** = 跨端数值差。
    /// > （真源：`spec/orchestrator.schema.json` 里那四处 ms 字段的 `maximum`。）
    public static let msMax: UInt32 = 2147483647

    /// `deps_mask` 的取值上限（`2^31 - 1` = 有符号 32 位能承载的最大值）。
    ///
    /// > ⚠️ 它和毫秒类字段是**同一个病**：`deps_mask` 落在 Kotlin 端的
    /// > **有符号 `Int`** 上 → bit31 置位时 Kotlin 读成负数、本端读成正数
    /// > = 跨端数值差；而它落在 **Core 的依赖判定**上
    /// > （`deps.toLong()` 会符号扩展 → 依赖永远不满足 → 那个 SDK 永远不初始化）。
    /// > 取 `2^31 - 1` ⇒ **bit31 必须为 0**。
    /// > （真源：`spec/plan-layout.md` §3.3.6。）
    public static let depsMaskMax: UInt32 = 2147483647

    /// `consent_mode` 的取值个数（0=att 1=cmp 2=manual）。
    public static let consentModeCount: UInt32 = 3

    /// `trigger` 的取值个数（0=consent 1=firstFrame 2=idle 3=manual）。
    public static let triggerCount: UInt32 = 4

    /// `on_condition_timeout` 的取值个数（0=skip 1=init_anyway）。
    public static let conditionTimeoutCount: UInt32 = 2

    /// `requires_mask` 的合法位（bit0=consent，bit1=login）。
    public static let requiresMaskAllowed: UInt32 = 0b11

    /// 动态段允许覆盖的字段位（bit0=trigger bit1=priority bit2=enabled bit3=condition_timeout_ms）。
    public static let dynamicAllowedFieldMask: UInt32 = 0b1111

    /// 解码一份 plan。
    ///
    /// - Throws: 任何结构性问题都 **抛错**（绝不部分加载）。
    public static func load(data: Data) throws -> LoadedPlan {
        let bytes = [UInt8](data)

        // ① too_short —— 字节数不足 96。
        guard bytes.count >= headerSize else {
            throw PlanLoadError.fileTooShort(expected: headerSize, actual: bytes.count)
        }

        // ── header ────────────────────────────────────────────────────────────
        // ② magic
        guard try slice(bytes, from: 0, to: 4) == magic else { throw PlanLoadError.badMagic }

        // ③ format_version
        let formatVersion = try readU16(bytes, at: 4)
        guard formatVersion == supportedFormatVersion else {
            throw PlanLoadError.unsupportedFormatVersion(formatVersion)
        }

        // ④ core_abi_version
        let coreAbiVersion = try readU16(bytes, at: 6)
        guard coreAbiVersion == supportedCoreAbiVersion else {
            throw PlanLoadError.unsupportedCoreAbiVersion(coreAbiVersion)
        }

        let staticOffset = try readU32(bytes, at: 12)
        let staticLen = Int(try readU32(bytes, at: 16))
        let dynamicOffsetRaw = Int(try readU32(bytes, at: 20))
        let dynamicLen = Int(try readU32(bytes, at: 24))

        // ⑤ static_offset —— 恒为 96。
        guard staticOffset == UInt32(headerSize) else {
            throw PlanLoadError.badStaticOffset(staticOffset)
        }

        // ⑥ static_len_too_small —— 装不下静态段头（10 个 u32）。
        guard staticLen >= staticHeaderSize else {
            throw PlanLoadError.staticLenTooSmall(UInt32(staticLen))
        }

        // ⑦ static_segment_overflow —— 文件比 header 声称的短。
        //
        // ⚠️ **用 Int 算**：u32 的 `static_len` 最大 4294967295，
        // `96 + static_len` 会溢出 u32 → Kotlin 端在这一点上是 Int 溢出。
        let staticEnd = Int(staticOffset) + staticLen
        guard staticEnd <= bytes.count else {
            throw PlanLoadError.staticSegmentOverflow(expected: staticEnd, actual: bytes.count)
        }

        // ⑧ dynamic_offset —— 必须是静态段末尾（段与段之间没有对齐填充）。
        guard dynamicOffsetRaw == staticEnd else {
            throw PlanLoadError.badDynamicOffset(expected: staticEnd, actual: dynamicOffsetRaw)
        }
        let dynamicOffset = dynamicOffsetRaw

        // ⑨ dynamic_segment_overflow —— 文件比 header 声称的短。
        let dynamicEnd = dynamicOffset + dynamicLen
        guard dynamicEnd <= bytes.count else {
            throw PlanLoadError.dynamicSegmentOverflow(expected: dynamicEnd, actual: bytes.count)
        }

        let planId = try slice(bytes, from: 28, to: 44)
        let staticHash = try slice(bytes, from: 44, to: 76)

        // ── 静态段的完整性校验（spec §2.1 规则 2）────────────────────────────
        // ⑩ static_hash —— 静态段被改过（包被篡改或损坏）→ 整份拒绝。
        let staticBytes = try slice(bytes, from: Int(staticOffset), to: staticEnd)
        guard Sha256.hash(staticBytes) == staticHash else {
            throw PlanLoadError.staticHashMismatch
        }

        // ── 静态段 ────────────────────────────────────────────────────────────
        // ⑪ entry_count —— 超过 32 → 整份拒绝。
        let entryCount = try readU32(bytes, at: Int(staticOffset) + 0)
        guard entryCount <= UInt32(maxEntries) else {
            throw PlanLoadError.entryCountOutOfRange(entryCount)
        }

        // ⑫ static_len_mismatch —— `static_len` 必须与 `entry_count` 自洽。
        let expectedStaticLen = staticHeaderSize + entrySize * Int(entryCount)
        guard staticLen == expectedStaticLen else {
            throw PlanLoadError.staticLenMismatch(expected: expectedStaticLen, actual: staticLen)
        }

        let consentMode = try readU32(bytes, at: Int(staticOffset) + 4)
        let consentTimeoutMs = try readU32(bytes, at: Int(staticOffset) + 8)
        let onTimeoutDeny = try readU32(bytes, at: Int(staticOffset) + 12)
        let budgetColdStartP95 = try readU32(bytes, at: Int(staticOffset) + 24)
        let budgetInitMs = try readU32(bytes, at: Int(staticOffset) + 28)
        let budgetSizeKb = try readU32(bytes, at: Int(staticOffset) + 32)
        let budgetInitTimeoutMs = try readU32(bytes, at: Int(staticOffset) + 36)

        // ⑬ consent_mode —— 不在枚举里 → 整份拒绝。
        guard consentMode < consentModeCount else {
            throw PlanLoadError.invalidConsentMode(consentMode)
        }

        // ⑭ consent_timeout_ms_range —— 毫秒类字段的上界（spec §3.3.1）。
        guard consentTimeoutMs <= msMax else {
            throw PlanLoadError.consentTimeoutMsOutOfRange(consentTimeoutMs)
        }

        // ⑮ init_budget_ms_range —— 同上（`budget_init_ms`，静态段头 slot 7）。
        guard budgetInitMs <= msMax else {
            throw PlanLoadError.initBudgetMsOutOfRange(budgetInitMs)
        }

        var entries: [RoSdkEntry] = []
        var adapterIds: [UInt32] = []
        entries.reserveCapacity(Int(entryCount))
        adapterIds.reserveCapacity(Int(entryCount))

        for index in 0..<Int(entryCount) {
            let base = Int(staticOffset) + staticHeaderSize + entrySize * index
            let sdkId = try readU32(bytes, at: base + 0)
            let adapterId = try readU32(bytes, at: base + 4)
            let priority = try readU32(bytes, at: base + 8)
            let trigger = try readU32(bytes, at: base + 12)
            let requiresMask = try readU32(bytes, at: base + 16)
            let onMainThread = try readU32(bytes, at: base + 20)
            let timeoutMs = try readU32(bytes, at: base + 24)
            let conditionTimeoutMs = try readU32(bytes, at: base + 28)
            let onConditionTimeout = try readU32(bytes, at: base + 32)
            let depsMask = try readU32(bytes, at: base + 36)
            let entryFlags = try readU32(bytes, at: base + 40)

            // ⑯ sdk_id —— 掩码宽度是 32 → 合法值 0...31。
            guard sdkId <= maxSdkId else {
                throw PlanLoadError.sdkIdOutOfRange(sdkId)
            }
            // ⑰ adapter_id
            guard adapterId <= maxAdapterId else {
                throw PlanLoadError.adapterIdOutOfRange(adapterId)
            }
            // ⑱ priority_range —— `priority` ∈ [0, 999]（spec §3.3.2）。
            //
            // ⚠️ **这不是一条新规则**：§3.2 一直写着 0–999，`ro-build` 一直按它校验
            // —— 只是端上解码器一直漏判 → 本轮补上 = **补既有规范**。
            guard priority <= priorityMax else {
                throw PlanLoadError.priorityOutOfRange(priority)
            }
            // ⑲ trigger —— 不在枚举里。
            guard trigger < triggerCount else {
                throw PlanLoadError.invalidTrigger(trigger)
            }
            // ⑳ requires_mask —— 只允许 bit0 / bit1。
            guard requiresMask & ~requiresMaskAllowed == 0 else {
                throw PlanLoadError.unknownRequiresMaskBits(requiresMask)
            }
            // ㉑ timeout_ms_range —— 毫秒类字段的上界（spec §3.3.1）。
            guard timeoutMs <= msMax else {
                throw PlanLoadError.timeoutMsOutOfRange(timeoutMs)
            }
            // ㉒ condition_timeout_ms_range —— 同上（entry slot 7）。
            guard conditionTimeoutMs <= msMax else {
                throw PlanLoadError.conditionTimeoutMsOutOfRange(conditionTimeoutMs)
            }
            // ㉓ on_condition_timeout —— 不在枚举里。
            guard onConditionTimeout < conditionTimeoutCount else {
                throw PlanLoadError.invalidConditionTimeout(onConditionTimeout)
            }
            // ㉔ deps_mask_range —— 上界 2^31-1 ⇒ bit31 必须为 0（spec §3.3.6）。
            //
            // ⚠️ **它和毫秒类字段是同一个病**：Kotlin 端用**有符号 Int** 承载
            //    `deps_mask` → bit31 置位时它读成负数、本端读成正数；
            //    而它落在 **Core 的依赖判定**上（符号扩展 → 依赖永远不满足
            //    → 那个 SDK 永远不初始化）→ 所以这条上界**必须**有。
            guard depsMask <= depsMaskMax else {
                throw PlanLoadError.depsMaskOutOfRange(depsMask)
            }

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
                    enabled: entryFlags & 0b1
                )
            )
            adapterIds.append(adapterId)
        }

        // ── 动态段（可缺省）──────────────────────────────────────────────────
        // `applied` = 动态段里 **至少有一条 override 真的改了字段**。
        //
        // ⚠️ **为什么不是「动态段存在」**：段存在但 `override_count == 0`，
        // 与「动态段缺省」（`dynamic_len == 0`）语义等价 —— 都按静态段正常工作
        // （`spec/plan-layout.md` §4.3「动态段可缺省」）。
        var applied = false
        if dynamicLen > 0 {
            // ㉕ dynamic_too_short —— 装不下 `override_count`。
            guard dynamicLen >= dynamicHeaderSize else {
                throw PlanLoadError.dynamicSegmentTooShort(UInt32(dynamicLen))
            }

            let overrideCount = try readU32(bytes, at: dynamicOffset)

            // ㉖ dynamic_len_mismatch —— `dynamic_len` 必须与 `override_count` 自洽。
            let expectedDynamicLen = dynamicHeaderSize + overrideSize * Int(overrideCount)
            guard dynamicLen == expectedDynamicLen else {
                throw PlanLoadError.dynamicLenMismatch(expected: expectedDynamicLen, actual: dynamicLen)
            }

            for index in 0..<Int(overrideCount) {
                let base = dynamicOffset + dynamicHeaderSize + overrideSize * index
                let sdkId = try readU32(bytes, at: base + 0)
                let fieldMask = try readU32(bytes, at: base + 4)

                // ㉗ field_mask —— 试图覆盖静态字段 → **整段拒绝**（spec §4.3）。
                guard fieldMask & ~dynamicAllowedFieldMask == 0 else {
                    throw PlanLoadError.forbiddenDynamicOverride(fieldMask)
                }

                let trigger = try readU32(bytes, at: base + 8)
                let priority = try readU32(bytes, at: base + 12)
                let enabled = try readU32(bytes, at: base + 16)
                let conditionTimeoutMs = try readU32(bytes, at: base + 20)

                // ㉘ dynamic_unknown_sdk —— 覆盖了计划里不存在的 sdk_id。
                //
                // ⚠️ **整份拒绝**（Kotlin / TypeScript 同口径）：动态段与静态段
                // 不自洽 = 这份计划不可信 → 降级为「全部手动初始化」，
                // **绝不**「忽略这一条、其余照常加载」（半份计划比没有计划更危险）。
                guard let target = entries.firstIndex(where: { $0.sdkId == sdkId }) else {
                    throw PlanLoadError.dynamicOverrideUnknownSdk(sdkId)
                }

                // ㉙ override_priority_range —— 覆盖的 `priority` ∉ [0, 999]。
                //
                // ⚠️ **mask 门控**（spec §3.3.3）：只有 `field_mask` bit1 置位时
                // 这个槽位才生效 → **只有置位时才判取值域**（未置位的槽位里
                // 放什么都无所谓 → 端上根本不会读它）。
                if fieldMask & 0b0010 != 0 {
                    guard priority <= priorityMax else {
                        throw PlanLoadError.overridePriorityOutOfRange(priority)
                    }
                }

                // ㉚ override_condition_timeout_ms_range —— 覆盖的
                // `condition_timeout_ms` 超过毫秒上界。
                //
                // ⚠️ **mask 门控**同上（bit3 置位才判）。
                if fieldMask & 0b1000 != 0 {
                    guard conditionTimeoutMs <= msMax else {
                        throw PlanLoadError.overrideConditionTimeoutMsOutOfRange(conditionTimeoutMs)
                    }
                }

                // `field_mask` 里 **置位** 的字段才覆盖（spec §4.3）。
                // 没有任何字段被置位 → 这条 override **没有改任何东西** → 不算 applied。
                var changed = false
                if fieldMask & 0b0001 != 0 { entries[target].trigger = trigger; changed = true }
                if fieldMask & 0b0010 != 0 { entries[target].priority = priority; changed = true }
                if fieldMask & 0b0100 != 0 { entries[target].enabled = enabled & 0b1; changed = true }
                if fieldMask & 0b1000 != 0 { entries[target].conditionTimeoutMs = conditionTimeoutMs; changed = true }
                if changed { applied = true }
            }
        }

        let plan = RoPlan(
            entries: entries,
            // ⚠️ **`entry_count` 取「解析出的条目数」**（Kotlin / TypeScript 同口径）。
            //
            // 与 `RoPlan.entryCount` 的注释（「原样透传文件里的 entry_count」）**不冲突**：
            // 那条注释说的是 `golden/core/vectors.json` 那条路径 ——
            // 那里 `entry_count` 可以故意非法（99）而 entries 只有 1 条。
            // plan.bin 这条路径 **不同**：⑫ 已经校验了
            // `static_len == 40 + 44 * entry_count` → 文件里的 `entry_count`
            // 与解析出的条目数 **必然相等**，取哪个都一样；取解析值是为了与另两端一致。
            entryCount: UInt32(entries.count),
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
            // ⚠️ **恒为 0**：指向未知 sdk_id 的 override 现在会让整份计划被拒绝。
            ignoredOverrideCount: 0
        )
    }

    /// 从文件读取并解码。
    public static func load(contentsOf url: URL) throws -> LoadedPlan {
        let data = try Data(contentsOf: url)
        return try load(data: data)
    }

    // MARK: - 内部

    /// 取一段字节（**带边界检查**）。
    ///
    /// > ⚠️ **为什么不能用 `bytes[lo..<hi]` 直接切**：
    /// > 数组切片越界是 Swift 的 **precondition failure** → **直接 trap（进程崩溃）**，
    /// > 既不是抛错也不是返回 nil。而 `spec/plan-layout.md` §2.1 要求解码器
    /// > **绝不崩溃** → 越界必须变成一个 `throw`。
    /// >
    /// > 每一处切片都走这里 → 「越界」永远是 **可捕获的错误**，不是进程崩溃。
    private static func slice(_ bytes: [UInt8], from lo: Int, to hi: Int) throws -> [UInt8] {
        guard lo >= 0, hi >= lo, hi <= bytes.count else {
            throw PlanLoadError.fileTooShort(expected: hi, actual: bytes.count)
        }
        return Array(bytes[lo..<hi])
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
