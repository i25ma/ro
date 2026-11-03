// =============================================================================
// RO Core —— TypeScript 入口
//
// **第三份实现**（Kotlin / Swift 之外）。
// 与另两端共享唯一的行为契约 `golden/core/vectors.json`，
// 输出必须 **逐字节相同**（由 `scripts/check-golden.sh` 三端比对）。
//
// 用法：
//
// ```ts
// import { onEvent, type RoAction, type RoPlan, type RoState } from "@ro/core";
//
// const actions: RoAction[] = [];
// onEvent(plan, 1, Date.now(), state, actions);
// ```
// =============================================================================

export {
  RoEvent,
  RoActionType,
  RoReason,
  RoTrigger,
  RoConsentMode,
  RoConditionTimeout,
  RoConsentState,
  RoLoginState,
  RoCore,
  triggerReason,
} from "./abi.ts";

export type {
  RoAction,
  RoPlan,
  RoSdkEntry,
  RoState,
} from "./abi.ts";

export { onEvent, isLegal } from "./core.ts";
export { parseVectors } from "./vectors.ts";
export type { GoldenCase, GoldenVector } from "./vectors.ts";
export { formatLine, formatTriples, run } from "./golden-runner.ts";
export type { GoldenRunResult } from "./golden-runner.ts";
