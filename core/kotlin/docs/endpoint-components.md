# 端上组件接线说明（T1.7 / T3.9 / T4.4 / T4.5 / T5.4）

> **本文件描述 RO 端上（Kotlin）新增的五个组件是怎么接线的、哪些是「模拟」的、
> 以及真机构建还差什么。**
>
> 适用范围：`ro/core/kotlin/`（模块根）。
> 行为契约仍以 [`spec/core-abi.md`](../../spec/core-abi.md) 为准 —— **本文不新增调度语义**。

---

## 0. 一句话总览

| 任务 | 组件 | 包 | 一句话 |
|---|---|---|---|
| T1.7 | 触发源 | `com.ro.core.trigger` | 把平台的时机信号翻译成 Core 事件，**平台 API 挡在接口后面** |
| T3.9 | 登录态来源 | `com.ro.core.login` | 客户注入「登录态怎么来」，RO **只消费三值状态** |
| T4.4 | 崩溃熔断 | `com.ro.core.govern` | 崩溃 → 上报 → **下次启动禁用该 SDK**；连续 3 次 → 永久熔断 |
| T4.5 | 远程降级与开关 | `com.ro.core.govern` | 轮询云端开关（**≤60s**），**只许改动态段**，离线回退本地缓存 |
| T5.4 | 内容通道（客户端一半） | `com.ro.core.content` | 内容拉取 + 本地缓存 + 渲染回调（**v1 只有接口**） |

> **它们都在宿主层**：Core（`com.ro.core` 目录下的直接文件）仍然是那个纯函数，
> 一行算法都没改。新增代码只在 **子包** 里，允许有线程、时钟与 I/O。

---

## 1. T1.7 触发源

### 接线

```
平台信号                                  RO
────────                                  ──
Choreographer / CADisplayLink ──┐
CMP / ATT 回调 ──────────────────┼──► RoTriggers ──► OrchestratorTriggerSink ──► RoOrchestrator
业务手动 ────────────────────────┤        （四个 TriggerSource）
主机空闲 ────────────────────────┘
```

```kotlin
val triggers = RoTriggers(OrchestratorTriggerSink(orchestrator))

// ① 首帧：平台胶水在宿主工程里（3 行）
triggers.attachFirstFrameHook(object : FirstFrameHook {
    override fun postFirstFrameCallback(onFrame: (Long) -> Unit) {
        choreographer.postFrameCallback { nanos -> onFrame(nanos) }
    }
})

// ② 同意：CMP / ATT 回调
triggers.onConsentChanged(RoConsentState.GRANTED)

// ③ 空闲：内部投给工作线程，主线程只付出一次入队
triggers.onIdle()

// ④ 手动
triggers.onManual()
```

### 两条硬规则怎么保证的

| 规则 | 实现 | 锁定它的用例 |
|---|---|---|
| `firstFrame` **只在渲染完成后**触发 | 触发信号 **只**来自平台帧回调；`onFrameRendered` 内部才派发 | `TriggerSources :: firstFrame：派发严格发生在帧回调 **之后**（顺序断言）` |
| `firstFrame` **只触发一次** | `AtomicBoolean.compareAndSet` 闩锁 | `TriggerSources :: firstFrame：帧回调之前不触发；帧回调之后只触发一次（闩锁）` |
| `idle` **不占主线程** | 一律 `worker.execute { ... }`（默认 `ro-trigger-idle` 单线程守护线程） | `TriggerSources :: idle：不在主线程派发（工作线程）`（断言回调线程 ≠ 主线程，且线程名可辨） |

### 模拟 vs 真实

| 部分 | 状态 |
|---|---|
| 触发源 → 编排器的整条链路 | **真实**（端上代码，无桩） |
| Android `Choreographer` / iOS `CADisplayLink` | **模拟**：本模块只声明 `FirstFrameHook` / `ChoreographerLike` 契约，**平台胶水由宿主工程写**（见 `FirstFrameTriggerSource.kt` 的示例） |

### 真机构建还差什么

- **Android SDK**：`Choreographer` 胶水（3 行）、`Handler(Looper.getMainLooper())` 主线程调度器；
- **Xcode / iOS**：`CADisplayLink` 胶水（首次回调即首帧）、`MainThreadDispatcher` 的 iOS 实现；
- 本模块 **不需要** Android SDK 就能编译与单测（`SourceScan` 组有一条用例专门守这条）。

---

## 2. T3.9 登录态来源

### 接线

```
客户账号系统 ──┐
token 存在性 ──┼─► RoLoginSource.onLoginChanged(state:Int) ─► RoLoginCoordinator
宿主轮询   ──┘                                                    │ 归一化 + 超时计时
                                                                   ▼
                                                        LoginStateSink ─► RoOrchestrator
```

```kotlin
// 协调器：下游用 SAM lambda 注入，**不需要改编排器任何一个方法**
val coordinator = RoLoginCoordinator(
    downstream = LoginStateSink { orchestrator.onLoginChanged(it) },
    clock = clock,                       // 条件超时计时要用
    conditionTimeoutMs = 3_000,         // 等待登录态超时
    loginGatedSdkIds = intArrayOf(0, 2), // 超时时要上报的 SDK
    telemetry = telemetry,
)

// 三选一注入：
val source = CallbackLoginSource(coordinator)                    // ① 客户回调
val source = TokenPresenceLoginSource(coordinator, probe)        // ② token 存在性
val source = PolledLoginSource(coordinator, provider)            // ③ 宿主轮询
```

### 四条验收怎么保证的

| 验收 | 实现 | 锁定它的用例 |
|---|---|---|
| ≥3 种来源形态，**注入后调度行为一致** | 三个形态最终都只做一件事：把归一化后的 `Int` 推给协调器 | `LoginSources :: 三种来源形态（客户回调 / token 存在性 / 宿主轮询）注入后调度行为完全一致` |
| 登出后 `requires:[login]` 的 SDK **不被误触发** | Core 侧：`login_state != logged_in` → 保持 pending（core-abi §5.1 c 步） | `LoginSources :: 登出后 requires:[login] 的 SDK 不会被误触发（保持 pending）` |
| 改选 **热生效**（无需重启） | 同一个编排器实例收到新的 `LOGGED_IN` → 重新评估 → 初始化 | `LoginSources :: 用户在设置里改选登录态 → 热生效（无需重启）` |
| **RO 不携带任何用户标识** | ① API 层面只有 `Int`；② 反射断言登录包所有公开方法/构造器 **不接受 String/CharSequence/Any**；③ 遥测负载只含枚举 | `LoginSources :: 登录态来源的 API 不接受任何字符串参数…` / `LoginSources :: RO 不携带任何用户标识…` |

### 模拟 vs 真实

| 部分 | 状态 |
|---|---|
| 归一化、超时、转发、热生效 | **真实**（端上代码） |
| 客户的账号系统 / token / 托管认证服务 | **模拟**：只声明 `TokenPresenceProbe` / `LoginStateProvider` 两个最小接口，**不依赖任何真实 SDK**（无 PlayFab / Firebase 依赖） |

### 真机构建还差什么

- 客户侧的账号系统适配（一行 `onLoginChanged` 或一个探针实现）；
- 宿主定时器调用 `coordinator.tick()`（**Core 不读时钟**，超时报错没人报）；
- ⚠️ **注意**：`on_condition_timeout = init_anyway` 时，「用户登出」与「等待超时」都会导致初始化
  （core-abi §5.3 明确记录了这条 v1 简化）。

---

## 3. T4.4 崩溃熔断

### 接线

```
SDK init ──► native 崩溃 ──► [宿主 NDK 信号处理器] ──► CrashSignal
                                                        │
                                        CrashCircuitBreaker │ 记账 + 上报 + 告警
                                                        ▼
                                              CrashStateStore（持久化）
                                                        │
                                        下次启动 onLaunch() ──► SdkDisableGate
                                                        ▼
                                              HostExecutor：被禁用的 SDK 不 init
```

```kotlin
val breaker = CrashCircuitBreaker(
    store = FileCrashStateStore(File(context.filesDir, "ro-crash-state.json")),
    telemetry = telemetry,
    alertSink = { alert -> myCrashReporter.report(alert) },
)

// 启动时：把「上次崩溃的 SDK」标记为本次禁用
val launch = breaker.onLaunch()
// 执行层消费闸门
HostExecutor(..., disableGate = breaker)

// 崩溃时（native：必须在信号处理器里记账，因为进程马上要死）
breaker.recordCrash(RoCrashSignals.nativeCrash(sdkId = 3, rawStack = stack))
```

### 状态机

| 事件 | `consecutive` | `pending_disable` | `permanent` | 结果 |
|---|---|---|---|---|
| 第 1 次崩溃 | 1 | ✔ | ✘ | 熔断打开 → 上报 `ro.sdk.circuit.open` + 告警；**下次启动禁用** |
| 第 2 次崩溃 | 2 | ✔ | ✘ | 继续计数（若 SDK 在被禁用期间仍崩，例如它在类静态初始化里就炸） |
| 第 3 次崩溃 | 3 | ✔ | ✔ | **永久熔断** + 告警（`CRASH_PERMANENT_TRIP`），之后每次启动都禁用 |
| 初始化成功一次 | 0 | ✘ | 不变 | 连续计数清零（**永久熔断只能由客户手动 `reset()` 解除**） |

### 模拟 vs 真实

| 部分 | 状态 |
|---|---|
| 状态机、持久化、跨启动禁用、永久熔断、告警、摘要 | **真实**（端上代码，`InMemoryCrashStateStore` 只是换了个存储介质） |
| **native 信号处理器**（`SIGSEGV` / `SIGABRT` 抓栈） | **模拟**：`CrashSignal` 是接口，本仓库 **没有 NDK**，抓栈必须由宿主工程实现 |
| 「上次启动崩溃」的标记文件 | **模拟**：由宿主在 **任何 SDK init 之前** 写标记；RO 这边读的是熔断状态文件 |

### 真机构建还差什么

1. **NDK 信号处理器**：`SIGSEGV` / `SIGABRT` / `SIGBUS` / `SIGILL` 的 handler，
   取出崩溃栈（`libunwind` / `backtrace()`）并调用 `recordCrash`；
   ⚠️ **记账必须发生在信号处理器里** —— 进程马上就要死了，异步上报来不及；
2. **「本次启动标记」**：在 **任何 SDK init 之前** 写一个标记文件；
   下次启动发现标记还在 → 说明上次是异常终止 → 读熔断状态；
3. **存储位置**：`context.filesDir`（Android）/ `Library/Caches`（iOS）；
4. **告警出口**：`RoAlertSink` → 客户的崩溃收集 SDK / 工单系统
   （遥测事件目录是 **闭集 8 个**，RO 不擅自新增事件）。

---

## 4. T4.5 远程降级与开关

### 接线

```
云端 dispatch 服务 ──HTTP──► RemotePolicyFetcher（宿主实现）
                                   │
                    RemotePolicyClient（轮询，间隔 ≤60s）
                       ├─ 校验（静态段护栏）
                       ├─ 通过 → RemotePolicyApplier ─► SdkDisableRegistry ─► HostExecutor
                       │                    └─► onApplied 回调（宿主重装计划）
                       └─ 拒绝 → 告警 + 保留上一份缓存策略
离线 → 本地缓存（最后一次通过校验的策略）
```

```kotlin
val gate = SdkDisableRegistry()
val applier = RemotePolicyApplier(gate) { policy ->
    // 宿主在这里重装计划（trigger / priority 覆盖需要新计划）
    orchestrator = buildOrchestrator(applier.overlay(plan))
}
val client = RemotePolicyClient(
    fetcher = { myHttp.get("/api/v1/policy") },       // 端点与鉴权全在宿主侧
    cache = FileRemotePolicyCache(File(context.filesDir, "ro-policy.json")),
    applier = applier,
    localPlanId = planId,                              // 本地编译计划的 plan_id
    localStaticHash = staticHash,                      // 本地静态段 sha256
    alertSink = { alert -> myReporter.report(alert) },
)
client.start()   // 立即拉一次，然后每 60s 一次
```

### 线格式（设备端协议 v1）

```json
{
  "protocol_version": 1,
  "plan_id": "0f9a…",
  "static_hash": "9ab1…",
  "kill_switch": false,
  "overrides": [
    { "sdk_id": 3, "trigger": 2, "priority": 50, "enabled": 0, "condition_timeout_ms": 1500 }
  ]
}
```

| 规则 | 实现 | 锁定它的用例 |
|---|---|---|
| **只许改动态段**（`trigger` / `priority` / `enabled` / `condition_timeout_ms`） | 顶层键与 override 键都是 **白名单**；出现任何静态字段名 → **整份拒绝 + 告警** | `Govern :: 远程策略：试图修改静态段 → **整份拒绝 + 告警**，缓存策略保留` |
| 策略必须属于 **本地这份计划** | `plan_id` 与 `static_hash` 双双比对，不符 → 整份拒绝 | `Govern :: 远程策略：plan_id / static_hash 与本地计划不一致 → 整份拒绝` |
| **≤60s 生效** | 轮询间隔默认 60s，**上限就是 60s**（超过自动夹到 60s） | `Govern :: 远程策略：轮询间隔默认 60s，且 **上限就是 60s**` |
| **离线回退本地缓存** | 拉不到 → 读缓存 → 重新校验 → 应用；连缓存都没有 → 沿用编译期计划 | `Govern :: 远程策略：离线 → 回退到 **本地缓存策略**` |
| kill-switch | `kill_switch = true` → `SdkDisableRegistry` 全局拦下所有 SDK | `Govern :: 远程 kill-switch 生效 → 全部 SDK 都不初始化（游戏本体照常）` |
| **线程安全** | `apply` 的状态（`current` / `disabledByPolicy`）与闸门落点（`enable` / `disable` / `setKillSwitch`）在**同一临界区**；`onApplied` 在**锁外**（并发 `apply` 时回调先后不保证与进入顺序一致，宿主应从 `currentPolicy()` / `overlay()` 读当前状态） | `Govern :: 策略应用器：并发 apply 与读策略 → 无异常、闸门与最终策略一致（线程安全回归）`；`Govern :: 策略应用器：onApplied 在锁外 → 回调阻塞期间其他线程仍能读策略（锁边界回归）` |

### 模拟 vs 真实

| 部分 | 状态 |
|---|---|
| 轮询、校验、护栏、缓存、离线兜底、应用、告警 | **真实**（端上代码，`RemotePolicyFetcher` 是宿主注入的接口） |
| HTTP 客户端、鉴权、服务端下发 | **模拟**：本仓 **只有设备端客户端**；端点与凭据 **全部由宿主配置**，仓内无任何默认地址 |
| `trigger` / `priority` / `condition_timeout_ms` 的 **实时生效** | **部分**：`enabled` / `kill_switch` **立即生效**（走闸门）；`trigger` / `priority` 需要宿主用 `RemotePlanOverlay` **重装计划**才生效（`onApplied` 回调就是干这个的） |

### 真机构建还差什么

- HTTP 客户端 + 鉴权（token 由宿主注入，**RO 不碰凭据**）；
- 后台轮询的保活：Android 建议 `WorkManager` 或前台服务（本模块的 `ro-policy-poll` 线程在后台被系统杀掉后就没了）；
- 服务端下发服务（在私有仓，本仓不依赖）。

---

## 5. T5.4 运行期内容通道（客户端一半）

### 接线

```kotlin
val channel = RoContentChannel(
    source = { request -> myContentPlatform.fetch(request) },  // 宿主实现
    cache = MyDiskCache(),                                     // 宿主实现持久化
    renderer = { entry -> myUi.showBanner(entry.payload) },    // 渲染回调
    clock = clock,
)
channel.request("season_banner_01", locale = "zh-CN")
```

| 情形 | 行为 |
|---|---|
| 缓存命中且未过期 | **不发网络请求**，直接渲染 |
| 缓存未命中 | 拉取 → 落缓存 → 渲染 |
| 缓存过期 + 拉取失败 | 回退到 **过期缓存**（宁可旧一点，也不要没有） |
| 都没有 | 返回 `null`，**不崩溃** |
| 来源抛异常 | **被隔离**（不许把游戏带崩），继续走缓存兜底 |

### 模拟 vs 真实

v1 **只有接口**：内容拉取 + 本地缓存 + 渲染回调。
**不包含**内容平台、实验平台、投放 / 分层 / 定向 —— 实验变体走遥测的 `variant_provider`
（`spec/telemetry-spec.md` §8.2），与内容通道是两条线。

---

## 6. 汇总：模拟 vs 真实

| 组件 | 真实实现 | 模拟 / 需要宿主提供 |
|---|---|---|
| T1.7 触发源 | 触发源 → 编排器整条链路 | 平台胶水（Choreographer / CADisplayLink / 主线程调度器） |
| T3.9 登录态 | 归一化、超时、转发、热生效 | 客户的账号系统（探针 / provider / 回调） |
| T4.4 崩溃熔断 | 状态机、持久化、禁用、永久熔断、摘要 | **NDK 信号处理器** + 「上次崩溃」标记 |
| T4.5 远程策略 | 轮询、护栏、缓存、兜底、应用 | HTTP 客户端 + 鉴权 + 服务端 |
| T5.4 内容通道 | 取内容的顺序与兜底 | 内容平台 + 持久化缓存 + UI |

> **真机构建还需要的外部依赖**：Android SDK（`Choreographer` / `Handler` / `WorkManager`）、
> NDK（信号处理器）、Xcode（`CADisplayLink` / iOS 侧主线程调度器）。
> 本模块 **三者都不需要** 就能编译与全量单测（离线、零第三方依赖）。

---

## 7. 已知的不一致 / 待澄清（**只报告，不改规范**）

1. **遥测事件目录里没有「登录态」事件**：`spec/telemetry-spec.md` §2 的 8 个事件是 **闭集**，
   没有承载登录态的事件；`reason = login_pending` 是 `ro.sdk.init.skipped` 的一个 reason 值
   （core-abi §5.4 把它列为 **宿主产出**）。因此「登录事件的遥测负载」目前只能表现为
   `ro.sdk.init.skipped(reason = login_pending)`，**其中不含登录枚举本身**
   （`state` 字段的枚举是 `granted/denied/revoked/unknown`，是同意态，不是登录态）。
   若要单独上报登录态，需要 **升遥测规范版本** 并新增事件 —— **不在本任务的权限内**。
2. **`ro.sdk.init.skipped(reason = login_pending)` 的语义**：Core 对「等登录」只保持 pending、
   不产出任何动作（core-abi §5.1 c 步），因此这条事件是 **宿主停止等待时的诊断事件**，
   SDK 本身仍保持 pending（稍后登录仍会初始化）。规范没有明确说这条事件该不该发 —— 本实现选择 **发**，
   因为它是「唯一的登录相关可观测点」，且 gate-semantics §6.5 允许 skipped 事件重复出现。
3. **崩溃熔断的遥测时点**：`ro.sdk.circuit.open` 在 **第 1 次崩溃**（= 熔断打开、下次启动禁用）
   与 **第 3 次崩溃**（= 永久熔断）各报一次。规范没有规定 native 崩溃的熔断阈值语义
   （`HealthGuard` 的阈值是 3，且针对的是 **可捕获异常**），这里取「native 崩溃 1 次即禁用」是因为
   native 崩溃 **进程直接死**，等 3 次意味着崩 3 次。
