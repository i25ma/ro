// =============================================================================
// RO Web 适配器 —— **「初始化时机可编排」的端到端证据**（主计划 T7.5 验收标准之二）
//
// ## 这份测试在钉什么
//
// 不是「两个适配器各自能调通」（那由各自的单测负责），而是钉住**它们与 RO Core
// 合在一起时的行为**：
//
// > **同一个第三方 SDK，在什么时刻被初始化，由 RO 决定，不由适配器决定。**
//
// 具体地，它证明四件事：
//
//   1. **同意之前，一个 SDK 都不初始化** —— 「用户没同意就不 init」不是口号，
//      而是可观察的「第三方入口调用次数 = 0」。
//   2. **同一份计划里，不同 SDK 的初始化发生在不同时间点** ——
//      GA4 的 trigger 是 `consent`、Facebook 的 trigger 是 `firstFrame`，
//      所以同意之后只有 GA4 被初始化，首帧之后才轮到 Facebook。
//      → 这条就是「**初始化时机可编排**」的字面含义。
//   3. **幂等**：重复派发同一个事件，**不会**重复初始化。
//   4. **同意回升**：先拒绝 → 后同意，**仍然能初始化**
//      （宿主在同意转 granted 时清空 `skipped_mask`）。
//
// ## ⚠️ 为什么用 `@ro/cocos` 的宿主编排器，而不是在测试里再写一个
//
// TS 端的宿主编排器目前只有**一份**实现（`RoOrchestrator`），
// 它虽然住在 `core/bindings/cocos/` 里，但**是平台无关的纯 JS**
// （只 import `core/typescript`，不碰任何 Cocos API）。
//
// → 用**真的那一份**做端到端证据，好过在测试里**再写一份**简化版：
//   后者只会证明「测试跟测试自己一致」，
//   而**宿主的五条义务**（`spec/core-abi.md` §5.2：
//   调用 Core 前置 `triggered_mask`、INIT 前置 `executed_mask`、
//   SKIP 置 `skipped_mask`、同意回升清空 `skipped_mask`、必须周期性 `tick()`）
//   恰恰是「时机可编排」这件事**成立的前提**。
//
// ⚠️ **这不意味着 Web 适配器依赖 Cocos** ——
//   两个适配器包（`ro-adapter-ga4-web` / `ro-adapter-facebook-pixel-web`）
//   **不 import 任何 Cocos 的东西**，它们的依赖只有 SPI。
//   这里的依赖是**测试方向**的（测试借用现成的宿主编排器）。
//   （把 `RoOrchestrator` 挪到平台中立包是后续的架构项，不在 T7.5 范围内。）
// =============================================================================

import test from "node:test";
import assert from "node:assert/strict";

import { RoOrchestrator } from "../../../core/bindings/cocos/src/orchestrator.ts";
import {
  RoConsentState,
  RoReason,
  RoTrigger,
} from "../../../core/typescript/src/abi.ts";
import type { RoPlan, RoSdkEntry } from "../../../core/typescript/src/abi.ts";
import type {
  RoAdapter,
  RoAdapterContext,
} from "../../adapter-api-ts/src/index.ts";
import { createGa4Adapter } from "../ro-adapter-ga4-web/src/index.ts";
import type { Ga4Scope } from "../ro-adapter-ga4-web/src/index.ts";
import { createFacebookPixelAdapter } from "../ro-adapter-facebook-pixel-web/src/index.ts";
import type { FacebookPixelScope } from "../ro-adapter-facebook-pixel-web/src/index.ts";

// ---- 冻结编号（与 spec/sdk-enum.json、spec/adapter-enum.json 一致）--------------

/** GA4 的 `sdk_id`。 */
const GA4_SDK_ID = 9;
/** GA4 Web 适配器的 `adapter_id`。 */
const GA4_ADAPTER_ID = 18;
/** Facebook Pixel 的 `sdk_id`。 */
const FB_SDK_ID = 10;
/** Facebook Pixel Web 适配器的 `adapter_id`。 */
const FB_ADAPTER_ID = 19;

// ---- 测试脚手架 --------------------------------------------------------------

/** 造一条 entry（默认全 0，只有 `sdkId` 必填）。 */
function entry(sdkId: number, overrides: Partial<RoSdkEntry> = {}): RoSdkEntry {
  return {
    sdkId,
    priority: 100,
    trigger: RoTrigger.FIRST_FRAME,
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

/** 造一份计划（`entryCount` 取条目数 —— 合法计划的默认形态）。 */
function planOf(entries: RoSdkEntry[]): RoPlan {
  return {
    entries,
    entryCount: entries.length,
    consentMode: 0,
    consentTimeoutMs: 800,
    onTimeoutDeny: 1,
    initBudgetMs: 350,
  };
}

/** 假作用域：只记录调用 —— 不发任何请求、不碰全局对象。 */
function fakeGa4Scope(): { scope: Ga4Scope; calls: unknown[][] } {
  const calls: unknown[][] = [];
  return {
    scope: {
      gtag: (...args: unknown[]): void => {
        calls.push(args);
      },
    },
    calls,
  };
}

function fakeFbScope(): { scope: FacebookPixelScope; calls: unknown[][] } {
  const calls: unknown[][] = [];
  return {
    scope: {
      fbq: (...args: unknown[]): void => {
        calls.push(args);
      },
    },
    calls,
  };
}

/** 一份「两个 SDK 各挂一个 trigger」的计划。 */
function twoSdkPlan(): RoPlan {
  return planOf([
    // GA4：等同意。
    entry(GA4_SDK_ID, {
      trigger: RoTrigger.CONSENT,
      requiresConsent: 1,
    }),
    // Facebook Pixel：等首帧（**也要同意** —— 它是追踪 SDK）。
    entry(FB_SDK_ID, {
      trigger: RoTrigger.FIRST_FRAME,
      requiresConsent: 1,
    }),
  ]);
}

/** 一套完整的运行期：两个适配器 + 假作用域。 */
function harness(): {
  ro: RoOrchestrator;
  ga4Calls: unknown[][];
  fbCalls: unknown[][];
  contexts: RoAdapterContext[];
} {
  const ga4 = fakeGa4Scope();
  const fb = fakeFbScope();
  const contexts: RoAdapterContext[] = [];

  // 用一层薄壳记录宿主传下来的 context —— 真实适配器**一个字段都不看**，
  // 但「宿主传对了」本身就是要断言的东西。
  const spy = (adapter: RoAdapter): RoAdapter => ({
    sdkId: adapter.sdkId,
    init(context: RoAdapterContext): void {
      contexts.push(context);
      adapter.init(context);
    },
  });

  const ro = new RoOrchestrator({
    plan: twoSdkPlan(),
    adapterIds: [GA4_ADAPTER_ID, FB_ADAPTER_ID],
    adapters: [
      spy(createGa4Adapter({ measurementId: "G-TEST", scope: ga4.scope })),
      spy(createFacebookPixelAdapter({ pixelId: "1234567890", scope: fb.scope })),
    ],
  });
  return { ro, ga4Calls: ga4.calls, fbCalls: fb.calls, contexts };
}

// -----------------------------------------------------------------------------
// 1. 同意之前：零调用
// -----------------------------------------------------------------------------

test("同意之前：两个第三方入口的调用次数都是 0", () => {
  const { ro, ga4Calls, fbCalls } = harness();

  // 同意状态「未知」—— 按安全默认，它等同于「没同意」。
  ro.onConsentChanged(RoConsentState.UNKNOWN);

  assert.equal(ga4Calls.length, 0, "GA4 在同意之前不得被初始化");
  assert.equal(fbCalls.length, 0, "Facebook Pixel 在同意之前不得被初始化");
});

test("同意被明确拒绝：同样一个都不初始化", () => {
  const { ro, ga4Calls, fbCalls } = harness();

  ro.onConsentChanged(RoConsentState.DENIED);

  assert.equal(ga4Calls.length, 0);
  assert.equal(fbCalls.length, 0);
});

// -----------------------------------------------------------------------------
// 2. 同一份计划里，不同 SDK 的初始化发生在不同时间点（**这是验收标准本身**）
// -----------------------------------------------------------------------------

test("同意之后：只有 trigger 已到的那个 SDK 被初始化（GA4 先、Facebook 等首帧）", () => {
  const { ro, ga4Calls, fbCalls } = harness();

  ro.onConsentChanged(RoConsentState.GRANTED);

  // GA4 的 trigger 是 `consent` —— 同意这一刻就到了 → 立即初始化。
  assert.equal(ga4Calls.length, 1, "GA4 应当在同意的那一刻被初始化");
  assert.deepEqual(ga4Calls[0], ["config", "G-TEST"]);

  // Facebook 的 trigger 是 `firstFrame` —— 首帧还没到 → **不许**初始化。
  assert.equal(fbCalls.length, 0, "首帧没到之前，Facebook Pixel 不该被初始化");
});

test("首帧到达：Facebook Pixel 这才被初始化（时机由计划里的 trigger 决定）", () => {
  const { ro, ga4Calls, fbCalls } = harness();

  ro.onConsentChanged(RoConsentState.GRANTED);
  ro.onFirstFrame();

  assert.equal(fbCalls.length, 2, "Facebook Pixel 应被初始化（init + PageView）");
  assert.deepEqual(fbCalls[0], ["init", "1234567890"], "先 init 再 track，顺序固定");
  assert.deepEqual(fbCalls[1], ["track", "PageView"]);

  // GA4 不会因为首帧到达而**再**初始化一次。
  assert.equal(ga4Calls.length, 1, "GA4 不得被重复初始化");
});

// -----------------------------------------------------------------------------
// 3. 幂等
// -----------------------------------------------------------------------------

test("重复派发同一个事件：不会重复初始化", () => {
  const { ro, ga4Calls, fbCalls } = harness();

  ro.onConsentChanged(RoConsentState.GRANTED);
  ro.onFirstFrame();
  ro.onFirstFrame();
  ro.onFirstFrame();
  ro.onConsentChanged(RoConsentState.GRANTED);

  assert.equal(ga4Calls.length, 1, "GA4 只该被初始化一次");
  assert.equal(fbCalls.length, 2, "Facebook 只该被初始化一次（init + track）");
});

// -----------------------------------------------------------------------------
// 4. 同意回升：先拒绝 → 后同意，仍然能初始化
// -----------------------------------------------------------------------------

test("先拒绝后同意：宿主清空 skipped_mask → GA4 仍然被初始化", () => {
  const { ro, ga4Calls } = harness();

  ro.onConsentChanged(RoConsentState.DENIED);
  assert.equal(ga4Calls.length, 0, "拒绝期间不得初始化");

  // 同意转为 granted → 宿主清空 skipped_mask → Core 重新评估 → GA4 初始化。
  ro.onConsentChanged(RoConsentState.GRANTED);
  assert.equal(ga4Calls.length, 1, "同意回升之后必须能初始化");
  assert.deepEqual(ga4Calls[0], ["config", "G-TEST"]);
});

// -----------------------------------------------------------------------------
// 5. 计划之外的 SDK 不会被初始化
// -----------------------------------------------------------------------------

test("注册了但不在计划里的适配器：永远不会被调用", () => {
  const ga4 = fakeGa4Scope();
  const fb = fakeFbScope();
  const orphanCalls: RoAdapterContext[] = [];

  // 计划之外的适配器：用一个**计划里没有的** `sdk_id`。
  //
  // ⚠️ **不能拿第二个 GA4 适配器来当「计划之外的那个」** ——
  //   它的 `sdk_id` 与计划里那个**相同** → 注册表会当场抛异常
  //   （「同一个 sdk_id 注册了多个适配器」）。
  //   那条守卫是**故意的**：静默覆盖会让「初始化了错误的适配器」完全看不出来。
  const orphan: RoAdapter = {
    sdkId: 20,
    init(context: RoAdapterContext): void {
      orphanCalls.push(context);
    },
  };

  const ro = new RoOrchestrator({
    plan: planOf([
      entry(GA4_SDK_ID, { trigger: RoTrigger.CONSENT, requiresConsent: 1 }),
    ]),
    adapterIds: [GA4_ADAPTER_ID],
    adapters: [
      createGa4Adapter({ measurementId: "G-TEST", scope: ga4.scope }),
      createFacebookPixelAdapter({ pixelId: "1234567890", scope: fb.scope }),
      orphan,
    ],
  });

  ro.onConsentChanged(RoConsentState.GRANTED);
  ro.onFirstFrame();

  assert.equal(ga4.calls.length, 1, "计划里的 GA4 正常初始化");
  assert.equal(orphanCalls.length, 0, "计划之外的适配器不得被调用");
  assert.equal(fb.calls.length, 0, "计划之外的 Facebook 不得被调用");
});

// -----------------------------------------------------------------------------
// 6. 宿主传下来的 context 字段对得上
// -----------------------------------------------------------------------------

test("宿主传给适配器的 context：sdk_id / adapter_id / trigger / reason 都对得上", () => {
  const { ro, contexts } = harness();

  ro.onConsentChanged(RoConsentState.GRANTED);
  ro.onFirstFrame();

  assert.equal(contexts.length, 2);

  const ga4Context = contexts[0];
  assert.equal(ga4Context.sdkId, GA4_SDK_ID);
  assert.equal(ga4Context.adapterId, GA4_ADAPTER_ID, "adapter_id 来自计划，不是手抄的");
  assert.equal(ga4Context.trigger, RoTrigger.CONSENT);
  assert.equal(ga4Context.reason, RoReason.TRIGGER_CONSENT, "reason = TRIGGER_BASE + trigger");
  assert.equal(ga4Context.timeoutMs, 200, "超时预算来自计划的 timeout_ms");

  const fbContext = contexts[1];
  assert.equal(fbContext.sdkId, FB_SDK_ID);
  assert.equal(fbContext.adapterId, FB_ADAPTER_ID);
  assert.equal(fbContext.trigger, RoTrigger.FIRST_FRAME);
  assert.equal(fbContext.reason, RoReason.TRIGGER_FIRST_FRAME);
});
