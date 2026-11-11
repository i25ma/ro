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

> **Android 的端上 Core（AAR）不在这个目录里** —— 它是随 tag 发布的 GitHub Release 附件
> `ro-core-android.aar`（外加 Maven 布局包 `ro-core-android-maven.zip`；见 §2）。

> ✅ **iOS 侧不再有任何 `.swift` 源文件。**
> Swift Core 的 C ABI 由 `core/swift` 的 `RoCoreC` target 用 `@_cdecl` 导出
> （规范见 [`spec/c-abi.md`](../../../../spec/c-abi.md)），
> 客户只需把 **预编译的 XCFramework** 加进 Xcode 工程。

---

## 2. 怎么装

> ⚠️ **Android 与 iOS 的状态不一样**（本仓当前版本 `0.1.1`）：
> ✅ **Android 端上 Core 的 AAR 已经产出** —— 随 tag 的 GitHub Release 附件
> `ro-core-android.aar`（**匿名可拉**，与 `ro-cli` 同一套形状：附件 + `SHA256SUMS` + 签名）；
> **同一次 Release 里还有 `ro-core-android-maven.zip`**（Maven 布局包 —— Unity 侧要靠它的
> POM 才知道该放哪个版本的 kotlin-stdlib，见下面第 2 / 3 步）；
> ❌ **iOS 的 `RoCoreC.xcframework` 至今没有任何流水线产出它** —— 那个作业需要 macOS runner，
> **跑过、但一次都没产出**（2026-10-31 那批真跑全红；修好之后尚未在真 macOS runner 上验证过）。

### Android

1. 把 `Android/RoUnityBridge.java` 复制到 `Assets/Plugins/Android/`；
2. 把 `ro-core-android.aar`（Release 附件）也放进 `Assets/Plugins/Android/`；
   **同一次 Release 还有 `ro-core-android-maven.zip`** —— 一并下载下来（**不用**放进工程），
   第 3 步要从它的 POM 里读 stdlib 的版本；
3. **额外放一份 kotlin-stdlib 的 jar** 到 `Assets/Plugins/Android/` ——
   版本**必须与 POM 里声明的一致**：那份 POM **只存在于 Maven 布局包**
   `ro-core-android-maven.zip` 里（**AAR 里没有 POM**），解压后的路径是
   `com/ro/core/ro-core-android/0.1.1/ro-core-android-0.1.1.pom`
   —— 读里面 `kotlin-stdlib` 的那个版本，**别写死版本号**（Kotlin 一升级就会过期）。

> **目录结构不用匹配包名。** `RoUnityBridge.java` 里的 `package com.ro.unity;`
> 与它所在的目录无关——Unity 只是把这些 `.java` 收进 `unityLibrary/src/main/java/`，
> 由 `javac` 按 `package` 声明解析。Unity 自己的 `UnityPlayerActivity.java`
> 也是这么放的（目录与包名不一致）。

> ⚠️ **AAR 必须存在**，否则 Android 构建会在编译 `.java` 时报
> `package com.ro.core does not exist`。这个 AAR 就是端上 Core 产物。

> ⚠️ **为什么第 3 步不能省**：AAR **故意不打包** kotlin-stdlib ——
> AAR 里的 jar 会被**原样**塞进客户 App 的 classpath；**要是**它带了 stdlib，
> 客户工程自己带 Kotlin 时就会**重复定义** → AGP 报
> `Duplicate class kotlin.jvm.internal.Intrinsics` → **客户构建直接失败**。
> Gradle 工程没这个问题：POM 里声明了 `org.jetbrains.kotlin:kotlin-stdlib`，
> Gradle 会自动解析；**Unity 没有依赖解析**，所以要手工放，**且只放一份**。
> （那份 POM 在 `ro-core-android-maven.zip` 里 —— 见第 3 步。）

### iOS

1. 把 `iOS/RoUnityBridge.mm` 复制到 `Assets/Plugins/iOS/`；
2. 把 `iOS/ro_core.h` 复制到 `Assets/Plugins/iOS/`（与 `.mm` **同目录**）；
3. 把 `RoCoreC.xcframework` 加进 Xcode 工程（拖到 `Framework, Libraries, and Embedded Content`；❌ **至今没产出**）。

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
