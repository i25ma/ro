// =============================================================================
// RO Web 适配器：Google Analytics 4（Web 端）
//
// ## 这个适配器是什么
//
// 一层**极薄**的封装：把「RO Core 判定现在该初始化了」翻译成一次第三方 SDK 的
// 初始化调用。
//
// > RO 决定**时机**，适配器只负责**怎么调**
// > （`spec/adapter-interface.md` §5：Core 决定该不该初始化，适配器只做怎么初始化）。
//
// ## 它严格遵守的红线（`spec/adapter-interface.md` §5.1）
//
// 1. ❌ **不判断用户是否同意**。
//    「什么时候初始化」是 RO Core 的职责；适配器内部再判一次，就等于多了一道门闩，
//    而多出来的门闩没有统一的撤销 / 重试语义
//    （`ro-cli bypass-scan` 的白名单正是按「经过 RO 门闩的初始化调用」划的）。
// 2. ❌ **不自己发网络请求**。
//    只调用页面**已经加载好**的第三方 SDK 全局入口；
//    第三方脚本片段的加载是**游戏页面**的事，不是适配器的。
// 3. ❌ **不读系统时钟**。
//    超时预算由宿主算好后放进 `RoAdapterContext.timeoutMs`；适配器不比较时间。
// 4. ❌ **不持有跨会话的可变状态**。适配器是无状态的。
// 5. ❌ **不按 SDK 编号分支**。
//    `sdk_id` 只作为**一个常量**声明一次，绝不写「编号等于某个值就怎样」——
//    那是排期决策，属于闭源服务端（`scripts/assert-no-hardcoded-decisions.sh` 守着这条）。
//
// ## 为什么「构造适配器」时什么都不做
//
// 初始化时机是 RO 的核心职责。若适配器在**构造时**就调用 SDK，
// 「谁决定初始化时机」就同时落在两个地方：RO 的门闩被绕开一半，
// 行为也无法用同一份计划复现。
//
// → 所以 `createGa4Adapter()` 只做**参数捕获与闭包构造**；
//   真正的那一次调用只发生在 `init()` 里，而 `init()` 只由 RO 宿主调用。
//
// ## 依赖
//
// 唯一的依赖是**适配器 SPI**（`adapters/adapter-api-ts/`，纯类型依赖）——
// 零第三方运行时依赖。
// =============================================================================

import type { RoAdapter, RoAdapterContext } from "../../../adapter-api-ts/src/index.ts";

/**
 * 本适配器负责的 `sdk_id`（与 `spec/sdk-enum.json` 的冻结值一致）。
 *
 * > ⚠️ **只声明一次、只当常量用** —— 绝不在任何地方拿它做比较
 * >   （「按 SDK 编号分支」是排期决策，属于闭源服务端）。
 */
const SDK_ID = 9;

/**
 * 适配器的作用域：**第三方 SDK 在页面上的全局入口**。
 *
 * > 为什么做成可注入的：测试需要一个假的作用域（只记录调用、不发任何请求），
 * > 而真实运行时用页面上的全局对象。
 */
export interface Ga4Scope {
  /** gtag 全局（由页面的 gtag.js 片段创建）。 */
  gtag?: (...args: unknown[]) => void;
}

/**
 * 构造参数。
 */
export interface Ga4AdapterOptions {
  /** 测量 ID（形如 "G-XXXXXX"）。 */
  readonly measurementId: string;
  /** 可选的 config 字段，原样传给 gtag("config", id, config)。 */
  readonly config?: Record<string, unknown>;
  /** 全局对象（默认 globalThis）—— 测试用假对象注入。 */
  readonly scope?: Ga4Scope;
}

/**
 * 造一个 Google Analytics 4 的 Web 适配器。
 *
 * > **构造时不做任何事**：不调用第三方入口、不碰全局对象、不读时钟。
 * >   唯一的一次调用发生在 `init()` 里 —— 而 `init()` 只由 RO 宿主调用。
 *
 * @param options 见 {@link Ga4AdapterOptions}。
 * @returns 适配器。
 * @throws 在 `init()` 里抛：作用域里没有 `gtag`，或测量 ID 为空。
 */
export function createGa4Adapter(options: Ga4AdapterOptions): RoAdapter {
  const { measurementId, config, scope } = options;
  // 默认作用域是页面上的全局对象；测试注入假对象。
  // ⚠️ 只**读**全局对象，从不往它上面挂东西。
  const target: Ga4Scope = scope ?? (globalThis as unknown as Ga4Scope);

  return {
    sdkId: SDK_ID,

    /**
     * 初始化第三方 SDK。
     *
     * > `context` 里带着触发源 / 超时预算 / 时刻，但**本适配器一个都不用**：
     * > 「该不该现在初始化」是 RO Core 的判断；「超时多久」是宿主的事；
     * > 时刻信息在这里**读不得**（红线 3）。
     *
     * @throws 作用域里没有 `gtag`，或测量 ID 为空 ——
     *   由宿主捕获、隔离、上报，不让游戏崩溃（`spec/adapter-interface.md` §4.1）。
     */
    init(_context: RoAdapterContext): void {
      if (typeof measurementId !== "string" || measurementId.trim() === "") {
        throw new Error(
          "RO Web 适配器：measurementId 为空 —— 无法初始化 Google Analytics 4",
        );
      }
      const gtag = target.gtag;
      if (typeof gtag !== "function") {
        throw new Error(
          "RO Web 适配器：页面上没有找到 gtag 全局入口 —— " +
            "请确认游戏页面已经加载了对应的第三方脚本片段",
        );
      }
      // 「有没有带 config」决定**参数个数** —— 不传 undefined：
      // 第三方 SDK 按参数个数区分语义（两参 = 只配置，三参 = 配置 + 附加字段）。
      if (config === undefined) {
        gtag("config", measurementId);
      } else {
        gtag("config", measurementId, config);
      }
    },
  };
}
