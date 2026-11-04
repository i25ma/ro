// =============================================================================
// RO Cocos 绑定 —— **宿主编排器**（TypeScript 版）
//
// ## 它是什么
//
// Kotlin 端 `com.ro.core.host.RoOrchestrator` + `com.ro.core.login.RoLoginCoordinator`
// 的**逐条移植**，合并成一个类（JS 层没有「下游回调」的对象图需求，
// 合成一个更省心，也更不容易漏掉「谁先谁后」）。
//
// ## 它做什么（core-abi.md §5.2 的宿主义务，**八条里落地了六条**）
//
// | # | 义务 | 本实现的落点 |
// |---|------|--------------|
// | 1 | 调用 Core **之前**把 `bit(event)` 置入 `triggered_mask` | `dispatch()` 的第一件事 |
// | 2 | 收到 `INIT_SDK` 后把 `bit(sdk_id)` 置入 `executed_mask` | `dispatch()` 的动作循环 |
// | 3 | 收到 `SKIP_SDK` 后把 `bit(sdk_id)` 置入 `skipped_mask` | 同上 |
// | 4 | 同意转为 `granted` 时**清空整个** `skipped_mask` | `onConsentChanged()` |
// | 5 | **必须周期性 `tick()`** 否则登录超时永不触发 | `tick()` |
// | 6 | 宿主**否决**了 `INIT_SDK`（适配器**根本没被调用**）→ 把那一位**从 `executed_mask` 撤回**、改记 `skipped_mask` | `dispatch()` → `markSkipped()`（**§5.2.2**） |
//
// ⚠️ **§5.2 原文有八行，本实现落地六行** —— 缺的两行**各有各的理由**，不许含糊：
//
// - **第 7 行「周期性调用编排器的 `tick()`（同意等待超时）」** ——
//   规范**自己**写明「同意超时**只影响可观测性**（多一条 `ro.consent.state`），
//   **不改变任何 SDK 的动作**」。
//   → 本包**没有遥测子系统** → 那条事件**压根不存在** → 对任何判定**零影响**。
//   → 所以这一行**不产生行为差异**，但它**确实没实现**（本包没有同意等待计时器）。
// - **第 8 行「捕获到崩溃信号时，把这次崩溃记进崩溃熔断器」** ——
//   规范 §5.6 要的是 **native 崩溃**（POSIX 信号处理器），**浏览器没有这个东西**
//   → Web 端**不适用**。
//   ⚠️ 「Web 端豁免还是补一条等价机制」是**待合同裁决**的一条
//   （遥测规范 §3 的 `host_engine` 闭集里也**没有** `web` 值）。
//
// ⚠️ **第 6 条的否决点，本实现落地了四个里的两个**：
// 「适配器未注册」与「**预算耗尽**」（`budget.ts`）。
// 另两个 —— **禁用闸门命中**与**熔断打开** —— 需要「SDK 禁用注册表」与
// 「Health Guard」这两个**本包还没有的能力**（属 T7.8 的范围），
// 在那之前**不能假装有**（没有就写「没有」，不许写「有」）。
//
// ⚠️ **第 2 条的顺序很关键**：
//    `executed_mask` 必须在**调用适配器之前**置位 ——
//    否则适配器在 init 里同步再触发一次事件，Core 会认为该 SDK 还没初始化过 → **重复初始化**。
//    Kotlin 端是同一个顺序（`RoOrchestrator.kt` 的 `dispatch`）。
//
// ⚠️ **第 6 条是对第 2 条的修正，不是替代**：
//    先置位（重入安全）→ 执行 → 宿主否决了再**撤回**并改记 `skipped_mask`。
//    撤回的原因见 `core-abi.md` §5.2.2：`executed_mask` 的语义是「已执行过」，
//    留着它会让 Core 第 d 步把「被依赖方已就绪」当成事实 → **依赖方照常初始化**，
//    而被依赖方其实压根没起来（冻结向量 `v035_budget_exhausted_by_host`）。
//
// ## 同意门闩的「回升」（core-abi.md §5.2.1）
//
// `skipped_mask` 是**幂等**的：一旦某个 SDK 因为「同意被拒 / 连带」被跳过，
// 它在本会话内就再也不会被初始化。
// → 用户「先拒绝 → 后同意」时，必须**清空整个 `skipped_mask`**，
// 否则「在设置里改选后热生效」这条验收标准直接落空。
//
// `executed_mask` **不受影响** —— 已经初始化过的 SDK 不会被二次初始化。
//
// ## 登录态：归一化 + 计时（core-abi.md §5.3）
//
// - **归一化**：只认 `unknown(0) / logged_in(1) / logged_out(2)`，其余一律按 `unknown`。
// - **计时从「第一次收到 unknown」开始**，**重复上报 unknown 不重置** ——
//   否则「一直报 unknown」会让超时永远不到。
// - **超时信号唯一**：把 `login_state` 翻成 `logged_out(2)`。
//   Core 见到 `logged_out` 时：`on_condition_timeout = init_anyway` → 直接初始化；
//   `skip`（schema 默认）→ 保持 pending（登出 ≠ 永久拒绝，用户稍后登录仍会初始化）。
//
// ## ⚠️ 本包**不含**遥测子系统 —— 因此同意等待超时**不产生任何行为变化**
//
// Kotlin 端的 `consent_timeout_ms` 超时只做一件事：**上报一条遥测事件**。
// 它 **不改** Core 的同意值、**不碰** `skipped_mask`、**不**重新派发 ——
// 所以超时前后的 Core 判定输入完全一样。
// → JS 端没有遥测，就没有那条事件可发 → **行为与 Kotlin 端逐字节一致**。
// （这不是「少实现了一半」，而是「少实现的那个一半不影响任何判定」——
//   规范 `core-abi.md` §5.2 第 7 行**自己**就是这么写的。）
//
// ## init 预算（宿主职责，**不属于 Core**）
//
// `init_budget_ms` 在 `plan.ts` 里**早就解码出来了**（`RoPlan.initBudgetMs`），
// 但在这之前**从没有任何人消费它** —— 于是同一份计划，
// Android / iOS 会因预算耗尽而**跳过**后续 SDK，**Web 端照常初始化**。
// → 现在本实现接上了 `budget.ts`（与 Kotlin / Swift 同口径），
// 并且按 `spec/adapter-interface.md` §3.3.2 第 2 条把
// **`min(entry.timeout_ms, 剩余预算)`** 传给适配器。
//
// ## 为什么这个类在 JS 层（而不是走原生桥）
//
// Cocos Creator 的 H5 场景要求 **零原生桥** —— 整条链路都是纯 JS：
// 计划解码（`plan.ts`）、调度（Core）、执行（适配器）。
// 适配器由用户自己写，Cocos 特有的东西（`cc.assetManager`、`cc.game`……）留在用户那一侧。
// =============================================================================

import {
  RoActionType,
  RoConsentState,
  RoEvent,
  RoLoginState,
  triggerReason,
} from "../../../typescript/src/abi.ts";
import type { RoAction, RoPlan, RoSdkEntry, RoState } from "../../../typescript/src/abi.ts";
import { onEvent } from "../../../typescript/src/core.ts";
import { RoBudgetExecutor } from "./budget.ts";
import { createRoAdapterRegistry } from "../../../../adapters/adapter-api-ts/src/index.ts";
import type { RoAdapterRegistry } from "../../../../adapters/adapter-api-ts/src/index.ts";
import type {
  RoAdapterContext,
  RoLogger,
  RoOptions,
  RoRuntime,
} from "./types.ts";

/**
 * `sdk_id` 对应的位（**无符号 32 位**）。
 *
 * ⚠️ JavaScript 的位运算是 32 位有符号的：`1 << 31` 得到 `-2147483648`。
 *    所以统一用 `>>> 0` 归一到无符号 32 位（与 `core.ts` 同口径）。
 */
function bitOf(sdkId: number): number {
  return (1 << sdkId) >>> 0;
}

/**
 * 登录态归一化：只认三个合法值，其余一律按 `unknown` 处理。
 *
 * 与 Kotlin `RoLoginCoordinator.normalize` / Swift `RoLoginCoordinator.normalize` 同口径。
 */
export function normalizeLoginState(state: number): number {
  if (state === RoLoginState.LOGGED_IN) return RoLoginState.LOGGED_IN;
  if (state === RoLoginState.LOGGED_OUT) return RoLoginState.LOGGED_OUT;
  return RoLoginState.UNKNOWN;
}

/**
 * 从计划里推出「等待登录态」的超时（毫秒）。
 *
 * ## 口径
 *
 * - 只看 **启用**（`enabled != 0`）且 **声明了 `requires: [login]`** 的条目；
 * - 只看 `condition_timeout_ms > 0` 的条目（`0` = **不等待** → 没有期限 → 不参与）；
 * - 取这些条目里 **最小** 的那个。
 *
 * ## 为什么取最小
 *
 * `login_state` 是 **整份计划共用一个** 的字段（core-abi.md §2），
 * 而 `condition_timeout_ms` 是 **每条 entry 各有** 的。
 * → 只能有一个「全计划通用」的超时点，
 * 而 **最早的等待到期就该翻转它**（晚的等到那时也已经到期了）。
 *
 * ## 缺省值
 *
 * 没有任何条目带正数的等待期限 → 返回 `0` = **不计时**（永不超时）。
 */
export function deriveLoginConditionTimeoutMs(plan: RoPlan | null): number {
  if (plan === null) return 0;
  let best = Number.POSITIVE_INFINITY;
  for (const entry of plan.entries) {
    if (entry.enabled === 0) continue;
    if (entry.requiresLogin === 0) continue;
    if (entry.conditionTimeoutMs <= 0) continue;
    if (entry.conditionTimeoutMs < best) best = entry.conditionTimeoutMs;
  }
  return Number.isFinite(best) ? best : 0;
}

/** RO 的宿主编排器（Cocos / H5 场景的纯 JS 实现）。 */
export class RoOrchestrator implements RoRuntime {
  /** 逻辑计划；`null` = 已降级为「全部手动初始化」。 */
  private readonly plan: RoPlan | null;

  /** 每个 entry 的 `adapter_id`（下标与 `plan.entries` 一一对应）。 */
  private readonly adapterIds: number[];

  /**
   * `sdk_id` → 适配器。
   *
   * > ⚠️ **这里用的是 SPI 那份注册表**（`adapters/adapter-api-ts/`），
   * >   **不是**本文件自己建的一张 Map ——
   * >   自己建一份就等于「注册表语义」有两处实现，
   * >   而两处迟早漂（例如「同一个 `sdk_id` 注册两次」该抛还是该覆盖，
   * >   只有注册表那一处说了算，见 `spec/adapter-interface.md` §3.3.3）。
   */
  private readonly registry: RoAdapterRegistry;

  /** `sdk_id` → entries 下标（宿主自己建表，避免每次遍历）。 */
  private readonly entryIndexBySdkId: Map<number, number>;

  /** 时钟（毫秒）。 */
  private readonly now: () => number;

  /** 日志回调（`null` = 静默）。 */
  private readonly logger: RoLogger | null;

  /** 「等待登录态」的超时（毫秒）；`0` = 不计时。 */
  private readonly loginConditionTimeoutMs: number;

  /**
   * init 预算执行器（宿主职责，**不属于 Core**）。
   *
   * > `core-abi.md` §5.4：`budget(4)` 由宿主产出 —— Core 是零时钟的纯函数，
   * > 它**永远不产出** `budget(4)`。
   */
  private readonly budget: RoBudgetExecutor;

  /** 当前状态（宿主持有，Core 只读）。 */
  private state: RoState = {
    consentState: RoConsentState.UNKNOWN,
    loginState: RoLoginState.UNKNOWN,
    executedMask: 0,
    skippedMask: 0,
    triggeredMask: 0,
  };

  /** 「开始等待登录态」的时刻（毫秒）；`-1` = 当前不在等待。 */
  private waitingSinceMs = -1;

  /** 是否已 `dispose()`。 */
  private disposed = false;

  constructor(options: RoOptions) {
    this.plan = options.plan ?? null;
    this.adapterIds = options.adapterIds ?? [];
    this.now = options.now ?? Date.now;
    this.logger = options.logger ?? null;
    this.loginConditionTimeoutMs =
      options.loginConditionTimeoutMs ?? deriveLoginConditionTimeoutMs(this.plan);

    // init 预算：**默认取计划里的 `init_budget_ms`**（Swift 端同口径），
    // 宿主可以显式覆盖（想要更紧的预算时）。
    // 计划缺失（fail-safe 降级）→ **不限预算**（与 Swift 端降级路径同口径）。
    this.budget = new RoBudgetExecutor(
      options.initBudgetMs ?? this.plan?.initBudgetMs ?? RoBudgetExecutor.UNLIMITED,
    );

    this.registry = createRoAdapterRegistry(options.adapters ?? []);

    this.entryIndexBySdkId = new Map();
    const entries = this.plan?.entries ?? [];
    for (let i = 0; i < entries.length; i += 1) {
      this.entryIndexBySdkId.set(entries[i].sdkId, i);
    }
  }

  /** 是否已降级为「全部手动初始化」（计划缺失或非法）。 */
  get isDegraded(): boolean {
    return this.plan === null;
  }

  /** 当前状态快照（只读副本）。 */
  getState(): RoState {
    return { ...this.state };
  }

  // ------------------------------------------------------------------ 触发源

  /** 同意状态变化（`0=unknown 1=granted 2=denied`）。 */
  onConsentChanged(consentState: number): void {
    if (this.disposed) return;
    // 宿主职责（core-abi.md §5.2.1）：从「不可初始化」迁移到 `granted` 时，
    // **清空整个 skipped_mask**（否则「先拒绝后同意」永远初始化不了）。
    const wasBlocked = this.state.consentState !== RoConsentState.GRANTED;
    this.state = { ...this.state, consentState };
    if (wasBlocked && consentState === RoConsentState.GRANTED) {
      this.state = { ...this.state, skippedMask: 0 };
    }
    this.dispatch(RoEvent.CONSENT_CHANGED);
  }

  /**
   * 登录状态变化（`0=unknown 1=logged_in 2=logged_out`）。
   *
   * 顺序与 Kotlin 的 `RoLoginCoordinator.onLoginChanged` 一致：
   * **归一化 → 更新计时 → 派发 → 检查超时**。
   */
  onLoginChanged(loginState: number): void {
    if (this.disposed) return;
    const normalized = normalizeLoginState(loginState);
    this.state = { ...this.state, loginState: normalized };
    if (normalized === RoLoginState.UNKNOWN) {
      // 还在等：开始（或继续）计时。
      // ⚠️ 重复上报 **不能** 重置计时，否则「一直报 unknown」会让超时永远不到。
      if (this.waitingSinceMs < 0) this.waitingSinceMs = this.now();
    } else {
      this.waitingSinceMs = -1;
    }
    this.dispatch(RoEvent.LOGIN_CHANGED);
    this.checkTimeout();
  }

  /** 首帧渲染完成。 */
  onFirstFrame(): void {
    if (this.disposed) return;
    this.dispatch(RoEvent.FIRST_FRAME);
  }

  /** 主机空闲。 */
  onIdle(): void {
    if (this.disposed) return;
    this.dispatch(RoEvent.IDLE);
  }

  /** 业务手动触发。 */
  onManual(): void {
    if (this.disposed) return;
    this.dispatch(RoEvent.MANUAL);
  }

  /**
   * 周期性调用（**≤ 1 秒一次**，见 `spec/core-abi.md` §5.3.1）。
   *
   * > **不调就永远不会超时** —— 「用户一直没登录」这件事没有任何推送，
   * > 只能靠轮询发现。
   */
  tick(): void {
    if (this.disposed) return;
    this.checkTimeout();
  }

  /** 释放（停掉计时与派发）。 */
  dispose(): void {
    this.disposed = true;
    this.waitingSinceMs = -1;
    // ⚠️ 注册表是**不可变**的（SPI 的契约），所以这里**没有** `clear()` 可调。
    //   `dispose()` 的语义是「不再派发」，不是「释放适配器引用」——
    //   适配器由调用方持有，宿主没有替它做主的道理。
  }

  // ------------------------------------------------------------------ 内部

  /** 派发一个事件给 Core，并把产出的动作落到宿主状态上。 */
  private dispatch(event: number): void {
    const plan = this.plan;
    if (plan === null) return; // fail-safe 降级：全部手动初始化
    if (this.disposed) return;

    // 宿主职责（core-abi.md §5.2）：调用 Core **之前**把 bit(event) 置入 triggered_mask。
    this.state = {
      ...this.state,
      triggeredMask: (this.state.triggeredMask | (1 << event)) >>> 0,
    };

    const out: RoAction[] = [];
    const ok = onEvent(plan, event, this.now(), this.state, out);
    if (!ok) return; // 非法计划 → 空动作集（绝不抛异常）

    for (const action of out) {
      if (action.action === RoActionType.INIT_SDK) {
        // ⚠️ 先置 executed_mask，再执行 —— 否则适配器里同步再触发事件会重复初始化。
        //    否决了再**撤回**（core-abi.md §5.2.2）：适配器**没被调用** ⇒ 这一位归 skipped_mask。
        this.state = {
          ...this.state,
          executedMask: (this.state.executedMask | bitOf(action.sdkId)) >>> 0,
        };
        const entry = this.entryOf(action.sdkId);
        if (entry === undefined) {
          // 计划里没有这条 entry（防御性路径）：适配器根本没被调用 → 改记 skipped。
          this.markSkipped(action.sdkId);
          continue;
        }
        const adapterInvoked = this.executeInit(entry, this.adapterIdOf(action.sdkId));
        if (!adapterInvoked) {
          // 宿主否决了这次初始化 → 这一位不能留在 executed_mask 里
          // （否则依赖方会被误判成「被依赖方已就绪」）。
          this.markSkipped(action.sdkId);
        }
      } else if (action.action === RoActionType.SKIP_SDK) {
        this.state = {
          ...this.state,
          skippedMask: (this.state.skippedMask | bitOf(action.sdkId)) >>> 0,
        };
      }
      // Core 只产出 init / skip 两种动作（core-abi.md §4.2）
    }
  }

  /**
   * 执行一次 init（转发给适配器；**适配器抛异常不得带崩宿主**）。
   *
   * ## 否决点（本端已实现的两个）
   *
   * | 顺序 | 否决点 | 判据 |
   * |---|---|---|
   * | ① | **预算耗尽** | `budget.isExhausted()` → **适配器根本没被调用** |
   * | ② | **适配器未注册** | 注册表里没有这个 `sdk_id` → **适配器根本没被调用** |
   *
   * 另两个（**禁用闸门命中** / **熔断打开**）需要本包还没有的
   * 「SDK 禁用注册表」与「Health Guard」→ 属 T7.8 的范围。
   *
   * @returns 适配器的 `init` **有没有被真的调用** —— 宿主回写位图的**唯一判据**
   *          （core-abi.md §5.2.2）。`false` = 宿主在动手之前就否决了
   *          → 那一位要改记 `skipped_mask`。
   */
  private executeInit(entry: RoSdkEntry, adapterId: number): boolean {
    // ① 预算耗尽 → 否决（**适配器根本没被调用**）。
    //    与 Kotlin / Swift **同序**：预算在「找适配器」**之前**判
    //    （Kotlin `HostExecutor.executeInit` 的 ② 在 ③ 之前）。
    if (this.budget.isExhausted()) {
      this.log("warn", `sdk_id ${entry.sdkId} 的 init 预算已耗尽 —— 跳过初始化`);
      return false;
    }

    // ② 找适配器：未注册 → 否决（同样**根本没被调用**）。
    const adapter = this.registry.get(entry.sdkId);
    if (adapter === undefined) {
      this.log("warn", `sdk_id ${entry.sdkId} 没有注册适配器 —— 跳过初始化`);
      return false;
    }
    const context: RoAdapterContext = {
      sdkId: entry.sdkId,
      adapterId,
      trigger: entry.trigger,
      // Core 产出的 init 动作，reason 恒为「对应 trigger 的原因码」（8..11）。
      reason: triggerReason(entry.trigger),
      // ⚠️ **超时预算 = min(条目自带的超时, 剩余预算)**
      //    （`spec/adapter-interface.md` §3.3.2 第 2 条 —— 这条**就是写给 Web 端的**）：
      //    单个 SDK 不能吃掉整个冷启动预算。
      timeoutMs: this.budget.effectiveTimeoutMs(entry.timeoutMs),
      nowMs: this.now(),
    };

    const startedAt = this.now();
    try {
      const result = adapter.init(context);
      const afterSync = this.now();
      // 同步部分的耗时先记账（同步适配器到这里就结束了）。
      this.budget.record(afterSync - startedAt);
      // 适配器可以返回 Promise；**拒绝**要被吞掉并记日志（不能变成未处理的 rejection）。
      if (result !== undefined && result !== null && typeof result.then === "function") {
        result.then(
          () => {
            // 异步部分的耗时**也要**记账（端到端实测，与两端同口径）。
            this.budget.record(this.now() - afterSync);
          },
          (error: unknown) => {
            // ⚠️ **无论成败都记账**（`spec/adapter-interface.md` §4）。
            this.budget.record(this.now() - afterSync);
            this.log("error", `sdk_id ${entry.sdkId} 的适配器初始化失败: ${describe(error)}`);
          },
        );
      }
    } catch (error) {
      // ⚠️ **抛异常也要记账**（`spec/adapter-interface.md` §4「无论成败 → 累加 init 预算」）：
      //    失败的 init **同样占用了冷启动时间**，不记账就等于「白送一份预算」。
      this.budget.record(this.now() - startedAt);
      this.log("error", `sdk_id ${entry.sdkId} 的适配器初始化抛异常: ${describe(error)}`);
    }
    // 适配器**确实被调用了**（哪怕它抛了异常 / 返回了 rejected Promise）→
    // 这次初始化机会已经用掉 → 保持 `executed_mask`（core-abi.md §5.2.2）。
    return true;
  }

  /**
   * 把 `sdk_id` 的位**从 `executed_mask` 撤回**，并置入 `skipped_mask`。
   *
   * 宿主**否决**了一次初始化（适配器**根本没被调用**：预算耗尽 / 熔断打开 /
   * 禁用闸门命中 / 适配器未注册）时调用 —— core-abi.md §5.2.2。
   *
   * ## 为什么必须**撤回**，而不是「只置 skipped」
   *
   * `executed_mask` 的语义是「**已执行过**」（幂等去重）。
   * 留着它 → Core 第 d 步把「被依赖方已就绪」当成事实 → **依赖方照常初始化**，
   * 而被依赖方其实压根没起来。
   * 冻结向量 `v035_budget_exhausted_by_host` 写的就是另一条：
   * 宿主把 sdk 0 标记为 skipped → 依赖方 sdk 1 被 `depend_blocked(7)` 连带跳过。
   *
   * ## 为什么撤回之后**不会**被再初始化一次
   *
   * 撤回后这一位落在 `skipped_mask` 里，而 Core 第 b2 步对 `skipped_mask`
   * 同样幂等 → 后续事件**不会**再产出这个 SDK 的 `init`。
   */
  private markSkipped(sdkId: number): void {
    const bit = bitOf(sdkId);
    this.state = {
      ...this.state,
      executedMask: (this.state.executedMask & ~bit) >>> 0,
      skippedMask: (this.state.skippedMask | bit) >>> 0,
    };
  }

  /** 检查「等待登录态」是否已超时。 */
  private checkTimeout(): void {
    if (this.loginConditionTimeoutMs <= 0) return;
    if (this.state.loginState !== RoLoginState.UNKNOWN) return;
    const since = this.waitingSinceMs;
    const now = this.now();
    if (since < 0) {
      // 第一次检查：从现在开始计时。
      this.waitingSinceMs = now;
      return;
    }
    if (now - since < this.loginConditionTimeoutMs) return;

    // 超时 → 宿主用 logged_out 表达「等不到了」（core-abi.md §5.3）。
    this.state = { ...this.state, loginState: RoLoginState.LOGGED_OUT };
    this.waitingSinceMs = -1;
    this.dispatch(RoEvent.LOGIN_CHANGED);
  }

  /** 按 `sdk_id` 找 entry。 */
  private entryOf(sdkId: number): RoSdkEntry | undefined {
    const index = this.entryIndexBySdkId.get(sdkId);
    if (index === undefined) return undefined;
    return this.plan?.entries[index];
  }

  /** 按 `sdk_id` 找 `adapter_id`。 */
  private adapterIdOf(sdkId: number): number {
    const index = this.entryIndexBySdkId.get(sdkId);
    if (index === undefined) return 0;
    return this.adapterIds[index] ?? 0;
  }

  /** 记一条日志（没给 logger 就静默）。 */
  private log(level: "info" | "warn" | "error", message: string): void {
    this.logger?.(level, message);
  }
}

/** 把任意异常变成一句人能读的文本。 */
function describe(error: unknown): string {
  if (error instanceof Error) return error.message;
  return String(error);
}
