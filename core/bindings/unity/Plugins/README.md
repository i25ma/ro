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
| `iOS/RoUnityBridge.mm` | iOS | 导出 `extern "C"` 符号（C# 的 `DllImport("__Internal")` 绑到这里） |
| `iOS/RoUnityBridgeSwift.swift` | iOS | 薄壳：把 Swift Core 的结果翻译成裸 C 标量 |

---

## 2. 怎么装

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
2. 把 `iOS/RoUnityBridgeSwift.swift` 复制到 `Assets/Plugins/iOS/`（见下方注意事项）；
3. 把 `ro-core-ios` 的 **XCFramework** 加进 Xcode 工程（拖到 `Framework, Libraries, and Embedded Content`）。

> ⚠️ **Unity 不保证编译 `Assets/Plugins/iOS/` 下的 `.swift` 源文件。**
> 若你的 Unity 版本 / 工程配置不编译它，`RoUnityBridge.mm` **照样能编译**
> （它在编译期不引用 Swift 类，见下方「为什么用 NSClassFromString」），
> 但运行时会报告「原生 Core 不可用」。
>
> 那种情况下的正解是：用 **直接导出同名 `ro_unity_*` C ABI 的 `ro-unity` iOS XCFramework**，
> 此时 `RoUnityBridge.mm` 甚至不需要放进工程（C# 直接绑那个 framework 的符号）。
>
> 这暴露了一个 **真实的接口缺口**：Swift Core 目前 **没有导出任何 C / ObjC ABI**
> （`@_cdecl` / `@objc` 一个都没有）——详见本包 `README.md` 的「已知缺口」。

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

它会把 C# 名字表 ↔ Java 方法 ↔ `.mm` 符号 ↔ Swift 选择器 **逐个比对**，
连 **参数个数** 一起比。

---

## 4. 为什么 `.mm` 用 `NSClassFromString` 而不是直接调 Swift 类

Swift 类与 ObjC 代码在 **同一个 Xcode target** 里时，ObjC 侧只能通过编译器生成的
`<ProductName>-Swift.h` 访问它——而那个头文件名取决于 **游戏工程的名字**
（Unity 生成的项目名不可预测）。

所以 `.mm`：

1. 用 `@protocol RoUnityBridgeShim` 约定 **选择器**；
2. 运行时用 `NSClassFromString(@"RoUnityBridgeSwift")` 找到实现。

好处：**薄壳缺席时 `.mm` 照样能编译**，而且会返回「原生 Core 不可用」，
而不是让整个 iOS 构建挂掉。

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
