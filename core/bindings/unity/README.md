# RO Unity Adapter

> **RO（Runtime Orchestrator）的 Unity 绑定。**
> RO 决定「每个第三方 SDK 什么时候初始化」；本包负责在 Unity 里把这件事做掉：
> 读 `plan.bin`、按 trigger 触发、把 init 派发到主线程或工作线程、并把异常隔离掉。

- **对应主计划任务**：T3.1（`RuntimeInitializeOnLoadMethod` 挂载 + IL2CPP 桥（JNI / ObjC））
- **对应交付物**：`ro-unity`（UPM 包，见主计划 §2.4.1）
- **上游契约**：[`spec/core-abi.md`](../../../spec/core-abi.md) §2 / §4 / §5、
  [`spec/plan-layout.md`](../../../spec/plan-layout.md)、
  [`spec/adapter-interface.md`](../../../spec/adapter-interface.md)

---

## 1. 架构

```
┌──────────────────────────── Unity 侧（本包）────────────────────────────┐
│                                                                            │
│  RoUnityBootstrap   [RuntimeInitializeOnLoadMethod]                        │
│        │                                                                   │
│        ▼                                                                   │
│  RoUnityRuntime     读 plan.bin / 每帧排队列 / 首帧 / 空闲                   │
│        │                                                                   │
│        ▼                                                                   │
│  RoOrchestrator     **宿主执行层**（core-abi §5.2 的五条宿主义务）           │
│        │                                                                   │
│        ├── IRoCoreBridge  ──┬── Android: JNI  ──▶ RoUnityBridge.java       │
│        │                   └── iOS: P/Invoke ─▶ RoUnityBridge.mm            │
│        │                                    └──▶ ro_core_*（C ABI）        │
│        │                                        └──▶ Swift RoCore / PlanLoader│
│        │                                                                   │
│        ├── IRoAdapterFactory  ──▶ 客户注册的适配器（零反射）                  │
│        ├── IRoMainThreadDispatcher ──▶ 主线程 / 工作线程派发                  │
│        ├── IRoTelemetrySink    ──▶ ro.* 编排元数据（可选，**宿主出口**）       │
│        └── IRoTelemetryForwarder ─▶ 原生遥测门面（**转发编排事实**，默认关闭） │
└────────────────────────────────────────────────────────────────────────────┘
```

**关键分工**（别搞混）：

| 谁 | 做什么 |
|---|---|
| **RO Core**（native，Kotlin / Swift） | **决定**「这个 SDK 现在该不该初始化」——门闩、依赖、trigger |
| **RoOrchestrator**（本包，C#） | **执行**动作：置 trigger 位、维护掩码、切线程、超时、异常隔离、预算 |
| **适配器**（客户提供） | 只做「怎么初始化这个 SDK」 |
| **原生遥测门面**（Kotlin / Swift） | **产出规范格式事件**（`session_id` / `seq` / 双时钟 / `event_id`）——见 §4.6 |

> Core 的调度算法 **没有** 在 C# 里重写一份——那会变成第二份行为定义，
> 与「三端逐字节一致」的纪律冲突。C# 侧只做 **宿主** 该做的事
> （`core-abi.md` §5.2 明确列了这些是宿主的职责）。
>
> **遥测也一样**：C# 侧 **不** 拼规范格式事件，
> 只把 **编排事实**（"某个 SDK 开始初始化了"）转发给原生侧（§4.6）。

---

## 2. 目录

| 路径 | 内容 | 依赖 UnityEngine？ |
|---|---|---|
| `Runtime/Core/` | 纯逻辑：ABI 常量、状态、宿主执行层、空闲观察器、来源接口 | ❌ **不依赖**（`noEngineReferences: true`） |
| `Runtime/Interop/` | 原生桥：JNI / P/Invoke / 名字表 / 线程准备 | ✅ |
| `Runtime/*.cs` | Unity 宿主：bootstrap、运行时、调度器、计划定位器 | ✅ |
| `Plugins/` | 原生胶水（Java / ObjC++ / C 头） | —— |
| `Editor/` | 编辑器菜单（打包前校验 `plan.bin`） | ✅ 仅编辑器 |
| `Tests/` | EditMode / PlayMode 测试 | ✅ 仅编辑器 |
| `ci/` | CI 片段 + 最小测试工程 | —— |
| `tools/` | 静态一致性检查（不需要 Unity） | —— |

---

## 3. 安装

### 3.1 UPM

```json
// Packages/manifest.json
{
  "dependencies": {
    "com.ro.unity": "https://github.com/i25ma/ro.git?path=core/bindings/unity"
  },
  "testables": ["com.ro.unity"]
}
```

### 3.2 原生胶水

**这一步 UPM 不会替你做**（Unity 的原生插件目录必须是 `Assets/Plugins/`）：

| 平台 | 要做的事 |
|---|---|
| Android | ① `Plugins/Android/RoUnityBridge.java` → `Assets/Plugins/Android/`；② 把 `ro-core-android.aar`（✅ 随 tag 发布的 Release 附件）也放进 `Assets/Plugins/Android/`；③ **额外放一份 kotlin-stdlib 的 jar**（版本**照 POM 走** —— POM 在 `ro-core-android-maven.zip` 里，见下方说明）；④ 把同一次 Release 的 `ro-core-android-maven.zip` 也下载下来（③ 的版本要从它的 POM 里读，**不用**放进工程） |
| iOS | ① `Plugins/iOS/RoUnityBridge.mm` → `Assets/Plugins/iOS/`；② `Plugins/iOS/ro_core.h` → `Assets/Plugins/iOS/`；③ 把 `RoCoreC.xcframework` 加进 Xcode 工程（❌ **至今没产出**） |

> ⚠️ **Android 与 iOS 的状态不一样**（本仓当前版本 `0.1.1`）：
>
> - ✅ **Android 端上 Core 的 AAR 已经产出** —— 随 tag 的 GitHub Release 附件
>   `ro-core-android.aar`（**匿名可拉**，与 `ro-cli` 同一套形状：附件 + `SHA256SUMS` + 签名）。
>   它**故意不含** kotlin-stdlib（**Unity 没有依赖解析**）→ Unity 侧要额外放
>   **与 POM 同版本**的 stdlib jar。
>   **POM 在哪**：那份 POM **只存在于 Maven 布局包** `ro-core-android-maven.zip` 里
>   （**同一次 Release 的另一个附件**；**AAR 里没有 POM**）——
>   解压后的路径是 `com/ro/core/ro-core-android/0.1.1/ro-core-android-0.1.1.pom`
>   → 读里面 `kotlin-stdlib` 的那个版本，**别写死版本号**（Kotlin 一升级就会过期）。
>   ⚠️ **只放一份**：客户工程自己带 Kotlin 时，多放的那份会与客户那份**重复定义**
>   → AGP 报 `Duplicate class kotlin.jvm.internal.Intrinsics` → **客户构建直接失败**。
> - ❌ **iOS 的 `RoCoreC.xcframework` 至今没有任何流水线产出它** —— 那个作业需要 macOS runner，
>   **跑过、但一次都没产出**（2026-10-31 那批真跑全红；修好之后尚未在真 macOS runner 上验证过）。
>
> → 少了这两个件，C# 侧会打日志「原生 Core 不可用」。

> ✅ **iOS 侧不再需要任何 `.swift` 源文件**——Swift Core 的 C ABI
> （`ro_core_*`）由 `core/swift` 的 `RoCoreC` target 用 `@_cdecl` 导出，
> 规范见 [`spec/c-abi.md`](../../../spec/c-abi.md)。

细节见 [`Plugins/README.md`](Plugins/README.md)。

---

## 4. 怎么用

### 4.1 放 `plan.bin`

```bash
ro-cli validate orchestrator.yaml
ro-cli build orchestrator.yaml --out Assets/StreamingAssets/plan.bin
```

放 `StreamingAssets/`（推荐）或 `Resources/`（兜底，资源名 `plan`）。

> Android 的 `StreamingAssets` 在 APK 内部，**不能** 用 `File.ReadAllBytes` 读——
> 本包用 `UnityWebRequest` 处理。这也是为什么装配是 **异步** 的。

### 4.2 注册适配器

```csharp
using RoUnity.Core;
using RoUnity.Runtime;

// 在任何时候都可以注册（静态注册会等到宿主建好再并入注册表）。
RoUnityRuntime.RegisterAdapter(new MyAppsFlyerAdapter());
```

适配器实现 `IRoAdapter`：

```csharp
public sealed class MyAppsFlyerAdapter : IRoAdapter
{
    public int SdkId => 0;          // spec/sdk-enum.json
    public int AdapterId => 0;      // spec/adapter-enum.json
    public bool RequiresMainThread => false;

    public void Init(int timeoutMs)
    {
        // 只调 SDK 的 init 入口。
        // ⚠️ 不得自行判断同意状态 —— 那是 RO 的门闩职责（adapter-interface.md §5.1）。
    }
}
```

### 4.3 喂同意与登录态

```csharp
using RoUnity.Core;

// 同意（iOS ATT / Android CMP / 手动开关，结果都走这里）
RoUnityRuntime.Instance.Orchestrator.OnConsentChanged(RoAbi.ConsentStateGranted);
RoUnityRuntime.Instance.Orchestrator.OnConsentChanged(RoAbi.ConsentStateDenied);

// 登录态
RoUnityRuntime.Instance.Orchestrator.OnLoginChanged(RoAbi.LoginStateLoggedIn);
RoUnityRuntime.Instance.Orchestrator.OnLoginChanged(RoAbi.LoginStateLoggedOut);
```

> **登出也必须上报**——否则 `requires: [login]` 的 SDK 在登出后仍保持已初始化。
>
> RO **不携带任何用户标识**：回调只传一个三值状态，不传 user_id / token / PII。

### 4.4 手动触发

```csharp
RoUnityRuntime.Instance.Orchestrator.OnManual();
```

> `manual` 也 **必须** 走 RO，不要自己去调 SDK 的 init——那等于绕过门闩。

### 4.5 删掉手写的 init 调用

**这一步不能省。** 留着原来手写的 SDK init 调用，等于绕过了门闩：
初始化时机不受 `plan.bin` 编排、耗时不进遥测、崩溃不被隔离。

```bash
ro-cli bypass-scan --path path/to/your/unity/project   # 期望：0 findings
```

### 4.6 遥测（**默认关闭**，宿主显式开启）

**不调用本节的方法 = 没有任何遥测**：编排照常跑，**一条事件都不产生**。
本包 **没有** 默认端点，也 **绝不** 隐式上报。

```csharp
using System.Collections.Generic;
using UnityEngine;
using RoUnity.Core;
using RoUnity.Runtime;

// 宿主启动时（拿到 plan.bin 之后）显式开启：
bool on = RoUnityRuntime.Instance.EnableTelemetry(new RoTelemetryOptions
{
    Endpoint    = "https://collector.example.com/v1/ro/events", // 必填
    Platform    = "android",                                      // 必填
    AppVersion  = Application.version,                            // 必填
    ColdStart   = true,                                           // 可选：不填 → 该字段不存在
    DeviceClass = "mid",                                         // 可选：不填 → 该字段不存在
    SdkVersions = new Dictionary<int, string> { [0] = "6.9.0" },  // 可选：查不到 → 不上报
});

// 应用退出 / 场景切换前：
RoUnityRuntime.Instance.EndTelemetrySession();   // 发 ro.session.end

// 周期性地冲一次队列（P1 的「攒够 5 条 **或** 10 秒」里的「10 秒」那条）：
RoUnityRuntime.Instance.FlushTelemetry();
```

**链路是四层的**：

```
C# RoOrchestrator ─▶ IRoTelemetryForwarder ─▶ RoUnityBridge.java (JNI)
                                                  │
                                                  ▼
                                Kotlin RoUnityTelemetry（门面）
                                └▶ TelemetryClient ─▶ **规范格式事件**
```

| 层 | 干什么 |
|---|---|
| C# `RoOrchestrator` | 只产生 **编排事实**（"某个 SDK 开始初始化了"） |
| C# `IRoTelemetryForwarder` | 转发的 **通道**（默认关闭 → 空操作） |
| Java `RoUnityBridge` | JNI 转发（一层不多不少） |
| Kotlin `RoUnityTelemetry` | 用现成的 `TelemetryClient` 产出 **规范格式事件** |

> **为什么不扩 `IRoTelemetrySink`**：它是 **宿主出口**（把编排结果告诉宿主），
> 回调签名里 **没有** `session_id` / `seq` / `t_mono` / `t_wall` / `event_id` / `event_type`
> —— **拼不出** 一条规范格式事件；而给它加方法是 **破坏性变更**
> （所有已接入的宿主都得改）。本包的做法是 **新增** `IRoTelemetryForwarder`，
> `IRoTelemetrySink` **一个方法都没加**。
>
> **为什么不在 C# 侧重写一份**：两套实现必然漂移，而「逐事件携带者」这种合同
> 一旦漂移 **没人会发现**。规范格式事件 **只在原生侧** 产出。

**关闭时零成本**：没开启时，转发出口的每个方法都是空操作
（不分配、不序列化、不跨 JNI 边界）。

⚠️ **两个已知的口径缺口**（先说清楚，别在看板上误读）：
>
> **2026-11-05 起 iOS 与 Android 同口径** —— iOS 的遥测链路已接通（`ro_core_telemetry_*`），下面两条对 **两个平台同样成立**（它们源于 C# 宿主读不到 plan.bin 的动态段，与平台无关）。

| 缺口 | 影响 |
|---|---|
| **`priority` 只能报 0** | `priority` 在 plan.bin 的 **动态段**里，而 Unity 的 C# 宿主层 **只读静态段的 6 个 int** → 拿不到真实值。它是 `ro.sdk.init.begin` 的 **必填字段**（缺了整条事件被拒收），因此报 **0**（合法取值 0–999）。**服务端不能把这个 0 读成「优先级 0」** |
| **`deferred_count` 可能偏高** | 规范口径是「**从未被调度的 enabled** SDK 个数」，而 C# 侧同样 **读不到 `enabled`** → 被配置关掉的 SDK 会被算进去 |

**不落盘**：门面 **不写磁盘**（JNI 通道不该传文件系统路径）→ 进程被系统杀死时，
队列里未发的事件会丢。这会由 `ro.session.end` 的 `partial` 字段 **如实标出**。

---

## 5. 触发源

| 触发源 | 谁来触发 | 说明 |
|---|---|---|
| `consent` | 客户 | 喂了同意结果就会触发（`OnConsentChanged`） |
| `firstFrame` | 本包 | `WaitForEndOfFrame`（所有相机渲染完之后） |
| `idle` | 本包 | **后台线程**判定，不占主线程；默认 30 秒无操作算空闲 |
| `manual` | 客户 | `OnManual()` |

> `idle` 的后台线程 **绝不** 调用 Unity API（静态检查强制，见 `tools/`）。
> 玩家活动由主线程检测并喂进去（`Input.anyKeyDown` / `Input.touchCount`）；
> 纯 Input System 工程里请显式调用 `RoUnityRuntime.Instance.NotifyUserActivity()`。

---

## 6. 已知缺口（**必须知道**）

| # | 缺口 | 影响 | 谁来解 |
|---|---|---|---|
| 1 | ~~**Swift Core 没有导出任何 C / ObjC ABI**~~ | ✅ **已修**：`core/swift` 的 `RoCoreC` target 用 `@_cdecl` 导出 `ro_core_*`（[`spec/c-abi.md`](../../../spec/c-abi.md)）。Unity 工程只需 `RoUnityBridge.mm` + `ro_core.h` + 预编译 XCFramework，**不再有任何 `.swift`** | —— |
| 2 | **`.NET` 无法安全地强杀托管线程** | init 超时只做 **记账**，线程会继续跑完（守护线程） | 与 Kotlin 侧的限制同源；需要真中断要由适配器自己保证 |
| 3 | **本包不含任何第三方 SDK 的适配器** | 客户要自己写适配器 —— 仓里**有**适配器模块（4 个 SDK × 2 个平台 + Crashlytics-Android；**清单与数量以** [`adapters/README.md`](../../../adapters/README.md) **为准**），但**没发布成 AAR / XCFramework**，本包也不带它们 | 主计划 T3.3–T3.6 |
| 4 | **IL2CPP / PlayMode 后端在本环境跑不了** | 本机装了 Unity 6000.6.7f1，但**没装 IL2CPP 模块**（`PlaybackEngines` 只有 WebGL 与 windowsstandalonesupport） | 有 Unity licence 的 CI（`.github/workflows/unity-tests.yml`） |

| 5 | **iOS 的 Unity 遥测未经真机验证** | **链路已接通**（2026-11-05：C ABI 追加 `ro_core_telemetry_*`，`RO_CORE_ABI_VERSION` 4 → 5）。**静态对账 + 变异自检 + 本机真编译**都有证据；但 **真机 / XCFramework 那条路** 仍缺 —— `ro-core-ios` XCFramework **至今没有任何流水线产出它**（见 `spec/c-abi.md` §10） | 要先有 XCFramework 打包链路（与 T8.1 同一条线）+ macOS runner 上的真机验证 |
| 6 | **C# 侧读不到 plan.bin 动态段** | `priority` 只能报 **0**；`deferred_count` 可能 **偏高**（见 §4.6） | plan.bin 动态段的 C# 解码器（本轮 **不写** —— 那是另一个缺口） |
| 7 | **Unity 侧遥测不落盘** | 进程被杀 → 未发事件丢失（由 `ro.session.end` 的 `partial` 如实标出） | 要跨 JNI 传文件系统路径（**不建议**） |

---

## 7. 本环境 **验证不了** 的部分

> 下面这些是 **真实存在的缺口**，不是免责声明式的客套。
> ✅ **2026-10-30 更新**：本机的 C# **已经过真编译器**（Unity 6000.6.7f1，
> EditMode **26/26 全绿**）——见 [`core/bindings/unity-ci/README.md`](../unity-ci/README.md) §4.3。
> 下面第 1 / 2 条已闭合，其余仍然成立。

| # | 未验证的东西 | 怎么验（需要什么） |
|---|---|---|
| 1 | ~~**C# 能编译**~~ | ✅ **已闭合**（2026-10-30）：本机 Unity 6000.6.7f1 真编译通过 |
| 2 | ~~**纯逻辑单测通过**~~ | ✅ **已闭合**（2026-10-30）：EditMode 26/26 通过 |
| 3 | **Unity 2021.3 / 2022.3 / 6000 都能编译运行** | `.github/workflows/unity-tests.yml`（需 Unity licence）；本机只验过 6000 |
| 4 | **Mono / IL2CPP 两种后端都通过** | 同上 |
| 5 | **Android JNI 通路真的通** | 出包安装，看 `[RO] RO 已装配: plan_id=...` |
| 6 | **iOS P/Invoke 通路真的通** | 同上（macOS + Xcode） |
| 7 | **空闲线程在真机上不崩** | 静置 60 秒，观察日志 |
| 8 | **Kotlin / Swift Core 的 API 名字与胶水一致** | **Android 侧**：**名字与参数个数**已机器化（`tools/check_unity_conformance.py` 把 C# 名字表 ↔ Java 方法逐条比，`tools/check_unity_telemetry.py` 再把遥测那四层对一遍）；**仍需人工核对的是「Java 桥 → Kotlin Core API」的调用形状**（方法签名与参数语义）—— C# 名字表在 `Runtime/Interop/RoNativeNames.Android.cs`，Java 桥在 `Plugins/Android/RoUnityBridge.java`，Kotlin 源码在 `core/kotlin/src/main/kotlin/com/ro/core/`（宿主层 `com/ro/core/host/`，Java 桥 `import` 的 `com.ro.core.*` 就在那儿）；**iOS 侧已机器化**：`scripts/check-c-abi.sh` 把 Swift 导出 ↔ C 头 ↔ Unity 头 ↔ `.mm` 转发 **四方对账** |
| 9 | **`.mm` 与 `ro_core.h` 能被 Xcode 编译** | macOS + Xcode 出包；本机没有 Xcode |
| 10 | **遥测链路在 Unity 侧真的跑通** | 出包安装，看日志（`[RO] 遥测已装上` 一类）；**C# 侧已编译、已单测**，但真机链路仍未验 |
| 11 | **JNI 那 11 个 `telemetry*` 方法真的对得上** | 已 **机器化**：`scripts/check-unity-telemetry.sh` 做 **四层逐方法对账**（C# ↔ Java ↔ Kotlin ↔ Swift）；但 **Java 本身也没在本机编译过** |
| 12 | **Unity 传过去的值能拼出合规事件** | 原生门面侧有 **本机单测**（Kotlin / Swift 全绿）；**Unity 调用点传什么值** 没验过（`priority = 0` / `deferred_count` 偏高，见 §4.6） |

### 已经跑过的检查

```bash
cd core/bindings/unity
python tools/check_unity_conformance.py --verbose   # 26 项检查，402 条断言
python tools/selftest_conformance.py                # 42 个用例全部被抓住
python tools/check_unity_telemetry.py --verbose     # 5 项检查，126 条断言（四层对账）
python tools/selftest_telemetry.py                  # 11 个用例全部被抓住

cd ../../..
bash scripts/check-unity-telemetry.sh               # 四层对账 + 检查器自检（run-all.sh 里的 check-unity-telemetry.sh 那一项）
bash scripts/check-c-abi.sh                         # C ABI 四方对账（Swift ↔ 头 ↔ 头 ↔ .mm）
```

> ⚠️ **为什么只写脚本名、不写「第几项」**：门禁清单每加一项，后面全部**平移** ——
> 写死的序号必然漂，**脚本名不会漂**。

---

## 8. 许可

Apache-2.0（与本仓一致）。
