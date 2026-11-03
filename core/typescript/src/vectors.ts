// =============================================================================
// golden 向量的读取（`golden/core/vectors.json`）
//
// 与 Kotlin（`com.ro.golden.GoldenVectors`）/ Swift（`RoGoldenSupport.GoldenVectors`）
// **同口径**：字段名与 `spec/core-abi.md` 的 C 结构体同名（snake_case），
// 缺省值与参考实现（`ro/tools/gen_core_vectors.py`）一致。
// =============================================================================

import type { RoAction, RoPlan, RoSdkEntry, RoState } from "./abi.ts";

/** 一个 golden 向量（`golden/core/vectors.json` 的一个元素）。 */
export interface GoldenVector {
  /** 向量编号（例如 `v001_consent_gate`）。 */
  id: string;
  /** 这组用例锁住的语义。 */
  description: string;
  /** 逻辑计划（`entries` 顺序 = 拓扑序）。 */
  plan: RoPlan;
  /** 用例列表。 */
  cases: GoldenCase[];
}

/** 一个 golden 用例。 */
export interface GoldenCase {
  /** 用例名（输出行的 `<vector_id>/<case_name>` 后半段）。 */
  name: string;
  /** 运行期状态（**已含** `bit(event)`，见 `golden/core/README.md`）。 */
  state: RoState;
  /** 事件编号。 */
  event: number;
  /** 事件发生时刻（毫秒）。 */
  nowMs: number;
  /** 期望的动作序列（顺序必须与 Core 的输出 **完全一致**）。 */
  expect: RoAction[];
}

/** 读一个整数字段；类型不对时用缺省值（与 Kotlin 的 `int(key, fallback)` 同口径）。 */
function intOf(source: Record<string, unknown>, key: string, fallback: number): number {
  const value = source[key];
  if (typeof value === "number" && Number.isFinite(value)) {
    return Math.trunc(value);
  }
  return fallback;
}

/** 读一个字符串字段。 */
function strOf(source: Record<string, unknown>, key: string, fallback: string): string {
  const value = source[key];
  return typeof value === "string" ? value : fallback;
}

/** 读一个数组字段；不是数组时当空数组。 */
function arrayOf(source: Record<string, unknown>, key: string): unknown[] {
  const value = source[key];
  return Array.isArray(value) ? value : [];
}

/** 把任意 JSON 值当成对象；不是对象就抛错（与 Kotlin 的 `asObject()` 同口径）。 */
function asObject(value: unknown, where: string): Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    throw new Error(`期望 JSON 对象，实际不是：${where}`);
  }
  return value as Record<string, unknown>;
}

function parseEntry(element: unknown, index: number): RoSdkEntry {
  const e = asObject(element, `plan.entries[${index}]`);
  return {
    sdkId: intOf(e, "sdk_id", 0),
    priority: intOf(e, "priority", 0),
    // 缺省触发器是 firstFrame（与 Kotlin 的 `RoTrigger.FIRST_FRAME` 同值）。
    trigger: intOf(e, "trigger", 1),
    requiresConsent: intOf(e, "requires_consent", 0),
    requiresLogin: intOf(e, "requires_login", 0),
    onMainThread: intOf(e, "on_main_thread", 0),
    timeoutMs: intOf(e, "timeout_ms", 0),
    conditionTimeoutMs: intOf(e, "condition_timeout_ms", 0),
    onConditionTimeout: intOf(e, "on_condition_timeout", 0),
    depsMask: intOf(e, "deps_mask", 0),
    enabled: intOf(e, "enabled", 1),
  };
}

function parsePlan(element: unknown): RoPlan {
  const p = asObject(element, "plan");
  return {
    entries: arrayOf(p, "entries").map(parseEntry),
    // ⚠️ entry_count **必须取自 JSON**，不能用 entries.length 代替
    // （golden/core/README.md「故意非法的向量」）：
    // v017_illegal_entry_count 的 entry_count = 99 而 entries 只有 1 条，
    // Core 正是靠 entry_count > 32 判定非法输入。
    entryCount: intOf(p, "entry_count", 0),
    consentMode: intOf(p, "consent_mode", 0),
    consentTimeoutMs: intOf(p, "consent_timeout_ms", 0),
    onTimeoutDeny: intOf(p, "on_timeout_deny", 1),
    initBudgetMs: intOf(p, "init_budget_ms", 0),
  };
}

function parseState(element: unknown): RoState {
  const s = asObject(element, "case.state");
  return {
    consentState: intOf(s, "consent_state", 0),
    loginState: intOf(s, "login_state", 0),
    executedMask: intOf(s, "executed_mask", 0),
    skippedMask: intOf(s, "skipped_mask", 0),
    triggeredMask: intOf(s, "triggered_mask", 0),
  };
}

function parseExpect(element: unknown): RoAction[] {
  return arrayOf(asObject(element, "case"), "expect").map((actionElement) => {
    const a = asObject(actionElement, "case.expect[]");
    return {
      action: intOf(a, "action", 0),
      sdkId: intOf(a, "sdk_id", 0),
      reason: intOf(a, "reason", 0),
    };
  });
}

/**
 * 从文本解析向量。
 *
 * @param text `vectors.json` 的内容。
 */
export function parseVectors(text: string): GoldenVector[] {
  const root: unknown = JSON.parse(text);
  if (!Array.isArray(root)) {
    throw new Error("向量文件的根必须是一个数组");
  }
  return root.map((element, index) => {
    const v = asObject(element, `vectors[${index}]`);
    const cases = arrayOf(v, "cases").map((caseElement) => {
      const c = asObject(caseElement, `vectors[${index}].cases[]`);
      return {
        name: strOf(c, "name", ""),
        state: parseState(c["state"]),
        event: intOf(c, "event", 0),
        nowMs: intOf(c, "now_ms", 0),
        expect: parseExpect(c),
      };
    });
    return {
      id: strOf(v, "id", ""),
      description: strOf(v, "description", ""),
      plan: parsePlan(v["plan"]),
      cases,
    };
  });
}
