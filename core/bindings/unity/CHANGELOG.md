# 更新日志

本文件记录本包（`ro-unity` UPM 包）的变更。

格式参考 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，
版本号遵循 [语义化版本](https://semver.org/lang/zh-CN/)。

---

## [未发布]

### 变更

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

### 新增

- **静态检查**（`tools/check_unity_conformance.py` 的 C3 项重写）：
  iOS 插件目录里 **不得再有 `.swift`**、`.mm` **必须** 包含 `ro_core.h`。
- **C ABI 四方对账**（`scripts/check-c-abi.sh`）：Swift 导出 ↔ C 头 ↔ Unity 头 ↔ `.mm` 转发映射。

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
