// =============================================================================
// RO Cocos 绑定 —— **宿主编排器**的行为测试
//
// ## 这些测试在钉什么
//
// 不是「跑通就行」，而是把 Kotlin 端 `RoOrchestrator` + `RoLoginCoordinator`
// 的**行为口径**逐条钉死 ——
// 因为 JS 端**没有**对端的测试来约束它：
// 「两端都是这样」这件事此前**没有任何检查**保证过。
//
// 钉住的口径（每条对应 core-abi.md 的一处明文）：
//
//   1. fail-safe 降级：`plan = null` → 什么都不做（不崩、不部分加载）
//   2. 触发闩锁：`bit(event)` 必须在调用 Core **之前**置入 `triggered_mask`
//   3. `executed_mask` 必须在**调用适配器之前**置位（否则重入会重复初始化）
//   4. `skipped_mask` 在同意转为 `granted` 时**清空整个掩码**
//   5. 登录态归一化：只认三值，其余按 `unknown`
//   6. 重复上报 `unknown` **不重置**等待计时
//   7. 超时信号唯一：`login_state = logged_out`
//   8. `init_anyway` → 超时后直接初始化；`skip` → 保持 pending
//   9. 被依赖方被跳过 → 连带跳过（reason = 7）
//  10. `enabled = 0` → **连 skip 都不产出**
//  11. 适配器抛异常 / Promise 拒绝 → **不得带崩宿主**
//  12. `tick()` 不调 → 登录超时永不触发
//  13. 宿主**否决**初始化（适配器根本没被调用）→ 那一位**从 `executed_mask` 撤回**、
//      改记 `skipped_mask`，依赖方**连带跳过**（reason = 7）（core-abi.md §5.2.2）
// =============================================================================

import test from "node:test";
import assert from "node:assert/strict";

import {
  RoConsentState,
  RoLoginState,
  RoReason,
  createRo,
} from "../src/index.ts";
import type { RoAdapterContext, RoPlan, RoSdkEntry } from "../src/index.ts";
import { deriveLoginConditionTimeoutMs, normalizeLoginState } from "../src/orchestrator.ts";

// ---- 测试脚手架 -------------------------------------------------------------

/** 造一条 entry（默认全 0，只有 sdkId / trigger 是必填）。 */
function entry(sdkId: number, overrides: Partial<RoSdkEntry> = {}): RoSdkEntry {
  return {
    sdkId,
    priority: 100,
    trigger: 1, // firstFrame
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

/**
 * 造一份计划（`entry_count` 取条目数 —— 合法计划的默认形态）。
 *
 * @param overrides 计划级覆盖（`init_budget_ms` / `consent_timeout_ms` 等）。
 */
function planOf(entries: RoSdkEntry[], overrides: Partial<RoPlan> = {}): RoPlan {
  return {
    entries,
    entryCount: entries.length,
    consentMode: 0,
    consentTimeoutMs: 800,
    onTimeoutDeny: 1,
    initBudgetMs: 350,
    ...overrides,
  };
}

/** 记录适配器收到的每一次 init。 */
interface Recorder {
  adapter: { sdkId: number; init(context: RoAdapterContext): void };
  calls: RoAdapterContext[];
}

function recorder(sdkId: number, onInit?: (context: RoAdapterContext) => void): Recorder {
  const calls: RoAdapterContext[] = [];
  return {
    calls,
    adapter: {
      sdkId,
      init(context: RoAdapterContext) {
        calls.push(context);
        onInit?.(context);
      },
    },
  };
}

/** 可手动推进的假时钟。 */
function fakeClock(start = 0): { now: () => number; advance(ms: number): void } {
  let value = start;
  return {
    now: () => value,
    advance(ms: number) {
      value += ms;
    },
  };
}

// ---- 1. fail-safe 降级 -------------------------------------------------------

test("fail-safe：plan 为 null 时什么都不做（不崩、不部分加载）", () => {
  const rec = recorder(0);
  const ro = createRo({ plan: null, adapters: [rec.adapter] });

  assert.equal(ro.isDegraded, true, "应当处于降级状态");
  ro.onFirstFrame();
  ro.onManual();
  ro.onConsentChanged(RoConsentState.GRANTED);
  ro.tick();

  assert.equal(rec.calls.length, 0, "降级时**不得**调用任何适配器");
  assert.equal(ro.getState().executedMask, 0);
  assert.equal(ro.getState().triggeredMask, 0);
});

// ---- 2. 触发闩锁 -------------------------------------------------------------

test("触发闩锁：bit(event) 在调用 Core 之前置入 triggered_mask", () => {
  const rec = recorder(0);
  const ro = createRo({ plan: planOf([entry(0)]), adapters: [rec.adapter] });

  // 只有 firstFrame 到位才初始化；此时 trigger 未到 → 不初始化
  ro.onIdle();
  assert.equal(rec.calls.length, 0, "idle 事件不满足 firstFrame 触发器 → 不初始化");
  assert.equal(
    ro.getState().triggeredMask & 0b0100,
    0b0100,
    "idle 的位应当已置入（bit N == trigger N：consent=0 firstFrame=1 idle=2 manual=3）",
  );

  ro.onFirstFrame();
  assert.equal(rec.calls.length, 1, "firstFrame 到位 → 初始化一次");
  assert.equal(ro.getState().triggeredMask & 0b0010, 0b0010);
  assert.equal(ro.getState().executedMask, 1, "初始化后 executed_mask 应当置位");
});

test("触发闩锁是**累积**的：先到 firstFrame 再到 consent，两个触发器都留着", () => {
  const rec = recorder(0);
  const ro = createRo({ plan: planOf([entry(0)]), adapters: [rec.adapter] });

  ro.onFirstFrame();
  assert.equal(rec.calls.length, 1);

  ro.onConsentChanged(RoConsentState.GRANTED);
  assert.equal(
    rec.calls.length,
    1,
    "已初始化过的 SDK 不得被二次初始化（executed_mask 幂等）",
  );
  assert.equal(ro.getState().triggeredMask & 0b0010, 0b0010);
  assert.equal(ro.getState().triggeredMask & 0b0001, 0b0001);
});

// ---- 3. executed_mask 的置位时机（重入）--------------------------------------

test("executed_mask 在调用适配器**之前**置位 → 适配器里重入不会重复初始化", () => {
  let reentered = false;
  const rec = recorder(0, () => {
    if (reentered) return;
    reentered = true;
    // 模拟「适配器初始化过程中又触发了一次事件」
    ro.onFirstFrame();
  });
  const ro = createRo({ plan: planOf([entry(0)]), adapters: [rec.adapter] });

  ro.onFirstFrame();
  assert.equal(rec.calls.length, 1, "重入不得导致第二次初始化");
  assert.equal(ro.getState().executedMask, 1);
});

// ---- 4. 同意门闩的回升 -------------------------------------------------------

test("同意门闩：同意被拒 → skip；之后转为 granted → 清空 skipped_mask 并初始化", () => {
  const rec = recorder(0);
  const ro = createRo({
    plan: planOf([entry(0, { requiresConsent: 1 })]),
    adapters: [rec.adapter],
  });

  ro.onFirstFrame();
  assert.equal(rec.calls.length, 0, "同意未表态 → 不初始化");
  assert.equal(ro.getState().skippedMask, 1, "同意未表态 → skip（掩码置位）");

  ro.onConsentChanged(RoConsentState.DENIED);
  assert.equal(ro.getState().skippedMask, 1);

  ro.onConsentChanged(RoConsentState.GRANTED);
  assert.equal(ro.getState().skippedMask, 0, "转为 granted → **整个** skipped_mask 清空");
  assert.equal(rec.calls.length, 1, "同意后应当初始化");
  assert.equal(ro.getState().executedMask, 1);
});

test("同意门闩：executed_mask **不**受同意回升影响（已初始化的不重复初始化）", () => {
  const rec = recorder(0);
  const ro = createRo({
    plan: planOf([entry(0, { requiresConsent: 1 })]),
    adapters: [rec.adapter],
  });

  ro.onConsentChanged(RoConsentState.GRANTED);
  ro.onFirstFrame();
  assert.equal(rec.calls.length, 1);

  ro.onConsentChanged(RoConsentState.DENIED);
  ro.onConsentChanged(RoConsentState.GRANTED);
  assert.equal(rec.calls.length, 1, "已初始化过的 SDK 不得二次初始化");
  assert.equal(ro.getState().executedMask, 1);
});

// ---- 5-8. 登录态 -------------------------------------------------------------

test("登录态：非法值按 unknown 归一化", () => {
  assert.equal(normalizeLoginState(RoLoginState.LOGGED_IN), RoLoginState.LOGGED_IN);
  assert.equal(normalizeLoginState(RoLoginState.LOGGED_OUT), RoLoginState.LOGGED_OUT);
  assert.equal(normalizeLoginState(RoLoginState.UNKNOWN), RoLoginState.UNKNOWN);
  assert.equal(normalizeLoginState(999), RoLoginState.UNKNOWN);
  assert.equal(normalizeLoginState(-1), RoLoginState.UNKNOWN);
});

test("登录态：重复上报 unknown **不重置**等待计时", () => {
  const clock = fakeClock(0);
  const rec = recorder(0);
  const ro = createRo({
    plan: planOf([entry(0, { requiresLogin: 1, conditionTimeoutMs: 1000 })]),
    adapters: [rec.adapter],
    now: clock.now,
  });

  ro.onLoginChanged(RoLoginState.UNKNOWN);
  clock.advance(600);
  ro.onLoginChanged(RoLoginState.UNKNOWN); // 重复上报 → 不得重置计时
  clock.advance(400); // 距**第一次**上报正好 1000ms
  ro.tick();

  assert.equal(
    ro.getState().loginState,
    RoLoginState.LOGGED_OUT,
    "等待超时 → login_state 翻成 logged_out（唯一的超时信号）",
  );
});

test("登录态：不调 tick() 就永远不会超时（Core 不读时钟）", () => {
  const clock = fakeClock(0);
  const ro = createRo({
    plan: planOf([entry(0, { requiresLogin: 1, conditionTimeoutMs: 1000 })]),
    now: clock.now,
  });

  ro.onLoginChanged(RoLoginState.UNKNOWN);
  clock.advance(100_000);
  // 没有 tick() → 状态不变
  assert.equal(ro.getState().loginState, RoLoginState.UNKNOWN);

  ro.tick();
  assert.equal(ro.getState().loginState, RoLoginState.LOGGED_OUT);
});

test("登录态：on_condition_timeout = skip → 超时后保持 pending（登出 ≠ 永久拒绝）", () => {
  const clock = fakeClock(0);
  const rec = recorder(0);
  const ro = createRo({
    plan: planOf([
      entry(0, { requiresLogin: 1, conditionTimeoutMs: 1000, onConditionTimeout: 0 }),
    ]),
    adapters: [rec.adapter],
    now: clock.now,
  });

  ro.onLoginChanged(RoLoginState.UNKNOWN);
  clock.advance(1000);
  ro.tick();

  assert.equal(ro.getState().loginState, RoLoginState.LOGGED_OUT);
  assert.equal(rec.calls.length, 0, "skip 策略 → 超时后**不**初始化");

  // 用户稍后登录 → 应当初始化
  ro.onFirstFrame();
  ro.onLoginChanged(RoLoginState.LOGGED_IN);
  assert.equal(rec.calls.length, 1, "用户稍后登录 → 初始化");
});

test("登录态：on_condition_timeout = init_anyway → 超时后直接初始化", () => {
  const clock = fakeClock(0);
  const rec = recorder(0);
  const ro = createRo({
    plan: planOf([
      entry(0, { requiresLogin: 1, conditionTimeoutMs: 1000, onConditionTimeout: 1 }),
    ]),
    adapters: [rec.adapter],
    now: clock.now,
  });

  ro.onLoginChanged(RoLoginState.UNKNOWN);
  clock.advance(1000);
  ro.tick();

  assert.equal(rec.calls.length, 1, "init_anyway → 超时后直接初始化");
  assert.equal(rec.calls[0].sdkId, 0);
});

test("deriveLoginConditionTimeoutMs：取「启用 + 需登录 + 正数期限」里的最小值", () => {
  assert.equal(
    deriveLoginConditionTimeoutMs(
      planOf([
        entry(0, { requiresLogin: 1, conditionTimeoutMs: 3000 }),
        entry(1, { requiresLogin: 1, conditionTimeoutMs: 1500 }),
        entry(2, { requiresLogin: 1, conditionTimeoutMs: 9000 }),
      ]),
    ),
    1500,
  );

  // 0 = 不等待 → 没有期限 → 不参与
  assert.equal(
    deriveLoginConditionTimeoutMs(
      planOf([entry(0, { requiresLogin: 1, conditionTimeoutMs: 0 })]),
    ),
    0,
    "只有 0 期限的条目 → 不计时",
  );

  // 禁用的条目不参与
  assert.equal(
    deriveLoginConditionTimeoutMs(
      planOf([
        entry(0, { requiresLogin: 1, conditionTimeoutMs: 1000, enabled: 0 }),
        entry(1, { requiresLogin: 1, conditionTimeoutMs: 4000 }),
      ]),
    ),
    4000,
    "禁用条目不参与最小值",
  );

  // 不需要登录的条目不参与
  assert.equal(
    deriveLoginConditionTimeoutMs(
      planOf([entry(0, { requiresLogin: 0, conditionTimeoutMs: 100 })]),
    ),
    0,
    "不需要登录 → 不计时",
  );

  assert.equal(deriveLoginConditionTimeoutMs(null), 0);
});

// ---- 9. 顺序依赖 -------------------------------------------------------------

test("顺序依赖：被依赖方被跳过 → 连带跳过（reason = depend_blocked）", () => {
  const rec0 = recorder(0);
  const rec1 = recorder(1);
  const ro = createRo({
    plan: planOf([
      entry(0, { requiresConsent: 1 }),
      entry(1, { depsMask: 1 }), // 依赖 sdk_id 0
    ]),
    adapters: [rec0.adapter, rec1.adapter],
  });

  ro.onFirstFrame();

  assert.equal(rec0.calls.length, 0, "依赖方因同意未表态被跳过");
  assert.equal(rec1.calls.length, 0, "被依赖方跳过 → 连带跳过");
  assert.equal(
    ro.getState().skippedMask,
    0b11,
    "两个 SDK 都应当在 skipped_mask 里",
  );
});

// ---- 10. 禁用 ---------------------------------------------------------------

test("enabled = 0 的条目：连 skip 都不产出（掩码里不留位）", () => {
  const rec = recorder(0);
  const ro = createRo({
    plan: planOf([entry(0, { requiresConsent: 1, enabled: 0 })]),
    adapters: [rec.adapter],
  });

  ro.onFirstFrame();
  assert.equal(rec.calls.length, 0);
  assert.equal(ro.getState().skippedMask, 0, "禁用条目**不得**在 skipped_mask 里留位");
  assert.equal(ro.getState().executedMask, 0);
});

// ---- 11. 适配器的异常不得带崩宿主 -------------------------------------------

test("适配器抛异常 → 宿主不崩（其余 SDK 照常初始化）", () => {
  const good = recorder(1);
  const ro = createRo({
    plan: planOf([entry(0), entry(1)]),
    adapters: [
      {
        sdkId: 0,
        init() {
          throw new Error("boom");
        },
      },
      good.adapter,
    ],
  });

  ro.onFirstFrame();
  assert.equal(good.calls.length, 1, "一个适配器炸了不应影响下一个");
  assert.equal(ro.getState().executedMask, 0b11, "两个 SDK 都算已处理");
});

test("适配器返回被拒绝的 Promise → 不产生未处理的 rejection", async () => {
  const errors: string[] = [];
  const ro = createRo({
    plan: planOf([entry(0)]),
    adapters: [
      {
        sdkId: 0,
        init: async () => {
          throw new Error("async boom");
        },
      },
    ],
    logger: (level, message) => {
      if (level === "error") errors.push(message);
    },
  });

  ro.onFirstFrame();
  // 让微任务队列跑完
  await new Promise((resolve) => setTimeout(resolve, 0));

  assert.equal(errors.length, 1, "拒绝必须被吞掉并记日志");
  assert.match(errors[0], /async boom/);
});

test("没有注册适配器的 sdk_id → 记一条 warn，不崩，且那一位改记 skipped_mask", () => {
  const messages: string[] = [];
  const ro = createRo({
    plan: planOf([entry(0)]),
    adapters: [],
    logger: (_level, message) => {
      messages.push(message);
    },
  });

  ro.onFirstFrame();
  assert.equal(messages.length, 1);
  assert.match(messages[0], /没有注册适配器/);
  assert.equal(
    ro.getState().executedMask,
    0,
    "适配器**根本没被调用** → 那一位不许留在 executed_mask 里（core-abi §5.2.2）",
  );
  assert.equal(ro.getState().skippedMask, 1, "宿主否决 → 改记 skipped_mask");
});

test("宿主否决初始化 → 依赖方**连带跳过**（reason = 7），不得被拉起来", () => {
  // 这是 core-abi.md §5.2.2 的核心后果，也是冻结向量
  // `v035_budget_exhausted_by_host` 描述的那件事：
  //   「宿主耗尽预算并把 sdk 0 标记为 skipped → sdk 0 无动作，
  //     其依赖方 sdk 1 被 depend_blocked(7) 连带跳过」
  //
  // ⚠️ 依赖方与被依赖方**必须**用不同的 trigger，否则 Core 在**同一次**调用里
  //    就把依赖放行了（§5.0：一次调用内的依赖满足用局部掩码），
  //    根本走不到「跨事件级联」这一步。
  const rec1 = recorder(1);
  const ro = createRo({
    plan: planOf([
      entry(0, { trigger: 1 }), // firstFrame
      entry(1, { trigger: 2, depsMask: 1 }), // idle，依赖 sdk_id 0
    ]),
    adapters: [rec1.adapter], // sdk_id 0 **没有**适配器 → 宿主否决
  });

  ro.onFirstFrame();
  assert.equal(rec1.calls.length, 0, "被依赖方没起来 → 依赖方此刻不得初始化");
  assert.equal(ro.getState().executedMask, 0, "谁都没初始化成");
  assert.equal(ro.getState().skippedMask, 0b01, "被依赖方记 skipped");

  // 第二个事件：被依赖方仍在 skipped_mask 里 → 依赖方连带跳过（reason = 7）
  ro.onIdle();
  assert.equal(
    rec1.calls.length,
    0,
    "被依赖方压根没初始化 → 依赖方**不得**被拉起来（否则依赖链是假的）",
  );
  assert.equal(ro.getState().executedMask, 0, "依赖方也归 skipped");
  assert.equal(ro.getState().skippedMask, 0b11, "两个 SDK 都记 skipped");
});

test("同一个 sdk_id 注册两个适配器 → **当场抛异常**（不静默覆盖）", () => {
  // 契约见 `spec/adapter-interface.md` §3.3.3：
  // JS 没有编译期 → 「同一个 sdk_id 注册两次」只能在**注册时**当场炸。
  // 静默「后者覆盖前者」会让「初始化了错误的适配器」这件事**完全看不出来**。
  const first = recorder(0);
  const second = recorder(0);
  assert.throws(
    () =>
      createRo({
        plan: planOf([entry(0)]),
        adapters: [first.adapter, second.adapter],
      }),
    /注册了多个适配器/,
  );
  // 两个适配器都**没有**被调用过 —— 抛异常发生在注册阶段，早于任何 init。
  assert.equal(first.calls.length, 0);
  assert.equal(second.calls.length, 0);
});

// ---- 12. 上下文与状态快照 ----------------------------------------------------

test("适配器上下文：adapter_id 按 entry 下标取，trigger / reason 对得上", () => {
  const rec = recorder(3);
  const ro = createRo({
    plan: planOf([entry(0), entry(1), entry(3, { trigger: 2 })]),
    adapterIds: [7, 8, 9],
    adapters: [rec.adapter],
    now: () => 1234,
  });

  ro.onIdle(); // trigger = idle(2)
  assert.equal(rec.calls.length, 1);
  assert.equal(rec.calls[0].sdkId, 3);
  assert.equal(rec.calls[0].adapterId, 9, "adapter_id 按 entry 下标取");
  assert.equal(rec.calls[0].trigger, 2);
  assert.equal(rec.calls[0].reason, RoReason.TRIGGER_IDLE);
  assert.equal(rec.calls[0].nowMs, 1234);
});

test("getState() 返回的是**副本** —— 改它不会影响内部状态", () => {
  const ro = createRo({ plan: planOf([entry(0)]) });
  const snapshot = ro.getState();
  snapshot.executedMask = 0xffffffff;
  snapshot.consentState = RoConsentState.GRANTED;
  assert.equal(ro.getState().executedMask, 0);
  assert.equal(ro.getState().consentState, RoConsentState.UNKNOWN);
});

test("dispose() 之后不再派发", () => {
  const rec = recorder(0);
  const ro = createRo({ plan: planOf([entry(0)]), adapters: [rec.adapter] });

  ro.dispose();
  ro.onFirstFrame();
  ro.onConsentChanged(RoConsentState.GRANTED);
  ro.tick();

  assert.equal(rec.calls.length, 0);
  assert.equal(ro.getState().executedMask, 0);
});

// ---- 13. init 预算（宿主职责；`core-abi.md` §5.4）---------------------------

test("init 预算耗尽 → 该 SDK **不被初始化**，那一位改记 skipped_mask", () => {
  // 这条以前在 Web 端**完全不存在**：`init_budget_ms` 早就解码出来了，
  // 却**从没有任何人消费它** → 同一份计划，Android / iOS 会因预算耗尽而跳过，
  // Web 端照常初始化。
  const clock = fakeClock(0);
  const first = recorder(0, () => clock.advance(10)); // 把 10ms 的预算吃光
  const second = recorder(1);
  const messages: string[] = [];
  const ro = createRo({
    plan: planOf([entry(0), entry(1)], { initBudgetMs: 10 }),
    adapters: [first.adapter, second.adapter],
    now: clock.now,
    logger: (_level, message) => {
      messages.push(message);
    },
  });

  ro.onFirstFrame();
  assert.equal(first.calls.length, 1, "预算还够 → 第一个照常初始化");
  assert.equal(second.calls.length, 0, "预算耗尽 → 第二个**不得**被初始化");
  assert.match(
    messages.join("\n"),
    /预算已耗尽/,
    "预算否决要留一条日志（否则线上只看到「某个 SDK 没起来」）",
  );
  assert.equal(ro.getState().executedMask, 0b01, "只有第一个算已执行");
  assert.equal(
    ro.getState().skippedMask,
    0b10,
    "被预算否决的那一位改记 skipped_mask（core-abi §5.2.2：适配器根本没被调用）",
  );
});

test("init 预算耗尽 → 依赖方**连带跳过**（reason = 7），不得被拉起来", () => {
  // 这是冻结向量 `v035_budget_exhausted_by_host` 在 Web 端的样子：
  //   「宿主耗尽预算并把被依赖方标记为 skipped → 依赖方被 depend_blocked(7) 连带跳过」
  //
  // ⚠️ 依赖方与被依赖方**必须**用不同的 trigger，否则 Core 在**同一次**调用里
  //    就把依赖放行了（§5.0：一次调用内的依赖满足用局部掩码）。
  const clock = fakeClock(0);
  const first = recorder(0, () => clock.advance(10)); // 吃光预算
  const blocked = recorder(1); // 依赖 sdk_id 0，但自己被预算否决
  const dependent = recorder(2); // 依赖 sdk_id 1 → 连带跳过
  const ro = createRo({
    plan: planOf(
      [
        entry(0, { trigger: 1 }), // firstFrame
        entry(1, { trigger: 1, depsMask: 0b01 }), // firstFrame，依赖 sdk_id 0
        entry(2, { trigger: 2, depsMask: 0b10 }), // idle，依赖 sdk_id 1
      ],
      { initBudgetMs: 10 },
    ),
    adapters: [first.adapter, blocked.adapter, dependent.adapter],
    now: clock.now,
  });

  ro.onFirstFrame();
  assert.equal(blocked.calls.length, 0, "预算耗尽 → sdk 1 不得被初始化");
  assert.equal(ro.getState().skippedMask, 0b010, "sdk 1 改记 skipped");

  // 第二个事件：sdk 1 仍在 skipped_mask 里 → sdk 2 被连带跳过（reason = 7）
  ro.onIdle();
  assert.equal(
    dependent.calls.length,
    0,
    "被依赖方压根没初始化 → 依赖方**不得**被拉起来（否则依赖链是假的）",
  );
  assert.equal(ro.getState().skippedMask, 0b110, "两个 SDK 都记 skipped");
});

test("init 预算 = 0 → **不限预算**（不是「一毫秒都不许花」）", () => {
  // 三端口径：Kotlin `UNLIMITED = 0` / Swift `unlimited = 0` / 本端 `UNLIMITED = 0`。
  // ⚠️ 曾经的真实事故：Kotlin 把 `0` 判成「**已耗尽**」→ 同一份
  //    `init_budget_ms = 0` 的计划，Android 端**一个 SDK 都初始化不了**、
  //    iOS 端照常初始化。
  const rec = recorder(0);
  const ro = createRo({
    plan: planOf([entry(0)], { initBudgetMs: 0 }),
    adapters: [rec.adapter],
  });

  ro.onFirstFrame();
  assert.equal(rec.calls.length, 1, "预算 0 = 不限 → 照常初始化");
  assert.equal(ro.getState().executedMask, 0b01);
  assert.equal(ro.getState().skippedMask, 0);
});

test("传给适配器的超时 = min(条目自带的超时, 剩余预算)", () => {
  // `spec/adapter-interface.md` §3.3.2 第 2 条 —— 这条**就是写给 Web 端的**：
  // 「`min(entry.timeout_ms, 剩余预算)` 再传给适配器」。
  const clock = fakeClock(0);
  const first = recorder(0, () => clock.advance(60)); // 吃掉 60ms
  const second = recorder(1);
  const ro = createRo({
    plan: planOf(
      [entry(0, { timeoutMs: 5000 }), entry(1, { timeoutMs: 5000 })],
      { initBudgetMs: 100 },
    ),
    adapters: [first.adapter, second.adapter],
    now: clock.now,
  });

  ro.onFirstFrame();
  assert.equal(first.calls.length, 1);
  assert.equal(second.calls.length, 1);
  assert.equal(
    first.calls[0].timeoutMs,
    100,
    "预算还有 100ms → 超时被夹到 min(条目自带 5000, 剩余 100) = 100",
  );
  assert.equal(
    second.calls[0].timeoutMs,
    40,
    "第一个吃掉 60ms → 剩余 40ms → 超时被夹到 min(条目自带 5000, 剩余 40) = 40",
  );
});

test("适配器抛异常 → 这次耗时**照样**从预算里扣掉（无论成败）", () => {
  // `spec/adapter-interface.md` §4：「**无论成败 → 累加 init 预算**」。
  // 失败的 init **同样占用了冷启动时间** —— 不记账就等于「白送一份预算」。
  // ⚠️ 这条以前在 Kotlin 端是**错的**（异常分支不记账），已修（见 Kotlin `HostExecutor`）。
  const clock = fakeClock(0);
  const boom = recorder(0, () => {
    clock.advance(10);
    throw new Error("boom");
  });
  const next = recorder(1);
  const ro = createRo({
    plan: planOf([entry(0), entry(1)], { initBudgetMs: 10 }),
    adapters: [boom.adapter, next.adapter],
    now: clock.now,
  });

  ro.onFirstFrame();
  assert.equal(boom.calls.length, 1, "适配器确实被调用过（抛异常也算调用）");
  assert.equal(
    next.calls.length,
    0,
    "失败的那次把预算吃光了 → 第二个**不得**被初始化（否则等于白送预算）",
  );
  assert.equal(ro.getState().executedMask, 0b01, "调用过 → 保持 executed（core-abi §5.2.2）");
  assert.equal(ro.getState().skippedMask, 0b10, "被预算否决的那一位改记 skipped");
});
