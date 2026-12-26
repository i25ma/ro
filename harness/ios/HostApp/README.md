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
harness/ios/
  ColdStartLaunchTests.swift   T0.5 的 30 次冷启动 + XCTApplicationLaunchMetric
  PerfReportWriter.swift        写 perf-ios.json（与 Android 侧同一份 schema）
  ResultBundleLoader.swift      读宿主机导出的逐次样本（见下面「T0.5 的两段式」）
  extract_launch_samples.py     宿主机侧：从 .xcresult 导出逐次样本
  policy_server.py              宿主机侧：按 RemotePolicyCodec 线格式吐策略（T4.5）
  HostApp/
    project.yml            xcodegen 规格（.xcodeproj 是生成物，别手改）
    orchestrator.yaml      这份 App 用的编排计划（iOS 那一列适配器）
    Resources/plan.bin     由 orchestrator.yaml 编译而来（构建产物，不入库）
    Sources/               AppDelegate / RootViewController / RoHost / StubAdapters /
                           GatedRegistry / DisplayLinkHook / ConsentBridge / TraceLog
    UITests/
      RoAcceptanceTests.swift  T2.1 / T1.7 / T2.5 的应用侧断言
```

## 怎么构建

```bash
# 1) 生成 Xcode 工程（.xcodeproj 是生成物）
brew install xcodegen
cd harness/ios/HostApp && xcodegen generate

# 2) 编译 plan.bin（确定性产物；.gitignore 排除了它）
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
| `RO_PERF_OUT` | `perf-ios.json` 的输出目录 |
| `RO_T1_7_ITERATIONS` | T1.7 的启动次数（默认 100） |

⚠️ **环境变量到不了 UI 测试进程**：xcodebuild 不会把它自己环境里的变量传给测试 runner。
要用 Xcode 的 **`TEST_RUNNER_` 前缀**约定：

```bash
TEST_RUNNER_RO_XCRESULT_PATH=/tmp/ro-launch-samples.json \
TEST_RUNNER_RO_PERF_OUT=/tmp/perf-out \
xcodebuild test-without-building ...
```

## 验收怎么跑

### T2.1 / T2.5（应用侧）

`RoAcceptanceTests.testConsentGatedSdksAreNotInitializedBeforeAuthorization`
—— 授权前，同意门闩的 SDK 一个都不许初始化、一次追踪请求都不许发出。
**抓包那一半**（T2.5 的另一半）用 mitmproxy / Charles 抓 `RO_TRACK_URL` 的请求数。

### T1.7

`testFirstFrameTriggeredInitHappensAfterFirstFrameRendered`
—— 每次启动都断言「firstFrame 触发的 SDK 初始化发生在首帧渲染**之后**」（默认 100 次启动）。

### T0.5 —— **两段式**（逐次样本在测试进程内读不到）

`XCTApplicationLaunchMetric` 的逐次值**只在 result bundle 里**，而 result bundle 要等测试**跑完**
才存在 → **测试进程内读不到**（真机上连路径都不在设备上）。所以：

```bash
# ① 跑测试并留下 result bundle（这一趟的断言会因"样本数不足"而红，是预期的）
xcodebuild test -resultBundlePath /tmp/perf.xcresult \
    -only-testing:HostAppUITests/ColdStartLaunchTests/testColdStartLaunchPerformance ...

# ② 宿主机侧导出逐次样本（秒；xcresulttool 给的单位就是 s）
python3 harness/ios/extract_launch_samples.py \
    --result /tmp/perf.xcresult --out /tmp/ro-launch-samples.json

# ③ 把样本喂回去 → 这一趟写出 perf-ios.json
TEST_RUNNER_RO_XCRESULT_PATH=/tmp/ro-launch-samples.json \
TEST_RUNNER_RO_PERF_OUT=/tmp/perf-out \
xcodebuild test-without-building ... -only-testing:.../testColdStartLaunchPerformance
```

### T4.5 —— 策略服务端

宿主侧起一个按 `RemotePolicyCodec` 线格式吐策略的服务（**必须读同一份 plan.bin**，
否则客户端会因 `plan_id` / `static_hash` 不匹配而**整份拒绝**）：

```bash
python3 harness/ios/policy_server.py --plan harness/ios/HostApp/Resources/plan.bin
# 手机上的宿主 App 指过来（Mac 的局域网 IP）
export RO_POLICY_URL="http://192.168.x.x:8099/policy"
# 翻转急停 → 设备端应当在下一次轮询（≤60s）后不再初始化任何 SDK
curl -X POST http://127.0.0.1:8099/admin/kill-switch -d '{"on": true}'
```

## 两个**已知缺口**（不是我随手带过的，是真问题）

1. **Swift 宿主层没有「远程禁用 / kill-switch」的官方接线点**：`RoOrchestrator` / `HostExecutor`
   只有「同意门闩」，没有接收 `SdkDisableGate` 的入口。所以 `GatedRegistry.swift` 在
   `RoAdapterFactory` 这一步自己挡（闸门说禁用 → 不创建适配器 → 记 `adapter_not_found`）。
   语义与 `SdkDisableRegistry.isDisabled` 一致，但**接线位置是宿主侧的**。
2. **`plan_id` / `static_hash` 的字符串形态**：Kotlin 侧是 `readHex(bytes, 28, 16)`（小写、无破折号），
   Swift 侧 `LoadedPlan.planId` 是 `[UInt8]` —— 宿主要自己拼字符串。本目录按 Kotlin 的形态拼
   （`RoHost.startPolicyPolling`），两边一致。

## 桩适配器说明

`StubAdapter` 只响应宿主的显式调用（`initialize` / `onConsentGranted` / `onConsentDenied`），
不做任何业务判断 —— 与 `spec/adapter-interface.md` 一致。**真实 SDK 的那一半由 T3.3–T3.6 覆盖**
（要真实 SDK 二进制）。
