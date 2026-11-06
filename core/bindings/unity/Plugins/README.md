# `Plugins/` —— 原生胶水

> **这个目录里的文件需要被放进 Unity 工程的 `Assets/Plugins/` 下。**
> 用 UPM 引入本包时，Unity **不会** 自动把 `Plugins/` 变成原生插件目录
> ——原生插件目录必须是 `Assets/Plugins/`（或工程根目录下的 `Plugins/`）。
>
> 做法见下方「怎么装」。

---

## 1. 文件清单

| 文件 | 平台 | 作用 |
|---|---|---|
| `Android/RoUnityBridge.java` | Android | JNI 侧：调 Kotlin 的 `PlanLoader` + `RoCore` |
| `iOS/RoUnityBridge.mm` | iOS | **纯转发层**：导出 `extern "C"` 符号（`ro_unity_*`），转发给 `ro_core_*` |
| `iOS/ro_core.h` | iOS | C ABI 声明（与 `core/swift/include/ro_core.h` **逐字节相同**） |

> ✅ **iOS 侧不再有任何 `.swift` 源文件。**
> Swift Core 的 C ABI 由 `core/swift` 的 `RoCoreC` target 用 `@_cdecl` 导出
> （规范见 [`spec/c-abi.md`](../../../../spec/c-abi.md)），
> 客户只需把 **预编译的 XCFramework** 加进 Xcode 工程。

---

## 2. 怎么装

> ⚠️ **AAR / XCFramework 今天都还没有产出**（本仓当前版本 `0.1.0`）：
> Android 侧的端上 Core 是**纯 JVM 模块**（不是 `com.android.library`），
> 仓里连「产出 AAR」的构建任务都没有；iOS 侧的 `ro-core-ios` XCFramework
> 只在 macOS CI 上产出，而那个作业**至今没跑过**。
> → 下面写的是 **v1 的目标形态**；发布件产出前，这一步装不成。

### Android

1. 把 `Android/RoUnityBridge.java` 复制到 `Assets/Plugins/Android/`；
2. 把 `ro-core` 的 **AAR** 也放进 `Assets/Plugins/Android/`（或用 Gradle 模板引入）。

> **目录结构不用匹配包名。** `RoUnityBridge.java` 里的 `package com.ro.unity;`
> 与它所在的目录无关——Unity 只是把这些 `.java` 收进 `unityLibrary/src/main/java/`，
> 由 `javac` 按 `package` 声明解析。Unity 自己的 `UnityPlayerActivity.java`
> 也是这么放的（目录与包名不一致）。

> ⚠️ **AAR 必须存在**，否则 Android 构建会在编译 `.java` 时报
> `package com.ro.core does not exist`。这个 AAR 就是端上 Core 产物。

### iOS

1. 把 `iOS/RoUnityBridge.mm` 复制到 `Assets/Plugins/iOS/`；
2. 把 `iOS/ro_core.h` 复制到 `Assets/Plugins/iOS/`（与 `.mm` **同目录**）；
3. 把 `ro-core-ios` 的 **XCFramework** 加进 Xcode 工程（拖到 `Framework, Libraries, and Embedded Content`）。

> ✅ **不需要任何 `.swift` 源文件。**
>
> 旧版本这里有一层 Swift 薄壳（`RoUnityBridgeSwift.swift`），靠
> `NSClassFromString` 在运行时找它。而 **Unity 不保证** 编译
> `Assets/Plugins/iOS/` 下的 `.swift` 源文件——薄壳缺席时 `.mm` 照样能编译，
> 但运行时会报「原生 Core 不可用」，而且客户 **很难自查**。
>
> 现在 `ro_core_*` 由 **预编译的 XCFramework** 直接导出，
> 失败模式也变了：**XCFramework 没链接 → 链接期就失败**，
> 而不是「编译通过、运行期才报原生 Core 不可用」。
>
> 想直接用 C ABI（不经过本包的 `.mm`）也行：
> `#include "ro_core.h"` 然后调 `ro_core_*` 即可，
> 符号清单与语义见 [`spec/c-abi.md`](../../../../spec/c-abi.md)。

---

## 3. 名字契约（改名 = 改 ABI）

两侧的名字必须 **逐字一致**：

| 平台 | C# 侧 | 原生侧 |
|---|---|---|
| Android | `Runtime/Interop/RoNativeNames.Android.cs` | `Android/RoUnityBridge.java` 的 `public static` 方法名 |
| iOS | `Runtime/Interop/RoNativeNames.iOS.cs` | `iOS/RoUnityBridge.mm` 的 `extern "C"` 符号名 |

**这三处必须同时改**，否则：

- Android：真机上抛 `AndroidJavaException: method not found`；
- iOS：真机上抛 `EntryPointNotFoundException`。

而且 **编译期完全发现不了**——所以有静态检查：

```bash
cd core/bindings/unity
python tools/check_unity_conformance.py
```

它会把 C# 名字表 ↔ Java 方法 ↔ `.mm` 符号 **逐个比对**，
连 **参数个数** 一起比。

C ABI 那一侧（Swift 导出 ↔ C 头 ↔ Unity 头 ↔ `.mm` 转发映射）
由 **另一道** 门禁负责：

```bash
bash scripts/check-c-abi.sh
```

---

## 4. 为什么 `.mm` 现在只是 **转发层**

Swift 的 `RoEvent` / `RoPlan` / `RoState` 是 **纯 Swift 类型**
（`public enum` / `public struct`，没有 `@objc`），**不能** 从 Objective-C 直接调用。
以前这层翻译由 **Swift 薄壳** 承担，`.mm` 通过 `NSClassFromString` 找它。

现在这层翻译搬进了 Swift 包本身（`RoCoreC` target），
并用 `@_cdecl` 导出成 **真正的 C ABI**：

```
C# [DllImport("__Internal")]
  → RoUnityBridge.mm          （extern "C" 的 ro_unity_*，签名不变）
    → ro_core_*               （预编译 XCFramework 里导出的 C 符号）
      → Swift RoCore / PlanLoader
```

好处：

1. **Unity 工程里一个 `.swift` 都没有** —— 不再依赖「Unity 会不会编译 `.swift`」；
2. **`.mm` 不再认识任何 Swift 类型** —— 它只做参数转发；
3. **C# 侧一行都不用改** —— `ro_unity_*` 的符号名与签名保持不变；
4. **失败模式变好**：XCFramework 没链接 → **链接期** 失败。

---

## 5. 线程

| 线程 | 能做什么 |
|---|---|
| Unity 主线程 | 全部 Unity API |
| RO 后台线程（空闲检测） | **只能** 做纯 C# 的事 + JNI 调用 |

Android 上，后台线程做 JNI 调用 **前** 必须 `AndroidJNI.AttachCurrentThread()`
——Unity 只会自动挂载它自己创建的线程。`Runtime/Interop/RoNativeThread.cs`
负责这件事（挂载一次、卸载一次）。

不挂载的后果：真机随机崩溃，报 `JNI DETECTED ERROR IN APPLICATION`。
