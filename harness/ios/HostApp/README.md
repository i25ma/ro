# `harness/ios/HostApp` —— iOS 宿主 App（真机验收用）

> **它是什么**：一个把 RO 接起来的**最小 iOS App**，供 `harness/ios` 的真机验收
> （T0.5 / T2.1 / T1.7 / T2.5 / T4.5）当被测对象。
> **它不是**：生产宿主示例，也不进发行包 —— 它是**验收工具**。

## 为什么需要它

`harness/ios/README.md` 写明：这套 XCTest 是「独立的 XCTest target，被测 App 是客户工程，
通过 `RO_APP_BUNDLE_ID` 指定」。而**本仓里没有任何 iOS 宿主工程**（`ro/` 下没有 `.xcodeproj`），
所以真机验收缺一个"被测 App"。这个目录就是补上它。

## 目录

```
HostApp/
  project.yml            xcodegen 规格（.xcodeproj 是生成物，别手改）
  orchestrator.yaml      这份 App 用的编排计划（iOS 那一列适配器）
  Resources/plan.bin     由 orchestrator.yaml 编译而来（构建产物）
  Sources/
    AppDelegate.swift        入口：起窗口 + 装 RO
    RootViewController.swift 最小界面：轨迹文本 + 五个触发按钮
    RoHost.swift             RO 接线（编排器 / 触发源 / 遥测 / 策略轮询）
    StubAdapters.swift       桩适配器（记录初始化；可发一条追踪请求）
    GatedRegistry.swift      把「远程禁用 / kill-switch」挡在适配器创建这一步
    DisplayLinkHook.swift    首帧钩子（CADisplayLink）
    ConsentBridge.swift      ATT → RO 同意状态
    TraceLog.swift           事件轨迹（界面可见 + 落 Documents/ro-trace.json）
  UITests/
    RoAcceptanceTests.swift  T2.1 / T1.7 / T2.5 的应用侧断言
```

## 怎么构建

```bash
# 1) 生成 Xcode 工程（.xcodeproj 是生成物）
brew install xcodegen
cd harness/ios/HostApp && xcodegen generate

# 2) 编译 plan.bin（确定性产物）
cargo run -p ro-cli -- build harness/ios/HostApp/orchestrator.yaml \
    --out harness/ios/HostApp/Resources/plan.bin

# 3) 跑 UI 测试（模拟器上先跑通）
xcodebuild test -project harness/ios/HostApp/HostApp.xcodeproj \
    -scheme HostApp -destination 'platform=iOS Simulator,name=iPhone 17 Pro'
```

真机：把 `-destination` 换成 `-destination 'platform=iOS,id=<UDID>'`，并保证
Xcode → Settings → Accounts 里登录了 Apple ID（自动签名），设备已「信任这台电脑」，
且 iOS 16+ 的 **开发者模式**已打开（设置 → 隐私与安全性 → 开发者模式）。

## 运行时环境变量（UI 测试用 `launchEnvironment` 注入）

| 变量 | 作用 |
|---|---|
| `RO_AUTO_ATT=1` | 启动后立刻请求 ATT 授权 |
| `RO_TRACK_URL` | 桩适配器初始化时发的「追踪请求」地址（T2.5 抓包看它） |
| `RO_POLICY_URL` | 远程策略的轮询地址（T4.5）；不给就不轮询 |
| `RO_POLICY_TOKEN` | 策略请求的 Bearer token（可选） |
| `RO_XCRESULT_PATH` | 宿主机导出的逐次冷启动样本 JSON（T0.5，见下） |
| `RO_T1_7_ITERATIONS` | T1.7 的启动次数（默认 100） |

## 验收怎么跑（四段）

1. **T2.1 / T2.5（应用侧）**：`RoAcceptanceTests.testConsentGatedSdksAreNotInitializedBeforeAuthorization`
   —— 授权前，同意门闩的 SDK 一个都不许初始化、一次追踪请求都不许发出。
   **抓包那一半**（T2.5 的另一半）用 mitmproxy / Charles 抓 `RO_TRACK_URL` 的请求数。
2. **T1.7**：`testFirstFrameTriggeredInitHappensAfterFirstFrameRendered`
   —— 每次启动都断言「firstFrame 触发的 SDK 初始化发生在首帧渲染**之后**」。
3. **T0.5**：`../ColdStartLaunchTests.swift`（30 次冷启动 + `XCTApplicationLaunchMetric`）。
4. **T4.5**：宿主已接好策略轮询（`RoHost.startPolicyPolling`），需要**宿主机侧**有一个
   按 `RemotePolicyCodec` 线格式吐策略的服务；用 `RO_POLICY_URL` 指过去即可。

## 三个**已知缺口**（不是我随手带过的，是真问题）

1. **T0.5 的逐次样本取不到**：`measure(metrics:iterations:)` 的逐次值**只在 result bundle 里**，
   而 result bundle 要等测试**跑完**才存在 → **测试进程内读不到**（真机上连路径都不在设备上）。
   本目录新增的 `../ResultBundleLoader.swift` 因此只做一件事：读**宿主机预先导出**的样本 JSON
   （`{"samples_seconds": [...]}`，由宿主机用 `xcrun xcresulttool` 从 result bundle 导出）。
   **导出那一步还没写** —— 谁来写、放在哪个脚本里，需要定。
2. **Swift 宿主层没有「远程禁用 / kill-switch」的官方接线点**：`RoOrchestrator` / `HostExecutor`
   只有「同意门闩」，没有接收 `SdkDisableGate` 的入口。所以 `GatedRegistry.swift` 在
   `RoAdapterFactory` 这一步自己挡（闸门说禁用 → 不创建适配器 → 记 `adapter_not_found`）。
   语义与 `SdkDisableRegistry.isDisabled` 一致，但**接线位置是宿主侧的**。
3. **`plan_id` / `static_hash` 的字符串形态**：Kotlin 侧是 `readHex(bytes, 28, 16)`（小写、无破折号），
   Swift 侧 `LoadedPlan.planId` 是 `[UInt8]` —— 宿主要自己拼字符串。本目录按 Kotlin 的形态拼
   （`RoHost.startPolicyPolling`），两边一致。

## 桩适配器说明

`StubAdapter` 只响应宿主的显式调用（`initialize` / `onConsentGranted` / `onConsentDenied`），
不做任何业务判断 —— 与 `spec/adapter-interface.md` 一致。**真实 SDK 的那一半由 T3.3–T3.6 覆盖**
（要真实 SDK 二进制）。
