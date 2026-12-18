# RO Round 2 —— 组件层的 Kotlin → Swift 移植

> **本轮交付物**：把 Kotlin 端的四个 **组件包**（触发源 / 登录态 / 熔断与远程策略 / 内容通道）
> 1:1 移植到 Swift / iOS 端，并补上跨端对照检查与单测。

---

## 0. ⚠️ **本轮代码从未被编译过**（最重要的一条）

| 事实 | 影响 |
|---|---|
| 本机 **没有 Swift 工具链**（`swiftc` / `swift.exe` 不在磁盘上，也不在 `PATH`） | 本轮新增的 **全部** Swift 源码（`Sources/RoTrigger`、`Sources/RoLogin`、`Sources/RoGovern`、`Sources/RoContent` 与 4 个测试 target）**从未经过编译器** |
| 无 macOS / Xcode / iOS SDK | `swift test`（XCTest）也跑不了 |

因此：

* ✅ **能在本机证明的**：类型清单两端一一对应（`tools/check_platform_parity.py`）、Core 未被破坏
  （`tools/core_mirror.py` 对全部冻结用例仍然吻合）、公开仓边界未被破坏（`cargo test`）。
* ❌ **只能由 CI（macOS runner）闭合的**：
  1. `swift build` —— 证明 **能编译**（类型、重载解析、语法）；
  2. `swift test` —— 证明本轮 4 个测试 target 与既有测试全绿；
  3. `scripts/check-golden.sh` —— Swift 与 Kotlin 的 runner 输出逐字节相同。

**任何「看起来对」的判断都不是编译结果。** 本轮的所有 Swift 代码都应视为 **未经编译器验证** 的代码。

> 顺带修掉的一个 **既有编译错误**：`Sources/RoTelemetryKit/RoTelemetry.swift` 里
> `payload.set(.sdkId, sdkId)` 之类把 `UInt32` 直接传给只接受 `UInt64` 的重载
> （Swift **不做** 整数类型的隐式转换）。同一文件里 `durationMs` / `actual` 等位置
> 本来就写了 `UInt64(...)`，只有这几处漏了。已按同样口径补齐显式转换（**值不变**），
> 否则整个包 `swift build` 必挂，本轮的交付物也就无从验证。

---

## 1. 文件对照表（Kotlin 包 → Swift 文件）

### 1.1 触发源（`com.ro.core.trigger` → `RoTrigger`）

| Kotlin | Swift | 镜像的语义 |
|---|---|---|
| `TriggerSource.kt` → `TriggerSource` | `Sources/RoTrigger/TriggerSource.swift` | 触发源契约：`trigger` + `detach()`；`firstFrame` 的闩锁不可撤销 |
| `TriggerSource.kt` → `RoTriggers` | `Sources/RoTrigger/TriggerSource.swift` | 触发源门面：四个来源一次装配，`close()` 释放 |
| `TriggerSource.kt` → `TriggerSink` | `Sources/RoTrigger/TriggerSink.swift` | 事件下游；`onConsentChanged` / `onLoginChanged` 有 **默认实现**（转成普通事件） |
| `TriggerSource.kt` → `OrchestratorTriggerSink` | `Sources/RoTrigger/TriggerSink.swift` | 把通用事件转成编排器专用入口；记住最近一次的同意 / 登录态 |
| `ManualTriggerSource.kt` | `Sources/RoTrigger/ManualTriggerSource.swift` | 手动触发：**不闩锁**，每次都派发 `MANUAL` |
| `IdleTriggerSource.kt` | `Sources/RoTrigger/IdleTriggerSource.swift` | 空闲触发：**一律投给工作队列**（绝不占用主线程）；不闩锁 |
| `ConsentTriggerSource.kt` | `Sources/RoTrigger/ConsentTriggerSource.swift` | 同意触发：只 **转发**，绝不碰 `skipped_mask`（门闩回升归宿主） |
| `FirstFrameTriggerSource.kt` → `FirstFrameHook` | `Sources/RoTrigger/FirstFrameTriggerSource.swift` | 平台首帧钩子契约（iOS 用 `CADisplayLink` 写 3 行胶水） |
| `FirstFrameTriggerSource.kt` → `ChoreographerLike` | `Sources/RoTrigger/FirstFrameTriggerSource.swift` | 「一帧回调」的最小抽象（**刻意保留 Kotlin 的名字**，好让两端逐类型比对） |
| `FirstFrameTriggerSource.kt` → `ChoreographerFirstFrameHook` | `Sources/RoTrigger/FirstFrameTriggerSource.swift` | 适配器：把上一条转成 `FirstFrameHook` |
| `FirstFrameTriggerSource.kt` → `FirstFrameTriggerSource` | `Sources/RoTrigger/FirstFrameTriggerSource.swift` | 首帧触发：**只在渲染完成后**、**只闩一次**；记住第一帧的时间戳 |

### 1.2 登录态（`com.ro.core.login` → `RoLogin`）

| Kotlin | Swift | 镜像的语义 |
|---|---|---|
| `RoLoginSource.kt` → `RoLoginSource` | `Sources/RoLogin/RoLoginSource.swift` | push 型契约；入参只有状态码，**API 层面传不进用户标识** |
| `RoLoginSource.kt` → `LoginStateSink` | `Sources/RoLogin/RoLoginSource.swift` | 下游（Kotlin 是 `fun interface`，Swift 是 **闭包类型别名**） |
| `RoLoginSource.kt` → `TokenPresenceProbe` | `Sources/RoLogin/RoLoginSource.swift` | token 存在性探针：**只回答有/无** |
| `RoLoginSource.kt` → `LoginStateProvider` | `Sources/RoLogin/RoLoginSource.swift` | 宿主轮询用的状态提供者 |
| `RoLoginSource.kt` → `CallbackLoginSource` | `Sources/RoLogin/RoLoginSource.swift` | 来源形态 1：客户账号系统回调 |
| `RoLoginSource.kt` → `TokenPresenceLoginSource` | `Sources/RoLogin/RoLoginSource.swift` | 来源形态 2：凭据变化时 `refresh()` |
| `RoLoginSource.kt` → `PolledLoginSource` | `Sources/RoLogin/RoLoginSource.swift` | 来源形态 3：宿主定时 `poll()` |
| `RoLoginCoordinator.kt` | `Sources/RoLogin/RoLoginCoordinator.swift` | 归一化（只认三值）+ 转发 + **条件超时**（超时 → `logged_out` + 上报 `login_pending`） |

### 1.3 熔断与远程策略（`com.ro.core.govern` → `RoGovern`）

| Kotlin | Swift | 镜像的语义 |
|---|---|---|
| `CrashSignal.kt` → `RoFaultDomain` | `Sources/RoGovern/CrashSignal.swift` | 故障域常量（`java` / `objc` / `native`） |
| `CrashSignal.kt` → `CrashSignal` | `Sources/RoGovern/CrashSignal.swift` | 崩溃信号契约（`sdk_id` / 故障域 / 原始堆栈） |
| `CrashSignal.kt` → `RoCrashSignals` | `Sources/RoGovern/CrashSignal.swift` | 三个工厂方法 |
| `CrashSignal.kt` → `SimpleCrashSignal` | `Sources/RoGovern/CrashSignal.swift` | 简单实现 |
| `CrashSignal.kt` → `RoStackDigest` | `Sources/RoGovern/RoStackDigest.swift` | 堆栈摘要（SHA-256 → 十六进制，截断 64；空堆栈返回 `nil`） |
| `CrashStateStore.kt` → `CrashStateStore` / `InMemory…` / `File…` | `Sources/RoGovern/CrashStateStore.swift` | 熔断状态持久化（内存版带 `writeCount`；文件版 **原子写**） |
| `CrashCircuitBreaker.kt` → `CrashCircuitBreaker` | `Sources/RoGovern/CrashCircuitBreaker.swift` | 状态机：首次崩溃 → `pending_disable`（下次启动禁用）；连续 3 次 → **永久熔断 + 告警**；成功一次清零；手动复位是解除永久熔断的唯一通路 |
| `CrashCircuitBreaker.kt` → `LaunchState` | `Sources/RoGovern/CrashCircuitBreaker.swift` | 本次启动的禁用情况 |
| `CrashCircuitBreaker.kt` → `CrashVerdict` | `Sources/RoGovern/CrashCircuitBreaker.swift` | 判定结果（Kotlin 的 sealed class → Swift 的 enum） |
| `RemotePolicy.kt` → `RemoteOverride` / `RemotePolicy` | `Sources/RoGovern/RemotePolicy.swift` | 动态段覆盖表（**只允许改四个字段**） |
| `RemotePolicy.kt` → `RemotePolicyCodec` | `Sources/RoGovern/RemotePolicyCodec.swift` | 线格式编解码 + **键白名单** + 值域校验 |
| `RemotePolicy.kt` → `RemotePlanOverlay` | `Sources/RoGovern/RemotePlanOverlay.swift` | 覆盖表 → 新计划（**不改入参**） |
| `RemotePolicyClient.kt` → `RemotePolicyFetcher` | `Sources/RoGovern/RemotePolicyClient.swift` | 策略来源（Kotlin 是 `fun interface`，Swift 是 **可抛错的闭包**） |
| `RemotePolicyClient.kt` → `RemotePolicyCache` / `InMemory…` / `File…` | `Sources/RoGovern/RemotePolicyClient.swift` | 策略缓存（只写 **通过校验** 的策略） |
| `RemotePolicyClient.kt` → `RemotePolicyApplier` | `Sources/RoGovern/RemotePolicyApplier.swift` | 落闸 + **精确回收** + 全局急停 + `onApplied` 回调；状态更新与闸门落点（`enable` / `disable` / `setKillSwitch`）在**同一临界区**，`onApplied` 在**锁外** |
| `RemotePolicyClient.kt` → `PollOutcome` | `Sources/RoGovern/RemotePolicyClient.swift` | 轮询结果（applied / fallback / rejected / none） |
| `RemotePolicyClient.kt` → `RemotePolicyClient` | `Sources/RoGovern/RemotePolicyClient.swift` | 轮询间隔 **夹到 [1s, 60s]**；静态段护栏；离线回退缓存 |
| `RoAlert.kt` → `RoAlertKind` / `RoAlert` / `RoAlertSink` | `Sources/RoGovern/RoAlertSink.swift` | 告警（**不是遥测事件**——遥测事件目录是闭集） |
| `SdkDisableRegistry.kt` → `SdkDisableRegistry` | `Sources/RoGovern/SdkDisableRegistry.swift` | 运行期禁用登记表 + kill-switch |
| （Kotlin 在 `host` 包）→ `SdkDisableGate` / `CompositeSdkDisableGate` | `Sources/RoGovern/SdkDisableGate.swift` | 禁用闸门契约 + 组合闸门（**位置挪到治理层**，见 §4） |

### 1.4 内容通道（`com.ro.core.content` → `RoContent`）

| Kotlin | Swift | 镜像的语义 |
|---|---|---|
| `RoContentChannel.kt` → `RoContentRequest` / `RoContentEntry` | `Sources/RoContent/RoContentChannel.swift` | 内容请求 / 内容条目（含 `isExpired`） |
| `RoContentChannel.kt` → `RoContentSource` / `RoContentCache` / `RoContentRenderer` | `Sources/RoContent/RoContentChannel.swift` | 拉取 / 缓存 / 渲染三个契约（v1 只有这三件） |
| `RoContentChannel.kt` → `InMemoryRoContentCache` | `Sources/RoContent/RoContentChannel.swift` | 内存缓存（带 `size`） |
| `RoContentChannel.kt` → `RoContentChannel` | `Sources/RoContent/RoContentChannel.swift` | 取内容顺序：**缓存命中且未过期 → 不发请求**；否则拉取 → 落缓存 → 渲染；拉不到 → **回退过期缓存**；都没有 → 返回 `nil` |

### 1.5 新增（Kotlin 组件包里没有对应物）

| Swift | 说明 |
|---|---|
| `Sources/RoGovern/RoMiniJsonWriter.swift` | 极简 JSON **写入器**（保序、紧凑）。解析侧复用包内已有的 `RoGoldenSupport/RoJSON.swift`；写入侧必须自己保序，因为 Swift 的 `Dictionary` 不保序，而 Kotlin 的 `MiniJson` 用 `LinkedHashMap` 保序（两端写出的文本因此逐字节一致） |
| `Sources/RoGovern/RemotePolicyApplier.swift` 的 internal `RemotePolicyGate` | 闸门写入面（`enable` / `disable` / `setKillSwitch`），`SdkDisableRegistry` 实现；仅包内可见，单测注入可阻塞假闸门，确定性验证 `setKillSwitch` 在锁内（不扩大公开 API） |

---

## 2. 测试对照（Kotlin 测试 → Swift 测试）

| Kotlin 测试 | Swift 测试 | 覆盖的语义 |
|---|---|---|
| `TriggerTest.kt` | `Tests/RoTriggerTests/TriggerTests.swift` | 首帧闩锁（回调前不触发、回调后只触发一次）、派发严格发生在帧回调 **之后**、idle **不占用主线程**、manual 可重复、同意 → 编排器状态 + 初始化、首帧端到端幂等、门面四来源齐备 |
| `LoginTest.kt` | `Tests/RoLoginTests/LoginTests.swift` | 三种来源形态 **行为完全一致**、登出后 `requires:[login]` **不误触发**、改选登录态 **热生效**、非法值 → `unknown`、等待超时 → `logged_out` + `login_pending`、遥测负载里 **只有枚举值** |
| `GovernTest.kt` | `Tests/RoGovernTests/GovernTests.swift` | 崩溃 → 下次启动禁用、连续 3 次 → **永久熔断 + 告警**、成功清零、手动复位、`ro.sdk.circuit.open` 负载、**原始堆栈绝不出现在事件与落盘里**、java/objc 故障域同一套状态机、轮询间隔夹取、合法策略被应用并缓存、离线回退缓存、**改静态段整份拒绝 + 告警**、`plan_id` / `static_hash` 不匹配整份拒绝、kill-switch 全量禁用、策略更新精确回收、动态覆盖改 trigger/priority、线格式白名单与往返、**并发 apply 串行（`setKillSwitch` 在临界区内）**、`onApplied` 在锁外（回调阻塞期间仍可读策略）、并发 apply / 读策略一致 |
| `ContentTest.kt` | `Tests/RoContentTests/ContentTests.swift` | 缓存命中不发请求、缓存未命中 → 拉取 → 落缓存 → 渲染、过期缓存 + 拉取失败 → 离线兜底、既没缓存又拉不到 → `nil`、来源抛异常被隔离 |

---

## 3. 有意做出的语义差异（逐条说明）

| # | 差异 | 原因 |
|---|---|---|
| 1 | **`RoTrigger` / `RoEvent` / `RoConsentState` / `RoLoginState` 用 **枚举** 而不是裸 `Int`** | Swift 端 Core ABI 本来就用 `UInt32` raw value 的枚举表达这些词汇表（`Sources/RoCoreKit/RoEnums.swift`）；raw value 与 Kotlin 端 **逐个相同**，但类型层面更安全 |
| 2 | **`RoLoginSource.onLoginChanged(state:)` 的入参是 `UInt32`（不是 `RoLoginState`）** | Kotlin 用裸 `Int`，因此 **非法值能传进来**、由协调器归一化成 `unknown`。要镜像这条语义，入参就不能是枚举 |
| 3 | **`fun interface` → 闭包类型别名**（`LoginStateSink` / `RoAlertSink` / `RemotePolicyFetcher` / `RoContentSource` / `RoContentRenderer`） | Kotlin 的 `fun interface` 是 SAM 接口，Swift 端最接近的表达就是闭包类型别名；调用点写法一致（`{ ... }`） |
| 4 | **`RemotePolicyFetcher` / `RoContentSource` 的闭包 **可抛错****，通道 / 客户端内部 `try` 兜住 | Kotlin 端靠 `catch (t: Throwable)` 兜住「拉取失败」「内容平台挂了」；Swift 的闭包不抛错就没法镜像这条 |
| 5 | **`IdleTriggerSource.close()` 之后 **不再派发**（而不是抛 `RejectedExecutionException`）** | GCD 的队列 **没有** 「关闭」概念；退化成「不再派发」比抛异常更安全 |
| 6 | **`SdkDisableGate` / `CompositeSdkDisableGate` 放在 `RoGovern`（Kotlin 在 `host` 包）** | 本轮不改动 `RoCoreHost` 的既有 API；且这两个类型的 **两个实现** 都在治理层。跨端对照脚本把 `host` 列为「不在组件范围」，因此不参与逐类型比对 |
| 7 | **遥测 `reason` 字段：Kotlin 写 **名字**（`"login_pending"`），Swift 写 **原因码**（`3`）** | **既有的** 遥测子系统口径差异（`RoTelemetry` vs Kotlin `TelemetryClient`），**不在本轮范围**；本轮只如实断言 Swift 侧的实际形态并注明差异 |
| 8 | **`CrashSignal` / `SimpleCrashSignal` 用 **值语义**（struct / 非 class-bound protocol）** | Kotlin 的 `CrashSignal` 是接口 + 类；Swift 端值语义更安全（不会被别名改写），语义等价 |
| 9 | **`sdk_id` 的类型**：治理层用 `Int`（Kotlin 的 `Int` 同宽），遥测出口处折成 `UInt32` | 遥测的 `sdk_id` 是 `UInt32`；`-1`（未知）折成 `RoEventId.noSdkId`，**绝不 trap** |

---

## 4. 已知缺口（**没有** 在本轮闭合）

1. **Swift 的 `HostExecutor` 不消费 `SdkDisableGate`**（Kotlin 的 `HostExecutor` 有 `disableGate` 参数）。
   本轮 **没有** 改动 `RoCoreHost`，因此「被禁用的 SDK 不会被初始化」这条 **端到端** 断言
   在 Swift 侧只能落到 **闸门层**（`isDisabled` / `reasonOf`）。
   → 要闭合，需要给 `RoCoreHost.HostExecutor` 加一个可选的 `disableGate` 入参（**另一轮** 的事）。
2. **`RoCoreHost` 的 `RoOrchestrator` 与 `RoTrigger` 的耦合**：Kotlin 的 `trigger` 包同样 `import` 宿主包，
   Swift 端保持一致（`RoTrigger` → 依赖 `RoCoreHost`）。
3. **本轮没有把 Swift 组件层与 Kotlin 组件层做 **逐行** 对拍**：只有类型清单对照
   （`tools/check_platform_parity.py`）。逐行对拍需要 **能跑起来的** Swift 工具链。
4. **`RoGovern` 复用了 `RoGoldenSupport` 的 JSON 解析器**（该 target 不在 `products` 里）。
   依赖合法（SwiftPM 允许 target 依赖 target），但 **角色上** 它原本是「golden runner 的内部工具」；
   将来若要把它提升为独立的 `RoJSON` target，需要同步改 `RoGoldenSupport`（本轮 **没动** 它）。

---

## 5. 本机实际跑过的验证

| 验证 | 命令 | 结果 |
|---|---|---|
| 跨端组件类型对照 | `python core/swift/tools/check_platform_parity.py` | ✅ 4 个组件包 / 52 个类型，**0 缺失**（退出码 0） |
| Swift 模块依赖自洽 | `python core/swift/tools/check_swift_imports.py` | ✅ 18 个 target / 60 个 `.swift` 文件，所有 `import` 都能解析到已声明的依赖 |
| Core 未被破坏 | `python core/swift/tools/core_mirror.py --vectors golden/core/vectors.json --out <tmp>` | ✅ 与全部冻结用例吻合（条数见 [`golden/core/README.md`](../../../golden/core/README.md) 的真源块） |
| 公开仓边界 | `cargo test --manifest-path Cargo.toml` | ✅ 全绿；含 `public_boundary.rs` 的 4 条边界断言（私有仓名字零命中） |
| 源码结构 | 一次性脚本（括号配平 / 制表符 / 行尾空格 / 行尾一致性 / 占位符扫描） | ✅ 28 个文件（本轮新增 + 改动的）**0 问题**；行尾统一为 LF（与既有树一致） |
| Swift 编译 | `swift build` / `swift test` | ❌ **本机没有 Swift 工具链**，**未执行** |
