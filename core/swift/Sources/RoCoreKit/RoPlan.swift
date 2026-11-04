/// 一份编排计划（core-abi.md §2 的 `RoPlan`）。
///
/// ⚠️ **entries 的顺序 = 拓扑序**（构建期由 `ro-build` 固化，见 `spec/plan-layout.md` §3.2）。
/// Core **不重排**——重排需要分配内存，会破坏「零分配」约束。
public struct RoPlan: Sendable {

    /// 条目数组（顺序即输出顺序）。
    public var entries: [RoSdkEntry]

    /// 头部声明的条目数。**与 `entries.count` 可能不一致**——
    /// Core 的合法性判定只看「是否超过 32」，不要求二者相等（与参考实现一致）。
    ///
    /// > ⚠️ **Core 路径**（`golden/core/vectors.json`）必须 **原样透传** 文件里的 `entry_count`：
    /// > `v017_illegal_entry_count` 故意让 `entry_count = 99` 而 `entries` 只有 1 条，
    /// > Core 正是靠 `entry_count > 32` 判定非法输入（core-abi.md §3）。
    /// >
    /// > ⚠️ **plan.bin 解码路径**（`RoCoreHost.PlanLoader`）**取解析出的条目数** ——
    /// > 与 Kotlin / TypeScript 两端同口径（2026-11-04 三端对齐）。
    /// > 这**不矛盾**：解码器**先**校验 `static_len == 40 + 44 * entry_count`，
    /// > 通过之后「声明值」与「解析值」必然相等 → 取哪一个都一样；
    /// > 声明值不等的那份（`entry_count = 99`）**在解码阶段就被拒**，
    /// > 根本到不了 Core。
    public var entryCount: UInt32

    /// 同意模式：0=att 1=cmp 2=manual。
    public var consentMode: UInt32

    /// 同意等待超时（毫秒）。
    public var consentTimeoutMs: UInt32

    /// 同意超时是否按拒绝处理（安全默认，恒为 1）。
    public var onTimeoutDeny: UInt32

    /// 本次会话的 init 预算（毫秒，**宿主使用**）。
    public var initBudgetMs: UInt32

    /// 完整构造：**`entryCount` 必须由调用方显式给出**（见 `entryCount` 的注释）。
    public init(
        entries: [RoSdkEntry],
        entryCount: UInt32,
        consentMode: UInt32 = RoConsentMode.att.rawValue,
        consentTimeoutMs: UInt32 = 0,
        onTimeoutDeny: UInt32 = 1,
        initBudgetMs: UInt32 = 0
    ) {
        self.entries = entries
        self.entryCount = entryCount
        self.consentMode = consentMode
        self.consentTimeoutMs = consentTimeoutMs
        self.onTimeoutDeny = onTimeoutDeny
        self.initBudgetMs = initBudgetMs
    }

    /// 便利构造：`entry_count` **等于** `entries.count`。
    ///
    /// > ⚠️ **禁止在「读取 plan.bin / vectors.json」的路径上使用它**——
    /// > 那两条路径必须原样透传文件里的 `entry_count`
    /// > （`golden/core/README.md`「故意非法的向量」）。
    /// > 这个便利构造只服务于手工装配与单元测试。
    public init(entries: [RoSdkEntry]) {
        self.init(entries: entries, entryCount: UInt32(entries.count))
    }
}
