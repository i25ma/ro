// =============================================================================
// RO Cocos 绑定 —— **init 预算执行器**（宿主侧，**不属于 Core**）
//
// ## 它是什么
//
// > `core-abi.md` §5.4：`budget(4)` 由宿主产出 —— 预算判定在宿主，不在 Core。
// > Core 是**零时钟**的纯函数，读不到时间，所以它**永远不产出** `budget(4)`。
//
// 预算的作用：**单个 SDK 的 init 不能吃掉整个冷启动预算**。
// 预算耗尽后，剩余的 SDK 不再 init（宿主据此记 `skipped_mask`）。
//
// ## 三端必须同口径
//
// 对等物：Kotlin `com.ro.core.host.BudgetExecutor` / Swift `RoCoreHost.BudgetExecutor`。
// **三个口径必须逐条对齐**：
//
// | 语义 | Kotlin | Swift | 本文件 |
// |---|---|---|---|
// | `0` ＝ **不限预算** | `UNLIMITED = 0` | `unlimited = 0` | `UNLIMITED = 0` |
// | 剩余预算（不限时） | `Int.MAX_VALUE` | `UInt64.max` | `Number.MAX_SAFE_INTEGER` |
// | 「已耗尽」 | `hasBudget && remaining <= 0` | `hasBudget && consumed >= limit` | `hasBudget && remaining <= 0` |
// | 单次超时 | `min(条目超时, 剩余预算)` | `min(条目超时, 剩余预算)` | `min(条目超时, 剩余预算)` |
// | 兜底超时（条目没带超时） | `DEFAULT_TIMEOUT_MS = 30_000` | `defaultTimeoutMs = 30_000` | `DEFAULT_TIMEOUT_MS = 30_000` |
//
// ⚠️ **本仓真的踩过 `0` 这一刀**：Kotlin 端曾经把 `0` 判成「**已耗尽**」，
//    而 Swift 端与 Kotlin 自己的 `UNLIMITED` 常量都写的是「不限」
//    → **两端对同一份 `init_budget_ms = 0` 的计划行为分叉**：
//    Android 端一个 SDK 都初始化不了，iOS 端照常初始化。
//    → 本文件按**「不限」**实现（与修好之后的 Kotlin / Swift 一致）。
//
// ## 为什么这个文件在 `@ro/cocos` 而不是 `@ro/core`
//
// `core/typescript/` 是**纯 Core**（零宿主、零时钟、零副作用）；
// 预算是**宿主职责** → 必须落在宿主层（`@ro/cocos`）。
// =============================================================================

/**
 * init 预算执行器（宿主侧）。
 *
 * @param totalBudgetMs 本次会话的 init 总预算（毫秒）；`0` ＝ **不限**。
 */
export class RoBudgetExecutor {
  /** 「不限制」的预算（`0` 表示不限）。 */
  static readonly UNLIMITED = 0;

  /**
   * 条目**没有**自带超时时用的兜底超时（毫秒）。
   *
   * 与 Kotlin `BudgetExecutor.DEFAULT_TIMEOUT_MS` / Swift
   * `HostExecutor.defaultTimeoutMs` **同值** —— 三端必须一致，
   * 否则同一个 SDK 在三端拿到的超时预算不同。
   */
  static readonly DEFAULT_TIMEOUT_MS = 30_000;

  /** 本次会话的 init 总预算（毫秒）；`0` ＝ 不限。 */
  readonly totalBudgetMs: number;

  /** 已消耗的预算（毫秒）。 */
  private spentMs = 0;

  constructor(totalBudgetMs: number) {
    this.totalBudgetMs = totalBudgetMs;
  }

  /** 是否配置了预算（`0` ＝ **不限**）。 */
  get hasBudget(): boolean {
    return this.totalBudgetMs !== RoBudgetExecutor.UNLIMITED;
  }

  /** 已消耗的预算（毫秒）。 */
  get spent(): number {
    return this.spentMs;
  }

  /**
   * 剩余预算（毫秒）；**不限预算**时是 {@link Number.MAX_SAFE_INTEGER}。
   *
   * > 与 Kotlin 的 `Int.MAX_VALUE` / Swift 的 `UInt64.max` 同口径。
   */
  remainingMs(): number {
    if (!this.hasBudget) return Number.MAX_SAFE_INTEGER;
    const remaining = this.totalBudgetMs - this.spentMs;
    return remaining > 0 ? remaining : 0;
  }

  /** 预算是否已耗尽。**不限预算时永远为 `false`**。 */
  isExhausted(): boolean {
    if (!this.hasBudget) return false;
    return this.spentMs >= this.totalBudgetMs;
  }

  /**
   * 记账一次 init 耗时。
   *
   * ⚠️ **无论成败都记账**（`spec/adapter-interface.md` §4：
   * 「无论成败 → 累加 init 预算」）——
   * 抛异常的 SDK **也占用了冷启动时间**，不记账就等于「白送一份预算」。
   * （Kotlin 端曾经只在成功/超时两条分支记账 → 与 Swift 端行为分叉，已修。）
   *
   * ⚠️ **适配器根本没被调用**的三种否决（禁用 / 熔断 / 预算已耗尽）
   *    **不记账** —— 那次 init 压根没发生，没有耗时。
   *
   * @param ms 本次 init 的耗时（毫秒）；负数按 0 处理（时钟回退）。
   * @return `true` = 这次 init **超出**了预算。
   */
  record(ms: number): boolean {
    if (ms > 0) this.spentMs += ms;
    return this.isExhausted();
  }

  /**
   * 本次调用允许分配的超时预算。
   *
   * 规则：`min(条目自带的超时, 剩余预算)` —— 单个 SDK 不能吃掉整个预算。
   *
   * **不限预算**时没有东西可夹：条目自带超时就用它，没带就用
   * {@link RoBudgetExecutor.DEFAULT_TIMEOUT_MS}。
   *
   * > 规范出处：`spec/adapter-interface.md` §3.3.2 第 2 条（**Web 端专属**）
   * > 「`min(entry.timeout_ms, 剩余预算)` 再传给适配器」。
   */
  effectiveTimeoutMs(entryTimeoutMs: number): number {
    if (!this.hasBudget) {
      return entryTimeoutMs <= 0 ? RoBudgetExecutor.DEFAULT_TIMEOUT_MS : entryTimeoutMs;
    }
    const remaining = this.remainingMs();
    if (remaining <= 0) return 0;
    return entryTimeoutMs <= 0 ? remaining : Math.min(entryTimeoutMs, remaining);
  }
}
