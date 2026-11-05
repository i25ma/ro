# 更新日志

本文件记录本包（`ro-unity` UPM 包）的变更。

格式参考 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，
版本号遵循 [语义化版本](https://semver.org/lang/zh-CN/)。

---

## [未发布]

### 变更

- **iOS 的遥测出口接通了**（2026-11-05）：`IosTelemetryForwarder` 从 **显式不可用** 的桩
  变成 **真转发**（P/Invoke → `ro_core_telemetry_*` → Swift 的 `RoUnityTelemetry` 门面）。
  - **C ABI 追加了一组遥测符号**（`RO_CORE_ABI_VERSION` 4 → **5**）：
    `ro_core_telemetry_{is_installed,install,uninstall,session_start,sdk_init_begin,sdk_init_end,sdk_init_skipped,consent_state,budget_exceeded,session_end,flush}`。
    文本一律 **显式长度**（不要求 NUL 结尾）；布尔用 `int32_t`（`0`/`1`）；
    `coldStart == -1` = 字段不存在；`sdkId < 0` → **不发事件**（身份字段不能报错值）。
  - ⚠️ **冻结向量未失效**：plan 契约版本 `core_abi_version` **保持 3** ——
    `RO_CORE_ABI_VERSION` 与 `core_abi_version` 是 **两个版本号**，**各自独立演进**。
  - ⚠️ **它不是 Unity 编译器**：`UnityEngine` 那一小块是 **桩** ——
    证不了「Unity 的真编译器也接受」，只挡得住「语法错误 / 类型不存在」这一类粗错。
  - **全链**：C ABI 头（真源 + Unity 副本 **逐字节相同**）→ Swift `@_cdecl` 导出 →
    `RoUnityBridge.mm` 的 `ro_unity_telemetry_*` → C# 名字表 / `IosTelemetryForwarder`。
- **平台桥接层第一次被真编译过**（2026-11-05）：
  `RoNativeBridge.iOS.cs` 与 `RoNativeBridge.Android.cs` 都被
  `#if UNITY_IOS/UNITY_ANDROID && !UNITY_EDITOR` 排除在编辑器构建之外，而本仓的 Unity CI
  **不构建** Android / iOS 播放器 → 它们 **一次都没被编译过**。
  真编译立刻暴露：两个文件 **都缺** `using RoUnity.Core;` → **CS0246**
  （`IRoCoreBridge` 解析不到）。已修。
  - 新增 `scripts/check-unity-platform-compile.sh`（第 **34** 项硬门禁）：
    用探针工程（`core/bindings/unity-ci/PlatformCompileProbe/`，配 `UnityEngine` 桩）
    把两个平台桥接真编一遍 + **变异自检**（注入缺陷 → 必须报红**并点名那个桥接文件**）。
- **C ABI 新增 `ro_core_session_consent_timeout`**（`RO_CORE_ABI_VERSION` 3 → **4**）：
  返回 plan 里的 `consent_timeout_ms`（`0` = **不计时**），未知句柄 → `0`。
  - **它解决什么**：Unity 的 C# 侧 plan 数据 **全部来自原生桥**
    （它不自己解析 `plan.bin`）→ 宿主实现「同意等待计时器」时
    **拿不到等待上限**。Kotlin / Swift 端能直接读 `plan`，不需要这一条；
    **Unity 需要**。
  - **全链已通**：Swift `@_cdecl` 导出 → C 头（真源 + Unity 副本 **逐字节相同**）→
    `RoUnityBridge.mm` 的 `ro_unity_consent_timeout` → C# 名字表 /
    `IRoCoreBridge.GetConsentTimeoutMs` / `RoOrchestrator.ConsentTimeoutMs`；
    Android 侧是 `RoUnityBridge.java` 的 `consentTimeoutMs(long)`。
  - ⚠️ **冻结向量未失效**：plan 契约版本 `core_abi_version` **保持 3**。
    `RO_CORE_ABI_VERSION` 与 `core_abi_version` 是 **两个版本号**，
    门禁已 **拆成两条独立断言**（见 `tools/selftest_c_abi.py`）。
  - **C# 侧的计时器本体还没写**（本机无 .NET / Unity 工具链 → 无法本地编译），
    只能由 Unity CI 收口。
- **iOS 桥不再依赖 Swift 薄壳**：Swift Core 现在导出 **真正的 C ABI**
  （`ro_core_*`，见 [`spec/c-abi.md`](../../../spec/c-abi.md)），
  `RoUnityBridge.mm` 降级为 **纯转发层**（`ro_unity_*` → `ro_core_*`）。
  - **删除** `Plugins/iOS/RoUnityBridgeSwift.swift`：
    Unity **不保证** 编译 `Assets/Plugins/iOS/` 下的 `.swift` 源文件，
    薄壳缺席时 `.mm` 照样能编译、但运行时才报「原生 Core 不可用」——
    客户 **很难自查**。现在 **失败模式前移到链接期**（XCFramework 没链接 → 链接失败）。
  - **新增** `Plugins/iOS/ro_core.h`：C ABI 声明
    （与 `core/swift/include/ro_core.h` **逐字节相同**）。
  - **C# 侧一行未改**：`ro_unity_*` 的符号名与签名保持不变。
- **`RoOrchestrator` 新增一个可选构造参数**（`IRoTelemetryForwarder telemetryForwarder = null`）：
  **源码兼容**（不传 = 行为与以前完全一样）。`IRoTelemetrySink` **一个方法都没加**。

### 修复

- **C# 层第一次被真编译器编译**（2026-10-30，本机 Unity 6000.6.7f1 + Personal licence，
  EditMode **26/26 全绿**）——此前它只被静态文本检查过，**从未进过任何编译器**。
  真跑挖出 4 个只有编译 / 运行才能发现的缺陷，已全部修复：
  - `Runtime/Core/RoOrchestrator.cs`：`new Thread(delegate { … })` 是 **CS0121**
    （无参匿名方法同时可转 `ThreadStart` 与 `ParameterizedThreadStart` → 二义性），
    改为 `new Thread(() => { … })`。
  - `Tests/RoIdleWatcherTests.cs`：调用了不存在的 `NotifyUserActivity()`
    → **CS1061**。真实契约是 `RoIdleWatcher.NotifyActivity()`（核心 API）；
    `NotifyUserActivity()` 是 Unity 侧的包装（`RoUnityIdleMonitor` / `RoUnityRuntime`）。
  - `Tests/RoOrchestratorTests.cs`：两个用例把 `bridge.EvaluateCallCount` 的期望值
    写成 `1`，但 `Install()` 本身就会补一次求值（`core-abi.md` §5.2）→ 改成比 **增量**。
  - `Tests/FakeCoreBridge.cs`：`NextActions` 的文档写的是「**下一次** `Evaluate`
    要产出的动作」，实现却 **每次求值都重放** → 与真实 Core 的幂等语义
    （`core-abi.md` §5.1 第 b / b2 步）相反，会把「宿主有没有清空掩码」测成假的。
    改为 **一次性消费**。

### 新增

- **静态检查**（`tools/check_unity_conformance.py` 的 C3 项重写）：
  iOS 插件目录里 **不得再有 `.swift`**、`.mm` **必须** 包含 `ro_core.h`。
- **C ABI 四方对账**（`scripts/check-c-abi.sh`）：Swift 导出 ↔ C 头 ↔ Unity 头 ↔ `.mm` 转发映射。
- **静态检查新增 C17**（`tools/check_unity_conformance.py`）：
  **CI 测试工程必须在包目录之外**，且 `file:` 引用必须解析到包根、`testables` 必须列出本包。
  配套自检 **1 个用例** + **3 个变异用例**（`file:` 路径写错 / 指向不存在目录 / `testables` 缺项）。

### 新增（遥测链路 · 主计划 T1.5 欠账②）

- **Unity 的遥测链路**（**默认关闭**，宿主显式开启）：
  - C# 侧 **只转发编排事实**，**不** 拼规范格式事件——
    规范格式事件由 **原生侧** 产出（Kotlin `TelemetryClient` / Swift `RoTelemetry`），
    两套实现不会漂移；
  - 新增 `Runtime/Core/IRoTelemetryForwarder.cs`（转发出口）
    与 `Runtime/Core/RoTelemetryOptions.cs`（端点 / 平台 / 版本 / 冷启动 / 机型 / SDK 版本表）；
  - Android：`RoNativeBridge.Android.cs` 的 `AndroidTelemetryForwarder`（JNI）+
    `Plugins/Android/RoUnityBridge.java` 的 11 个 `telemetry*` 静态方法；
  - 原生门面：Kotlin `com.ro.core.host.RoUnityTelemetry` 与
    Swift `RoCoreHost.RoUnityTelemetry`（**互为对等物**，方法名与参数一一对应）；
  - 宿主入口：`RoUnityRuntime.EnableTelemetry` / `EndTelemetrySession` / `FlushTelemetry`。
- **四层对账门禁**（`tools/check_unity_telemetry.py` + `tools/selftest_telemetry.py`
  + `scripts/check-unity-telemetry.sh`）：
  C# ↔ Java ↔ Kotlin ↔ Swift **逐方法** 对账，
  专门克「改了名字忘了改另一层」这类 **静默失效**。
  接入 `scripts/run-all.sh`（**21 项 → 22 项**）。
- **一致性检查新增 3 项**（`tools/check_unity_conformance.py` 的 **C14 / C15 / C16**）：
  C# 侧 **不得** 使用规范事件的探测方法名（否则 Unity 会被误判成规范事件生产者）；
  `IRoTelemetryForwarder` 的每个实现类 **必须** 实现全部成员；
  转发实现里 **不得** 起线程 / 定时器。
  配套自检 **4 个用例**（C14 / C15 / C16 各 1 个 + C16 的 **全限定写法**
  `new System.Threading.Thread(` —— 这一条是被 **变异测试** 逼出来的：
  检查器原本只认 `new Thread(`，写全限定名就能绕过去）。

### 已知缺口

- **iOS 的 Unity 遥测没有链路**：`IosTelemetryForwarder` 是 **显式不可用** 的桩——
  扩 `ro_core_*` C ABI 必须让 `RO_CORE_ABI_VERSION` +1，
  而它会改动 `plan.bin` 头里的 `core_abi_version` → **冻结向量失效**。
  ⚠️ **2026-11-04 订正**：最后那句 **是错的** ——
  `RO_CORE_ABI_VERSION` 与 `core_abi_version` 是 **两个版本号**，
  门禁曾把两者 **强制相等**（于是「扩 C ABI」被迫作废冻结向量），
  现已 **拆成两条独立断言**（`tools/selftest_c_abi.py` 的 M11 / M12 两条用例盯着这件事）。
  扩 C ABI 现在 **只** 升 C ABI 版本，plan.bin 与冻结向量 **不动**。
- **C# 侧读不到 plan.bin 动态段**：`priority` 只能报 **0**（它是必填字段），
  `deferred_count` 可能 **偏高**（读不到 `enabled`）。
- **Unity 侧遥测不落盘**：进程被杀 → 未发事件丢失（由 `partial` 如实标出）。
- **C# 侧已编译、已单测，但遥测链路仍未经真机验证**：
  EditMode 26/26 全绿只证明 **宿主执行层** 的逻辑，
  **JNI / P/Invoke 的真机通路** 仍需出包验证。
- **CI 测试工程已移出包目录**（`core/bindings/unity/ci/` → `core/bindings/unity-ci/`）：
  Unity 会把 `file:` 引用的本地包 **挂进工程**，包目录里若装着这个工程就形成
  **自引用递归**（`Detected Library folder embedded in an asset folder` + GUID 冲突 +
  API Updater 挑错同名程序集 + 目录监控溢出）。这不是清缓存能修的，必须换目录。

---

## [1.0.0] — 2026-10-26

首个版本（主计划 **T3.1**：Unity Adapter —— `RuntimeInitializeOnLoadMethod` 挂载 + IL2CPP 桥）。

### 新增

- **宿主执行层**（`Runtime/Core/`，纯 C#，不依赖 `UnityEngine`）：
  - `RoOrchestrator` —— 实现 `core-abi.md` §5.2 的五条宿主义务（置 trigger 位、
    维护 `executed_mask` / `skipped_mask`、门闩回升、切线程、超时、异常隔离、预算）；
  - `RoAbi` —— Core ABI v3 的冻结常量；
  - `RoPlanHeader` —— `plan.bin` 96 字节头的解析与快速失败；
  - `RoIdleWatcher` —— 空闲判定（可在没有 Unity 的机器上单测）；
  - `RoCallbackLoginSource` / `RoCallbackConsentSource` —— 形状无关的来源接口与回调式实现。
- **Unity 宿主**（`Runtime/`）：
  - `RoUnityBootstrap` —— `SubsystemRegistration` 重置静态状态 + `AfterSceneLoad` 挂载；
  - `RoUnityRuntime` —— 读 `plan.bin`、每帧排主线程队列、首帧触发、空闲监控；
  - `RoUnityDispatcher` —— 任意线程 → Unity 主线程的投递（**不碰 Unity API**）；
  - `RoUnityPlanLocator` —— `StreamingAssets` / `Resources` 定位（Android 走 `UnityWebRequest`）。
- **原生桥**（`Runtime/Interop/` + `Plugins/`）：
  - Android：JNI（`AndroidJavaClass` → `RoUnityBridge.java` → Kotlin Core）；
  - iOS：P/Invoke（`[DllImport("__Internal")]` → `RoUnityBridge.mm` → Swift Core）；
  - 名字表（`RoNativeNames.*.cs`）作为 **唯一真源**，与原生胶水逐字对齐。
- **编辑器工具**（`Editor/`）：`Tools ▸ RO ▸ 校验 plan.bin`。
- **静态一致性检查**（`tools/`）：12 项检查 + 12 个自检用例，**不需要 Unity**。
- **CI 片段**（`ci/`）：三个 Unity 版本 × Mono / IL2CPP 后端的测试作业
  （**尚未接入主 CI** —— 需要 Unity licence，见 `ci/README.md`）。

### 已知缺口

- Swift Core **没有导出 C / ObjC ABI**（`@_cdecl` / `@objc` 一个都没有），
  iOS 桥依赖随包提供的 Swift 薄壳；Unity 不保证编译 `Assets/Plugins/iOS/` 下的
  `.swift` 源文件。
- init 超时只做 **记账**：.NET 无法安全地强杀托管线程。
- 本包 **不含** 四个第三方 SDK 的适配器。
