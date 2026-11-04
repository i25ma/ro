// =============================================================================
// RO Cocos 绑定 —— 对外类型
//
// ## SPI 在哪里
//
// **`RoAdapter` / `RoAdapterContext` 不在这里定义** —— 它们在
// [`adapters/adapter-api-ts/`](../../../../adapters/adapter-api-ts/src/index.ts)
// （TypeScript 版适配器 SPI 的**唯一真源**，对等物是 Kotlin 的 `adapters/adapter-api/`）。
//
// → 本文件只**再导出**它们。
//   把 SPI 放在 Cocos 包里会让「通用 Web 适配器」反过来依赖一个 Cocos 包 ——
//   那种依赖方向是错的。
//
// ## 本文件里剩下的都是 **Cocos / 运行期** 特有的类型
//
// 它们不属于适配器 SPI：SPI 只描述「适配器怎么被调用」，
// 而运行期门面（`createRo` / `RoOptions` / `RoRuntime`）描述的是「宿主怎么用 Core」。
// =============================================================================

import type { RoPlan, RoState } from "../../../typescript/src/abi.ts";
import type { RoAdapter } from "../../../../adapters/adapter-api-ts/src/index.ts";

// ---- SPI 的再导出（**唯一真源**在 adapters/adapter-api-ts/）--------------------
export type {
  RoAdapter,
  RoAdapterContext,
  RoAdapterRegistry,
} from "../../../../adapters/adapter-api-ts/src/index.ts";
export { createRoAdapterRegistry } from "../../../../adapters/adapter-api-ts/src/index.ts";

/** 日志级别。 */
export type RoLogLevel = "info" | "warn" | "error";

/** 日志回调。 */
export type RoLogger = (level: RoLogLevel, message: string) => void;

/**
 * `createRo` 的参数。
 *
 * ## 最小用法
 *
 * ```ts
 * import { createRo } from "@ro/cocos";
 *
 * const ro = createRo({
 *   plan,                       // 逻辑计划（`loadPlan` 的产物）
 *   adapters: [ga4Adapter, fbAdapter],
 * });
 * ro.onConsentChanged(1);      // 用户同意
 * ro.onFirstFrame();           // 首帧渲染完成
 * ```
 */
export interface RoOptions {
  /**
   * 逻辑计划。**必须**来自 `loadPlan`（或与之等价的来源）。
   *
   * > `null` = **fail-safe 降级**：计划缺失或被拒时，游戏走「全部手动初始化」的
   * > 老路径 —— 本包**什么都不做**（绝不崩溃、绝不部分加载）。
   * > 这与 Kotlin 端 `RoOrchestrator(plan = null, ...)` 同口径。
   */
  plan: RoPlan | null;
  /**
   * 每个 entry 的 `adapter_id`（下标与 `plan.entries` 一一对应）。
   *
   * > `loadPlan` 的产物里就有（`loaded.adapterIds`）—— **别手抄**，
   * > 抄错了就是「初始化了错误的适配器」。
   */
  adapterIds?: number[];
  /** 适配器（按 `sdk_id` 匹配）。 */
  adapters?: RoAdapter[];
  /** 时钟（毫秒）。**默认 `Date.now`** —— 只用于「等待登录态超时」的计时。 */
  now?: () => number;
  /** 日志回调。**默认静默**（不打印任何东西）。 */
  logger?: RoLogger;
  /**
   * 「等待登录态」的超时（毫秒）。
   *
   * > `0` = 不计时（`spec/core-abi.md` §5.3.1）。
   * > **缺省** = 计划里所有「启用的、声明了 `requires: [login]` 的」条目中
   * > **最小**的 `condition_timeout_ms` ——
   * > 因为 `login_state` 是**整份计划共用一个**的字段（core-abi.md §2），
   * > 最早的等待到期就该翻转它。
   */
  loginConditionTimeoutMs?: number;
  /**
   * init 总预算（毫秒）。
   *
   * > **缺省** = 计划里的 `init_budget_ms`（`RoPlan.initBudgetMs`）——
   * > 与 Swift 端 `RoOrchestrator` 的接线方式一致。
   * > `0` ＝ **不限预算**（不是「一毫秒都不许花」——
   * > 那会让所有 SDK 永远初始化不了）。
   *
   * > 想比计划更紧时显式覆盖（Kotlin / Swift 两端都允许宿主自带一份预算）。
   */
  initBudgetMs?: number;
}

/**
 * 运行期接口（游戏唯一需要调用的东西）。
 *
 * > 与 Kotlin 的 `RoOrchestrator` / Swift 的 `RoOrchestrator` **同名同义**。
 */
export interface RoRuntime {
  /**
   * 是否已降级为「全部手动初始化」（计划缺失 / 被拒）。
   *
   * > 降级时本包**什么都不做** —— 游戏的「老路径」由游戏自己负责。
   */
  readonly isDegraded: boolean;
  /** 同意状态变化（`0=unknown 1=granted 2=denied`）。 */
  onConsentChanged(consentState: number): void;
  /** 登录状态变化（`0=unknown 1=logged_in 2=logged_out`）。 */
  onLoginChanged(loginState: number): void;
  /** 首帧渲染完成。 */
  onFirstFrame(): void;
  /** 主机空闲。 */
  onIdle(): void;
  /** 业务手动触发。 */
  onManual(): void;
  /**
   * 周期性调用（**≤ 1 秒一次**，见 `spec/core-abi.md` §5.3.1）。
   *
   * > **不调就永远不会超时** —— 「用户一直没登录」这件事没有任何推送，
   * > 只能靠轮询发现。
   */
  tick(): void;
  /** 当前状态快照（只读）。 */
  getState(): RoState;
  /** 释放（清掉监听与计时）。 */
  dispose(): void;
}
