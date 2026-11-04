// =============================================================================
// RO Cocos 绑定 —— **Cocos 生命周期胶水**的测试
//
// ## 钉住的点
//
//   1. `onFirstFrame` → `ro.onFirstFrame()`
//   2. `onSceneLoaded` → `ro.onIdle()`
//   3. `onFrame` → `ro.tick()`，且 **按 1 秒节流**（core-abi.md §5.3.1 的硬要求）
//   4. 返回的解绑函数 → 取消订阅 + `ro.dispose()`
//
// ## 为什么用「假运行期」而不是真的 `createRo`
//
// `attachCocos` 的入参是 `RoRuntime` **接口** ——
// 所以可以直接塞一个记录调用的假实现，把「谁在什么时候被调了」**逐条**钉死。
// 用真的 `createRo` 只能观察间接后果（掩码变化），
// 那样就**测不出「tick 到底被调了几次」** —— 而那正是节流要保证的东西。
//
// ⚠️ 本测试**不 import "cc"** ——
//    本包不依赖 Cocos 运行时，`cc` 的 API 由用户注入（见 `src/cocos.ts` 顶部说明）。
// =============================================================================

import test from "node:test";
import assert from "node:assert/strict";

import { attachCocos } from "../src/index.ts";
import type { RoRuntime, RoState } from "../src/index.ts";

/** 记录每一次调用的假运行期。 */
function fakeRuntime(): { runtime: RoRuntime; calls: string[]; disposed: () => boolean } {
  const calls: string[] = [];
  let disposed = false;
  const state: RoState = {
    consentState: 0,
    loginState: 0,
    executedMask: 0,
    skippedMask: 0,
    triggeredMask: 0,
  };
  const runtime: RoRuntime = {
    isDegraded: false,
    onConsentChanged: () => calls.push("onConsentChanged"),
    onLoginChanged: () => calls.push("onLoginChanged"),
    onFirstFrame: () => calls.push("onFirstFrame"),
    onIdle: () => calls.push("onIdle"),
    onManual: () => calls.push("onManual"),
    tick: () => calls.push("tick"),
    getState: () => ({ ...state }),
    dispose: () => {
      disposed = true;
      calls.push("dispose");
    },
  };
  return { runtime, calls, disposed: () => disposed };
}

test("attachCocos：把 Cocos 的三个钩子接到运行期上", () => {
  const fake = fakeRuntime();

  const dispose = attachCocos(fake.runtime, {
    onFirstFrame: (cb) => cb(),
    onSceneLoaded: (cb) => cb(),
    onFrame: (cb) => cb(),
  });

  assert.deepEqual(
    fake.calls,
    ["onFirstFrame", "onIdle", "tick"],
    "三个钩子应当分别驱动 firstFrame / idle / tick",
  );

  dispose();
  assert.ok(fake.disposed(), "解绑应当顺带 dispose 运行期");
});

test("attachCocos：tick() 按 1 秒节流（不是每帧都调）", () => {
  const fake = fakeRuntime();

  const dispose = attachCocos(fake.runtime, {
    onFrame: (cb) => {
      // 连调三次 —— 都在同一毫秒内
      cb();
      cb();
      cb();
    },
  });

  assert.equal(
    fake.calls.filter((c) => c === "tick").length,
    1,
    "1 秒内的多帧只应当触发一次 tick（core-abi.md §5.3.1：≤ 1 秒一次）",
  );

  dispose();
});

test("attachCocos：解绑后取消全部订阅", () => {
  const fake = fakeRuntime();
  let firstFrameOff = 0;
  let sceneOff = 0;

  const dispose = attachCocos(fake.runtime, {
    onFirstFrame: (cb) => {
      cb();
      return () => {
        firstFrameOff += 1;
      };
    },
    onSceneLoaded: (cb) => {
      cb();
      return () => {
        sceneOff += 1;
      };
    },
  });

  assert.equal(firstFrameOff, 0);
  assert.equal(sceneOff, 0);

  dispose();

  assert.equal(firstFrameOff, 1, "解绑应当取消每个订阅");
  assert.equal(sceneOff, 1);
});

test("attachCocos：解绑函数里某个 off 抛异常 → 不得带崩调用方", () => {
  const fake = fakeRuntime();

  const dispose = attachCocos(fake.runtime, {
    onFirstFrame: () => () => {
      throw new Error("off boom");
    },
  });

  assert.doesNotThrow(() => dispose());
  assert.ok(fake.disposed(), "即便 off 抛异常，也应当把运行期释放掉");
});

test("attachCocos：没给钩子也不报错（钩子全是可选的）", () => {
  const fake = fakeRuntime();
  const dispose = attachCocos(fake.runtime, {});
  assert.deepEqual(fake.calls, []);
  dispose();
});
