import type { RoPlan, RoState } from "../../../typescript/src/abi.ts";

/**
 * 一次 init 的上下文（交给适配器）。
 *
 * ⚠️ **不要在这里放「宿主内部状态」**（掩码、同意态……）——
 *    适配器只需要知道「**为什么现在初始化我**」。
 */
export interface RoAdapterContext {
  /** 这个适配器负责的 `sdk_id`。 */
  readonly sdkId: number;
  /** 适配器编号（来自 `plan.bin` 的 `adapter_id`）。 */
  readonly adapterId: number;
  /** 命中的 trigger：`0=consent 1=firstFrame 2=idle 3=manual`。 */
  readonly trigger: number;
  /** Core 给出的 reason（`8..11` = 对应的 trigger 原因）。 */
  readonly reason: number;
  /** 本次 init 的超时预算（毫秒；来自计划的 `timeout_ms`）。 */
  readonly timeoutMs: number;
  /** 本次 init 发起时的时刻（毫秒）。 */
  readonly nowMs: number;
}

/**
 * JS 侧的 SDK 适配器。
 *
 * ## 与 Kotlin / Swift 的 `RoAdapter` 的对应关系
 *
 * | Kotlin / Swift | JS（本包） |
 * |---|---|
 * | `RoAdapter.init(context, timeoutMs)` | `init(context)`（超时预算在 `context.timeoutMs` 里） |
 * | `RoAdapterFactory`（零反射注册表） | 直接传数组（JS 没有反射，**注册表就是数组**） |
 * | `RoContext`（参数上下文） | `RoAdapterContext` |
 *
 * > ⚠️ **本包不依赖 Cocos 的 `cc` 模块** —— 适配器由用户自己写，
 * > Cocos 特有的东西（`cc.assetManager`、`cc.game`…）留在用户那一侧。
 * > 这就是「**H5 场景零原生桥**」的前提：整条链路都是纯 JS。
 */
export interface RoAdapter {
  /** 这个适配器负责的 `sdk_id`（与计划里的 `sdk_id` 对应）。 */
  readonly sdkId: number;
  /**
   * 初始化这个 SDK。
   *
   * > Core **只决定「要不要初始化」**，具体怎么初始化是适配器的事
   * > （core-abi.md §5.4：Core 的输出只有 init / skip 两种动作）。
   *
   * @param context 本次 init 的上下文。
   */
  init(context: RoAdapterContext): void | Promise<void>;
}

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
