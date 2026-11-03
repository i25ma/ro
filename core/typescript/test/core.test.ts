// =============================================================================
// RO Core —— 语义单测（TypeScript 第三份实现）
//
// 与 Kotlin（`CoreCoverageTest`）/ Swift（`RoCoreTests`）**同口径**：
// 同一份语义，两端各写一遍 —— 因为「各自自洽的测试，证不了跨端一致」。
// 跨端一致性由 `golden/core/vectors.json` 的 **逐字节比对** 负责。
// =============================================================================

import { test } from "node:test";
import assert from "node:assert/strict";

import {
  RoActionType,
  RoConditionTimeout,
  RoConsentState,
  RoLoginState,
  RoReason,
  isLegal,
  onEvent,
} from "../src/index.ts";
import type { RoAction, RoPlan, RoSdkEntry, RoState } from "../src/index.ts";

function entry(overrides: Partial<RoSdkEntry> = {}): RoSdkEntry {
  return {
    sdkId: 0,
    priority: 100,
    trigger: 1,
    requiresConsent: 0,
    requiresLogin: 0,
    onMainThread: 0,
    timeoutMs: 200,
    conditionTimeoutMs: 0,
    onConditionTimeout: 0,
    depsMask: 0,
    enabled: 1,
    ...overrides,
  };
}

function plan(entries: RoSdkEntry[], entryCount?: number): RoPlan {
  return {
    entries,
    entryCount: entryCount ?? entries.length,
    consentMode: 0,
    consentTimeoutMs: 800,
    onTimeoutDeny: 1,
    initBudgetMs: 350,
  };
}

function state(overrides: Partial<RoState> = {}): RoState {
  return {
    consentState: RoConsentState.UNKNOWN,
    loginState: RoLoginState.UNKNOWN,
    executedMask: 0,
    skippedMask: 0,
    triggeredMask: 0,
    ...overrides,
  };
}

function run(
  thePlan: RoPlan,
  theState: RoState,
  event: number = 1,
): { ok: boolean; actions: RoAction[] } {
  const actions: RoAction[] = [];
  const ok = onEvent(thePlan, event, 0, theState, actions);
  return { ok, actions };
}

// ---- 非法输入 -------------------------------------------------------------

test("非法 plan（entry_count > 32）→ 空动作集 + 返回 false", () => {
  const thePlan = plan([entry()], 99);
  const result = run(thePlan, state({ triggeredMask: 0b1111 }));
  assert.equal(result.ok, false);
  assert.deepEqual(result.actions, []);
});

test("plan 为 null / state 为 null → 返回 false 且不产出动作", () => {
  const actions: RoAction[] = [];
  assert.equal(onEvent(null, 1, 0, state(), actions), false);
  assert.deepEqual(actions, []);
  assert.equal(onEvent(plan([entry()]), 1, 0, null, actions), false);
  assert.deepEqual(actions, []);
});

test("isLegal：entry_count 与 entries 长度 **不要求相等**，只卡上限", () => {
  assert.equal(isLegal(plan([entry()], 99)), false);
  assert.equal(isLegal(plan([entry()], 1)), true);
  assert.equal(isLegal(plan([], 0)), true);
});

// ---- 同意门闩 -------------------------------------------------------------

test("同意未满足 → skip（denied=1 / unknown=2），且 **不再检查 trigger**", () => {
  const thePlan = plan([entry({ requiresConsent: 1 })]);

  const denied = run(thePlan, state({ consentState: RoConsentState.DENIED }));
  assert.deepEqual(denied.actions, [
    { action: RoActionType.SKIP_SDK, sdkId: 0, reason: RoReason.CONSENT_DENIED },
  ]);

  const unknown = run(thePlan, state({ consentState: RoConsentState.UNKNOWN }));
  assert.deepEqual(unknown.actions, [
    { action: RoActionType.SKIP_SDK, sdkId: 0, reason: RoReason.CONSENT_UNKNOWN },
  ]);
});

test("同意已给 → init（reason = 8 + trigger）", () => {
  const thePlan = plan([entry({ requiresConsent: 1, trigger: 3 })]);
  const result = run(
    thePlan,
    state({ consentState: RoConsentState.GRANTED, triggeredMask: 0b1000 }),
  );
  assert.deepEqual(result.actions, [
    { action: RoActionType.INIT_SDK, sdkId: 0, reason: RoReason.TRIGGER_MANUAL },
  ]);
});

// ---- 幂等 / 禁用 ----------------------------------------------------------

test("已执行（executed_mask）→ 不产出动作", () => {
  const thePlan = plan([entry()]);
  const result = run(thePlan, state({ executedMask: 0b1, triggeredMask: 0b1111 }));
  assert.deepEqual(result.actions, []);
});

test("已跳过（skipped_mask）→ 不产出动作", () => {
  const thePlan = plan([entry()]);
  const result = run(thePlan, state({ skippedMask: 0b1, triggeredMask: 0b1111 }));
  assert.deepEqual(result.actions, []);
});

test("被禁用（enabled = 0）→ **连 skip 都不产出**", () => {
  const thePlan = plan([entry({ enabled: 0, requiresConsent: 1 })]);
  const result = run(thePlan, state({ consentState: RoConsentState.DENIED }));
  assert.deepEqual(result.actions, []);
});

// ---- trigger 闩锁 ---------------------------------------------------------

test("trigger 还没到（triggered_mask 没有该位）→ pending", () => {
  const thePlan = plan([entry({ trigger: 1 })]);
  const result = run(thePlan, state({ triggeredMask: 0b0000 }));
  assert.deepEqual(result.actions, []);
});

test("trigger 已到 → init", () => {
  const thePlan = plan([entry({ trigger: 1 })]);
  const result = run(thePlan, state({ triggeredMask: 0b0010 }));
  assert.deepEqual(result.actions, [
    { action: RoActionType.INIT_SDK, sdkId: 0, reason: RoReason.TRIGGER_FIRST_FRAME },
  ]);
});

// ---- 登录条件 -------------------------------------------------------------

test("需要登录但未登录 → pending（不 init、不 skip）", () => {
  const thePlan = plan([entry({ requiresLogin: 1 })]);
  const result = run(thePlan, state({ triggeredMask: 0b1111 }));
  assert.deepEqual(result.actions, []);
});

test("登出 + init_anyway → init（且 **跳过 trigger 检查**）", () => {
  const thePlan = plan([
    entry({ requiresLogin: 1, onConditionTimeout: RoConditionTimeout.INIT_ANYWAY }),
  ]);
  const result = run(thePlan, state({ loginState: RoLoginState.LOGGED_OUT }));
  assert.deepEqual(result.actions, [
    { action: RoActionType.INIT_SDK, sdkId: 0, reason: RoReason.TRIGGER_FIRST_FRAME },
  ]);
});

test("已登录 → init", () => {
  const thePlan = plan([entry({ requiresLogin: 1 })]);
  const result = run(
    thePlan,
    state({ loginState: RoLoginState.LOGGED_IN, triggeredMask: 0b0010 }),
  );
  assert.deepEqual(result.actions, [
    { action: RoActionType.INIT_SDK, sdkId: 0, reason: RoReason.TRIGGER_FIRST_FRAME },
  ]);
});

// ---- 顺序依赖 -------------------------------------------------------------

test("被依赖方尚未执行 → pending", () => {
  const thePlan = plan([entry({ sdkId: 1, depsMask: 0b1 })]);
  const result = run(thePlan, state({ triggeredMask: 0b1111 }));
  assert.deepEqual(result.actions, []);
});

test("被依赖方已被跳过 → 连带跳过（reason = 7）", () => {
  const thePlan = plan([entry({ sdkId: 1, depsMask: 0b1 })]);
  const result = run(thePlan, state({ skippedMask: 0b1, triggeredMask: 0b1111 }));
  assert.deepEqual(result.actions, [
    { action: RoActionType.SKIP_SDK, sdkId: 1, reason: RoReason.DEPEND_BLOCKED },
  ]);
});

test("被依赖方已执行 → init", () => {
  const thePlan = plan([entry({ sdkId: 1, depsMask: 0b1 })]);
  const result = run(
    thePlan,
    state({ executedMask: 0b1, triggeredMask: 0b0010 }),
  );
  assert.deepEqual(result.actions, [
    { action: RoActionType.INIT_SDK, sdkId: 1, reason: RoReason.TRIGGER_FIRST_FRAME },
  ]);
});

// ---- 位掩码边界（sdk_id = 31）--------------------------------------------

test("sdk_id = 31 的位必须正确（JS 的位运算是 32 位有符号的）", () => {
  const thePlan = plan([entry({ sdkId: 31 })]);
  const executed = run(thePlan, state({ executedMask: 0x80000000, triggeredMask: 0b1111 }));
  assert.deepEqual(executed.actions, []);

  const fresh = run(thePlan, state({ triggeredMask: 0b1111 }));
  assert.deepEqual(fresh.actions, [
    { action: RoActionType.INIT_SDK, sdkId: 31, reason: RoReason.TRIGGER_FIRST_FRAME },
  ]);
});
