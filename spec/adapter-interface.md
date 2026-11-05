# RO Adapter Interface v1（`adapter_interface_version = 1`）

> **本文件是 RO 与第三方 SDK 之间唯一的适配契约。**
> 一个 adapter 把「某个 SDK 的初始化」包成 RO 能统一编排的一次调用；
> RO 不认识任何具体 SDK，只认识本接口。
>
> **v1 的范围**：适配器只负责 **init / 生命周期**。
> 归因回调、推送回调、事件上报**不在本接口内**——那属于业务侧或对应 SDK 自己的职责（ADR-006）。

---

## 1. 为什么需要适配器

| 问题 | 没有适配器 | 有适配器 |
|---|---|---|
| RO 怎么知道 `AppsFlyerLib.init()` 要传什么参数？ | 猜 → 编译不过 | 适配器封装 |
| 不同 SDK 的 init 耗时差异巨大，怎么排序？ | 无从得知 | 端上实测，回报给云端 |
| SDK init 崩了怎么办？ | 整个 App 崩 | 适配器抛异常，宿主隔离 |
| SDK 要在主线程 init？ | 靠约定 | 适配器声明 `requiresMainThread` |

> **关键性质：适配器是一个独立 artifact（一个 AAR / 一个 XCFramework）。**
> 未使用的 SDK **不会进入游戏包体**——这是 RO「包体增量 ≤120KB」承诺的实现基础。

---

## 2. 身份与编号

| 概念 | 取值来源 | 说明 |
|---|---|---|
| `sdk_id` | [`sdk-enum.json`](sdk-enum.json) | 被编排的第三方 SDK 的编号 |
| `adapter_id` | [`adapter-enum.json`](adapter-enum.json) | 适配器 artifact 的编号，**写进 `plan.bin`** |
| `artifact` | `ro-adapter-<sdk>-<platform>` | 适配器 artifact 名，**出现在 `orchestrator.yaml`** |

**规则（由 CI 校验）**：

1. `adapter_id` **只增不改**，**已有编号永不复用**——否则老 `plan.bin` 的数值会静默错位。
2. **一个 sdk 在一个平台上只有一个 adapter**（`one_adapter_per_sdk_per_platform`）。
3. `adapter_id ∈ [0, 31]`——与 `sdk_id` 共享 32 位编号空间（`deps_mask` 是位掩码）。
4. 适配器名必须与 `adapter-enum.json` 完全一致，否则构建期报 `E010 ADAPTER_MISSING`。

---

## 3. 接口定义

### 3.0 SPI 的**唯一真源**（构建拓扑约束）

`com.ro.adapter` 包下的类型（`RoAdapter` / `RoContext` / `RoAdapterException` /
`RoAdapterFactory` / `RoAdapterRegistry` / `RoAdapterDeclaration` / `RoConsentHook` /
`RoIosPlatformGuard`）**全仓只允许存在一份定义**。

**「唯一真源」是按平台分的**——每个平台有它自己的 SPI 声明语言，
但**每个平台内部只允许有一份**：

| 平台 | SPI 真源位置 | 形态 | 谁在消费 |
|---|---|---|---|
| Kotlin / Android | `ro/adapters/adapter-api/` | artifact `com.ro.adapters:adapter-api` | 9 个适配器模块（4 个 SDK × 2 平台 + Crashlytics-Android）、conformance 套件、模板工程、运行时（`ro/core/kotlin`） |
| Swift / iOS | `ro/core/swift/Sources/RoAdapterKit/` | SwiftPM target `RoAdapterKit` | Swift 适配器、`ro/core/swift` 运行时 |
| **TypeScript / Web** | `ro/adapters/adapter-api-ts/` | npm 包 `@ro/adapter-api` | Web 适配器、`@ro/cocos`（**再导出**，不另立一份） |

> ⚠️ **三份 SPI 是三份「声明」，不是三份「语义」**——
> 它们的字段语义必须**逐条对得上**（见 §3.1 / §3.2 / §3.3 的对照表）。
> 物理形态不要求一致（这与 Core ABI 的处理原则相同，见 [`core-abi.md`](core-abi.md) §2），
> 但**语义分叉**就是 bug —— 例如「Web 端忘了 `timeoutMs`」会让超时预算失去上界。

| 事实 | 说明 |
|---|---|
| **真源位置** | `ro/adapters/adapter-api/`（artifact `com.ro.adapters:adapter-api`） |
| **消费方** | 9 个适配器模块、conformance 套件、适配器模板工程，以及**运行时**（`ro/core/kotlin`） |
| **运行时如何拿到它** | Gradle **composite build**：`ro/core/kotlin/settings.gradle.kts` 里 `includeBuild("../../adapters")` |

**为什么这条是硬约束**：同一 classpath 上出现**同包同名**的两份定义，
JVM 会抛 `NoSuchMethodError` / `ClassFormatError` —— 而且报错点离原因十万八千里
（往往表现为某个毫不相干的 SDK 方法「莫名其妙不存在」），极难排查。

**两种常见做法都是错的**：

| 做法 | 后果 |
|---|---|
| 在运行时侧**复制一份**源码 | 运行时 jar 与 adapter jar 各带一份 `com.ro.adapter.RoAdapter` → 重复类 |
| 在运行时侧用 `srcDir` **内嵌** SPI 源码 | 效果一样糟：SPI 被再打进运行时 jar，重复问题原封不动 |

所以运行时必须**依赖那个 artifact**，让重复在构建期就不可能发生。

> **CI 保障**：`ro/crates/ro-scan` 与 Kotlin 构建都会扫描 `com.ro.adapter` 的重复定义；
> 任何一方重新引入第二份拷贝，构建即失败。

### 3.1 Kotlin / Android

```kotlin
package com.ro.adapter

/**
 * RO 适配器接口 v1。
 *
 * 约束：
 *  - init() 必须是**可抛异常**的：宿主据此做异常隔离（主计划 T4.3）
 *  - init() 不得自行决定「要不要初始化」——那是 RO 的门闩职责
 *  - init() 不得读取系统时钟来做业务判断（RO 负责时间基准）
 */
interface RoAdapter {

    /** 适配器对应的 sdk_id（与 spec/sdk-enum.json 一致）。 */
    val sdkId: Int

    /**
     * 是否必须在主线程初始化。
     * 为 true 时宿主保证在主线程调用；为 false 时宿主可放到工作线程。
     */
    val requiresMainThread: Boolean

    /**
     * 执行初始化。
     *
     * @param context Android Context（由宿主提供，保证非空）
     * @param timeoutMs 本次调用的超时预算（宿主据此中断）
     * @throws Exception 初始化失败——宿主捕获、隔离、上报，不让游戏崩溃
     */
    fun init(context: Context, timeoutMs: Int)
}
```

### 3.2 Swift / iOS

```swift
public protocol RoAdapter {
    /// 适配器对应的 sdk_id（与 spec/sdk-enum.json 一致）。
    var sdkId: Int { get }

    /// 是否必须在主线程初始化。
    var requiresMainThread: Bool { get }

    /// 执行初始化。失败时抛出错误，由宿主捕获、隔离、上报。
    func initialize(timeoutMs: Int) throws
}
```

> **两端字段语义一致即可，物理形态不要求一致**——这与 Core ABI 的处理原则相同
> （见 [`core-abi.md`](core-abi.md) §2）。

### 3.3 Web / TypeScript

> **真源**：`ro/adapters/adapter-api-ts/`（npm 包 `@ro/adapter-api`）。
> 这是 §3.0 那张表里 TypeScript 那一行的落点 —— **全仓只允许这一份**。

```ts
/** 一次 init 的上下文（交给适配器）。 */
export interface RoAdapterContext {
  readonly sdkId: number;      // 这个适配器负责的 sdk_id
  readonly adapterId: number;   // 来自 plan.bin 的 adapter_id
  readonly trigger: number;     // 命中的 trigger：0=consent 1=firstFrame 2=idle 3=manual
  readonly reason: number;      // Core 给出的 reason（8..11 = 对应的 trigger 原因）
  readonly timeoutMs: number;   // 本次 init 的超时预算（毫秒）
  readonly nowMs: number;       // 本次 init 发起时的时刻（毫秒）
}

/** JS 侧的 SDK 适配器。 */
export interface RoAdapter {
  readonly sdkId: number;
  init(context: RoAdapterContext): void | Promise<void>;
}

/** 适配器注册表（零反射）。 */
export interface RoAdapterRegistry {
  get(sdkId: number): RoAdapter | undefined;
  readonly sdkIds: number[];
}

/** 造一个注册表；同一个 sdk_id 注册两次会**当场抛异常**。 */
export function createRoAdapterRegistry(
  adapters: readonly RoAdapter[],
): RoAdapterRegistry;
```

#### 3.3.1 与 Kotlin / Swift 的字段对照

| 概念 | Kotlin / Android | Swift / iOS | TypeScript / Web |
|---|---|---|---|
| `sdkId` | `val sdkId: Int` | `var sdkId: Int { get }` | `readonly sdkId: number` |
| `requiresMainThread` | `val requiresMainThread: Boolean` | `var requiresMainThread: Bool { get }` | **不存在**（见下） |
| init 入口 | `init(context: Context, timeoutMs: Int)` | `initialize(timeoutMs: Int) throws` | `init(context: RoAdapterContext)` |
| 失败语义 | 抛异常 | `throws` | 抛异常 / 返回 rejected Promise |
| 注册表 | `RoAdapterFactory`（零反射显式映射） | `RoAdapterRegistry` | `createRoAdapterRegistry()`（显式数组） |

#### 3.3.2 Web 端的三个**刻意差异**

这三条**不是漏项**，每一条都有理由：

1. **没有 `requiresMainThread`。**
   浏览器是单线程的 —— JS 里**没有「主线程」这回事**。
   「要不要在主线程初始化」这个信息在 Web 端由**计划**携带
   （`plan.bin` 的 `on_main_thread` 位），由**宿主**读，不是适配器声明的。

2. **`timeoutMs` 在 `context` 里，而不是单独一个参数。**
   超时预算与 Kotlin 端完全同源：由**宿主**算
   `min(entry.timeout_ms, 剩余预算)` 再传给适配器 ——
   适配器**不读时钟**（§5.1 第 3 条）。
   放进 context 只是少一个参数，语义不变。

3. **init 可以返回 `Promise`。**
   Web 端的 SDK 初始化经常是异步的。宿主**必须** `await`（或显式处理 rejection）
   —— 与 Kotlin 端「宿主负责异常隔离」是同一条义务（§4.1）。

#### 3.3.3 Web 端的注册与发现

Web 端**没有构建期代码生成**（也没有 Gradle composite build），
注册表就是**一个显式数组**：

```ts
const registry = createRoAdapterRegistry([
  createGa4Adapter({ measurementId: "G-XXXX" }),
  createFacebookPixelAdapter({ pixelId: "1234567890" }),
]);
```

> ⚠️ **同一个 `sdk_id` 注册两次会当场抛异常** ——
> 静默「后者覆盖前者」会让「初始化了错误的适配器」这件事**完全看不出来**。
> Kotlin 端的重复注册在**编译期**就暴露了（显式 `when` 映射）；
> JS 没有编译期 → 只能**当场**炸。

**未注册的 `sdk_id`** → `registry.get(sdkId)` 返回 `undefined` → 宿主上报
`ro.sdk.init.end(result=exception, result_detail="adapter_not_found")`，**不崩溃**
（语义与 Kotlin / Swift 端一致，见 §7）。

#### 3.3.4 Web 端的**构造期零调用**

**构造适配器不得触发任何 SDK 调用。**
`createGa4Adapter({ measurementId })` 只是**记住参数**；
真正调 `gtag("config", …)` 的时机**只能**是 `init()` 被宿主调用时。

> **为什么这是硬约束**：
> 「初始化时机可编排」是 RO 的**核心价值**——
> 如果适配器在构造时就把 SDK 初始化了，那么「用户同意之前不初始化」这条承诺
> **在架构上就已经失效**，而且这种失效**从代码里看不出来**
> （`new Ga4Adapter(...)` 看起来什么都没干）。
> → 这条由 `scripts/check-web-adapters.sh` 的静态扫描**机械守住**。

---

## 4. 生命周期

```
宿主执行层
  │
  ├─ 1. 从 plan.bin 装配出 RoPlan（entries 已按拓扑序）
  │
  ├─ 2. Core.ro_on_event(...) 产出动作序列（纯函数）
  │
  ├─ 3. 对每个 ACTION_INIT_SDK：
  │      ├─ 查 adapter 工厂 → 拿到 RoAdapter 实例
  │      ├─ 超时预算 = min(entry.timeout_ms, 剩余 init 预算)
  │      ├─ 若 adapter.requiresMainThread → 切主线程；否则 → 工作线程
  │      ├─ try { adapter.init(...) }
  │      │    ├─ 成功 → executed_mask |= bit(sdk_id)，上报 ro.sdk.init.end(result=ok)
  │      │    ├─ 超时 → 中断，上报 ro.sdk.init.end(result=timeout)
  │      │    └─ 抛异常 → 捕获，上报 ro.sdk.init.end(result=exception)，该 SDK 本会话不再重试
  │      └─ 无论成败 → 累加 init 预算；预算耗尽 → 上报 ro.budget.exceeded
  │
  └─ 4. ACTION_SKIP_SDK → 不调用适配器，只上报 ro.sdk.init.skipped(reason)
```

### 4.1 宿主必须保证的三件事

| 事项 | 原因 |
|---|---|
| **异常必须被捕获** | 一个 SDK 崩了不能带崩游戏（T4.3） |
| **必须设置超时并可中断** | 单 SDK 超时不能吃掉整个 init 预算（T4.1） |
| **主线程切换由宿主做** | 适配器只声明需求，不自己切线程 |

> **适配器不得自行调用别的 SDK**。适配器之间没有依赖关系——
> SDK 之间的先后顺序由 `dependsOn` 表达，由 **RO 的 Core** 决定，不由适配器决定。

---

## 5. 门闩与适配器的边界（**不可越界**）

这是本规范最重要的一节。

| 谁做 | 做什么 |
|---|---|
| **RO Core** | 决定「这个 SDK 现在该不该初始化」——门闩、依赖、预算、trigger |
| **RO 宿主** | 执行动作：切线程、超时、异常隔离、遥测 |
| **适配器** | 只做「怎么初始化这个 SDK」——参数怎么填、调用哪个入口 |
| **第三方 SDK** | 它自己的一切行为 |

### 5.1 适配器**禁止**做的事

1. ❌ **不得自行判断同意状态**。「用户没同意就不 init」是 RO 的职责，
   适配器里再写一遍就出现了**第二个门闩**，而第二个门闩不会有统一的撤销/重试语义。
2. ❌ **不得在 init 之外触发网络请求**。适配器只允许调 SDK 的 init 入口。
   （例外：SDK 的 init 本身必然可能发网络请求——那是 SDK 的行为，不是适配器额外做的。）
3. ❌ **不得读取系统时钟做业务判断**。
4. ❌ **不得持有跨会话的可变状态**（除非是明确的崩溃计数，见 §6）。

> **第 1 条是硬红线。** `ro-cli bypass-scan` 的白名单规则就是按这条划的：
> **「经过 RO 门闩的 init 调用」才合规**；适配器内部自己再判一次同意 → 属于绕过。

### 5.2 `ro-cli bypass-scan` 的白名单语义

扫描器判定「合规」的条件：**该 init 调用发生在 RO 门闩保护的路径上**。
具体到源码层：

| 形态 | 判定 |
|---|---|
| 适配器内部直接调 SDK init（适配器源码里的 init 调用点） | ✅ 合规——适配器**就是**被门闩保护的那一层 |
| 业务代码直接调 SDK init（`AppsFlyerLib.getInstance().init(...)` 在业务 `onCreate` 里） | ❌ **绕过** |
| 注释里、字符串字面量里的 init 调用 | ✅ 不算（不是调用） |
| 业务代码调了 `RoOrchestrator` / `ROOrchestrator` 的公开 API | ✅ 合规 |
| 业务代码在**同意状态判定**（`isConsentGranted()` / `RoConsent.GRANTED` / `.granted`）之后调 init | ✅ 合规 |
| 业务代码只在**拒绝方向**判定（`RoConsent.DENIED`）附近调 init | ❌ **绕过**——白名单只认放行方向 |
| 附近只有**泛化**门闩词（`gate`） | ⚠️ **可疑**，需人工确认 |

> **规则表的唯一真源是 [`gate-whitelist.json`](gate-whitelist.json)**（机器可读，
> `bypass-scan` 直接消费）；行为解释与分层理由见
> [`gate-semantics.md`](gate-semantics.md) §8。
> 本表只是**摘要**——两者冲突时以 JSON 为准。

> **扫描器是文本级的**（ADR-006：v1 没有字节码级能力）。
> 它能发现「明显的直连 init」，但**证明不了「没有绕过」**——
> 动态调用、反射、间接封装都能骗过文本扫描。这条边界必须写进客户交付物。

---

## 6. 崩溃与熔断

| 概念 | 归属 | 说明 |
|---|---|---|
| 连续失败计数 | **宿主** | 宿主捕获异常后累加，**跨会话持久化** |
| 熔断打开 | **宿主** | 达到阈值 → 后续事件中该 SDK 直接产出 `ACTION_SKIP_SDK(reason=circuit_open)` |
| native crash 熔断 | **宿主 + 平台** | 下次启动读取上次的 crash 记录 → 禁用该 SDK |
| **适配器** | 只负责抛异常 | **不自己计数、不自己熔断** |

> **适配器不持有跨会话状态**——因为适配器实例的生命周期由宿主决定，
> 让它存熔断计数会导致「换了宿主就丢状态」。熔断计数属于宿主的持久化层。

---

## 7. 注册与发现

适配器通过**构建期生成**的注册表被宿主发现：

```kotlin
// ro-adapter-<sdk>-<platform> 内的自动注册（KSP/注解处理器或手写）
class AppsFlyerAdapter : RoAdapter {
    override val sdkId: Int = 0
    override val requiresMainThread: Boolean = false
    override fun init(context: Context, timeoutMs: Int) {
        AppsFlyerLib.getInstance().init(
            AppsFlyerConversionConfig(context, ...), null
        )
    }
}
```

宿主侧的工厂（由构建期生成，**运行时零反射**）：

```kotlin
// runtime-generated: RoAdapterRegistry.kt
object RoAdapterRegistry {
    fun create(sdkId: Int, adapterId: Int): RoAdapter? = when (adapterId) {
        0 -> AppsFlyerAdapter()   // ro-adapter-appsflyer-android
        2 -> MaxAdapter()
        4 -> OneSignalAdapter()
        6 -> FirebaseAnalyticsAdapter()
        else -> null
    }
}
```

> **零反射**是硬要求：反射会让「未使用的 SDK 是否真的不进包」变得不可验证，
> 而且反射本身会引入类加载开销（直接吃掉 RO 的 8ms 冷启动预算）。

**未注册的 `adapter_id`** → 宿主上报 `ro.sdk.init.end(result=exception, result_detail="adapter_not_found")`，
**不崩溃**。

**Web / TypeScript 端**的注册形态见 §3.3.3：没有构建期生成，注册表就是**显式数组**
（`createRoAdapterRegistry([...])`），重复 `sdk_id` **当场抛异常**；
未注册 → `get()` 返回 `undefined` → 同样上报 `adapter_not_found` 且不崩溃。
**语义与移动端一致，只是发现时机不同。**

---

## 8. conformance 套件（`adapters/conformance/`）

每个适配器必须通过同一套一致性测试。测试项：

| # | 检查 | 通过标准 |
|---|---|---|
| C1 | `sdkId` 与 `adapter-enum.json` 一致 | 完全相等 |
| C2 | `requiresMainThread` 声明 | 与该 SDK 的实际约束一致（**由人评审确认**） |
| C3 | init 可抛异常 | 用一个必抛异常的假实现验证异常能穿出适配器 |
| C4 | init 不自行判断同意状态 | **人工评审**：适配器源码里不得出现同意状态判断 |
| C5 | init 不读系统时钟做业务判断 | 人工评审 + 静态扫描 |
| C6 | init 内不调其它 SDK | 人工评审 |
| C7 | 重复 init 安全 | 宿主保证只调一次；适配器重复调用不得崩溃 |

> **C4/C5/C6 无法自动化**（它们是语义约束，不是行为约束）。
> 自动化只能覆盖 C1/C2/C3/C7 ——这一点必须写在 conformance README 里，
> 不能让人误以为「过了 conformance 就没有绕过风险」。

---

## 9. 新增一个适配器的流程

主计划 T3.7 的验收标准是「新增一个适配器 ≤2 人天」。流程：

1. 在 [`sdk-enum.json`](sdk-enum.json) 追加 SDK（**只增不改**，拿新 `sdk_id`）。
2. 在 [`adapter-enum.json`](adapter-enum.json) 追加两个 adapter（android + ios），拿新 `adapter_id`。
3. 复制 `adapters/adapter-sdk/` 模板 → 填 `init()` 实现。
4. 写 conformance 测试。
5. 在 `orchestrator.yaml` 里加一条 `sdks[]` 记录。
6. `ro-cli validate` → `ro-cli build` → 真机验证。

**预计耗时**：步骤 1–2 共 10 分钟，步骤 3–4 约 1.5 人天，步骤 5–6 约 0.5 人天。

**Web / TypeScript 端**（主计划 T7.5）走的是**另一条分支**，因为它没有 Gradle / 构建期生成：

1. 在 `sdk-enum.json` 追加 SDK（拿新 `sdk_id`），
   并在它的 `init_anchors` 里加一条 `platform: "web"` 的锚点
   （`symbol` = SDK 的全局入口名，`method` = 初始化方法名）。
2. 在 `adapter-enum.json` 追加 adapter（`platform: "web"`），拿新 `adapter_id`。
3. 在 `adapters/adapters-web/` 下建 `ro-adapter-<sdk>-web/` 包，
   实现 `RoAdapter`（从 `@ro/adapter-api` import，**不许自己定义一份**）。
4. 写单测（**零网络**：用假的 `gtag` / `fbq` 替身断言调用形态）。
5. `scripts/check-web-adapters.sh` → 绿。

> ⚠️ **步骤 1 的 `init_anchors` 不是文档** —— 它是**被机器读的事实**：
> 门禁会拿它与源码对账（源码里必须有那个 `symbol`，必须有那个 `method` 字面量）。
> 写成文档里的「描述」而不落进这张表 → 门禁无从校验 → 表与实现会漂。

---

## 10. 版本与兼容性

| 变更 | 允许 | `adapter_interface_version` |
|---|---|---|
| 新增可选方法 | ✅（带默认实现） | minor |
| 新增事件类型 | ✅ | minor |
| 改变 `init()` 语义 | ❌ | —— |
| 改变 `sdkId` 语义 | ❌ | —— |
| 改变「适配器不得判断同意状态」这条约束 | ❌ | —— |

`adapter_interface_version` 与 `core_abi_version` **相互独立**——
新增一个 SDK 不需要改 Core ABI，但改 Core 调度语义不需要改适配器接口。
