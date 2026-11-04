// =============================================================================
// RO Cocos 绑定 —— **包入口**
//
// ## 一行接入
//
// ```ts
// import { createRo, loadPlan } from "@ro/cocos";
//
// const loaded = loadPlan(bytes);          // plan.bin → 逻辑计划（失败则整份拒绝）
// const ro = createRo({
//   plan: loaded.ok ? loaded.loaded.plan : null,
//   adapterIds: loaded.ok ? loaded.loaded.adapterIds : [],
//   adapters: [ga4Adapter, fbAdapter],
// });
// ro.onFirstFrame();
// ```
//
// ## 这个包是什么
//
// **Cocos Creator 3.x 的 JS 层绑定**：把 RO 的「按需初始化 SDK」能力
// 接进游戏，**不碰原生**（H5 场景零原生桥），**零运行时依赖**，
// **直接发 TypeScript 源码**（与 `@ro/core` 同款，没有构建步骤）。
//
// ## 目录
//
// | 文件 | 职责 |
// |------|------|
// | `src/plan.ts` | `plan.bin` 的**严格**解码器（任何一处对不上 → 整份拒绝） |
// | `src/sha256.ts` | 纯 TypeScript 的 SHA-256（**不依赖 `node:crypto`**） |
// | `src/budget.ts` | init 预算执行器（**宿主职责**，与 Kotlin / Swift 同口径） |
// | `src/orchestrator.ts` | 宿主编排器（core-abi.md §5.2 的**六条**宿主义务落地 + **两个**否决点） |
// | `src/cocos.ts` | Cocos 生命周期胶水（**由用户注入 `cc` 的 API**） |
// | `src/types.ts` | 对外类型 |
//
// ## ⚠️ 为什么 SHA-256 要自己写
//
// `plan.bin` 的静态段 hash 必须在**端上**校验（plan-layout.md §2.1 第 2 条）。
// 用 `node:crypto` 的话：
//   · **浏览器 / H5 没有 `node:crypto`** → 打包直接失败；
//   · `crypto.subtle` 是**异步**的，而且**只在安全上下文（HTTPS / localhost）**存在
//     → 明文 HTTP 的 H5 页面直接没有它。
// → 自己写一份同步的纯 TS 实现，**到处都能跑**。
// （本包有与 Node `crypto` 对拍的测试 —— 见 `test/sha256.test.ts`。）
// =============================================================================

import { RoOrchestrator } from "./orchestrator.ts";
import type { RoOptions, RoRuntime } from "./types.ts";

export { RoOrchestrator, deriveLoginConditionTimeoutMs, normalizeLoginState } from "./orchestrator.ts";
export { RoBudgetExecutor } from "./budget.ts";
export { loadPlan } from "./plan.ts";
export {
  PLAN_CORE_ABI_VERSION,
  PLAN_ENTRY_SIZE,
  PLAN_FORMAT_VERSION,
  PLAN_HEADER_SIZE,
  PLAN_MAGIC,
  PLAN_MAX_ADAPTER_ID,
  PLAN_MAX_ENTRIES,
  PLAN_MAX_SDK_ID,
  PLAN_OVERRIDE_SIZE,
  PLAN_STATIC_HEADER_SIZE,
} from "./plan.ts";
export { attachCocos } from "./cocos.ts";
export { sha256Hex } from "./sha256.ts";

export type {
  LoadedPlan,
  PlanHeader,
  PlanLoadResult,
} from "./plan.ts";
export type { CocosHooks } from "./cocos.ts";
export type {
  RoAdapter,
  RoAdapterContext,
  RoLogLevel,
  RoLogger,
  RoOptions,
  RoRuntime,
} from "./types.ts";

// Core 的常量一并转出 ——
// 免得用户为了写 `ro.onConsentChanged(RoConsentState.GRANTED)` 还要多引一个包。
export {
  RoActionType,
  RoConditionTimeout,
  RoConsentMode,
  RoConsentState,
  RoEvent,
  RoLoginState,
  RoReason,
  RoTrigger,
} from "../../../typescript/src/abi.ts";

/**
 * 创建 RO 运行期。
 *
 * ## 最小用法
 *
 * ```ts
 * const ro = createRo({ plan, adapters: [ga4, fb] });
 * ```
 *
 * ## fail-safe
 *
 * `plan` 传 `null`（或 `loadPlan` 拒绝了这份 `plan.bin`）→ 运行期 **什么都不做**，
 * `ro.isDegraded === true` —— 游戏走「全部手动初始化」的老路径。
 * **绝不崩溃、绝不部分加载**（plan-layout.md §2.1 第 3 条）。
 *
 * @param options 见 {@link RoOptions}。
 * @returns 运行期。
 */
export function createRo(options: RoOptions): RoRuntime {
  return new RoOrchestrator(options);
}
