# RO —— Swift / iOS 端实现

> RO（Runtime Orchestrator）是一个 **移动端 SDK 初始化编排器**：
> 它把 AppsFlyer / MAX / OneSignal / Firebase Analytics 等 SDK 的初始化
> **延后并排序**，以缩短冷启动时间。
>
> 本目录是 RO 的 **Swift 端**，与 Android 端（`ro/core/kotlin/`）共享
> **同一份行为契约**（`ro/spec/core-abi.md` + `ro/golden/core/vectors.json`）。

---

## 1. 目录结构

```
core/swift/
├── Package.swift              # SwiftPM 清单（零第三方依赖）
├── README.md                  # 本文件
├── PARITY.md                  # ★ Core 与 core-abi.md §5.1 的逐行对照（主要验证证据）
├── include/
│   └── ro_core.h              # ★ C ABI 声明（**唯一声明真源**，spec/c-abi.md）
├── Sources/
│   ├── RoCoreKit/             # ★ 纯函数调度器（零 I/O / 零线程 / 零时钟 / 零分配）
│   │   ├── RoEnums.swift      #   冻结枚举（UInt32 raw value）
│   │   ├── RoSdkEntry.swift   #   ABI 类型
│   │   ├── RoPlan.swift       #   ABI 类型
│   │   ├── RoState.swift      #   ABI 类型
│   │   ├── RoAction.swift     #   ABI 类型
│   │   └── RoCore.swift       #   ★ 唯一入口 onEvent + §5.1 算法本体
│   ├── RoAdapterKit/          # 适配器协议（adapter-interface.md §3.2）+ 零反射注册表
│   ├── RoDigest/              # ★ 纯 Swift SHA-256（唯一实现；plan.bin 校验 / 崩溃摘要 / event_id）
│   ├── RoTelemetryKit/        # 遥测子系统：事件 / 会话 / 双时钟 / 幂等键 / outbox / 传输
│   ├── RoCoreHost/            # 宿主执行层：plan.bin 解码 / 调度 / 线程 / 超时 / 熔断 / 预算
│   ├── RoCoreC/               # ★ C ABI 壳（c-abi.md）：`@_cdecl` 导出 `ro_core_*`
│   ├── RoGoldenSupport/       # golden runner 的可复用部分（JSON 解析 + 向量模型 + 输出格式）
│   └── RoGoldenRunner/        # golden runner 可执行文件
├── Tests/
│   ├── RoCoreTests/           # 行为 + 纯净性扫描 + 冻结向量 + runner 格式
│   ├── RoDigestTests/         # SHA-256 标准向量（FIPS 180-4）
│   ├── RoTelemetryTests/      # seq / 幂等 / 补报 / 丢弃策略 / off 模式 / variant_id / 字段闭集 / **event_id 冻结向量**
│   ├── RoCoreHostTests/       # plan.bin 解码 / 编排器 / 执行器
│   └── RoCoreCTests/          # C ABI 契约（版本号 / 失败路径 / 错误槽 / 幂等）
└── tools/
    ├── core_mirror.py         # Core 算法的 Python 镜像（本地无 Swift 工具链时的验证替身）
    ├── sha256_mirror.py       # SHA-256 的 Python 镜像（与 hashlib 对拍）
    └── check_c_abi.py         # ★ C ABI 四方对账（Swift 导出 ↔ C 头 ↔ Unity 头 ↔ .mm）
```

> ⚠️ **SHA-256 为什么单独成一个 target**：它有三个使用方（`RoCoreHost` 校验 `plan.bin` 静态段、
> `RoGovern` 算崩溃堆栈摘要、`RoTelemetryKit` 算 `event_id`）。
> 它**不能**进 `RoCoreKit` —— `RoCoreKit` 的机械约束是**零 I/O / 零线程 / 零时钟 / 零分配**
> （`CorePurityScanTests` 逐符号扫描），而 SHA-256 必然要分配数组；
> 它也**不能**进 `RoCoreHost` —— `RoCoreHost` 依赖 `RoTelemetryKit`，而 `RoTelemetryKit` 需要 SHA-256，
> 那样会**成环**。所以它住在自己的 `RoDigest` target 里，三方都依赖它，
> **全仓仍然只有这一份 SHA-256 实现**。

### 职责边界

| 模块 | 干什么 | **不**干什么 |
|---|---|---|
| `RoCoreKit` | 「这个 SDK 现在该不该初始化」——门闩、依赖、trigger | 不读文件、不发网络、不起线程、不读时钟、不打日志、不分配中间对象 |
| `RoCoreHost` | 「怎么执行」——切线程、超时、异常隔离、熔断、预算、遥测转发 | **不**判断业务门闩（那是 Core 的事） |
| `RoTelemetryKit` | 「报什么」——事件目录、会话、双时钟、幂等键、outbox、传输 | **不**上报任何业务语义事件；不做分桶 |
| `RoAdapterKit` | 「怎么初始化某个 SDK」 | **不**自行判断同意状态；不持有跨会话状态 |
| `RoCoreC` | 「怎么被 C / ObjC 调用」——`@_cdecl` 导出 `ro_core_*` | **不**新增任何行为；**不**判定业务门闩 |

### 模块名 ≠ 类型名（**两者是两件事**，别混）

| | 是什么 | 2026-11-05 之后 |
|---|---|---|
| **模块名** | SwiftPM 的 target / product / `import` 的名字 | `RoCoreKit` / `RoAdapterKit` / `RoTelemetryKit` |
| **类型名** | 模块里的顶层类型 | `RoCore` / `RoAdapter` / `RoTelemetry`（**一个都没动**） |

- Swift 的**类型名**仍然是 `RoCore`（`public enum RoCore`）与 `RoAdapter`
  （`public protocol RoAdapter`）—— 与 Kotlin 的 `object RoCore` /
  `interface RoAdapter`、TypeScript 的 `export const RoCore` **逐端同名**。
  Kotlin 客户 SPI `com.ro.adapter.RoAdapter` 与 Swift 协议 `RoAdapter` **零改动**。
  （`RoTelemetry` 是 **Swift 独有**的类型 —— Kotlin / TypeScript 端根本没有它。）
- **为什么改模块名**：**模块名 == 顶层类型名** → `.swiftinterface`（`BUILD_LIBRARY_FOR_DISTRIBUTION=YES`
  的产物）**过不了往返**（`'RoTrigger' is not a member type of enum 'RoCore.RoCore'`）。
  详见 `Package.swift` 顶部那段说明与 `scripts/check-xcframework.sh` 的 5d 段。
- ✅ **这个形态原有 _三处_，现在一处都不剩**：`RoCore` / `RoAdapter` / `RoTelemetry`。
  第三处（模块 `RoTelemetry` 里的 `public final class RoTelemetry`）**当年数漏了** ——
  是本轮新建的命名守卫 `tools/check_naming.py`（门禁 `scripts/check-naming.sh`）
  **当场抓出来的**，随后一并改名（`RoTelemetry` → `RoTelemetryKit`）。
  → 守卫的「已知冲突」表现在是**空的**：将来若再出现同形的冲突，
    **未登记**的一律**判红**，登记的必须写明「为什么不判红」。
- 守卫还守着另外三件事：**旧模块名零残留**（`Package.swift` / 目录 / `import`）、
  **改名台账 ↔ `Package.swift` 对账**、**类型名未变**（逐端点名，恰好一处声明）。
  每条断言都有**变异自检**（`tools/selftest_naming.py`）证明它**真的会红**。

---

## 2. 构建与测试

> ⚠️ **本机没有 Swift 工具链**（见 §6），以下命令 **必须** 在 CI（macOS runner）上执行。

```bash
cd core/swift

# 构建
swift build                     # 默认 debug
swift build -c release

# 跑全部测试
swift test

# 只跑 Core 的测试
swift test --filter RoCoreTests

# 生成 golden runner（CI 的 check-golden.sh 找的就是这个路径）
swift build -c debug
# → .build/debug/ro-golden-runner

# 手动跑一次 golden runner
.build/debug/ro-golden-runner \
  --vectors ../../golden/core/vectors.json \
  --out /tmp/swift.out

# 与 Kotlin 端逐字节比对（仓库根目录）
bash scripts/check-golden.sh
```

> **产物名必须是 `ro-golden-runner`**：`scripts/check-golden.sh` 找的是
> `core/swift/.build/debug/ro-golden-runner`。target 名叫 `RoGoldenRunner`（源码目录名），
> **产物名由 Package.swift 里的 `.executable(name: "ro-golden-runner", …)` 决定**。

### golden runner 的参数

| 参数 | 含义 |
|---|---|
| `--vectors <path>` | `golden/core/vectors.json` 的路径（建议绝对路径） |
| `--out <path>` | 规范化输出的写入路径 |
| `--latch-event` | **默认关闭**。打开后 runner 会代劳宿主把 `bit(event)` 置入 `triggered_mask`（契约 §3 步骤 2 的字面口径）——**它与冻结向量冲突**，仅用于复现该口径 |

stdout **不输出任何东西**；规范化结果写进 `--out`；差异信息写 stderr；
有 mismatch 时退出码为 `1`。

---

## 3. Core 的硬约束，以及它们 **怎么被强制**

`core-abi.md` §1 规定 Core 必须是：纯函数、零 I/O、零线程、零分配、零时钟、
不修改入参、绝不崩溃、幂等。

| 约束 | 怎么做到 | 怎么 **被强制** |
|---|---|---|
| 零 I/O | `RoCoreKit` **连 `import Foundation` 都没有** | `CorePurityScanTests.testCoreTargetContainsNoForbiddenAPIs` + `testCoreTargetImportsNothing`（扫描源码，去掉注释与字符串后匹配禁用符号） |
| 零线程 | 没有任何调度器/队列/Task | 同上（`DispatchQueue` / `Task` / `async` / `Thread` / `NSLock` …） |
| 零时钟 | `nowMs` 由调用方传入；Core 不读任何时钟 | 同上（`Date(` / `DispatchTime` / `CFAbsoluteTime` / `Timer` …） |
| 零分配 | 输出写进 **调用方** 的 `inout [RoAction]`；无中间数组/字典/字符串 | 代码结构 + 源码扫描（`String(` / `Data(` / `malloc` …） |
| 不修改入参 | `RoState` 是 **struct 值类型**，以值传入 → 函数拿到的是拷贝 | `testCoreDoesNotMutateState` |
| 绝不崩溃 | 非法输入 → `false` + 空动作集；所有移位/加法都有守卫 | `testNilPlanReturnsFalseWithNoActions` / `testOutOfRangeSdkIdDoesNotTrap` / `testOutOfRangeTriggerDoesNotTrap`；源码扫描禁止强解包（`!` 只能作为 `!=` 出现）与 `fatalError`/`precondition`/`abort` |
| 幂等 | `executed_mask` / `skipped_mask` 双闸门 | `testIdempotenceOnExecutedAndSkipped` |

> 扫描是 **源码级** 的（去注释 + 去字符串），并有一条测试断言扫描 **不是空转**
> （`testScanIsNotVacuous`）——防止注释里提一句某个符号就误报，也防止路径写错导致空过。

---

## 4. 关键设计决定

### 4.1 `trigger` 是 **闩锁**，不是瞬时事件匹配

宿主在调用 Core **之前** 把 `bit(event)` 置入 `state.triggeredMask`；
Core 只读它。闩锁一旦置位就永久成立 ——
「首帧之后 + 登录之后才初始化」这个主用例就靠它成立。

### 4.2 一次调用内的依赖满足用 **局部掩码**

本次遍历中已产出 `init` 的 SDK 视为已满足依赖，
因此「同一个事件里 init 的被依赖方」不必等到下一个事件。

### 4.3 熔断与预算在 **宿主**，不在 Core

`core-abi.md` §5.4 明确：`login_pending(3)` / `budget(4)` / `circuit_open(5)` 与
`ACTION_REPORT(3)` **不由 Core 产出**。Core 的输出只有两种：**初始化** 或 **跳过**。
`RoCoreBehaviourTests.testCoreNeverProducesHostSideReasonsOrReportAction`
用 3×3×4×2 = 72 种状态组合穷举断言这条。

### 4.4 `plan.bin` 是 **紧凑 u32 流**，不是 C 结构体

`PlanLoader` 用显式字节偏移 + 小端逐字段读，**绝不** `unsafeBitCast` 一个 C struct
（`spec/plan-layout.md` §1 明令禁止）。解码 **严格**：任何结构性问题都 **抛错**，
绝不部分加载。

### 4.5 遥测的 **双时钟与 seq 只有一个归属**

时钟与会话上下文属于 `RoTelemetryKit`，宿主执行层 **不得** 再实现一套（spec §4.1 / §4.4）。
幂等键是 **确定性** 的 `hash(session_id ∥ sdk_id ∥ event_type ∥ seq)`，
**绝不** 用随机 UUID（随机 id 会让重试去重失效）。

### 4.6 遥测字段字典是 **闭集**，而且是 **类型层面** 的

`RoTelemetryPayload.set` **只接受 `RoTelemetryField`**（31 个），
因此「字典外字段」在类型层面就 **写不进去**，
不需要运行期检查，也不会被绕过。

### 4.7 Core 的 **C ABI** 是 **壳**，不是 **第二份实现**

`RoCoreC` target 用 `@_cdecl` 导出 10 个 `ro_core_*` 符号
（规范见 [`spec/c-abi.md`](../../spec/c-abi.md)）：

- 它 **只** 做两件事：把 `plan.bin` 解码成会话、把 `RoCore.onEvent` 的结果
  翻译成 **裸 C 标量**；
- 它 **不** 重新实现调度算法——算法仍然 **只有** `RoCore` 一份；
- 它 **只用基本类型**，**绝不** 跨语言传 Swift `struct`
  （struct 的内存布局不保证与 C 一致）；
- 错误文本与 `plan_id` 都写进 **调用方提供的缓冲区**，**不返回裸指针**。

> **为什么它不能进 `RoCoreKit`**：`RoCoreKit` 有零 I/O / 零线程 / 零时钟 / 零分配的
> 机械约束（`CorePurityScanTests` 逐符号扫描），而 C ABI 必须持有会话表
> （要分配、要加锁）。它是 **宿主层** 的壳。

**它解决了什么**：Unity **不保证** 编译 `Assets/Plugins/iOS/` 下的 `.swift` 源文件。
以前 iOS 桥靠一层随包提供的 Swift 薄壳，薄壳缺席时 `.mm` 照样能编译，
但运行时报「原生 Core 不可用」——客户 **很难自查**。
现在 C ABI 在 **预编译的 XCFramework** 里，Unity 工程里 **一个 `.swift` 都没有**。

**它怎么被保证**：声明真源是 `include/ro_core.h`，
四方对账（Swift 导出 ↔ C 头 ↔ Unity 头 ↔ `.mm` 转发映射）由
`tools/check_c_abi.py` + `scripts/check-c-abi.sh` 强制。

---

## 5. 跨端一致性

| 事项 | 约定 |
|---|---|
| 行为契约 | `ro/golden/core/vectors.json`（41 向量 / 101 用例）——**Swift 必须逐条复现** |
| runner 输出格式 | `ro/scripts/GOLDEN-RUNNER-CONTRACT.md` §4 |
| `triggered_mask` 口径 | runner **原样使用** 向量里的值（**不**代劳置位）；`--latch-event` 可切到字面口径，但会与冻结向量冲突 —— **冲突条数是算出来的，不要写死**（见 [`golden/core/README.md`](../../golden/core/README.md) 的真源块） |
| 空动作行 | 冒号后为空，**行尾不留空格**（契约示例里的尾随空格与规则文字矛盾，两端统一按 **规则文字**） |
| `plan.entry_count` | **必须原样取自 JSON**，不能用 `entries.count` 代替（`v017_illegal_entry_count` 靠它判定非法） |

详见 [`PARITY.md`](PARITY.md)。

---

## 6. ⚠️ 本机 **没有 Swift 工具链** —— 验证到哪一步了

| 事实 | 影响 |
|---|---|
| Swift 6.4.1 的 Windows 安装只注册了 **SDK 扩展组件**；`swift.exe` / `swiftc.exe` **不在磁盘上**，也不在 `PATH` | **Swift 代码从未在本地编译或运行过。** 编译期错误（类型、语法、重载解析）**本地无法发现** |
| 无 macOS / Xcode / iOS SDK | `swift test`（XCTest）也跑不了 |
| 本机只有 **JDK 8**（Kotlin 端要 JDK 17） | Kotlin golden runner **无法本地跑**，跨端逐字节比对只能由 CI 做 |
| 本机有 **Python 3.14** | 可以做 **算法级** 的验证（见下） |

### 已经实际跑过的验证

| 验证 | 手段 | 结果 |
|---|---|---|
| 算法正确性 | `tools/core_mirror.py`（把 `RoCore.swift` 逐行复刻成 Python）跑全部冻结用例 | ✅ 全部吻合 |
| runner 输出格式 | 同一镜像生成 `.out`，逐行校验格式与契约示例 | ✅ 吻合（空动作行无尾随空格） |
| SHA-256 | `tools/sha256_mirror.py` 与 `hashlib` 对拍 | ✅ 8/8 一致 |
| 源码结构 | 34 个 `.swift` 文件的括号配平、占位符扫描 | ✅ 无问题 |
| C ABI 四方对账 | `tools/check_c_abi.py`（Swift 导出 ↔ C 头 ↔ Unity 头 ↔ `.mm` 转发映射） | ✅ 10 个符号逐个一致 |

### CI 必须闭合的缺口

1. `swift build` —— 证明 **能编译**（本机无法验证的一环）。
2. `swift test` —— 证明单测全绿，其中包含：
   - `CorePurityScanTests`：Core 的零 I/O / 零线程 / 零时钟 / 无强解包；
   - `GoldenVectorsTests`：全部冻结用例逐条复现 + runner 格式（条数由向量文件本身决定，不写死）；
   - `RoTelemetryTests`：seq 连续、幂等、补报、丢弃策略、off 模式、variant_id、字段闭集；
   - `RoCoreHostTests`：SHA-256、plan.bin 严格解码、编排器、执行器；
   - `RoCoreCTests`：C ABI 的版本号 / 失败路径 / 错误槽 / 幂等。
3. `scripts/check-golden.sh` —— Swift 与 Kotlin 的 runner 输出 **逐字节相同**。

> ⚠️ **`RoCoreC` 的 Swift 代码同样 **从未被编译器检查过**——
> `tools/check_c_abi.py` 只能证明 **ABI 的形状** 一致，
> 证明不了 **它能编译**、更证明不了 **行为正确**。

---

## 7. 本目录 **没有** 做的事（明确清单）

| 没做 | 原因 / 去处 |
|---|---|
| **没有** Swift 适配器实现（AppsFlyer / MAX / OneSignal / Firebase 的 iOS adapter） | 适配器是 **独立 artifact**（`ro/adapters/adapters/ro-adapter-*-ios/`），由 **别的 agent** 按 `spec/adapter-interface.md` 写；本目录只提供 **协议** 与 **零反射注册表** |
| **没有** 打包成 XCFramework / CocoaPods / SPM 发行物 | 发行流程在 `ro/.github/workflows/release.yml` 与主计划里；本目录只出源码包 |
| **没有** Unity / Cocos 的 C++ 胶水层 | `ro/core/bindings/` 由别的 agent 负责。**但** Swift 侧的 C ABI（`RoCoreC` / `include/ro_core.h`）**已经**提供好了——见 §4.7 |
| **没有** gzip 压缩的 HTTP 传输 | spec §6.3.1 规定「gzip **可选、默认不压缩**」，本端**正好落在默认口径上**；gzip 需要压缩算法，而本仓要求 **零第三方依赖**。`RoTelemetryTransport` 是 **可插拔** 的，客户可自行实现带 gzip 的传输（须自行确认端点支持解压） |
| **没有** plan.bin 的 **生成**（构建侧） | 构建侧在 Rust（`ro/crates/ro-build`）；本目录只 **解码** |
| **没有** YAML 解析器 | plan 是 **二进制**；YAML 由构建侧消化（`PlanLoader` 里没有任何 YAML/JSON 解析） |
| **没有** 业务语义事件上报 | spec §1.1 的所有权条款：RO 只报 `ro.*` 命名空间 |
| **没有** 实验分桶 | spec §8.1：分桶是客户的事，RO 只消费结果（`setVariantProvider`） |
| **没有** `plan_id`（uuidv5）的 **校验** | `spec/plan-layout.md` §2.1 的端上加载规则只要求校验 magic / format_version / core_abi_version / static_hash。`plan_id` 被 **读出并透出**，但没有重算比对（那需要 SHA-1） |
| **没有** `.windows` 平台声明 | CI 的 Swift job 跑在 macOS；声明用不到的平台只会给老版本 SwiftPM 增加 manifest 解析风险。需要时加一行即可（代码只用 Foundation / Dispatch，Windows 上都可用） |
| **没有** `ro-cloud/` 的任何引用 | 公开仓与私有仓严格隔离 |

---

## 8. 许可

本目录属于 RO 公开仓，遵循 **Apache-2.0**（见仓库根目录的 `LICENSE` / `NOTICE`）。
