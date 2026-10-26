# 门闩与适配器的边界：Core 决定「是否」，适配器决定「怎么」

> 对应规范：[`spec/adapter-interface.md`](../../spec/adapter-interface.md) §5。
> 这一节用 **具体代码** 说明什么是 **绕过（bypass）**，以及它怎么被修掉。

---

## 1. 一句话边界

| 谁 | 决定什么 | 不决定什么 |
|---|---|---|
| **RO Core**（纯函数） | 这个 SDK **现在该不该初始化**（trigger / requires / dependsOn / 预算） | 不知道任何具体 SDK 的 API |
| **RO 宿主** | **怎么执行**（切线程、超时、异常隔离、遥测） | 不做业务判断 |
| **适配器** | **怎么初始化这个 SDK**（参数怎么填、调哪个入口） | **不决定要不要初始化** |

一句话：**「要不要」归 Core，「怎么」归适配器。**

---

## 2. 绕过长什么样（反面示例）

假设宿主想「用户同意之后才初始化 AppsFlyer」。有三种写法，只有第一种是对的。

### ❌ 绕过 1：适配器自己判断同意状态

```kotlin
// adapters/ro-adapter-appsflyer-android/.../AppsFlyerAndroidAdapter.kt
class AppsFlyerAndroidAdapter(
    private val consentProvider: () -> Boolean,   // ← 第二个门闩
) : RoAdapter {

    override fun init(context: RoContext, timeoutMs: Int) {
        if (!consentProvider()) return            // ← 硬红线（spec §5.1 第 1 条）
        AppsFlyerLib.getInstance().init(AppsFlyerConversionConfig(context.appContext, devKey), null)
    }
}
```

**为什么是绕过**：

1. 出现了 **第二个门闩**。它没有 RO 那套统一的「撤销 / 重试 / 预算 / 遥测」语义；
2. 用户 **撤回同意** 时，RO Core 会撤回调度，但适配器里的这个门闩 **不会** 撤销已经发生的初始化；
3. 遥测会 **说谎**：RO 报 `ro.sdk.init.end(result=ok)`，实际用户可能压根没同意。

### ❌ 绕过 2：业务代码直接调 SDK

```kotlin
// 业务侧 Application.onCreate
class MyApp : Application() {
    override fun onCreate() {
        super.onCreate()
        AppsFlyerLib.getInstance().init(AppsFlyerConversionConfig(this, KEY), null)  // ← 绕过
    }
}
```

这行代码 **完全绕开了 RO**：不受门闩控制、不计入 init 预算、不上报遥测、
崩溃时也没有宿主做隔离。`ro-cli bypass-scan` 的判定规则见 spec §5.2。

### ❌ 绕过 3：适配器读时钟做业务判断

```kotlin
override fun init(context: RoContext, timeoutMs: Int) {
    if (System.currentTimeMillis() - installedAt < 3_600_000) return   // ← C5
    AppsFlyerLib.getInstance().init(...)
}
```

**为什么是绕过**：RO 负责时间基准（`trigger` 表达的是「什么时候」，不是「距上次多久」）。
适配器自己读时钟，意味着调度语义被复制了一份，且 **不可观测**。

---

## 3. 正确的写法

### ✅ 修复 1：同意状态由 Core 决定，适配器只响应

```kotlin
// orchestrator.yaml —— 门闩写在【编排方案】里，不写在代码里
sdks:
  - id: appsflyer
    requires: [consent]        # ← 「要不要初始化」的唯一真源
    trigger: firstFrame
    dependsOn: []
```

```kotlin
// 适配器：只做「怎么初始化」
override fun init(context: RoContext, timeoutMs: Int) {
    AppsFlyerLib.getInstance().init(
        AppsFlyerConversionConfig(context.appContext, devKey),
        null,
    )
}
```

Core 产出 `ACTION_INIT_SDK` → 宿主调用 `adapter.init(...)`；
Core 产出 `ACTION_SKIP_SDK` → 宿主 **不调用** 适配器。

### ✅ 修复 2：初始化后的同意状态同步，走 **显式回调**

归因 SDK 有时还需要「同意之后把状态同步给 SDK」。这条路径 **不经过 init**，因此它不是门闩：

```kotlin
// adapter-api：契约（宿主显式调用，适配器只转发）
interface RoConsentHook {
    fun onConsentGranted()
    fun onConsentDenied()
}
```

```kotlin
// AppsFlyer 适配器：只有转发，没有任何分支
class AppsFlyerAndroidHostStateHook(
    private val relay: AppsFlyerStateRelay = AppsFlyerStateRelay.SdkRelay,
) : RoConsentHook {
    override fun onConsentGranted() { relay.relay(true) }
    override fun onConsentDenied() { relay.relay(false) }
}
```

分工：

| 谁 | 做什么 |
|---|---|
| RO Core / 宿主 | 决定 **什么时候** 调 `onConsentGranted()` / `onConsentDenied()` |
| 适配器 | 只 **转发**；**不判断**、**不分支**、**不决定** 要不要初始化 |

conformance 的 **C4 静态扫描** 会检查两件事：

1. 适配器里出现 `consent` / `granted` / `denied` 相关的标识符时，
   必须在 **契约白名单** 里（`RoConsentHook` / `onConsentGranted` / `onConsentDenied`）；
2. 出现在 **条件分支** 里（`if` / `when` / `&&` / `||` / `?:`）→ **无条件违规**，白名单也不豁免。

### ✅ 修复 3：时间语义写进编排方案

```yaml
sdks:
  - id: max
    trigger: firstFrame        # ← 「什么时候」写在方案里
    requires: [consent]
    dependsOn: [appsflyer]    # ← 「先后顺序」也写在方案里
```

适配器里 **一行时间判断都没有**。

---

## 4. 一张对照表

| 行为 | 归属 | 在哪里表达 |
|---|---|---|
| 「要不要初始化」 | RO Core | `orchestrator.yaml` 的 `trigger` / `requires` / `dependsOn` |
| 「超时怎么算」 | 宿主 | 宿主用 `timeoutMs` 中断；适配器 **不读时钟** |
| 「崩了怎么办」 | 宿主 | 宿主捕获 `RoAdapterException` → 隔离 → 上报 |
| 「连续失败计数 / 熔断」 | 宿主 | 宿主持久化；适配器 **不计数** |
| 「init 参数怎么填」 | 适配器 | `init()` 里 |
| 「调哪个入口」 | 适配器 | `init()` 里 |

---

## 5. 自动化能证明什么、不能证明什么

conformance 的 **C4 / C5 / C6 是语义约束**，静态扫描只能给出 **文本级近似**：

| 能抓到 | 抓不到 |
|---|---|
| 明写的 `if (consentGranted)` | 反射 / 动态调用 |
| 明写的 `System.currentTimeMillis()` | 字符串拼出来的方法名 |
| 明写的跨 SDK 符号引用 | 同名符号的跨包引用 |

> **所以：通过 conformance ≠ 不存在门闩绕过。**
> 这一条必须写进客户交付物，也是 [`conformance/README.md`](../conformance/README.md) 的核心结论。
> 人工评审清单见 [`conformance/MANUAL-REVIEW.md`](../conformance/MANUAL-REVIEW.md)。
