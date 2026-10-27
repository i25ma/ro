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
│        └── IRoTelemetrySink    ──▶ ro.* 编排元数据（可选）                    │
└────────────────────────────────────────────────────────────────────────────┘
```

**关键分工**（别搞混）：

| 谁 | 做什么 |
|---|---|
| **RO Core**（native，Kotlin / Swift） | **决定**「这个 SDK 现在该不该初始化」——门闩、依赖、trigger |
| **RoOrchestrator**（本包，C#） | **执行**动作：置 trigger 位、维护掩码、切线程、超时、异常隔离、预算 |
| **适配器**（客户提供） | 只做「怎么初始化这个 SDK」 |

> Core 的调度算法 **没有** 在 C# 里重写一份——那会变成第二份行为定义，
> 与「三端逐字节一致」的纪律冲突。C# 侧只做 **宿主** 该做的事
> （`core-abi.md` §5.2 明确列了这些是宿主的职责）。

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
    "com.ro.unity": "https://github.com/<org>/ro.git?path=core/bindings/unity"
  },
  "testables": ["com.ro.unity"]
}
```

### 3.2 原生胶水

**这一步 UPM 不会替你做**（Unity 的原生插件目录必须是 `Assets/Plugins/`）：

| 平台 | 要做的事 |
|---|---|
| Android | ① `Plugins/Android/RoUnityBridge.java` → `Assets/Plugins/Android/`；② 把 `ro-core` 的 AAR 也放进 `Assets/Plugins/Android/` |
| iOS | ① `Plugins/iOS/RoUnityBridge.mm` → `Assets/Plugins/iOS/`；② `Plugins/iOS/ro_core.h` → `Assets/Plugins/iOS/`；③ 把 `ro-core-ios` 的 XCFramework 加进 Xcode 工程 |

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
ro-cli bypass-scan path/to/your/unity/project   # 期望：0 findings
```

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
| 3 | **本包不含四个第三方 SDK 的适配器** | 客户要自己写适配器，或用后续的适配器包 | 主计划 T3.3–T3.6 |
| 4 | **Unity Editor 测试在本环境跑不了** | 见下节 | 有 Unity licence 的 CI |

---

## 7. 本环境 **验证不了** 的部分

> 下面这些是 **真实存在的缺口**，不是免责声明式的客套。
> 本包的 C# **没有经过任何编译器**——本机没有 Unity、没有 .NET SDK、没有 Mono。

| # | 未验证的东西 | 怎么验（需要什么） |
|---|---|---|
| 1 | **C# 能编译** | 有 Unity 的机器上打开工程；或 `dotnet build` 纯逻辑部分 |
| 2 | **纯逻辑单测通过** | `dotnet test`（见 [`Tests/README.md`](Tests/README.md)）或 Unity Test Runner |
| 3 | **Unity 2021.3 / 2022.3 / 6000 都能编译运行** | `ci/unity-tests.yml`（需 Unity licence） |
| 4 | **Mono / IL2CPP 两种后端都通过** | 同上 |
| 5 | **Android JNI 通路真的通** | 出包安装，看 `[RO] RO 已装配: plan_id=...` |
| 6 | **iOS P/Invoke 通路真的通** | 同上（macOS + Xcode） |
| 7 | **空闲线程在真机上不崩** | 静置 60 秒，观察日志 |
| 8 | **Kotlin / Swift Core 的 API 名字与胶水一致** | Android 侧仍需人工核对（见 `Plugins/Android/RoUnityBridge.java` 顶部注释里引用的具体源文件位置）；**iOS 侧已机器化**：`scripts/check-c-abi.sh` 把 Swift 导出 ↔ C 头 ↔ Unity 头 ↔ `.mm` 转发 **四方对账** |
| 9 | **`.mm` 与 `ro_core.h` 能被 Xcode 编译** | macOS + Xcode 出包；本机没有 Xcode |

### 已经跑过的检查

```bash
cd core/bindings/unity
python tools/check_unity_conformance.py --verbose   # 13 项检查，170 条断言
python tools/selftest_conformance.py                # 13 个用例全部被抓住

cd ../../..
bash scripts/check-c-abi.sh                         # C ABI 四方对账（Swift ↔ 头 ↔ 头 ↔ .mm）
```

---

## 8. 许可

Apache-2.0（与本仓一致）。
