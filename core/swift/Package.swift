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
// | `RoCoreKit`     | **纯函数调度器**（core-abi.md §3 / §5.1）                     | ❌ 全部禁止             |
// | `RoAdapterKit`  | 适配器协议（adapter-interface.md §3.2）+ 零反射注册表          | ❌ 协议本身是纯声明     |
// | `RoDigest`      | **纯 Swift SHA-256**（零第三方依赖；plan.bin 校验 / event_id） | ❌ 纯计算，无副作用     |
// | `RoTelemetryKit`| 遥测子系统（telemetry-spec.md）：事件 / 会话 / 双时钟 / outbox | ✅ 允许                 |
// | `RoCoreHost`    | 宿主执行层：plan.bin 解码、调度、线程、超时、熔断、预算        | ✅ 允许                 |
// | `RoCoreC`       | **C ABI 壳**（c-abi.md）：`@_cdecl` 导出 `ro_core_*` 符号     | ✅ 允许（会话表要加锁） |
// | `RoTrigger`     | 触发源：把平台的「时机信号」翻译成 Core 事件（T1.7）           | ✅ 允许                 |
// | `RoLogin`       | 登录态来源抽象与协调器（T3.9）                                | ✅ 允许                 |
// | `RoGovern`      | 崩溃熔断（T4.4）+ 远程降级与开关（T4.5）                       | ✅ 允许                 |
// | `RoContent`     | 运行期内容通道（T5.4 的客户端一半）                             | ✅ 允许                 |
// | `RoGoldenSupport` | golden runner 的可复用部分：JSON 解析 / **JSON 写出** / 向量模型 / 输出格式 | ✅ 只读输入 |
// | `RoGoldenRunner`| golden runner 可执行文件（scripts/GOLDEN-RUNNER-CONTRACT.md） | ✅ 允许（只读输入 + 写输出）|
// | `RoPlanSupport` | plan runner 的可复用部分：plan 向量解码 + **规范化** + 报告   | ✅ 只读输入             |
// | `RoPlanRunner`  | plan runner 可执行文件（scripts/PLAN-RUNNER-CONTRACT.md）   | ✅ 允许（只读输入 + 写输出）|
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
//
// --------------------------------------------------------------------------------
// ## 为什么模块名带 `Kit` 后缀（**别把它改回去**）
// --------------------------------------------------------------------------------
//
// ⚠️ **模块名 == 顶层类型名** → SwiftPM 的 `.swiftinterface` **过不了往返**，
//    而 `.swiftinterface` 是 `BUILD_LIBRARY_FOR_DISTRIBUTION=YES`（**动态库**概念）
//    的产物 → 静态库一开它就编译失败。2026-10-31 第三次真跑（iOS）的首因：
//
//        RoCore.private.swiftinterface:188:18: error:
//          'RoTrigger' is not a member type of enum 'RoCore.RoCore'
//
//    机制：模块 `RoCore` 里**又有一个顶层枚举也叫 `RoCore`** →
//    interface 把同模块的引用写成**模块限定名** `RoCore.RoTrigger` →
//    重新解析时 `RoCore` **被同名的枚举遮蔽** →
//    「枚举 `RoCore` 的成员 `RoTrigger`」不存在 → 编译失败。
//
//    这个形态当时有**三处**：模块 `RoCore` + 模块 `RoAdapter`（后者是顶层
//    `public protocol RoAdapter` 且**自引用**）+ 模块 `RoTelemetry`
//    （顶层 `public final class RoTelemetry`）——「模块名 == 顶层类型名」
//    是本仓的**一种写法习惯**，不是一处手滑。
//
//    ⚠️ **2026-11-05 更正**：当年只数到**两处** —— 第三处（`RoTelemetry`）**当时漏掉了**，
//    是本轮新建的命名守卫 `tools/check_naming.py` **当场抓出来的**
//    （它按 `Package.swift` 推导出的每一个 target 扫「模块名 == 顶层类型名」）。
//    → 第三处随后**一并改名**（`RoTelemetry` → **`RoTelemetryKit`**），
//      所以这个形态现在**一处都不剩**。
//    → 守卫的「已知冲突」表现在是**空的**；将来若再出现同形的冲突，
//      **未登记**的一律**判红**，登记的必须写明「为什么不判红」。
//    → 处理这类冲突要**改模块名**，**不是**改类型名 ——
//      类型名是三端契约的一部分，改它要牵动冻结向量与三方对账。
//
// → **2026-11-05 处置：把三处模块名都改掉** ——
//    `RoCore` → **`RoCoreKit`**、`RoAdapter` → **`RoAdapterKit`**、
//    `RoTelemetry` → **`RoTelemetryKit`**。
//
//    ⚠️ **改的只是 Swift 的模块名（target / product / import），
//       三端的「类型名」一个都没动**：
//       Kotlin 的 `object RoCore`、Swift 的 `enum RoCore`、TS 的 `const RoCore`
//       **仍然同名**（`tools/check_typescript.py` 的 `constants` / `surface`
//       子命令逐值对账，守的就是这个）；Kotlin 客户 SPI `com.ro.adapter.RoAdapter`
//       与 Swift 协议 `RoAdapter` 也**一律不动**。
//       （`RoTelemetry` 是 **Swift 独有**的类型 —— Kotlin / TypeScript 端
//         根本没有它，所以它改名**不涉及**任何端间契约。）
//       → 改名的**收益**只落在 Swift 的 import 路径上，
//         Kotlin / TypeScript 客户**零感知**，冻结向量**一个字都不动**。
//
//    → 这条禁令（静态库不开 library evolution）**仍然保留**：
//      它是**动态库**的概念，静态库没有 ABI 可演进 ——
//      与本包的 interface 能否往返是两回事。
//      由 `scripts/check-xcframework.sh` 的 5d 段机械守着。
import PackageDescription

let package = Package(
    name: "RuntimeOrchestrator",
    platforms: [
        .iOS(.v14),
        .macOS(.v12),
    ],
    products: [
        // 纯函数 Core：游戏与其它宿主直接依赖它。
        .library(name: "RoCoreKit", targets: ["RoCoreKit"]),
        // 适配器协议：SDK 适配器 artifact 依赖它。
        .library(name: "RoAdapterKit", targets: ["RoAdapterKit"]),
        // 遥测子系统。
        .library(name: "RoTelemetryKit", targets: ["RoTelemetryKit"]),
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
        // plan runner（`scripts/PLAN-RUNNER-CONTRACT.md`）。
        //
        // ⚠️ **产物名必须是 `ro-plan-runner`**：门禁脚本按这个名字找二进制
        // （`core/swift/.build/debug/ro-plan-runner`）；target 名 `RoPlanRunner` 只决定
        // 源码目录，**产物名由 product 决定**。
        //
        // > 它与 golden runner **并列**（两个契约、两份向量文件、两种输出格式）
        // > → 合成一个 binary 加 `--mode plan` 会让「跑哪个契约」变成运行期开关：
        // > 开关写错 → 跑的是另一份契约的输出，而门禁照样绿。
        .executable(name: "ro-plan-runner", targets: ["RoPlanRunner"]),
    ],
    targets: [
        .target(name: "RoCoreKit"),
        .target(name: "RoAdapterKit"),
        // SHA-256 的**唯一**实现。三个使用方（RoCoreHost / RoGovern / RoTelemetryKit）
        // 都依赖它 —— 口径不一致比重复代码更危险，同一件事只写一次。
        //
        // ⚠️ 它**不能**进 `RoCoreKit`：RoCoreKit 的机械约束是零 I/O / 零线程 / 零时钟 /
        // 零分配（CorePurityScanTests 逐符号扫描），而 SHA-256 必然要分配数组。
        .target(name: "RoDigest"),
        .target(name: "RoTelemetryKit", dependencies: ["RoCoreKit", "RoDigest"]),
        .target(name: "RoCoreHost", dependencies: ["RoCoreKit", "RoAdapterKit", "RoTelemetryKit", "RoDigest"]),
        // C ABI 壳（c-abi.md）：`@_cdecl` 导出 `ro_core_*` 符号。
        //
        // ⚠️ 它 **不能** 进 `RoCoreKit`：RoCoreKit 的机械约束是零 I/O / 零线程 / 零时钟 /
        // 零分配（CorePurityScanTests 逐符号扫描），而 C ABI 必须持有会话表
        // （要分配、要加锁）。它是 **宿主层** 的壳。
        .target(name: "RoCoreC", dependencies: ["RoCoreKit", "RoCoreHost"]),
        // 触发源：需要 `RoOrchestrator`（编排器适配器），与 Kotlin 端同样依赖宿主层。
        .target(name: "RoTrigger", dependencies: ["RoCoreKit", "RoCoreHost"]),
        // 登录态：条件超时计时用遥测子系统的双时钟。
        .target(name: "RoLogin", dependencies: ["RoCoreKit", "RoTelemetryKit"]),
        // 熔断 / 远程策略：SHA-256 复用 `RoDigest` 的纯 Swift 实现，
        // JSON 解析 **与 JSON 写出** 复用包内的最小实现（`RoGoldenSupport`）。
        .target(name: "RoGovern", dependencies: ["RoCoreKit", "RoTelemetryKit", "RoCoreHost", "RoGoldenSupport", "RoDigest"]),
        // 内容通道：过期判断用遥测子系统的双时钟。
        .target(name: "RoContent", dependencies: ["RoTelemetryKit"]),
        .target(name: "RoGoldenSupport", dependencies: ["RoCoreKit"]),
        .executableTarget(name: "RoGoldenRunner", dependencies: ["RoCoreKit", "RoGoldenSupport"]),
        // plan runner 的**可复用部分**：解码 + **规范化**（camelCase → snake_case）+ 报告。
        //
        // ⚠️ **为什么单独一个库 target**：executable target **不能** 被 test target 依赖
        // → 逻辑必须放库 target，runner 与单测 **跑同一份代码**
        // （与 `RoGoldenSupport` / `RoGoldenRunner` 同构，见文件头的说明）。
        //
        // ⚠️ **它依赖 `RoCoreHost`**（`PlanLoader` 在那里）→ 所以它 **不能** 进
        // `RoGoldenSupport`：那会让「JSON 解析 / JSON 写出」这一层反过来依赖宿主执行层。
        .target(name: "RoPlanSupport", dependencies: ["RoCoreKit", "RoCoreHost", "RoGoldenSupport"]),
        .executableTarget(name: "RoPlanRunner", dependencies: ["RoPlanSupport", "RoGoldenSupport"]),
        .testTarget(name: "RoCoreTests", dependencies: ["RoCoreKit", "RoGoldenSupport"]),
        .testTarget(name: "RoDigestTests", dependencies: ["RoDigest"]),
        // 会话生命周期（规范 §3.2）的对等测试要跑 **宿主门面**（编排器 + 执行器），
        // 所以这个 target 也依赖 `RoCoreHost` / `RoCoreKit` / `RoAdapterKit`。
        .testTarget(name: "RoTelemetryTests", dependencies: ["RoTelemetryKit", "RoDigest", "RoCoreKit", "RoAdapterKit", "RoCoreHost"]),
        // `plan.bin` 解码器要 **逐条** 断言 `golden/plan/vectors.json`（**每一条**向量），
        // 而那份文件是 JSON → 复用包内的最小 JSON 解析器（`RoGoldenSupport`），
        // **不另写一份**（口径不一致比重复代码更危险）。
        // ⚠️ **条数不要写死在这里** —— 真源在 `golden/plan/vectors.json`
        //    与 `tools/gen_plan_vectors.py`；写死的数字必然漂（本轮就漂过一次）。
        .testTarget(name: "RoCoreHostTests", dependencies: ["RoCoreKit", "RoAdapterKit", "RoTelemetryKit", "RoCoreHost", "RoDigest", "RoGoldenSupport"]),
        // plan **runner** 的单测（`scripts/PLAN-RUNNER-CONTRACT.md`）：
        // 断言它产出的 **JSON Lines 报告** 与冻结 `expect` 逐字段相等、
        // 坏输入 **当场炸**、用法错 → 退出码 2。
        // `RoDigest` 用于 **独立重算** 静态段 hash（不信任解码器自己的结论）。
        .testTarget(name: "RoPlanRunnerTests", dependencies: ["RoCoreKit", "RoCoreHost", "RoDigest", "RoPlanSupport", "RoGoldenSupport"]),
        // `RoDigest` 是 plan.bin 的 `static_hash` 校验所需（SHA-256）——
        // 没有它就没法在测试里造出一份 **合法** 的 plan.bin，
        // 于是 C ABI 的 **成功路径**（建会话 → 读字段）就永远测不到。
        .testTarget(name: "RoCoreCTests", dependencies: ["RoCoreC", "RoCoreHost", "RoCoreKit", "RoDigest"]),
        // 触发源测试要构造编排器，而编排器的执行器需要 **遥测子系统的双时钟**
        // （`RoClock` 属于 `RoTelemetryKit`，spec §4.1 规定时钟基准唯一归属遥测子系统）
        // → 这个 target 也必须显式依赖 `RoTelemetryKit`，否则 `RoClock` 不在作用域里。
        .testTarget(name: "RoTriggerTests", dependencies: ["RoCoreKit", "RoAdapterKit", "RoCoreHost", "RoTrigger", "RoTelemetryKit"]),
        .testTarget(name: "RoLoginTests", dependencies: ["RoCoreKit", "RoAdapterKit", "RoTelemetryKit", "RoCoreHost", "RoLogin"]),
        .testTarget(name: "RoGovernTests", dependencies: ["RoCoreKit", "RoTelemetryKit", "RoGovern"]),
        .testTarget(name: "RoContentTests", dependencies: ["RoTelemetryKit", "RoContent"]),
    ]
)
