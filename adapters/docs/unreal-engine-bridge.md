# Unity / Cocos 如何触达同一套适配器 API

> 📌 **文件名说明**：`unreal-engine-bridge.md` 是主计划沿用的历史命名，
> 内容实际覆盖的是 **Unity / Cocos** 两条桥接路径（RO v1 的目标引擎是 Unity + 原生 Android，
> Unreal 不在 Phase 1 范围内）。文件名暂不改动，以免与主计划里的引用脱节。
>
> **本文只描述「契约」，不实现绑定。**
> `ro/core/bindings/**` 由 core owner 负责；本文件的作用是把
> **适配器侧需要被满足的前提** 写清楚，避免两端各写各的。

---

## 1. 为什么要写这份契约

Unity（IL2CPP / Mono）和 Cocos（native / web）都不是「Android 应用」，
它们的宿主代码是 **C# / TypeScript**，不是 Kotlin。
但 RO 的调度语义必须 **两端一致**，否则同一个 `orchestrator.yaml`
在 Unity 和原生 Android 上会排出不同的顺序。

结论：**Core 与适配器都留在原生侧（Kotlin / Swift），
引擎侧只通过一个 **薄桥** 触达它。**

```
┌──────────────┐   JNI / ObjC    ┌──────────────────────┐
│ Unity (C#)   │ ──────────────▶ │ RO Core (Kotlin/Swift)│
│ Cocos (TS)   │ ──────────────▶ │  + Adapter (Kotlin)  │
└──────────────┘                 └──────────────────────┘
      │                                      │
      │ 只问「现在该做什么」                    │ 只管「怎么初始化这个 SDK」
      ▼                                      ▼
  动作序列（纯数据）                      第三方 SDK
```

**引擎侧不持有任何 SDK 逻辑**，因此：

- 未使用的 SDK 依然不进包体（适配器仍是独立 artifact）；
- 同意状态、登录态等门闩输入只有一份真源（在 Core 侧）。

---

## 2. 桥必须提供的契约

### 2.1 引擎侧 → 原生侧

| 能力 | 说明 |
|---|---|
| **送入编排方案** | 把 `plan.bin`（或等价字节流）交给原生侧。字节序、对齐、校验和以 spec 的 `plan.bin` 规范为准。 |
| **送入门闩状态** | `consent_state` / `login_state`（plan v2.1 引入的显式状态）。**引擎侧不做判断**，只把事实告诉原生侧。 |
| **拉取动作序列** | 引擎侧请求「下一步做什么」，原生侧返回 **纯数据** 的动作序列。 |
| **上报执行结果** | 每个 `ACTION_INIT_SDK` 的结果（ok / timeout / exception）回传给原生侧（或直接进遥测队列）。 |

### 2.2 原生侧 → 引擎侧

| 能力 | 说明 |
|---|---|
| **无** | **原生侧不需要回调引擎做任何业务判断。** |

> 🔒 **硬约束**：原生侧 **不得** 反过来问引擎「同不同意」。
> 那会把第二个门闩引入引擎侧，与 spec §5.1 第 1 条冲突。

### 2.3 触发时机

| 引擎时机 | 建议动作 |
|---|---|
| `RuntimeInitializeOnLoadMethod`（Unity） | 挂载桥、加载 `plan.bin`、首次拉取动作序列 |
| 首帧之后（`firstFrame` trigger） | 拉取并执行被排到这一档的动作 |
| 同意状态变化 | 送入新的 `consent_state`，再拉一次动作序列 |
| 登录态变化 | 送入新的 `login_state`，再拉一次动作序列 |

> `trigger` 的具体档位由 Core 决定；引擎侧 **只负责按时机调用**，
> **不决定** 「这个 SDK 该不该现在初始化」。

---

## 3. 适配器侧对桥的要求（这部分是本仓的责任）

1. **适配器 API 与平台无关**：`RoAdapter.init(context, timeoutMs)` 不感知引擎。
2. **`RoContext` 是抽象**：`appContext` 在 Android 上是 `android.content.Context`，
   在桥接场景下可以是一个包装对象——适配器 **只把它透传给 SDK**，
   不做类型判断（那是宿主的责任）。
3. **适配器不知道「谁在调用」**：Unity 宿主与原生 Android 宿主用的是 **同一批** 适配器类。
   因此适配器里 **不允许** 出现 `UnityPlayer`、`Cocos2dx` 之类的引擎符号。
4. **线程语义由宿主决定**：`requiresMainThread` 是适配器 **声明** 的需求，
   桥接宿主同样负责据此选线程（Unity → IL2CPP 下要小心 Unity 主线程限制）。
5. **异常必须能穿过桥**：适配器抛 `RoAdapterException`，
   宿主必须 **捕获并隔离**，不能让它冒泡到引擎层导致游戏崩溃。

---

## 4. 为什么 iOS 侧是 Swift 而不是 Kotlin

iOS 的桥是 **ObjC / Swift ↔ C#**（IL2CPP 生成 ObjC 导出），
因此 iOS 适配器用 Swift 实现（spec §3.2 的 `RoAdapter` 协议）。
本仓 `adapters/ro-adapter-*-ios/` 里的 Kotlin 类是 **契约锚点**：
它们固定 `sdk_id` / `adapter_id` / 入口符号与签名，
供 conformance 自动校验「Swift 侧必须实现同一个入口」。

---

## 5. 不在本文件范围内的事

| 事项 | 归属 |
|---|---|
| JNI / ObjC 导出的具体签名、线程模型、内存模型 | core owner（`ro/core/bindings/**`） |
| Core 的动作序列语义 | core owner |
| 适配器的 `init()` 实现 | **本仓** |
| 适配器的编号 / artifact / 初始化锚点 | **本仓**（与 `spec/adapter-enum.json` 一致） |

> 本仓与 bindings 之间的 **唯一契约** 就是上面第 2 节的四件事。
> 只要契约不变，适配器侧不需要为任何引擎做特殊处理。
