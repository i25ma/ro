# Unity 接入指南

> **本文件是 RO 的 Unity 客户接入指南。**
> 目标：**读完这一页就能接完**。接入耗时目标 ≤1 小时。
>
> - 适用版本：本文写的是 **RO v1 的目标形态**；本仓库当前版本是 **`0.1.1`**（见 §1.2）
> - 前置条件：能构建出 Android / iOS 包的 Unity 工程；已接入至少一个第三方 SDK
> - 耗时：约 30–60 分钟（其中**真机验证**另需一台设备）

> 非 Unity 的 Android / iOS 原生接入见 [`quickstart-5min.md`](quickstart-5min.md)。

---

## 0. 你将要做什么（30 秒）

1. 装 UPM 包 + **手动放原生胶水**（Unity 的原生插件目录不会自动生效）
2. 放一个 `orchestrator.yaml`，编译成 `plan.bin` 打进包
3. 注册你的 SDK 适配器（写几行 C#）
4. 把**同意结果**和**登录状态**喂进去
5. 触发源交给 RO
6. **删掉原来手写的 SDK init 调用**
7. 跑 `ro-cli bypass-scan` 确认没有残留

---

## 1. 装依赖

### 1.1 UPM 包

```json
// Packages/manifest.json
{
  "dependencies": {
    "com.ro.unity": "https://github.com/i25ma/ro.git?path=core/bindings/unity"
  }
}
```

### 1.2 原生胶水（**这一步 UPM 不会替你做**）

Unity 的原生插件目录必须是 `Assets/Plugins/`，所以要从包里复制出来：

| 平台 | 复制什么 | 还要做什么 |
|---|---|---|
| **Android** | `Plugins/Android/RoUnityBridge.java` → `Assets/Plugins/Android/` | 把 `ro-core-android.aar` 也放进 `Assets/Plugins/Android/`（✅ 随 tag 发布），**外加**一份 kotlin-stdlib 的 jar（版本**照 POM 走** —— 见下），并把同一次 Release 的 `ro-core-android-maven.zip` 下载下来（**POM 在它里面**） |
| **iOS** | `Plugins/iOS/RoUnityBridge.mm` → `Assets/Plugins/iOS/`<br>`Plugins/iOS/ro_core.h` → `Assets/Plugins/iOS/` | 把 `RoCoreC.xcframework` 加进 Xcode 工程（❌ **至今没产出**） |

> ⚠️ **Android 与 iOS 的状态不一样** —— 本仓库当前版本（`0.1.1`）：
>
> - ✅ **Android 端上 Core 的 AAR 已经产出**：随 tag 的 GitHub Release 附件
>   `ro-core-android.aar`（**匿名可拉**，与 `ro-cli` 同一套形状：附件 + `SHA256SUMS` + 签名）。
>   **同一次 Release 里还有 `ro-core-android-maven.zip`**（Maven 布局包 —— Unity 侧要靠它的
>   POM 才知道该放哪个版本的 kotlin-stdlib，见下）。
> - ❌ **iOS 的 `RoCoreC.xcframework` 至今没有任何流水线产出它** ——
>   那个作业需要 macOS runner，**跑过、但一次都没产出**
>   （2026-10-31 那批真跑全红；修好之后尚未在真 macOS runner 上验证过）。
>
> → 所以**今天 Unity 的 Android 原生层装得上**，**iOS 那一层还装不上**：
> 少了它，C# 侧会打日志「原生 Core 不可用」，编排器不会真正调度。

> ⚠️ **Unity 侧还要额外放一份 kotlin-stdlib 的 jar**（放在 `Assets/Plugins/Android/`）——
> Unity 工程**不带 Kotlin**，而 AAR 里**故意没有**打包 stdlib：
> 客户工程自己带 Kotlin 时，**手工放的那份**会与客户那份**重复定义** →
> AGP 报 `Duplicate class kotlin.jvm.internal.Intrinsics` → **客户构建直接失败**。
> 版本**必须与 POM 里声明的一致** —— **不要写死版本号**，照 POM 走；而且**只放一份**。
>
> **POM 在哪**（Unity 侧唯一的麻烦就在这儿）：那份 POM **只存在于 Maven 布局包**
> `ro-core-android-maven.zip` 里 —— 它是**同一次 Release 的另一个附件**，
> **AAR 里没有** POM。解压后的路径是
> `com/ro/core/ro-core-android/0.1.1/ro-core-android-0.1.1.pom`
> → 打开它，读 `kotlin-stdlib` 那个依赖的版本号，**照那个版本**去放 stdlib jar。
>
> （Gradle / Maven 工程没这个问题：POM 里声明了 `org.jetbrains.kotlin:kotlin-stdlib`，
> Gradle 会自动解析。Unity 没有依赖解析，所以要手工放。）
>
> ✅ **iOS 侧不需要任何 `.swift` 源文件**——Swift Core 的 C ABI（`ro_core_*`）
> 由 **预编译的 XCFramework** 直接导出。
> （旧版本这里有一层 Swift 薄壳，而 Unity 不保证编译 `Assets/Plugins/iOS/` 下的
> Swift 源文件；那层薄壳已经删掉了。）
> 细节见 [`core/bindings/unity/Plugins/README.md`](../../core/bindings/unity/Plugins/README.md)。

### 1.3 装 `ro-cli`（§2 编译 `plan.bin` 要用它）

`ro-cli` 是**单个静态二进制**，仓库根目录有两个在线安装器：

```bash
# macOS / Linux
curl -fsSL https://raw.githubusercontent.com/i25ma/ro/v0.1.1/install.sh | sh
```

```powershell
# Windows（PowerShell）
irm https://raw.githubusercontent.com/i25ma/ro/v0.1.1/install.ps1 | iex
```

装完验证：

```bash
ro-cli --version     # 0.1.1
ro-cli --help        # 9 个子命令
```

> 安装器会**校验 SHA-256**，对不上就失败（不装）；加 `--require-signature` 还会走
> cosign 离线验签。细节见 [`quickstart-5min.md`](quickstart-5min.md) §1.1。

---

## 2. 放一个 `orchestrator.yaml`

和原生接入 **完全一样**——RO 的编排计划与引擎无关：

```yaml
version: 1

budgets:
  coldStartP95Ms: 2000
  initBudgetMs: 350

consent:
  mode: cmp            # iOS=att / Android=cmp / 手动=manual
  timeoutMs: 800
  onTimeout: deny      # 安全默认：同意状态未知 → 拒绝追踪（不可改）
  onDeny: skip

sdks:
  - id: appsflyer
    trigger: consent          # 同意后才初始化
    requires: [consent]
    priority: 10
    timeoutMs: 200

  - id: max
    trigger: firstFrame       # 首帧后初始化
    requires: [consent]
    priority: 20
    timeoutMs: 300

  - id: onesignal
    trigger: firstFrame       # 推送不需要同意
    requires: []
    priority: 5

  - id: firebase_analytics
    trigger: idle             # 空闲时初始化，不抢启动
    requires: [consent]
    priority: 30
```

**三个维度各自独立**（别把它们混用）：

| 字段 | 回答的问题 | 取值 |
|---|---|---|
| `trigger` | **何时**可以执行（时间） | `consent` / `firstFrame` / `idle` / `manual` |
| `requires` | **必须先满足什么**（状态） | `consent` / `login` |
| `dependsOn` | **必须排在谁之后**（顺序） | 其它 SDK 的 `id` |

### 编译成 `plan.bin`

```bash
ro-cli validate orchestrator.yaml      # 先校验
ro-cli build orchestrator.yaml --out Assets/StreamingAssets/plan.bin
```

Unity 侧的查找顺序：`StreamingAssets/plan.bin` → `Resources/plan`。

> **YAML 不进包。** 只有编译后的 `plan.bin` 进包——客户端因此不需要 YAML/JSON 解析器。

---

## 3. 写适配器（每个 SDK 一个小类）

适配器只做一件事：**怎么初始化这个 SDK**。

```csharp
using RoUnity.Core;

public sealed class AppsFlyerAdapter : IRoAdapter
{
    public int SdkId => 0;                      // spec/sdk-enum.json
    public int AdapterId => 0;                  // spec/adapter-enum.json
    public bool RequiresMainThread => false;    // 主线程要求由你声明

    public void Init(int timeoutMs)
    {
        // 只调 SDK 的 init 入口。
        // ⚠️ 不得自行判断同意状态 —— 那是 RO 的门闩职责。
    }
}
```

| 字段 | 含义 |
|---|---|
| `SdkId` | 被编排的 SDK 编号（`spec/sdk-enum.json`） |
| `AdapterId` | 适配器编号（`spec/adapter-enum.json`），写进 `plan.bin` |
| `RequiresMainThread` | **必须**在主线程初始化时置 `true`；否则 RO 放到工作线程 |
| `Init(timeoutMs)` | 执行初始化；**抛异常是可以的**——RO 会捕获、隔离、上报，游戏不受影响 |

注册（**在任何时候都可以**，包括游戏启动前）：

```csharp
using RoUnity.Runtime;

RoUnityRuntime.RegisterAdapter(new AppsFlyerAdapter());
```

> **零反射**：适配器是显式注册的列表，所以「没用的 SDK 不会进包体」这件事是可验证的。

---

## 4. 喂同意与登录态

### 4.1 同意

```csharp
using RoUnity.Core;

// Android：你的 CMP / UMP 回调里：
RoUnityRuntime.Instance.Orchestrator.OnConsentChanged(RoAbi.ConsentStateGranted);
RoUnityRuntime.Instance.Orchestrator.OnConsentChanged(RoAbi.ConsentStateDenied);
```

> iOS 的 `ATTrackingManager.requestTrackingAuthorization` **无法被 hook**，
> 必须由你的代码调用，**结果**再喂给 RO。

### 4.2 登录态

```csharp
RoUnityRuntime.Instance.Orchestrator.OnLoginChanged(RoAbi.LoginStateLoggedIn);
RoUnityRuntime.Instance.Orchestrator.OnLoginChanged(RoAbi.LoginStateLoggedOut);
```

配 `requires: [login]` 的 SDK（例如支付 SDK、登录后才展示的广告位）会**等登录后才初始化**。

> RO **不携带任何用户标识**（不传 user_id，只传状态）。
>
> **登出也必须上报**——否则 `requires: [login]` 的 SDK 会在登出后仍保持已初始化。

### 4.3 请求同意（可选）

```csharp
RoUnityRuntime.Instance.Orchestrator.RequestConsent();
```

RO 不会自己弹窗；它调用你注入的钩子。

---

## 5. **删掉原来手写的 SDK init 调用**（必做）

这是整个接入里**唯一不能省**的一步。

```csharp
// ❌ 删掉这些
// AppsFlyerLib.getInstance().init(settings, listener);
// AppLovinSdk.initializeSdk(context);
// OneSignal.init(context, push);
// FirebaseAnalytics.Instance.Initialize();
```

**为什么必须删**：留着就等于**绕过了门闩**——初始化时机不受 `plan.bin` 编排、
耗时不进遥测、崩溃不被隔离、审核时也无法说明「哪些 SDK 在什么条件下初始化」。

**怎么确认删干净**（不需要真机）：

```bash
ro-cli bypass-scan --path path/to/your/unity/project
# 期望：0 findings
```

---

## 6. 触发源

| 触发源 | 谁来触发 | 你要做什么 |
|---|---|---|
| `consent` | RO | 不用管——第 4 步喂了同意结果就会触发 |
| `firstFrame` | RO | 不用管——首帧渲染完成后自动触发 |
| `idle` | RO | 不用管——默认 30 秒无操作算空闲；**在后台线程判定，不占主线程** |
| `manual` | **你** | 业务想立刻初始化某个 SDK 时：<br>`RoUnityRuntime.Instance.Orchestrator.OnManual()` |

> `manual` 也**必须走 RO**，不要自己去调 SDK 的 init——那还是绕过。

> **纯 Input System 工程**：RO 默认用 `Input.anyKeyDown` / `Input.touchCount` 检测玩家活动。
> 那类工程里请显式调用 `RoUnityRuntime.Instance.NotifyUserActivity()`。

---

## 7. 验证

### 7.1 不需要真机

```bash
ro-cli validate orchestrator.yaml                  # 配置合法
ro-cli build orchestrator.yaml --out plan.bin      # 编译成功（可重复，字节一致）
ro-cli bypass-scan --path path/to/your/unity/project   # 0 findings
```

再确认 `plan.bin` 真的进了包：解包 apk / .app，确认 `Assets/StreamingAssets/plan.bin` 存在。

编辑器里还可以用 `Tools ▸ RO ▸ 校验 plan.bin` 检查头部。

### 7.2 ⚠️ 需要真机

| # | 验证什么 | 怎么做 | 需要什么 |
|---|---|---|---|
| 1 | **原生桥真的通了** | 启动后看日志有 `[RO] RO 已装配: plan_id=...` | 真机 |
| 2 | **未同意时零追踪请求** | mitmproxy / Charles 抓包：未同意状态下，发往广告 / 归因域名的请求数 **= 0** | 真机 + 抓包环境 |
| 3 | **同意后正常初始化** | 同意后重跑，看归因回调 / 广告位 / 推送注册是否正常 | 真机 |
| 4 | **撤回同意热生效** | 设置里撤回同意 → 追踪类 SDK 立即停用，**无需重启** | 真机 |
| 5 | **登录后才初始化的 SDK** | 登录前后各抓一次包 / 看日志，确认登录前**未**初始化 | 真机 |
| 6 | **空闲触发器生效** | 静置 60 秒，确认 `trigger: idle` 的 SDK 被初始化，且游戏无异常 | 真机 |
| 7 | **崩溃隔离** | 注入一个必崩的假 SDK → 游戏不崩、该 SDK 被熔断 | 真机 |
| 8 | **冷启动没有变慢** | `ro-cli perf-gate --report <报告> --thresholds harness/android/thresholds.yaml` | 真机 + 设备农场 |

> 第 8 项的阈值（冷启动 p95 增量 ≤8ms / 包体 ≤120KB / ≤150KB）是**预算**，
> 不是承诺——实际数字以你自己设备上的测量报告为准。
> （Android 包体增量的一个**实测口径**见 [`quickstart-5min.md`](quickstart-5min.md) §1.2 —— **口径以 §1.2 为准**：那是**合成探针 App**（R8 裁剪后）的数字，不是真游戏的增量。）

---

## 8. 故障排查

| 症状 | 多半是 | 怎么查 |
|---|---|---|
| 日志说「已降级为「全部手动初始化」」 | `plan.bin` 缺失、版本不匹配、或 `static_hash` 对不上 | 确认 `plan.bin` 在包里；确认 core 与 plan 版本同源；编辑器里用 `Tools ▸ RO ▸ 校验 plan.bin` |
| 日志说「原生 Core 不可用」 | Android 缺 `ro-core-android.aar`（或缺 kotlin-stdlib 的 jar）；iOS 缺 XCFramework（现在 **不再** 与 Swift 薄壳有关） | 见 §1.2 |
| Android 构建报 `Duplicate class kotlin.jvm.internal.Intrinsics` | kotlin-stdlib **放了两份**（手工放的那份与客户工程里那份） | AAR **故意不含** stdlib；按 §1.2 放**与 POM 同版本**的那一份，且**只放一份** |
| ATT 弹窗出现时归因已经跑了 | **第 5 步没删干净** | `ro-cli bypass-scan` 看 findings |
| 某个 SDK 一直不初始化 | 它的 `trigger` 没到，或 `requires` 的条件没满足 | 看遥测事件 `ro.sdk.init.skipped` 的原因码；`consent` 条件**永远不会**因超时而放行 |
| 登录后才初始化的 SDK 不动 | 登录状态没喂进来 | 确认登出时也调用 `OnLoginChanged(RoAbi.LoginStateLoggedOut)` |
| 第一次启动正常，第二次就重复初始化 | 状态没持久化 / 被清 | `executed_mask` 由宿主持有，不要在每次启动重建 |
| 游戏偶发崩溃，日志里有 `JNI DETECTED ERROR` | 空闲后台线程没挂到 JVM 上 | 确认用的是本包提供的 `RoNativeThread`；不要自己另起线程调 JNI |
| 包体比预期大 | 引入了用不到的 adapter | 只保留实际用到的适配器 |

---

## 9. 你可能还想知道

| 想知道 | 看哪 |
|---|---|
| 完整的 API 参考 | [`core/bindings/unity/README.md`](../../core/bindings/unity/README.md) |
| 原生胶水怎么装、名字契约 | [`core/bindings/unity/Plugins/README.md`](../../core/bindings/unity/Plugins/README.md) |
| 「客户端形态」档案（登录 / 同意的几种来源） | [`docs/client-profiles.md`](../client-profiles.md) |
| 配置字段的完整定义与错误码 | [`spec/orchestrator.schema.json`](../../spec/orchestrator.schema.json)、`spec/plan-format.md` |
| `plan.bin` 的字节布局 | [`spec/plan-layout.md`](../../spec/plan-layout.md) |
| 端上 Core 的行为契约 | [`spec/core-abi.md`](../../spec/core-abi.md) |
| 遥测上报了什么（以及**没**上报什么） | [`spec/telemetry-spec.md`](../../spec/telemetry-spec.md) |
| 为什么是「编排」而不是「聚合」 | [`docs/adr/ADR-001.md`](../adr/ADR-001.md) |
| 我们**不做**什么（能力边界） | [`docs/adr/ADR-006.md`](../adr/ADR-006.md) |

> **一句话**：RO 决定你的 SDK **什么时候**初始化；你的 SDK 照旧做自己的事。
> 接完之后，你的手写 init 调用应该归零。
