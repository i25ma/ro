# RO 端上 Core（Kotlin）

> **Runtime Orchestrator 的 Android / JVM 端实现**：一个 **纯函数** 的 SDK 初始化编排器，
> 外加宿主执行层与遥测子系统。
>
> 本模块实现的唯一行为契约是 [`spec/core-abi.md`](../../spec/core-abi.md)（Core ABI v3），
> 跨端行为由 [`golden/core/vectors.json`](../../golden/core/vectors.json)（41 向量 / 101 用例）冻结。

---

## 1. 这个模块是什么

| 层 | 包 | 职责 | 约束 |
|---|---|---|---|
| **Core** | `com.ro.core` | 调度算法（纯函数） | 零 I/O / 零线程 / 零分配 / 零时钟 / 不改入参 / 不抛异常 |
| **适配器接口** | `com.ro.adapter` | `RoAdapter` / `RoContext` / 零反射注册表 | 不判断同意、不读时钟、不调别的 SDK |
| **宿主执行层** | `com.ro.core.host` | 读 `plan.bin`、执行动作、异常隔离、熔断、预算 | 熔断/预算/超时 **属于宿主**，不属于 Core |
| **遥测子系统** | `com.ro.core.telemetry` | 8 个封闭事件、双时钟、会话上下文、分级队列、outbox、幂等键 | 时钟与会话上下文的 **唯一归属** |
| **触发源** | `com.ro.core.trigger` | `firstFrame` / `consent` / `manual` / `idle` 四个来源（T1.7） | 平台 API 挡在接口后面 → **无 Android SDK 也能编译** |
| **登录态** | `com.ro.core.login` | 登录态来源抽象（T3.9）：3 种可注入形态 | **只认三值状态**，不携带任何用户标识 |
| **治理** | `com.ro.core.govern` | 崩溃熔断（T4.4）+ 远程降级与开关（T4.5） | 熔断状态 **持久化**；远程策略 **只许改动态段** |
| **内容通道** | `com.ro.core.content` | 内容拉取 + 本地缓存 + 渲染回调（T5.4 客户端一半） | v1 **只有接口**，不含内容平台 / 实验平台 |
| **工具** | `com.ro.json` / `com.ro.golden` | 极简 JSON、golden runner | 只服务于上面几层 |

> **包名边界**：`com.ro.core` 目录下的 **直接文件**（`RoCore.kt` 等）是 **纯函数 Core**，
> 由 `SourceScan` 组强制（零 I/O / 零线程 / 零分配 / 零 import）；
> 其下的 **子包**（`host` / `telemetry` / `trigger` / `login` / `govern` / `content`）都是 **宿主层**，
> 允许有线程、时钟与 I/O —— 它们不属于 Core ABI。

---

## 2. 构建与测试（**离线可用**）

### 2.1 前置

| 工具 | 本机路径 | 说明 |
|---|---|---|
| JDK 17 | `D:\workspace\learn\ai\.toolchain\jdk-17.0.20.1+1` | `JAVA_HOME` 指向它 |
| Gradle 8.14.3 | `D:\workspace\learn\ai\.toolchain\gradle-8.14.3` | `RO_GRADLE_HOME` 指向它 |

> 本仓 **不提供 gradle wrapper**（`gradle-wrapper.jar` 无法在离线环境可靠生成），
> 因此同目录下的 `gradlew` / `gradlew.sh` / `gradlew.bat` 是 **转发脚本**：
> 依次找 `$RO_GRADLE_HOME` → `$GRADLE_HOME` → 常见安装位置；找不到就打印明确的错误与期望路径并退出。

### 2.2 常用命令（本机实测可用）

```bash
cd ro/core/kotlin

# ① 全量构建 + 测试（CI 用的就是这条）
./gradlew --no-daemon --offline --console=plain :ro-core:build :ro-core:test

# ② 只跑测试
./gradlew --offline --console=plain roTest

# ③ 只编译
./gradlew --offline --console=plain compileKotlin

# ④ 跑 golden runner（写规范化输出到文件）
./gradlew --quiet --console=plain goldenRun \
  --args="--vectors <仓库根>/golden/core/vectors.json --out <输出文件>"

# ⑤ 跨端一致性检查（需要 Swift 端也落地）
bash ../../scripts/check-golden.sh
```

Windows 下用 `gradlew.bat` 代替 `./gradlew`（参数完全一致）。

### 2.3 为什么没有 JUnit / kotlin-test

**离线约束**：本机 Gradle 缓存里只有 `kotlin-stdlib`，没有 `kotlin-test`、也没有
`junit-platform-engine`——**离线解析不了**。为了让构建保持 hermetic，测试改用
**纯 `main()` 运行器**：

- 测试代码写在标准 test source set（`src/test/kotlin`）；
- 标准 `test` 任务 **不执行**（没有 JUnit 引擎）：把它的扫描目录与 classpath 清空，
  让它变成 `NO-SOURCE`（而不是「扫到一堆类却跑不起来」），并让它 **依赖** `roTest`；
- `roTest` 用 JavaExec 跑 `com.ro.testkit.RoTestMain`，断言失败 → 退出码非 0 → **Gradle 构建失败**。

因此 `gradle test` / `gradle build` / `gradle check` 都会真正跑测试，CI 的门禁语义不变
（CI 日志里会看到 `:roTest` 跑出 104 条 `[PASS]`，随后 `:test NO-SOURCE`）。

### 2.4 依赖

**零第三方依赖**：只用 Kotlin stdlib + JDK。JSON 由 `com.ro.json.MiniJson` 手写
（遥测只有约 31 个已知字段，手写比引依赖更可控，也保住了离线可构建）。

---

## 3. Golden runner

契约见 [`scripts/GOLDEN-RUNNER-CONTRACT.md`](../../scripts/GOLDEN-RUNNER-CONTRACT.md)。

```bash
cd ro/core/kotlin
./gradlew --quiet --console=plain goldenRun \
  --args="--vectors /abs/path/to/ro/golden/core/vectors.json --out /abs/path/to/out.txt"
```

- **stdout 不输出任何东西**；规范化结果写进 `--out`（UTF-8 无 BOM、行尾 LF、末尾保留换行符）；
- 与 `expect` 不一致时：**第一处差异打到 stderr**，退出码非 0；
- `--latch-event`：可选开关，见 §6.1。

---

## 4. 包布局

```
ro/core/kotlin/
├── settings.gradle.kts          根工程（名字 ro-core）+ 别名子工程 :ro-core
├── build.gradle.kts             Kotlin 2.2.10 / JVM 17 / roTest / goldenRun
├── gradle.properties
├── gradlew  gradlew.sh  gradlew.bat    转发脚本（非 wrapper）
├── ro-core/build.gradle.kts     别名子工程：把 build/test 委托给根工程（见 §7）
├── README.md
└── src/
    ├── main/kotlin/com/ro/
    │   ├── core/                ← 纯函数 Core（被源码扫描的门禁覆盖）
    │   │   ├── RoCore.kt            唯一入口 + §5.1 主算法
    │   │   ├── RoEnums.kt           冻结枚举（事件/动作/原因/trigger/…）
    │   │   ├── RoSdkEntry.kt        ABI 数据类
    │   │   ├── RoPlan.kt
    │   │   ├── RoState.kt
    │   │   ├── RoAction.kt
    │   │   └── RoActionBuffer.kt    调用方拥有的零分配输出缓冲
    │   ├── core/host/           ← 宿主执行层
    │   │   ├── PlanHeader.kt  PlanLoader.kt
    │   │   ├── RoOrchestrator.kt  HostExecutor.kt
    │   │   ├── HealthGuard.kt  BudgetExecutor.kt
    │   │   └── SdkDisableGate.kt   崩溃熔断 / 远程 kill-switch 的落闸点
    │   ├── core/telemetry/      ← 遥测子系统
    │   │   ├── TelemetryEvent.kt  SessionContext.kt  EventId.kt
    │   │   ├── EventQueue.kt  Outbox.kt  TelemetryTransport.kt
    │   │   └── VariantProvider.kt  TelemetryClient.kt  RoClock.kt
    │   ├── core/trigger/        ← 触发源（T1.7）
    │   │   ├── TriggerSource.kt         TriggerSink / TriggerSource / RoTriggers
    │   │   ├── ManualTriggerSource.kt
    │   │   ├── IdleTriggerSource.kt     工作线程派发（不占主线程）
    │   │   ├── ConsentTriggerSource.kt
    │   │   └── FirstFrameTriggerSource.kt  首帧闩锁 + 平台钩子接口
    │   ├── core/login/          ← 登录态来源抽象（T3.9）
    │   │   ├── RoLoginSource.kt         契约 + 3 种来源形态
    │   │   └── RoLoginCoordinator.kt    归一化 / 转发 / 条件超时
    │   ├── core/govern/         ← 治理（T4.4 + T4.5）
    │   │   ├── RoAlert.kt               告警出口
    │   │   ├── CrashSignal.kt           崩溃信号 + 堆栈摘要
    │   │   ├── CrashStateStore.kt       状态持久化
    │   │   ├── CrashCircuitBreaker.kt   崩溃熔断状态机
    │   │   ├── SdkDisableRegistry.kt    运行期禁用登记
    │   │   ├── RemotePolicy.kt          策略模型 + 编解码 + 静态段护栏
    │   │   └── RemotePolicyClient.kt    轮询 / 缓存 / 离线兜底
    │   ├── core/content/        ← 运行期内容通道（T5.4 客户端一半）
    │   │   └── RoContentChannel.kt
    │   ├── golden/              ← golden runner（GoldenRunner.kt / GoldenVectors.kt）
    │   └── json/                ← 极简 JSON
    └── test/kotlin/com/ro/
        ├── testkit/             ← 零依赖测试骨架（TestKit / SourceScan / RoTestMain）
        └── test/                ← 10 组用例（104 条）
```

---

## 5. Core 的硬约束 **如何被强制**

约束本身写在 [`spec/core-abi.md`](../../spec/core-abi.md) §1；本模块 **不靠代码评审保证**，
而是让测试把源码当被测输入读进来：

| 约束 | 强制它的用例（`SourceScan` 组） |
|---|---|
| 零 I/O / 零线程 / 零时钟 / 零日志 | 扫描 `com/ro/core/*.kt`，禁止 `java.io` / `java.net` / `java.util.concurrent` / `kotlin.system` / `System.currentTimeMillis` / `SystemClock` / `Thread` / `Executor` / `Coroutine` / `synchronized` / `Random` / `println(` / `System.out` …（标识符按 **词边界** 匹配，`isMainThread` 不会误伤） |
| 只用 Kotlin 内建 | `com/ro/core/*.kt` **不允许任何 import** |
| 零分配（算法体） | `RoCore.kt` 里禁止 `mutableListOf(` / `arrayOf(` / `IntArray(` / `HashMap(` / `listOf(` / `.map {` … |
| 输出容器由调用方拥有 | `RoActionBuffer` 的数组 **只允许在构造期分配**（函数体之后出现 `IntArray(` 即失败） |
| 宿主层不解析文本 | 扫描 `com/ro/core/host/*.kt`，禁止 `Yaml` / `Json` / `gson` / `jackson` / `serialization` / `com.ro.json` —— plan 是 **二进制**，不需要文本解析器 |
| 遥测目录封闭 | 事件类型 **恰好 8 个**，且与规范逐个相等 |
| 遥测字段闭集 | 字段字典 **恰好 33 个**；用 JDK 反射列出负载类型的实例字段，与字典 **一一对应**；序列化后的 JSON 键集合必须正好等于字典 |
| 端上模块 **无 Android SDK 依赖** | 扫描 **全部** 主源码（去掉注释后）：禁止 `import android.` / `import androidx.` / `android.view.Choreographer` —— 触发源的平台胶水由宿主工程提供 |
| 适配器 SPI **只有一份定义** | 扫描全部主源码：禁止出现 `package com.ro.adapter` —— SPI 的唯一真源在 `ro/adapters/adapter-api`（两份同包同名类进同一 classpath → JVM `NoSuchMethodError`，且报错点离原因极远） |

### 5.1 两个 Core 入口

```kotlin
// 契约指定签名（core-abi.md §3）
RoCore.onEvent(plan, event, nowMs, state, out: MutableList<RoAction>): Boolean

// 零分配变体：输出写进调用方拥有的 RoActionBuffer（全程原始 Int）
RoCore.onEventInto(plan, event, nowMs, state, out: RoActionBuffer): Boolean
```

两者 **共用同一份算法体**（`private inline fun evaluate` + 内联的 sink 回调），
因此行为逐字节一致（有专门的用例对照两条通道）。

- `MutableList` 通道：容器不分配，但每条动作会分配一个 `RoAction` 值对象（Kotlin data class 的必然结果）；
- `RoActionBuffer` 通道：**真正的零分配**（三个 `Int` 数组，构造时一次性分配，之后反复复用）。

**非法输入**（`plan == null` / `state == null` / `entry_count > 32` / `entries.size > 32`）
→ 返回 `false` 且动作列表 **为空**，**绝不抛异常、绝不部分加载**。

---

### 5.2 新增组件与 **新增的宿主义务**

#### 门闩回升规则（**必须遵守**）

> **当同意状态从「不可初始化」（`unknown` / `denied`）迁移到 `granted` 时，
> 宿主必须清空整个 `state.skipped_mask`，然后重新评估。**

出处：`spec/core-abi.md` §5.2.1 / `spec/gate-semantics.md` §6。

- **已实现**：`RoOrchestrator.onConsentChanged` 里 `state = state.copy(skippedMask = 0L)`；
- **为什么**：不清空的话，「用户先拒绝 → 后同意」的那个 SDK 在本会话内 **永远不会被初始化**，
  「用户在设置里改选后 **热生效（无需重启）**」这条验收标准直接落空；
- **为什么清空整个**：掩码里只可能有「同意门闩直接跳过」（reason 1/2）与「连带跳过」（reason 7），
  两者都因同意回升而失效；`enabled: false` 的 SDK 根本不产生 skip 动作；
- **不影响**：`executed_mask` 不变 → 「同一会话内同一 SDK 至多初始化一次」仍然成立；
- **锁定它的用例**：`HostLayer :: 编排器：门闩回升 —— 先拒绝后同意 → skipped_mask 清空，SDK 重新初始化（热生效）`。

#### 新增的宿主义务（端上接线清单）

| # | 宿主义务 | 归属 | 落地位置 |
|---|---|---|---|
| 1 | 首帧 **渲染完成后** 才触发 `firstFrame`（且只触发一次） | 宿主 | `FirstFrameHook`（Android `Choreographer` / iOS `CADisplayLink` 胶水） |
| 2 | `idle` **不许占用主线程** | 宿主 | `IdleTriggerSource`（默认投给 `ro-trigger-idle` 工作线程） |
| 3 | 同意状态变化 → 更新 `state.consent_state` + 派发 `CONSENT_CHANGED` | 宿主 | `ConsentTriggerSource` |
| 4 | 登录态变化 → 更新 `state.login_state` + 派发 `LOGIN_CHANGED` | 宿主 | `RoLoginCoordinator`（**只认三值**） |
| 5 | 等待登录态超时的计时（Core 不读时钟） | 宿主 | `RoLoginCoordinator.tick()`（宿主定时器调用） |
| 6 | native 崩溃后 **下次启动禁用该 SDK**；连续 3 次 → **永久熔断 + 告警** | 宿主 | `CrashCircuitBreaker`（状态持久化在 `CrashStateStore`） |
| 7 | 崩溃的 **原始堆栈只在进程内存在**，只上报 sha256 摘要 | 宿主 | `RoStackDigest` |
| 8 | 远程策略 **只许改动态段**；越权 → **整份拒绝 + 告警** | 宿主 | `RemotePolicyCodec` + `RemotePolicyClient` |
| 9 | 远程策略 **≤60s 生效**；离线 → 回退本地缓存 | 宿主 | `RemotePolicyClient`（轮询间隔上限 60s） |
| 10 | 被禁用的 SDK **不初始化**（崩溃熔断 / kill-switch） | 宿主 | `SdkDisableGate` → `HostExecutor` |

> 这 10 条 **全部在宿主层**：Core 仍然只产出「初始化」或「跳过」两种动作（core-abi.md §5.4）。

---

## 6. 与冻结契约的 **两处已知歧义**（已按「冻结向量优先」处理）

### 6.1 `triggered_mask`：`runner` 要不要代劳置位？

`scripts/GOLDEN-RUNNER-CONTRACT.md` §3 步骤 2 写的是「把 `bit(case.event)` 置入 `triggered_mask`」，
但冻结向量里 **有几条用例** 故意用 `triggered_mask = 0` 表达「这个 trigger 还没到」
（它们的 `event` 都是 firstFrame(1)）。若 runner 无条件 OR 上 `bit(event)`，就会把
「trigger 还没到」误当成「trigger 已到」，产出本不该产出的 INIT，与 `expect` 不符。

参考实现（`ro/tools/gen_core_vectors.py`，**冻结向量的生成者**）**不设置这个位**，
并且能复现全部冻结用例。因此本实现：

- **默认**：按向量的 `triggered_mask` 原样使用（全部用例复现）；
- **可选**：`--latch-event` 打开契约 §3 的字面口径（此时会有若干条用例与 `expect` 不符）。

> ⚠️ **冲突条数不写死**：它是「置位口径改变了结果」的用例数 —— 一条**派生量**，
> 向量一改它就变。具体条数见 [`golden/core/README.md`](../../golden/core/README.md)
> 的**真源块**（「闩锁冲突」那一行），由 `tools/gen_core_vectors.py --check` 逐个核对；
> Kotlin / Swift / TypeScript 三端测试各自**独立实算**
> （同一条用例跑两次 Core、取差集），再与 runner 报告的条数对账。
>
> ⚠️ **别把「`triggered_mask = 0`」等同于「会冲突」**：`v026_three_dimensions` 的
> 第一条用例同样是 `triggered_mask = 0`，但它**不冲突** —— 同意门闩在 trigger 判定
> **之前**生效，置不置 `bit(1)` 都产出同一条 `skip(reason=2)`。
>
> ⚠️ **Swift 端必须采用同一口径**，否则 `scripts/check-golden.sh` 的逐字节比对会在那几条上失败。

### 6.2 空动作行 **行尾有没有空格**

契约 §4 的「无动作」规则写的是「该行冒号后为空（**行尾不留空格**）」，
但同一条规则的示例却写成 `...: `（带一个尾随空格）—— **自相矛盾**。

本实现按 **规则文字**：无动作的行以 `:` 结尾，**不留尾随空格**。
> ⚠️ Swift 端必须采用同一口径。

### 6.3 字段字典：31（不是 28）

规范 §3 的表格实际列出 **31** 个字段（正文里的「28 个字段」是旧数字，已被更正）。
本实现按 **表格** 来：33 个字段，一个不多一个不少。

---

## 7. 与 CI 的对接

| CI 位置 | 命令 | 本模块的对应物 |
|---|---|---|
| `.github/workflows/ci.yml`（kotlin job） | `./gradlew --no-daemon :ro-core:build :ro-core:test` | 根工程持有全部源码；**别名子工程** `:ro-core` 把 `build` / `test` 委托给根工程（Gradle 的 `:ro-core:xxx` 必须指向真实子工程，根工程改名成 ro-core 也不行——已实测） |
| `scripts/check-golden.sh` | `cd core/kotlin && ./gradlew --quiet --console=plain goldenRun --args="--vectors … --out …"` | 根工程的 `goldenRun` 任务；它同时检查 `$KOTLIN_DIR/gradlew` 存在，因此同目录 **必须** 有 `gradlew`（本模块同时提供 `gradlew` / `gradlew.sh` / `gradlew.bat`） |

> `gradlew` / `gradlew.sh` 在 POSIX 上需要可执行位。
> 本仓 **还没有任何提交**，因此执行位还没进 git 索引；提交前请执行：
>
> ```bash
> git add --chmod=+x core/kotlin/gradlew core/kotlin/gradlew.sh
> ```
>
> （否则 Linux 上 `./gradlew` 会直接 `Permission denied`，CI 的 Kotlin job 会红。）

---

## 8. **没有** 在本模块实现的东西

| 未实现 | 归谁 | 说明 |
|---|---|---|
| **Swift Core** | `core/swift` | 另一份实现，必须与本模块 **逐字节一致**（跑同一份 golden vectors） |
| **TypeScript Core** | `core/typescript` | Phase 2 |
| **各 SDK 的具体适配器** | `ro/adapters/**` | 本模块只 **依赖** SPI（`com.ro.adapters:adapter-api`）；具体适配器在 `ro/adapters/adapters/registry`（构建期生成的 `when` 映射） |
| **Unity / Cocos 绑定** | `core/bindings/**` | JNI / UPM / Cocos 桥接 |
| **Android 平台胶水**（Handler 主线程、CMP、ATT、Choreographer） | 接入方 | 本模块用 `MainThreadDispatcher` / `consentRequester` / `FirstFrameHook` 抽象留出注入点 |
| **NDK 崩溃信号处理器** | 接入方 | native 崩溃要靠 `SIGSEGV`/`SIGABRT` handler 抓栈；本模块只提供 `CrashSignal` 契约与状态机 |
| **服务端 Collector / dispatch 服务** | 私有仓 | 幂等落库、`seq` 完整性校验、策略下发；本模块只实现 **设备端客户端** |
| **覆盖率报告** | — | 没有可离线解析的覆盖率插件；改为 **逐分支命名用例**（§5.1 的每一步都有对应用例），见 §9 |

> **适配器 SPI 只有一份**：`com.ro.adapter.*` 的唯一真源是 `ro/adapters/adapter-api`
> （artifact `com.ro.adapters:adapter-api`），本模块通过 `settings.gradle.kts` 的
> composite build **依赖** 它，**不复制源码**——两份同包同名类进同一 classpath
> 会抛 JVM `NoSuchMethodError`，且报错点离原因极远。`SourceScan` 组有一条用例专门守这条。

---

## 9. 测试清单（104 条，全部通过）

| 组 | 条数 | 覆盖什么 |
|---|---|---|
| `CoreGoldenVectors` | 7 | **全部 golden 用例逐条复现**（条数由向量文件本身决定）；故意非法的向量被 Core 整体拒绝（**标记 ⟺ Core 拒绝**的双向不变量）；`entry_count` 取自向量本身；runner 输出格式；runner 输出与 `expect` 逐行一致；`--latch-event` 的冲突面**独立实算**并与 runner 逐条对账；`deliberately_illegal` 标记被忽略 |
| `CoreAlgorithm` | 20 | 非法输入（null plan / null state / entry_count 越界 / 条目数越界）；幂等；禁用；同意优先于 trigger；登录 pending；登出 + skip / init_anyway；trigger 闩锁；同次调用内满足依赖；跳过传染；输出顺序 = entries 顺序；**不改入参**；**绝不产出 reason 3/4/5 与 action 3**；两条通道行为一致；缓冲满不抛异常 |
| `SourceScan` | 10 | 见 §5 的表格（含 **无 Android SDK 依赖**、**适配器 SPI 只有一份定义**） |
| `HostLayer` | 19 | `plan.bin` 严格解码（合法 / hash 不匹配 / 版本不匹配 / 截断 / magic 错 / 长度不符 / entry_count 越界 / 动态段覆盖 / 越界 field_mask / 未知 sdk_id）；编排器（首帧、同意被拒、降级）；异常隔离与熔断；预算；adapter_not_found；零反射注册表；遥测关闭时 SDK 行为不变 |
| `Telemetry` | 12 | seq 连续；重试幂等（10 次重试 = 1 个 event_id）；失败重试 event_id 不变；**outbox 补报（模拟进程被杀）原 session_id / 原 seq 无空洞**；先落盘→再发送→确认才清；**P0 永不丢**；丢弃顺序（先 P2 后 P1）；P1 批量（5 条 / 10 秒）；P0 立即、P2 会话末；**off 模式零副作用**；variant_id 存在 / 不存在 / 绝不缓存；event_id 确定性 |
| `EventIdVectors` | 4 | **17 条冻结向量逐条复现**（遥测规范 §5.1）；向量文件格式合法（6 列 / 32 位小写 hex）；**编码自定界**（拼接歧义不撞）；`seq` 越出 uint32 必须显式失败 |
| `TriggerSources` | 7 | firstFrame **帧回调前不触发**、**回调后只触发一次**、**记住帧时间戳**、**顺序断言**；idle **不占主线程**；manual；consent；端到端（firstFrame 驱动编排器，幂等） |
| `LoginSources` | 7 | **3 种来源形态注入后调度行为完全一致**；登出后 `requires:[login]` 不被误触发；**改选热生效（无需重启）**；只认三值；条件超时 → `logged_out` + `login_pending` 上报；**负载里没有任何用户标识**；**API 不接受字符串参数** |
| `Govern` | 12 | native 崩溃 → **下次启动禁用该 SDK**（游戏仍可玩）；**连续 3 次 → 永久熔断 + 告警**；`ro.sdk.circuit.open` 载荷；**stack_digest 只报摘要**（事件与落盘都不含原始堆栈）；java 故障域同路径；轮询间隔 **默认 60s / 上限 60s**；合法覆盖被接受并缓存；**离线回退缓存**；**改静态段 → 整份拒绝 + 告警**；`plan_id`/`static_hash` 不符 → 拒绝；**kill-switch 生效**；动态覆盖改 trigger/priority 且 **不改入参** |
| `ContentChannel` | 5 | 缓存命中 **不发网络请求**；未命中 → 拉取 → 落缓存 → 渲染；过期 + 拉取失败 → **回退过期缓存**；都没有 → 返回 null；来源抛异常 → **被隔离** |

---

## 10. 许可

与仓库一致：**Apache-2.0**（见仓库根目录的 `LICENSE` / `NOTICE`）。
