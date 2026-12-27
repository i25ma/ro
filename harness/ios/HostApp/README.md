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
  track_server.py               宿主机侧：追踪请求计数服务端（T2.5 抓包那一半）
  run-acceptance.sh             一条命令跑完全部验收（见下面「怎么跑」）
  HostApp/
    project.yml            xcodegen 规格（.xcodeproj 是生成物，别手改）
    orchestrator.yaml      这份 App 用的编排计划（iOS 那一列适配器）
    Resources/plan.bin     由 orchestrator.yaml 编译而来（构建产物，不入库）
    Sources/               AppDelegate / RootViewController / RoHost / StubAdapters /
                           GatedRegistry / DisplayLinkHook / ConsentBridge / TraceLog
    UITests/
      RoAcceptanceTests.swift  T2.1 / T2.5 / T1.7 / T4.5 的应用侧断言
```

## 怎么跑（一条命令）

```bash
# 模拟器（冒烟口径）
DEVELOPER_DIR=/Applications/Xcode-26.3.0.app/Contents/Developer \
  bash harness/ios/run-acceptance.sh

# 真机（门禁口径）
bash harness/ios/run-acceptance.sh --device <UDID>
```

脚本把下面这一整条链固化成**一个入口 + 一张结论表**：

| 步骤 | 做什么 |
|---|---|
| 前置检查 | `xcodebuild` 能不能跑（`xcode-select` 指向 CommandLineTools 时会给出 `DEVELOPER_DIR` 提示）、`xcodegen`、`python3` |
| `plan.bin` | 缺失或比 `orchestrator.yaml` 旧就重编（宿主与策略服务端**必须同一份**） |
| Xcode 工程 | `xcodegen generate`（`.xcodeproj` 是生成物，不入库） |
| 策略服务端 | 起 `policy_server.py`；真机用 Mac 的局域网 IP，模拟器用 `127.0.0.1` |
| 编译 | `xcodebuild build-for-testing`（**一次**），后面都 `test-without-building` |
| T2.1 / T2.5 | 授权前不初始化、未同意时零请求（应用侧） |
| T1.7 | firstFrame 触发在首帧渲染之后（默认 100 次启动） |
| T4.5 | 远程禁用 / kill-switch 生效 |
| T0.5 | 两段式：先跑出 result bundle → 导出逐次样本 → 喂回再跑 → 写 `perf-ios.json` → `ro-cli perf-gate` 判定 |

> **为什么要有这个脚本**：原先是**六步手工流程**，每一步都可能因为「忘了某一步」
> 而得到一个**看起来像结论、其实不是结论**的结果 ——
> 最典型：忘了 `TEST_RUNNER_` 前缀 → 样本读不到 → 门禁「跳过」而不是「通过」。

## 怎么构建（单独做某一步时）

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

### T2.1 / T2.5（应用侧 + 抓包那一半）

`RoAcceptanceTests.testConsentGatedSdksAreNotInitializedBeforeAuthorization`
—— 授权前，同意门闩的 SDK 一个都不许初始化、一次追踪请求都不许发出。

**抓包那一半**（T2.5 的另一半）由**追踪请求计数服务端**（`harness/ios/track_server.py`）提供：

| 阶段 | 判据 | 取证 |
|---|---|---|
| 未同意 | 服务端收到 **0** 个请求 | `GET /__count` → 0 |
| 同意之后 | 服务端收到 **≥1** 个请求 | `GET /__count` → 2 |

> ⚠️ **第二阶段是对照组，不能省**：只断言「0 个」的话，
> **抓包压根没接上**也会得到同样的结论 → 空转。
> 所以必须同时证明「同意之后确实有请求打进来」。
>
> ⚠️ **为什么用接收端计数，而不是 mitmproxy / Charles**：
> 代理会**改写流量**（解密证书、请求头）→ 看到的未必是端上真的发的东西；
> 而本服务数的是「真的有一个请求打到这里」。
> 对「零请求」这个判据来说，**接收端的计数比旁路抓包更直接**。
> （真机上要抓**真实 SDK** 的流量时，仍需 mitmproxy/Charles —— 那一半仍缺。）

桩适配器在初始化时把请求发到 `RO_TRACK_URL`（服务端地址），
所以「同意后有没有请求」这件事**由服务端说了算**，不由 App 自说自话。

### T1.7

`testFirstFrameTriggeredInitHappensAfterFirstFrameRendered`
—— 每次启动都断言「firstFrame 触发的 SDK 初始化发生在首帧渲染**之后**」（默认 100 次启动）。

### T0.5 —— **两段式**（逐次样本在测试进程内读不到）

`XCTApplicationLaunchMetric` 的逐次值**只在 result bundle 里**，而 result bundle 要等测试**跑完**
才存在 → **测试进程内读不到**（真机上连路径都不在设备上）。所以：

```bash
# ① 跑测试并留下 result bundle（这一趟**只测量**，必须**通过**）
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

> ⚠️ **第一趟必须「通过」，不能「失败」** ——
> XCTest 会把**失败**用例的逐次测量**丢掉**（2026-12-27 本机实测：
> 失败 → result bundle 里 **0** 条 metric；通过 → **30** 条）。
> 旧实现是靠 `PerfReportWriter` 里那个 `precondition(!samples.isEmpty)`
> **把测试进程带崩**才把样本传下去的 —— 那是**意外**，不是设计，
> 而且每次都在 `~/Library/Logs/DiagnosticReports/` 留下一份 .ips 崩溃报告。
> 现在第一趟改成「**只测量 + 通过**」，于是**崩溃会被脚本直接判红** ✓。
>
> ⚠️ 顺带一个口径细节：XCTest 的 `measure` 闭包会**多跑一次**（热身），
> 所以闭包执行 31 次、而**记进 metric 的是 30 条**。

### T4.5 —— 远程禁用 / kill-switch

端上断言：`RoAcceptanceTests.testKillSwitchStopsSdkInitialization`。

顺序是「**先等策略生效、再开同意**」：

1. 等第一次 `policy_applied`（策略管道通了）；
2. 翻转服务端急停 → 等到 `policy_applied killSwitch=true gateKillSwitch=true`（判据 ≤60s）；
3. **同意回升** → 本该由 appsflyer 接手的那一轮初始化**必须被闸门挡下来**：
   轨迹里要出现 `gate_blocked sdk=0`，且**不能**有 `adapter_init`。

> ⚠️ **为什么断言不能只有「没有 `adapter_init`」**：那会**空转** ——
> 「压根没触发初始化」也会同样通过。所以同时断言 `gate_blocked`：
> 它证明 SDK **确实被尝试创建了**、是**被闸门挡下来的**。
>
> ⚠️ **为什么必须先开策略再开同意**：Core 的判定是「**幂等** + trigger 闩锁」——
> SDK 一旦执行过或跳过，本会话内就不再产出动作。反过来（先开同意、后翻急停）
> 那一轮初始化会成功 → 测到的就是「同意门闩」而不是「远程禁用」。

宿主的闸门状态记在轨迹里（`policy_applied` 的 detail）：

```
policy_applied  killSwitch=true overrides=0 gateKillSwitch=true disabled=4/4
```

`disabled=N/M` 里的 N 是「`isDisabled` 判定为禁用的 SDK 个数」——
急停打开时它等于 M（全部），因为 `isDisabled` 在 kill-switch 打开时对**任何** sdkId 都返回 true。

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

## 三个**已知缺口**（不是我随手带过的，是真问题）

1. **Swift 宿主层没有「远程禁用 / kill-switch」的官方接线点**：`RoOrchestrator` / `HostExecutor`
   只有「同意门闩」，没有接收 `SdkDisableGate` 的入口。所以 `GatedRegistry.swift` 在
   `RoAdapterFactory` 这一步自己挡（闸门说禁用 → 不创建适配器 → 记 `adapter_not_found`）。
   语义与 `SdkDisableRegistry.isDisabled` 一致，但**接线位置是宿主侧的**。
2. **`plan_id` / `static_hash` 的字符串形态**：Kotlin 侧是 `readHex(bytes, 28, 16)`（小写、无破折号），
   Swift 侧 `LoadedPlan.planId` 是 `[UInt8]` —— 宿主要自己拼字符串。本目录按 Kotlin 的形态拼
   （`RoHost.startPolicyPolling`），两边一致。
3. **UI 刷新会让 XCUITest 的快照活锁（2026-12-27 实测）**：`RootViewController` 原本每 0.5 秒
   把同一段轨迹文本 `set` 回控件 → 控件的无障碍快照每次都算「变了」→ 正在取的快照作废 →
   重取 → 又作废。症状是 UI 测试卡在「找某个按钮」这一步，直到 XCUITest 自己的
   **15 分钟**超时才继续（实测同一用例：偶发卡 906 秒，另两次 16 秒就过）。
   修法有两半：**界面只在内容真的变了时才重贴**（`RootViewController.refresh`），
   以及**测试侧缓存轨迹元素**（`RoAcceptanceTests.traceView`）——
   每次 `app.textViews["ro.trace"]` 都是一次无障碍查询，等待循环里密到一定程度会把快照队列打满。
   修完连跑 3 轮：**21s / 21s / 23s**，不再复现。

## 桩适配器说明

`StubAdapter` 只响应宿主的显式调用（`initialize` / `onConsentGranted` / `onConsentDenied`），
不做任何业务判断 —— 与 `spec/adapter-interface.md` 一致。**真实 SDK 的那一半由 T3.3–T3.6 覆盖**
（要真实 SDK 二进制）。
