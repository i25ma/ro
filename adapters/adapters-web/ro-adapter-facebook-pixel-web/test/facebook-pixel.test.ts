// =============================================================================
// Facebook Pixel Web 适配器的单测。
//
// ## 为什么这些测试重要
//
// 本适配器**唯一**可观察的行为就是「什么时候、按什么顺序调用了第三方入口」。
// → 所以测试只做一件事：**用假作用域记录调用**，逐条钉死调用形态、参数与顺序。
//
// ## 纪律
//
//   · 假作用域是**纯内存**的调用记录器 —— 绝不发任何网络请求，
//     也绝不往全局对象上挂东西（全局对象只被**读**，不被写）。
//   · 「构造适配器后、初始化之前调用次数为 0」这条断言是本适配器的核心契约：
//     初始化时机由 RO 编排，不是适配器自己决定。
// =============================================================================

import test from "node:test";
import assert from "node:assert/strict";

import { createFacebookPixelAdapter } from "../src/index.ts";
import type { FacebookPixelScope } from "../src/index.ts";
import { createRoAdapterRegistry } from "../../../adapter-api-ts/src/index.ts";
import type { RoAdapterContext } from "../../../adapter-api-ts/src/index.ts";

/** 一次调用记录。 */
interface Call {
  readonly args: readonly unknown[];
}

/** 假作用域：只记录调用 —— 不发请求、不碰全局对象。 */
function fakeScope(): { scope: FacebookPixelScope; calls: Call[] } {
  const calls: Call[] = [];
  const scope: FacebookPixelScope = {
    fbq: (...args: unknown[]): void => {
      calls.push({ args });
    },
  };
  return { scope, calls };
}

/** 一份上下文（内容对适配器无意义 —— 它一个字段都不用）。 */
function ctx(): RoAdapterContext {
  return {
    sdkId: 10,
    adapterId: 19,
    trigger: 0,
    reason: 8,
    timeoutMs: 1000,
    nowMs: 0,
  };
}

/** 取第 n 次调用的参数（不存在就当场失败，而不是让断言拿到 undefined）。 */
function argsOf(calls: readonly Call[], index: number): readonly unknown[] {
  const call = calls[index];
  assert.ok(call !== undefined, `第 ${index + 1} 次调用不存在`);
  return call.args;
}

// -----------------------------------------------------------------------------
// 核心契约
// -----------------------------------------------------------------------------

test("构造适配器不触发任何调用 —— 初始化时机由 RO 编排", () => {
  const { scope, calls } = fakeScope();
  const adapter = createFacebookPixelAdapter({ pixelId: "123", scope });
  assert.equal(calls.length, 0);
  assert.equal(adapter.sdkId, 10);
});

test("初始化时依次调用：先配置 ID，再打一次页面浏览", () => {
  const { scope, calls } = fakeScope();
  const adapter = createFacebookPixelAdapter({ pixelId: "123", scope });
  adapter.init(ctx());
  assert.equal(calls.length, 2);
  assert.deepEqual(argsOf(calls, 0), ["init", "123"]);
  assert.deepEqual(argsOf(calls, 1), ["track", "PageView"]);
});

test("关掉页面浏览上报 → 只调用配置那一次，一次上报都没有", () => {
  const { scope, calls } = fakeScope();
  const adapter = createFacebookPixelAdapter({
    pixelId: "123",
    trackPageView: false,
    scope,
  });
  adapter.init(ctx());
  assert.equal(calls.length, 1);
  assert.deepEqual(argsOf(calls, 0), ["init", "123"]);
});

// -----------------------------------------------------------------------------
// 失败路径（异常由宿主隔离 —— `spec/adapter-interface.md` §4.1）
// -----------------------------------------------------------------------------

test("作用域里没有第三方入口 → 初始化时抛异常（信息里能看出缺 fbq）", () => {
  const adapter = createFacebookPixelAdapter({ pixelId: "123", scope: {} });
  assert.throws(() => adapter.init(ctx()), /fbq/);
});

test("Pixel ID 为空 → 初始化时抛异常，且一次调用都没发生", () => {
  const { scope, calls } = fakeScope();
  const adapter = createFacebookPixelAdapter({ pixelId: "", scope });
  assert.throws(() => adapter.init(ctx()), /pixelId/);
  assert.equal(calls.length, 0);
});

// -----------------------------------------------------------------------------
// SPI 形状
// -----------------------------------------------------------------------------

test("符合适配器 SPI：能进注册表、能按 sdk_id 找回", () => {
  const { scope } = fakeScope();
  const adapter = createFacebookPixelAdapter({ pixelId: "123", scope });
  const registry = createRoAdapterRegistry([adapter]);
  assert.deepEqual(registry.sdkIds, [10]);
  assert.equal(registry.get(10), adapter);
  assert.equal(registry.get(9), undefined);
});
