// =============================================================================
// RO Cocos 绑定 —— **Cocos 生命周期胶水**
//
// ## 为什么单独一个文件
//
// `src/` 下其它文件 **完全不碰 Cocos** —— 它们是纯 TypeScript，
// 在 Node / 浏览器 / Cocos 里都能跑（这也是「H5 场景零原生桥」的前提）。
//
// 而这一层要碰 Cocos Creator 3.x 的 API（`director`、`game`……）。
// 本包 **不 `import "cc"`** ——
//   · `cc` 只在 **Cocos 编辑器/运行时** 里存在，npm 上没有这个包；
//   · 一旦静态 `import "cc"`，本包在纯 Node（单测、CI）里就**根本加载不了**。
//
// → 折中：**由用户把 Cocos 的 API 注入进来**。
//    代价是多写几行样板；收益是本包在 **任何** 环境都能被加载与测试。
//
// ## 典型接法（Cocos Creator 3.x）
//
// ```ts
// import { director, Director, game } from "cc";
// import { createRo, attachCocos } from "@ro/cocos";
//
// const ro = createRo({ plan, adapters: [ga4, fb] });
//
// attachCocos(ro, {
//   onFirstFrame:   (cb) => director.once(Director.EVENT_AFTER_DRAW, cb),
//   onSceneLoaded:  (cb) => director.once(Director.EVENT_AFTER_SCENE_LAUNCH, cb),
//   onFrame:        (cb) => { game.frameMove = cb; },
// });
// ```
// =============================================================================

import type { RoRuntime } from "./types.ts";

/**
 * Cocos 生命周期钩子（由用户注入）。
 *
 * 每个钩子接收一个回调，**返回一个「取消订阅」函数**（可选 ——
 * 返回 `void` 表示该钩子只订阅一次、无法取消）。
 */
export interface CocosHooks {
  /**
   * 首帧渲染完成（Cocos：`director.once(Director.EVENT_AFTER_DRAW, cb)`）。
   *
   * → 触发 `ro.onFirstFrame()`，让 `trigger: firstFrame` 的 SDK 就绪。
   */
  onFirstFrame?: (callback: () => void) => (() => void) | void;

  /**
   * 场景加载完成（Cocos：`director.once(Director.EVENT_AFTER_SCENE_LAUNCH, cb)`）。
   *
   * → 触发 `ro.onIdle()`，让 `trigger: idle` 的 SDK 就绪。
   */
  onSceneLoaded?: (callback: () => void) => (() => void) | void;

  /**
   * 每帧回调（Cocos：`game.frameMove = cb`）。
   *
   * → 驱动 `ro.tick()`（登录等待超时检查）。
   */
  onFrame?: (callback: () => void) => (() => void) | void;
}

/** `tick()` 的最小间隔（毫秒）。 */
const TICK_INTERVAL_MS = 1000;

/**
 * 把 RO 的运行期接到 Cocos 的生命周期上。
 *
 * @param ro 运行期（`createRo` 的产物）。
 * @param hooks Cocos 钩子（由用户注入 —— 本包不 `import "cc"`）。
 * @returns 一个「解绑」函数（取消全部订阅并 `ro.dispose()`）。
 *
 * ## ⚠️ `tick()` 的节流
 *
 * `core-abi.md` §5.3.1 要求宿主 **≤ 1 秒调一次 `tick()`** ——
 * 不调就永远不会触发「等待登录态超时」。
 * 本函数按 **1 秒** 节流：每帧调 `onFrame` 也不会把 `tick()` 打成每帧执行。
 *
 * 但要注意：**游戏暂停时 `game.frameMove` 不跑** → 计时也就停了。
 * → 严格来说，「暂停期间也要计时」需要宿主自己接一个定时器。
 *   本函数不替宿主做这个决定（**暂停时该不该超时**是业务决策）。
 */
export function attachCocos(ro: RoRuntime, hooks: CocosHooks): () => void {
  const disposers: Array<() => void> = [];

  const subscribe = (
    hook: ((callback: () => void) => (() => void) | void) | undefined,
    callback: () => void,
  ): void => {
    if (hook === undefined) return;
    const off = hook(callback);
    if (typeof off === "function") disposers.push(off);
  };

  subscribe(hooks.onFirstFrame, () => {
    ro.onFirstFrame();
  });

  subscribe(hooks.onSceneLoaded, () => {
    ro.onIdle();
  });

  let lastTickMs = 0;
  subscribe(hooks.onFrame, () => {
    const now = Date.now();
    if (now - lastTickMs < TICK_INTERVAL_MS) return;
    lastTickMs = now;
    ro.tick();
  });

  return () => {
    for (const off of disposers) {
      try {
        off();
      } catch {
        // 解绑失败不应该把调用方炸掉 —— 解绑是清理，不是业务。
      }
    }
    disposers.length = 0;
    ro.dispose();
  };
}
