// swift-tools-version:5.9
//
// RO —— Runtime Orchestrator 的 Swift / iOS 端实现。
//
// 本包 **零第三方依赖**：SwiftPM 必须能在 **无网络** 的环境里解析成功。
// 因此 JSON 解析、SHA-256、HTTP 传输全部是本仓自带的最小实现（见各 target 内的说明）。
//
// 目标划分（与 core-abi.md / telemetry-spec.md / adapter-interface.md 对齐）：
//
// | target          | 职责                                                        | 允许 I/O / 线程 / 时钟 |
// |-----------------|-------------------------------------------------------------|------------------------|
// | `RoCore`        | **纯函数调度器**（core-abi.md §3 / §5.1）                     | ❌ 全部禁止             |
// | `RoAdapter`     | 适配器协议（adapter-interface.md §3.2）+ 零反射注册表          | ❌ 协议本身是纯声明     |
// | `RoDigest`      | **纯 Swift SHA-256**（零第三方依赖；plan.bin 校验 / event_id） | ❌ 纯计算，无副作用     |
// | `RoTelemetry`   | 遥测子系统（telemetry-spec.md）：事件 / 会话 / 双时钟 / outbox | ✅ 允许                 |
// | `RoCoreHost`    | 宿主执行层：plan.bin 解码、调度、线程、超时、熔断、预算        | ✅ 允许                 |
// | `RoCoreC`       | **C ABI 壳**（c-abi.md）：`@_cdecl` 导出 `ro_core_*` 符号     | ✅ 允许（会话表要加锁） |
// | `RoTrigger`     | 触发源：把平台的「时机信号」翻译成 Core 事件（T1.7）           | ✅ 允许                 |
// | `RoLogin`       | 登录态来源抽象与协调器（T3.9）                                | ✅ 允许                 |
// | `RoGovern`      | 崩溃熔断（T4.4）+ 远程降级与开关（T4.5）                       | ✅ 允许                 |
// | `RoContent`     | 运行期内容通道（T5.4 的客户端一半）                             | ✅ 允许                 |
// | `RoGoldenSupport` | golden runner 的可复用部分：JSON 解析 / 向量模型 / 输出格式  | ✅ 只读输入             |
// | `RoGoldenRunner`| golden runner 可执行文件（scripts/GOLDEN-RUNNER-CONTRACT.md） | ✅ 允许（只读输入 + 写输出）|
//
// > **为什么多一个 `RoGoldenSupport`**：输出格式（`action,sdk_id,reason` 的分隔符、
// > 空动作行要不要尾随空格）是 **跨端逐字节比对** 的契约，必须能被 **单测** 覆盖；
// > 而 executable target **不能** 被 test target 依赖。
// > 因此把「解析 + 格式 + 跑批」放进一个库 target，runner 与单测 **跑同一份代码**。
// > 它 **不在** `products` 里 —— 不是对外发布的库，只是包内工具。
// >
// > ⚠️ `RoGovern` 也 **复用** 它的最小 JSON 解析器（`RoJSONParser`）：
// > 远程策略的线格式必须能被完整解析，而本仓要求 **零第三方依赖**，
// > 因此这里复用同一份实现，而不是再写一个（口径不一致比重复代码更危险）。
//
// > ⚠️ **`.windows` 平台刻意不声明**：CI 的 Swift job 跑在 macOS 上，
// > 声明一个用不到的平台只会给老版本 SwiftPM 增加 manifest 解析风险，收益为零。
// > 需要时在 `platforms:` 里加一行 `.windows` 即可（本包的代码只用 Foundation / Dispatch，
// > 两者在 Windows 上都可用）。
import PackageDescription

let package = Package(
    name: "RuntimeOrchestrator",
    platforms: [
        .iOS(.v14),
        .macOS(.v12),
    ],
    products: [
        // 纯函数 Core：游戏与其它宿主直接依赖它。
        .library(name: "RoCore", targets: ["RoCore"]),
        // 适配器协议：SDK 适配器 artifact 依赖它。
        .library(name: "RoAdapter", targets: ["RoAdapter"]),
        // 遥测子系统。
        .library(name: "RoTelemetry", targets: ["RoTelemetry"]),
        // 宿主执行层：Unity / Cocos 的 iOS 壳层依赖它。
        .library(name: "RoCoreHost", targets: ["RoCoreHost"]),
        // C ABI 壳（c-abi.md）：导出 `ro_core_*` C 符号。
        //
        // ⚠️ **为什么需要它**：Swift 的 `RoCore` 是纯 Swift 类型，没有 C / ObjC ABI，
        // 而 **Unity 不保证** 编译 `Assets/Plugins/iOS/` 下的 `.swift` 源文件。
        // 有了这个 product，Unity 工程只需 `RoUnityBridge.mm` + `ro_core.h`
        // + 预编译 XCFramework —— **一个 `.swift` 都不需要**。
        // ⚠️ **必须显式写 `type: .static`** ——
        //    SwiftPM 的 `.library` 不写 `type` 就是 `automatic`，而
        //    **xcodebuild 对 `automatic` 的 product 不会产出「静态库」** ——
        //    它只编出模块与目标文件（`Products/<cfg>-<sdk>/` 里只有
        //    `RoCoreC.swiftmodule`，没有 `libRoCoreC.a`），
        //    构建**成功**却没有产物（2026-10-31 第四次真跑的头号症状）。
        //    对称的事实：`xcodebuild` 要产出 framework 也必须显式写
        //    `type: .dynamic`（否则同样只出模块）。
        //    契约（`xcframework-contract.json`）写的也是 `library_type: static` ——
        //    两处由 `scripts/check-xcframework.sh` 的 5e 段对账，
        //    不许一份写死、另一份不写。
        .library(name: "RoCoreC", type: .static, targets: ["RoCoreC"]),
        // 触发源（T1.7）。
        .library(name: "RoTrigger", targets: ["RoTrigger"]),
        // 登录态来源抽象（T3.9）。
        .library(name: "RoLogin", targets: ["RoLogin"]),
        // 崩溃熔断（T4.4）+ 远程降级与开关（T4.5）。
        .library(name: "RoGovern", targets: ["RoGovern"]),
        // 运行期内容通道（T5.4 的客户端一半）。
        .library(name: "RoContent", targets: ["RoContent"]),
        // golden runner。
        //
        // ⚠️ **产物名必须是 `ro-golden-runner`**：`scripts/check-golden.sh` 找的是
        // `core/swift/.build/debug/ro-golden-runner`；target 名 `RoGoldenRunner` 只决定
        // 源码目录，**产物名由 product 决定**。
        .executable(name: "ro-golden-runner", targets: ["RoGoldenRunner"]),
    ],
    targets: [
        .target(name: "RoCore"),
        .target(name: "RoAdapter"),
        // SHA-256 的**唯一**实现。三个使用方（RoCoreHost / RoGovern / RoTelemetry）
        // 都依赖它 —— 口径不一致比重复代码更危险，同一件事只写一次。
        //
        // ⚠️ 它**不能**进 `RoCore`：RoCore 的机械约束是零 I/O / 零线程 / 零时钟 /
        // 零分配（CorePurityScanTests 逐符号扫描），而 SHA-256 必然要分配数组。
        .target(name: "RoDigest"),
        .target(name: "RoTelemetry", dependencies: ["RoCore", "RoDigest"]),
        .target(name: "RoCoreHost", dependencies: ["RoCore", "RoAdapter", "RoTelemetry", "RoDigest"]),
        // C ABI 壳（c-abi.md）：`@_cdecl` 导出 `ro_core_*` 符号。
        //
        // ⚠️ 它 **不能** 进 `RoCore`：RoCore 的机械约束是零 I/O / 零线程 / 零时钟 /
        // 零分配（CorePurityScanTests 逐符号扫描），而 C ABI 必须持有会话表
        // （要分配、要加锁）。它是 **宿主层** 的壳。
        .target(name: "RoCoreC", dependencies: ["RoCore", "RoCoreHost"]),
        // 触发源：需要 `RoOrchestrator`（编排器适配器），与 Kotlin 端同样依赖宿主层。
        .target(name: "RoTrigger", dependencies: ["RoCore", "RoCoreHost"]),
        // 登录态：条件超时计时用遥测子系统的双时钟。
        .target(name: "RoLogin", dependencies: ["RoCore", "RoTelemetry"]),
        // 熔断 / 远程策略：SHA-256 复用 `RoDigest` 的纯 Swift 实现，
        // JSON 解析复用包内的最小解析器（`RoGoldenSupport`）。
        .target(name: "RoGovern", dependencies: ["RoCore", "RoTelemetry", "RoCoreHost", "RoGoldenSupport", "RoDigest"]),
        // 内容通道：过期判断用遥测子系统的双时钟。
        .target(name: "RoContent", dependencies: ["RoTelemetry"]),
        .target(name: "RoGoldenSupport", dependencies: ["RoCore"]),
        .executableTarget(name: "RoGoldenRunner", dependencies: ["RoCore", "RoGoldenSupport"]),
        .testTarget(name: "RoCoreTests", dependencies: ["RoCore", "RoGoldenSupport"]),
        .testTarget(name: "RoDigestTests", dependencies: ["RoDigest"]),
        // 会话生命周期（规范 §3.2）的对等测试要跑 **宿主门面**（编排器 + 执行器），
        // 所以这个 target 也依赖 `RoCoreHost` / `RoCore` / `RoAdapter`。
        .testTarget(name: "RoTelemetryTests", dependencies: ["RoTelemetry", "RoDigest", "RoCore", "RoAdapter", "RoCoreHost"]),
        .testTarget(name: "RoCoreHostTests", dependencies: ["RoCore", "RoAdapter", "RoTelemetry", "RoCoreHost", "RoDigest"]),
        // `RoDigest` 是 plan.bin 的 `static_hash` 校验所需（SHA-256）——
        // 没有它就没法在测试里造出一份 **合法** 的 plan.bin，
        // 于是 C ABI 的 **成功路径**（建会话 → 读字段）就永远测不到。
        .testTarget(name: "RoCoreCTests", dependencies: ["RoCoreC", "RoCoreHost", "RoCore", "RoDigest"]),
        // 触发源测试要构造编排器，而编排器的执行器需要 **遥测子系统的双时钟**
        // （`RoClock` 属于 `RoTelemetry`，spec §4.1 规定时钟基准唯一归属遥测子系统）
        // → 这个 target 也必须显式依赖 `RoTelemetry`，否则 `RoClock` 不在作用域里。
        .testTarget(name: "RoTriggerTests", dependencies: ["RoCore", "RoAdapter", "RoCoreHost", "RoTrigger", "RoTelemetry"]),
        .testTarget(name: "RoLoginTests", dependencies: ["RoCore", "RoAdapter", "RoTelemetry", "RoCoreHost", "RoLogin"]),
        .testTarget(name: "RoGovernTests", dependencies: ["RoCore", "RoTelemetry", "RoGovern"]),
        .testTarget(name: "RoContentTests", dependencies: ["RoTelemetry", "RoContent"]),
    ]
)
