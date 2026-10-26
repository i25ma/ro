import Foundation

/// init 预算执行器（主计划 T4.1）。
///
/// > **为什么预算在宿主而不在 Core**：core-abi.md §5.4 明确 `budget(4)`
/// > 属于宿主执行层——预算判定要 **实测** 每次 init 的耗时，
/// > 而 Core 是 **零时钟** 的纯函数，读不到时间。
///
/// 语义：预算是 **累计 init 耗时**（毫秒）。用满之后，后续的 SDK 不再初始化，
/// 并上报 `ro.budget.exceeded(budget_kind = init_total)`。
public final class BudgetExecutor {

    /// 没有配置预算时的含义：**不限预算**。
    ///
    /// > `init_budget_ms == 0` 被解释为「没有预算约束」，
    /// > 而不是「一毫秒都不许花」——后者会让所有 SDK 永远初始化不了。
    public static let unlimited: UInt32 = 0

    /// 预算上限（毫秒）。
    public let limitMs: UInt32

    private let lock = NSLock()
    private var consumed: UInt64 = 0

    public init(budgetMs: UInt32) {
        self.limitMs = budgetMs
    }

    /// 是否配置了预算。
    public var hasBudget: Bool { limitMs != BudgetExecutor.unlimited }

    /// 已消耗的累计耗时（毫秒）。
    public var consumedMs: UInt64 {
        lock.lock()
        defer { lock.unlock() }
        return consumed
    }

    /// 剩余预算（毫秒）；没有预算时是 `UInt64.max`。
    public var remainingMs: UInt64 {
        lock.lock()
        defer { lock.unlock() }
        guard hasBudget else { return UInt64.max }
        let limit = UInt64(limitMs)
        return consumed >= limit ? 0 : limit - consumed
    }

    /// 预算是否已经用尽。
    public func isExhausted() -> Bool {
        guard hasBudget else { return false }
        lock.lock()
        defer { lock.unlock() }
        return consumed >= UInt64(limitMs)
    }

    /// 累加一次 init 的耗时（无论成败——spec §4「无论成败 → 累加 init 预算」）。
    public func consume(_ ms: UInt64) {
        lock.lock()
        consumed &+= ms
        lock.unlock()
    }

    /// 清空累计值（新会话）。
    public func reset() {
        lock.lock()
        consumed = 0
        lock.unlock()
    }
}
