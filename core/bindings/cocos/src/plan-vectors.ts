// =============================================================================
// RO Cocos 绑定 —— 冻结向量的**解码 + 规范化**
//
// ## 它解决什么问题
//
// `golden/plan/vectors.json` 里的 `expect` 是 **snake_case** 的逻辑计划
// （那是 Python 参考编码器写出来的**契约**）；
// 而 TS 端的 `RoPlan` 是 **camelCase** 的。
//
// 两边对不上时，「TS 解码器能不能还原契约」这件事就**没法比**了。
// → 本模块把 TS 的解码结果**规范化成与 `expect` 同形**，
// 于是「逐字段相等」这件事变成一次**机械的结构比较**。
//
// ## 为什么规范化只在**一处**
//
// 规范化逻辑如果散落在测试、runner、门禁三处 → 三处迟早漂。
// → 全部走 `decodeVector()`，改一处就够。
//
// ## 为什么**不**在这里做比较
//
// 比较逻辑另有两份（TypeScript 侧在 `test/vectors.test.ts`，Python 侧在
// `tools/check_cocos_binding.py`）—— **两份独立实现**。
// 一份比较逻辑写错了、另一份恰好也写错了，才会一起放过一个缺陷。
// 两份独立实现同时犯同一个错的概率极低 —— 这正是「三端各写各的、
// 再逐字节比对」这套办法的全部价值。
// =============================================================================

import { loadPlan } from "./plan.ts";

/** 一条 entry 的**规范化**形状（与 `expect.plan.entries[]` 同形）。 */
export interface CanonicalEntry {
  sdk_id: number;
  adapter_id: number;
  priority: number;
  trigger: number;
  requires_consent: number;
  requires_login: number;
  on_main_thread: number;
  timeout_ms: number;
  condition_timeout_ms: number;
  on_condition_timeout: number;
  deps_mask: number;
  enabled: number;
}

/** 规范化后的逻辑计划（与 `expect.plan` 同形）。 */
export interface CanonicalPlan {
  entry_count: number;
  consent_mode: number;
  consent_timeout_ms: number;
  on_timeout_deny: number;
  init_budget_ms: number;
  entries: CanonicalEntry[];
}

/** 「加载成功」的规范化结果（与 `expect` 同形）。 */
export interface CanonicalLoaded {
  kind: "loaded";
  plan: CanonicalPlan;
  adapter_ids: number[];
  plan_id: string;
  static_hash: string;
}

/** 「整份拒绝」的规范化结果。 */
export interface CanonicalRejected {
  kind: "rejected";
  /** 人类可读的拒绝理由（**文本不是契约** —— 契约只是它含某个关键词）。 */
  reason: string;
}

/** 规范化后的向量结果。 */
export type CanonicalVector = CanonicalLoaded | CanonicalRejected;

/** 冻结向量文件里的一条向量（`golden/plan/vectors.json`）。 */
export interface PlanVector {
  id: string;
  description?: string;
  plan_b64: string;
  expect: {
    kind: string;
    plan?: Record<string, unknown>;
    adapter_ids?: number[];
    plan_id?: string;
    static_hash?: string;
    reason_contains?: string;
  };
}

/**
 * 把 base64 的 `plan_b64` 解成字节。
 *
 * ⚠️ **base64 解码失败必须抛出去** —— 不能吞成空字节：
 *    空字节会被解码器判成「太短」→ 变成一条「拒绝」→
 *    而期望值说的是「加载成功」→ 会被抓出来；
 *    但如果期望值碰巧也是「拒绝」，就**静默放过**了。
 *    → 解码失败必须**当场炸**，让调用方立刻知道「输入本身坏了」。
 */
export function decodePlanB64(planB64: string): Uint8Array {
  const binary = atob(planB64);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i += 1) {
    bytes[i] = binary.charCodeAt(i) & 0xff;
  }
  return bytes;
}

/**
 * 解一条向量 → 规范化结果。
 *
 * @param vector 冻结向量文件里的一条。
 * @returns 规范化结果（加载成功 / 整份拒绝）。
 */
export function decodeVector(vector: PlanVector): CanonicalVector {
  const bytes = decodePlanB64(vector.plan_b64);
  const result = loadPlan(bytes);
  if (!result.ok) {
    return { kind: "rejected", reason: result.reason };
  }
  const loaded = result.loaded;
  const entries: CanonicalEntry[] = loaded.plan.entries.map((entry, index) => ({
    sdk_id: entry.sdkId,
    adapter_id: loaded.adapterIds[index] ?? 0,
    priority: entry.priority,
    trigger: entry.trigger,
    requires_consent: entry.requiresConsent,
    requires_login: entry.requiresLogin,
    on_main_thread: entry.onMainThread,
    timeout_ms: entry.timeoutMs,
    condition_timeout_ms: entry.conditionTimeoutMs,
    on_condition_timeout: entry.onConditionTimeout,
    deps_mask: entry.depsMask,
    enabled: entry.enabled,
  }));
  return {
    kind: "loaded",
    plan: {
      entry_count: loaded.plan.entryCount,
      consent_mode: loaded.plan.consentMode,
      consent_timeout_ms: loaded.plan.consentTimeoutMs,
      on_timeout_deny: loaded.plan.onTimeoutDeny,
      init_budget_ms: loaded.plan.initBudgetMs,
      entries,
    },
    adapter_ids: [...loaded.adapterIds],
    plan_id: loaded.planId,
    static_hash: loaded.staticHash,
  };
}
