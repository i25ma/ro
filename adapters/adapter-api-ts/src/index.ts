// =============================================================================
// RO 适配器接口（TypeScript / Web 版）—— **唯一真源**
//
// ## 为什么单独一个包
//
// `spec/adapter-interface.md` §3.0 说：SPI **全仓只允许存在一份定义**。
// Kotlin 那边是 `adapters/adapter-api/`（`com.ro.adapter` 包）——
// 因为 JVM 上出现两份同包同名定义会抛 `NoMethodError`，而且报错点离原因十万八千里。
//
// TypeScript 没有「重复类」这种失败模式，但**合同**照样只能有一份：
//   · Kotlin 端 `com.ro.adapter.RoAdapter`
//   · Swift 端 `RoAdapterKit.RoAdapter`
//   · **本文件**（Web / TS 端 `RoAdapter`）
//
// → 所以本包是 `adapters/adapter-api/` 的**对等物**，而不是某个绑定包的一部分。
//   （把 SPI 放在 Cocos 包里会让「通用 Web 适配器」反过来依赖一个 Cocos 包 ——
//   那种依赖方向是错的。）
//
// ## 两端字段语义一致即可，物理形态不要求一致
//
// 这与 Core ABI 的处理原则相同（`spec/core-abi.md` §2）：
//
// | Kotlin / Android | Swift / iOS | TypeScript / Web（本文件） |
// |---|---|---|
// | `val sdkId: Int` | `var sdkId: Int { get }` | `readonly sdkId: number` |
// | `val requiresMainThread: Boolean` | `var requiresMainThread: Bool { get }` | **无**（见下） |
// | `init(context: Context, timeoutMs: Int)` | `initialize(timeoutMs: Int) throws` | `init(context: RoAdapterContext)` |
//
// ⚠️ **TS 端为什么没有 `requiresMainThread`**：
//    浏览器里**没有「主线程」这回事** —— JS 是单线程的。
//    而「要不要在主线程初始化」这个信息在 Web 端由**计划**携带
//    （`plan.bin` 的 `on_main_thread` 位），由**宿主**读，不是适配器声明的。
//    → 不是「漏了」，是**这一端没有这个概念**。
//
// ⚠️ **TS 端的 `timeoutMs` 为什么在 context 里而不是单独一个参数**：
//    与 Kotlin 端一样，超时预算由**宿主**算（`min(entry.timeout_ms, 剩余预算)`）
//    再传给适配器 —— 适配器**不读时钟**（`spec/adapter-interface.md` §5.1 第 3 条）。
//    放进 context 只是为了少一个参数；语义完全相同。
//
// ## 适配器**禁止**做的事（`spec/adapter-interface.md` §5.1，硬红线）
//
// 1. ❌ **不得自行判断同意状态** —— 「用户没同意就不 init」是 RO 的职责。
//    适配器里再写一遍就出现了**第二个门闩**，而第二个门闩不会有统一的撤销 / 重试语义。
// 2. ❌ **不得在 init 之外触发网络请求**。
// 3. ❌ **不得读取系统时钟做业务判断**。
// 4. ❌ **不得持有跨会话的可变状态**。
//
// → 这四条由 `scripts/check-web-adapters.sh` 的静态扫描**机械守住**。
// =============================================================================

/**
 * 一次 init 的上下文（交给适配器）。
 *
 * ⚠️ **不要在这里放「宿主内部状态」**（掩码、同意态……）——
 *    适配器只需要知道「**为什么现在初始化我**」。
 */
export interface RoAdapterContext {
  /** 这个适配器负责的 `sdk_id`（与 `spec/sdk-enum.json` 一致）。 */
  readonly sdkId: number;
  /** 适配器编号（来自 `plan.bin` 的 `adapter_id`，与 `spec/adapter-enum.json` 一致）。 */
  readonly adapterId: number;
  /** 命中的 trigger：`0=consent 1=firstFrame 2=idle 3=manual`。 */
  readonly trigger: number;
  /** Core 给出的 reason（`8..11` = 对应的 trigger 原因）。 */
  readonly reason: number;
  /** 本次 init 的超时预算（毫秒；来自计划的 `timeout_ms`）。 */
  readonly timeoutMs: number;
  /** 本次 init 发起时的时刻（毫秒）。 */
  readonly nowMs: number;
}

/**
 * JS 侧的 SDK 适配器。
 *
 * ## 与 Kotlin / Swift 的 `RoAdapter` 的对应关系
 *
 * | Kotlin / Swift | JS（本包） |
 * |---|---|
 * | `RoAdapter.init(context, timeoutMs)` | `init(context)`（超时预算在 `context.timeoutMs` 里） |
 * | `RoAdapterFactory`（零反射注册表） | `createRoAdapterRegistry()`（注册表就是数组 —— JS 没有反射） |
 * | `RoContext`（参数上下文） | `RoAdapterContext` |
 *
 * > Core **只决定「要不要初始化」**，具体怎么初始化是适配器的事
 * > （`spec/core-abi.md` §5.4：Core 的输出只有 init / skip 两种动作）。
 */
export interface RoAdapter {
  /** 这个适配器负责的 `sdk_id`（与计划里的 `sdk_id` 对应）。 */
  readonly sdkId: number;
  /**
   * 初始化这个 SDK。
   *
   * > Core **只决定「要不要初始化」**，具体怎么初始化是适配器的事
   * > （core-abi.md §5.4：Core 的输出只有 init / skip 两种动作）。
   *
   * @param context 本次 init 的上下文。
   * @throws 初始化失败 —— **宿主捕获、隔离、上报，不让游戏崩溃**
   * （`spec/adapter-interface.md` §4.1）。
   */
  init(context: RoAdapterContext): void | Promise<void>;
}

/**
 * 适配器注册表（对等物：Kotlin `RoAdapterRegistry` / Swift `RoAdapterRegistry`）。
 *
 * > **语义与 Kotlin 端完全一致**：
 * > 未注册的 `sdk_id` → 返回 `undefined` → 宿主上报
 * > `ro.sdk.init.end(result=exception, result_detail="adapter_not_found")`，
 * > **不崩溃**。
 */
export interface RoAdapterRegistry {
  /** 按 `sdk_id` 找适配器；找不到返回 `undefined`。 */
  get(sdkId: number): RoAdapter | undefined;
  /** 已注册的 `sdk_id` 全集（升序）。 */
  readonly sdkIds: number[];
}

/**
 * 造一个适配器注册表。
 *
 * > ⚠️ **同一个 `sdk_id` 注册两次会抛异常** ——
 * > 静默「后者覆盖前者」会让「初始化了错误的适配器」这件事**完全看不出来**。
 * > Kotlin 端 `RoAdapterRegistry` 用的是「零反射的显式映射」，
 * > 那边的重复注册在**编译期**就暴露了；JS 没有编译期 → 只能在这里**当场**炸。
 *
 * @param adapters 适配器数组。
 * @returns 注册表。
 */
export function createRoAdapterRegistry(
  adapters: readonly RoAdapter[],
): RoAdapterRegistry {
  const bySdkId = new Map<number, RoAdapter>();
  for (const adapter of adapters) {
    if (bySdkId.has(adapter.sdkId)) {
      throw new Error(
        `sdk_id ${adapter.sdkId} 注册了多个适配器 —— ` +
          "静默覆盖会让「初始化了错误的适配器」这件事完全看不出来",
      );
    }
    bySdkId.set(adapter.sdkId, adapter);
  }
  const sdkIds = [...bySdkId.keys()].sort((a, b) => a - b);
  return {
    get(sdkId: number): RoAdapter | undefined {
      return bySdkId.get(sdkId);
    },
    sdkIds,
  };
}
