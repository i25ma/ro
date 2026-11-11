# 5 分钟快速接入指南

> **本文件是 RO 的客户接入指南**，覆盖 Android 与 iOS 的完整链路。
> 目标：**读完这一页就能接完**。接入耗时目标 ≤1 小时（主计划 T5.3 的验收标准）。

- **适用版本**：本文写的是 **RO v1 的目标形态**；本仓库当前版本是 **`0.1.1`**（见下方横幅）
- **前置条件**：能构建出 release 包的 Android / iOS 工程；已接入至少一个第三方 SDK
- **耗时**：约 30–60 分钟（其中**真机验证**另需一台设备）

> ⚠️ **本文件写的是 v1 的对外门面，当前仓库还不是那个版本**
> --------------------------------------------------------------
> **今天能用**的是第 2、6、8 节里的**命令**
> （`ro-cli validate` / `build` / `bypass-scan` 都是仓里真实存在的子命令），
> **外加第 1 节的 Android 端上 Core**（随 tag 发布的 AAR + Maven 布局包，见 §1.2）。
>
> **今天照抄会失败**的有两处：
>
> 1. **第 1 节的 iOS 与适配器部分** —— iOS 的 XCFramework 与「每个 SDK 一个适配器 artifact」
>    **都还没发布**（**Android 端上 Core 已经有了**，见 §1.2）。见 §1。
> 2. **第 3、4、5、7 节** —— 里面的 `RoOrchestrator.instance` /
>    `ROOrchestrator.shared` / `install()` / `onConsent()` 是 **v1 对外门面**的形态，
>    而**本仓库当前版本是 `0.1.1`——那一层门面还没提供**：
>    仓里现在只有**内部宿主 API**（Kotlin `com.ro.core.host.RoOrchestrator` /
>    Swift `RoCoreHost.RoOrchestrator`，**构造 + 事件回调**，没有单例、没有 `install()`）。
>
> → 照着第 3、4、5、7 节写代码前，**先确认你手上的版本**；
> 拿不准就以 [`spec/`](../../spec/) 下的合同为准。
> （Unity 那一路的接入指南 [`unity.md`](unity.md) 用的是**仓里真实存在的** C# API。）

---

## 0. 你将要做什么（30 秒）

1. 加依赖（core + 你用到的 adapter）
2. 放一个 `orchestrator.yaml`，编译成 `plan.bin` 打进包
3. 在 `Application` / `AppDelegate` 里**装一次**编排器
4. 把**同意结果**和**登录状态**喂进去
5. 触发源交给 RO
6. **删掉原来手写的 SDK init 调用**
7. 跑 `ro-cli bypass-scan` 确认没有残留

---

## 1. 加依赖

只加 **core + 你实际用到的 adapter**——没引入的 adapter 根本不进包体。

> ⚠️ **这一节今天只有一部分照抄会失败。**
>
> **Android 端上 Core 已经有发布件了**（随 tag 发布，§1.2）；
> **还没有**的是：iOS 的 XCFramework、每个 SDK 一个适配器 artifact、UPM 注册表。
>
> | 你需要的件 | v1 目标形态 | 今天的真实状态 |
> |---|---|---|
> | Android 端上 Core | Maven 上的 AAR | ✅ **已产出（随 tag 发布）** —— Release 附件 `ro-core-android.aar` + `ro-core-android-maven.zip`；坐标 `com.ro.core:ro-core-android:0.1.1`（**本地 Maven 布局包**，不是公共 registry） |
> | Android 适配器 | 每个 SDK 一个 Maven artifact | ❌ **未发布** —— 源码在仓里（§1.3），但**没有**发布成 AAR / XCFramework |
> | iOS 端上 Core | `RoCoreC.xcframework` | ❌ **未发布** —— 流水线里**有**这个作业，但它要 macOS runner，**跑过、但一次都没产出**（2026-10-31 那批真跑全红） |
> | iOS 适配器 | 每个 SDK 一个 XCFramework | ❌ **未发布** |
>
> **今天能装上的**：`ro-cli`（§1.1）**与 Android 端上 Core**（§1.2）。
> 端上 Core 的**源码坐标**见 §1.3——坐标是真的，但那是**源码坐标**，没发布成 artifact。

### 1.1 装 `ro-cli`（两个平台都要用它）

`ro-cli` 是**单个静态二进制**（Linux / macOS / Windows 各一份），仓库根目录有两个在线安装器：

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

> 安装器会**校验 SHA-256**，对不上就失败（不装）；
> 加 `--require-signature` 还会走 cosign 离线验签。
> 细节见仓根 [`install.sh`](../../install.sh) 与 [`install.ps1`](../../install.ps1)。

### 1.2 装端上 Core（Android —— 今天**有**发布件）

> ✅ **Android 端上 Core 现在有发布件了**：随 tag 的 GitHub Release 一起发出去
> （`https://github.com/i25ma/ro/releases` 上的**附件 + `SHA256SUMS` + cosign 签名**，
> 与既有 `ro-cli` 同一套形状）。
>
> | 附件 | 是什么 | 谁用 |
> |---|---|---|
> | `ro-core-android.aar` | 端上 Core 的 AAR | Unity（丢进 `Assets/Plugins/Android/`）或当本地 AAR 依赖 |
> | `ro-core-android-maven.zip` | **Maven 布局**的本地仓库（`com/ro/core/ro-core-android/0.1.1/…`） | Gradle / Maven 工程 |

**为什么是 Release 附件，而不是一个公开的 Maven 仓库？**

- GitHub Packages 的 Maven 仓库**不支持匿名拉取**——公开包也要 PAT / `GITHUB_TOKEN`；
- Maven Central 要 Sonatype 账号 + 域名验证——那是**商务动作**，本仓自己闭合不了。

→ 所以**没有**「加一行坐标就能装上」的公共 Maven 仓库；客户拿到的是**附件**，
下面两种接法都**不需要任何凭据**。

#### A. Gradle / Maven 工程

把 `ro-core-android-maven.zip` 解压到本地任意目录（解压出来是标准 Maven 布局）：

```gradle
repositories {
    // 解压出来的那个目录
    maven { url = uri("file:///path/to/ro-maven-repo") }
}

dependencies {
    implementation("com.ro.core:ro-core-android:0.1.1")
}
```

> **AAR 里放了什么**（**三个包，不多不少**）：端上 Core（`com.ro.core.**`）+
> 适配器 SPI（`com.ro.adapter.**`）+ Core 在用的迷你 JSON 解析器（`com.ro.json.**`）。
> **不含**冻结向量的 runner（那是门禁工具，不是端上运行时），
> **也不含** kotlin-stdlib（原因见本节末尾）。
>
> **kotlin-stdlib**：POM 里声明的依赖**只有** `org.jetbrains.kotlin:kotlin-stdlib`，
> 版本由 Gradle 解析得出。Gradle 工程里它会被**自动**拉下来——**你不用管**。

#### B. Unity

`Assets/Plugins/Android/` 里放 `ro-core-android.aar`，再加上仓里已有的
`core/bindings/unity/Plugins/Android/RoUnityBridge.java`（同样放进 `Assets/Plugins/Android/`）。

> ⚠️ **Unity 侧还要额外放一份 kotlin-stdlib 的 jar** —— Unity 工程**不带 Kotlin**，
> 而 AAR 里**故意没有**打包 stdlib：客户工程自己带 Kotlin 时，**手工放的那份**会与客户那份
> **重复定义** → AGP 报 `Duplicate class kotlin.jvm.internal.Intrinsics`
> → **客户构建直接失败**。
> stdlib 的版本**必须与 POM 里声明的一致**，而且**只放一份**。
>
> **POM 在哪**：POM **不在 AAR 里**（AAR 只有 4 个条目）——它在 **Maven 布局包**
> `ro-core-android-maven.zip` 里面：
> `com/ro/core/ro-core-android/<版本>/ro-core-android-<版本>.pom`。
> → **Unity 这条路也要下载那个 zip**，从那份 POM 里读出 `kotlin-stdlib` 的版本。
> （**不要写死版本号** —— Kotlin 一升级，写死的那个就会与 POM 对不上。）
>
> 细节见 [`unity.md`](unity.md) §1.2。

#### 包体会变大多少（Android）

> **预算**（是预算，不是承诺）：端上 Core + 全部 adapter 胶水层合计 **≤300KB**
> （Android **release AAB 增量 ≤120KB** / iOS 二进制增量 ≤150KB）。
> ⚠️ **先看口径**：Android 那 120KB 指「**release AAB 的增量**」，
> **不是 AAR 文件本身的大小** —— AAR 是未压缩的 jar + 资源，
> 装进你的 App 之后经 R8 裁剪，**留下来的**才是你的包体增量。
> （拿 AAR 文件大小去比 120KB 会得出「超了」的错结论。）
> SDK 本身的体积是你本来就要付的，不算 RO 的账。
>
> **我们在什么口径上量过**：用 AGP 8.7.3 + R8 的**合成探针 App**量过一次，
> release AAB 的增量 **≈ 50KB** —— 那是 **Unity Android 桥接真正用到的那一组
> 可达 class**（R8 裁剪之后）。两个别的口径差很多，别混：
>
> · 只算 Core 判定算法那一小撮：约 **14KB**
> · **一件不裁**地保留整个 Core：约 **139KB** —— 这是**上界，不是你的增量**；
>   R8 会把用不到的裁掉。**只有你关掉裁剪**（`minifyEnabled = false`）才会真的按这个数走，
>   而那也会**超出 120KB 的预算**。
>
> ⚠️ **那是一次性测量**：具体数字随 **R8 / AGP 版本**浮动，
> 你的工程还要**加上你真正用到的那几个适配器**。
> 仓里的 [`AarConsumeProbe`](../../core/bindings/android-ci/AarConsumeProbe/README.md)
> 是**消费**探针（证明「AAR 真能被 AGP 吃下」），**它不测体积**。
> 预算本身由 `ro-cli perf-gate` 在**真机报告**上把关
> （阈值真源 = 仓里的 `harness/android/thresholds.yaml`）。

### 1.3 源码坐标对照表（给要读源码的人）

端上 Core 与适配器的**源码就在这个仓里**，坐标也是真的——
但这一列全是**源码坐标**：模块在仓里，**没有**发布成任何 artifact。
（**唯一**发布出去的坐标是 §1.2 的 `com.ro.core:ro-core-android:0.1.1`。）

| 构件 | 坐标 / 包名 | 在仓里的位置 | 发布状态 |
|---|---|---|---|
| 端上 Core（Kotlin / JVM） | `com.ro.core:ro-core:0.1.1` | `core/kotlin` | **源码坐标** —— ❌ 未发布成 artifact |
| 适配器 SPI | `com.ro.adapters:adapter-api:0.1.1` | `adapters/adapter-api` | **源码坐标** —— ❌ 未发布成 artifact（SPI 本体已**并进** §1.2 的 AAR） |
| AppsFlyer 适配器（Android） | `com.ro.adapters:ro-adapter-appsflyer-android:0.1.1` | `adapters/adapters/ro-adapter-appsflyer-android` | **源码坐标** —— ❌ 未发布成 artifact |
| 端上 Core（Swift） | SwiftPM 包 `RuntimeOrchestrator` | `core/swift` | **源码坐标** —— ❌ 未发布成 artifact |

> ⚠️ **但这些源码坐标今天不能直接依赖**，两件事要说清楚：
>
> 1. **Gradle**：这些模块只存在于源码树，没发布到任何仓库；
>    用 composite build 挂进来的接法**本机实测还有坑**——
>    同时挂 `core/kotlin` 与 `adapters` 时，端上 Core 的坐标能被替换，
>    **适配器的坐标不能**（会被当成「去 Maven 上找」）。
> 2. **SwiftPM**：它**只在仓库根目录找 `Package.swift`**（不支持子目录），
>    而本仓的 Swift 包在 `core/swift/` —— 所以**没法用远程 URL 加它**，
>    只有 clone 之后走**本地路径**（下面这条本机实测能解析）：
>
>    ```swift
>    dependencies: [
>        .package(path: "../ro/core/swift")
>    ]
>    ```
>
>    ```swift
>    .target(
>        name: "Game",
>        dependencies: [
>            .product(name: "RoCoreKit", package: "swift"),
>            .product(name: "RoCoreHost", package: "swift"),
>        ]
>    )
>    ```
>
>    ⚠️ **本地路径依赖的 `package:` 标签是目录名（`swift`），不是包名
>    （`RuntimeOrchestrator`）** —— 写错会报
>    `unknown package 'RuntimeOrchestrator' in dependencies of target 'Game'`。
>
> → 正式接入请用 §1.2 的发布件（这一列是给要读源码 / 改源码的人看的）。

---

## 2. 放一个 `orchestrator.yaml`

放在工程根目录（**进 Git**，它是结构契约）：

```yaml
version: 1

budgets:
  coldStartP95Ms: 2000
  initBudgetMs: 350

consent:
  mode: att            # iOS=att / Android=cmp / 手动=manual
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

> **`requires` 里带 `consent` 的 SDK，在同意之前绝不会初始化**——这是合规的硬保证。

### 编译成 `plan.bin`

```bash
ro-cli validate orchestrator.yaml      # 先校验
ro-cli build orchestrator.yaml --out app/src/main/assets/plan.bin
```

iOS 把 `plan.bin` 加进 target 的 resources（同名 `plan.bin`）。

> **YAML 不进包。** 只有编译后的 `plan.bin` 进包——客户端因此不需要 YAML/JSON 解析器。
> **同一份 YAML 在 Windows / macOS / Linux 上编译出的 `plan.bin` 字节完全一致**，
> 所以 CI 缓存与跨平台协作不会出问题。

---

## 3. 装一次编排器

### Android

```kotlin
class GameApplication : Application() {
    override fun onCreate() {
        super.onCreate()

        val planBytes = assets.open("plan.bin").use { it.readBytes() }
        RoOrchestrator.instance.install(context = this, planBytes = planBytes)
    }
}
```

### iOS

```swift
final class AppDelegate: NSObject, UIApplicationDelegate {
    func application(_ application: UIApplication,
                     didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]?) -> Bool {
        if let url = Bundle.main.url(forResource: "plan", withExtension: "bin"),
           let data = try? Data(contentsOf: url) {
            ROOrchestrator.shared.install(plan: data)
        }
        return true
    }
}
```

> **`plan.bin` 校验失败时会 fail-safe 降级为「全部手动初始化」**（你原来的老路径兜底），
> 绝不会崩溃。启动后看一眼日志确认 plan 被正确加载。

---

## 4. 接同意门闩（**最容易出错的一步**）

### iOS：把 ATT 调用迁过来

> ⚠️ **iOS 的系统 API 无法被 hook**，所以 `ATTrackingManager.requestTrackingAuthorization`
> 必须由你的代码调用，**结果**再喂给 RO。

```swift
import AppTrackingTransparency

func requestTrackingIfNeeded() {
    ATTrackingManager.requestTrackingAuthorization { status in
        ROOrchestrator.shared.onConsent(status == .authorized ? .granted : .denied)
    }
}
```

> **关键**：授权弹窗**出现之前**，所有 `requires: [consent]` 的 SDK 都不应该被初始化。
> 如果你看到 ATT 弹窗出来时归因 SDK 已经跑了，说明第 6 步没做干净。

### Android：CMP 回调里喂结果

```kotlin
// 你的 CMP（Google UMP / 自研）回调里：
RoOrchestrator.instance.onConsent(if (granted) RoConsent.GRANTED else RoConsent.DENIED)
```

### 用户撤回同意

⚠️ **「拒绝」与「撤回」是两件不同的事**（[`spec/gate-semantics.md`](../../spec/gate-semantics.md) §5.4）：

| | **拒绝**（denied） | **撤回**（revoked） |
|---|---|---|
| 含义 | 用户**一开始就没同意** | **同意过，之后又收回了** |
| Core 侧 | `denied(2)` | `denied(2)`（**同义**，Core 不区分） |
| 遥测 `state` | `denied` | **`revoked`**（归因上不能混） |
| 已初始化的 SDK | 没什么可停的（本来就没初始化） | **要停**（适配器收到 `onConsentDenied()`） |
| 门闩回升 | 有（之后同意 → 清 `skipped_mask`） | **没有**（撤回不是同意） |

```kotlin
// 拒绝：用户一开始就没同意
RoOrchestrator.instance.onConsent(RoConsent.DENIED)

// 撤回：同意过之后又收回 → **走独立入口**
RoOrchestrator.instance.onConsentRevoked()
```

> **撤回必须走独立入口**：只有宿主知道「这是撤回」，
> 才能（①）停掉**已经初始化**的追踪类 SDK、（②）在遥测里记 `revoked` 而不是 `denied`。
> 拿「拒绝」冒充撤回 → **已初始化的 SDK 不会被停用**（合规事故），
> 而且事后归因会把「撤回」算成「拒绝」。

---

## 5. 接登录态（可选，但游戏客户基本都要）

RO **不提供账号系统，只消费登录状态**——你登录成功 / 登出时告诉它一声：

```kotlin
RoOrchestrator.instance.onLoginChanged(RoLoginState.LOGGED_IN)
RoOrchestrator.instance.onLoginChanged(RoLoginState.LOGGED_OUT)
```

```swift
ROOrchestrator.shared.onLoginChanged(.loggedIn)
ROOrchestrator.shared.onLoginChanged(.loggedOut)
```

配 `requires: [login]` 的 SDK（例如支付 SDK、登录后才展示的广告位）会**等登录后才初始化**。
**RO 不携带任何用户标识**（不传 user_id，只传状态）。

> **登出也必须上报**——否则 `requires: [login]` 的 SDK 会在登出后仍保持已初始化。

---

## 6. **删掉原来手写的 SDK init 调用**（必做）

这是整个接入里**唯一不能省**的一步。

```kotlin
// ❌ 删掉这些
// AppsFlyerLib.getInstance().init(settings, listener)
// AppLovinSdk.initializeSdk(context)
// OneSignal.init(context, push)

class GameApplication : Application() {
    override fun onCreate() {
        super.onCreate()
        RoOrchestrator.instance.install(context = this, planBytes = planBytes)
        // 不再有任何 SDK 的 init 调用
    }
}
```

```swift
// ❌ 删掉这些
// AppsFlyerLib.start(with: options) { ... }
// ALSdk.startWithCompletionHandler { ... }
// OneSignal.initialize(self)
```

**为什么必须删**：留着就等于**绕过了门闩**——初始化时机不受 `plan.bin` 编排、耗时不进遥测、
崩溃不被隔离、审核时也无法说明"哪些 SDK 在什么条件下初始化"。

**怎么确认删干净**（不需要真机）：

```bash
ro-cli bypass-scan --path path/to/your/project
# 期望：0 findings
```

> `bypass-scan` 是**源码文本级**扫描，扫 `.kt` / `.java` / `.swift` / `.m` / `.cs` 里的
> 第三方 SDK 初始化调用。**它只看源码**——字节码级扫描是商业版的服务端能力，不在开源 CLI 里。
> 它的规则表来自 [`spec/sdk-enum.json`](../../spec/sdk-enum.json) 的 `init_anchors`。

---

## 7. 触发源

| 触发源 | 谁来触发 | 你要做什么 |
|---|---|---|
| `consent` | RO | 不用管——第 4 步喂了同意结果就会触发 |
| `firstFrame` | RO | 不用管——Android 用 Choreographer 首个 vsync，iOS 用 CADisplayLink 首个 vsync |
| `idle` | RO | 不用管——宿主空闲时触发，不占主线程 |
| `manual` | **你** | 业务想立刻初始化「手动那一批」SDK 时：<br>`RoOrchestrator.onManual()`（触发计划里 `trigger: manual` 的那些 SDK；**按单个 sdk_id 手动初始化**的接口目前**还没有**） |

> `manual` 也**必须走 RO**，不要自己去调 SDK 的 init——那还是绕过。

---

## 8. 验证

### 8.1 不需要真机

```bash
ro-cli validate orchestrator.yaml                  # 配置合法
ro-cli build orchestrator.yaml --out plan.bin      # 编译成功（可重复，字节一致）
ro-cli bypass-scan --path path/to/your/project     # 0 findings
```

再确认 `plan.bin` 真的进了包：解包 apk / .app，看 `assets/plan.bin` 是否存在。

### 8.2 ⚠️ 需要真机

| # | 验证什么 | 怎么做 | 需要什么 |
|---|---|---|---|
| 1 | **未同意时零追踪请求** | mitmproxy / Charles 抓包：未同意状态下，发往广告 / 归因域名的请求数 **= 0** | 真机 + 抓包环境 |
| 2 | **同意后正常初始化** | 同意后重跑，看归因回调 / 广告位 / 推送注册是否正常 | 真机 |
| 3 | **撤回同意热生效** | 设置里撤回同意 → 追踪类 SDK 立即停用，**无需重启** | 真机 |
| 4 | **登录后才初始化的 SDK** | 登录前后各抓一次包 / 看日志，确认登录前**未**初始化 | 真机 |
| 5 | **崩溃隔离** | 注入一个必崩的假 SDK → 游戏不崩、该 SDK 被熔断 | 真机 |
| 6 | **冷启动没有变慢** | `ro-cli perf-gate --report <报告> --thresholds harness/android/thresholds.yaml` | 真机 + 设备农场 |

> **第 6 项的阈值**（冷启动 p95 增量 ≤8ms / **release AAB 增量** ≤120KB / iOS 二进制增量 ≤150KB）是**预算**，
> 不是承诺——实际数字以你自己设备上的测量报告为准。
> 阈值真源 = 仓里的 `harness/android/thresholds.yaml`（`ro-cli perf-gate` 读的就是它）。
> 测量方法与 JSON 格式见 [`harness/PERF-REPORT-SCHEMA.md`](../../harness/PERF-REPORT-SCHEMA.md)。

---

## 9. 故障排查

| 症状 | 多半是 | 怎么查 |
|---|---|---|
| 日志说 plan 被拒绝 / 降级为手动初始化 | `plan.bin` 缺失、`format_version` / `core_abi_version` 不匹配、或 `static_hash` 对不上 | 确认 `plan.bin` 在包里；确认 core 与 plan 版本同源 |
| ATT 弹窗出现时归因已经跑了 | **第 6 步没删干净** | `ro-cli bypass-scan` 看 findings |
| 某个 SDK 一直不初始化 | 它的 `trigger` 没到，或 `requires` 的条件没满足 | 看遥测事件 `ro.sdk.init.skipped` 的原因码；`consent` 条件**永远不会**因超时而放行 |
| **用户先拒绝、后来在设置里同意，SDK 却再也不初始化** | 宿主在同意状态回升时**没有清 `skipped_mask`** | 这是宿主义务（`spec/core-abi.md` §5.2.1）：同意状态迁移到 `granted` 时必须清空整个 `skipped_mask` 再重新评估。宿主 SDK 已实现；自研宿主必须照做。完整规则见 [`spec/gate-semantics.md`](../../spec/gate-semantics.md) §6 |
| 登录后才初始化的 SDK 不动 | 登录状态没喂进来 | 确认登出时也调用了 `onLoginChanged(LOGGED_OUT)`；确认 `account_system` 不是 `own` 时已注入登录态 |
| 第一次启动正常，第二次就重复初始化 | 状态没持久化 / 被清 | `executed_mask` 由宿主持有，不要在每次启动重建 |
| 包体比预期大 | 引入了用不到的 adapter | 只保留实际用到的 adapter artifact |
| Android 构建报 `Duplicate class kotlin.jvm.internal.Intrinsics` | kotlin-stdlib **重复定义**（手工放的那份与客户工程里那份） | AAR **故意不含** stdlib；按 §1.2 放**与 POM 同版本**的那一份，且**只放一份** |
| 冷启动变慢了 | 某个 SDK 仍是 `trigger: firstFrame` 且耗时高 | 用 `ro-cli perf-gate` 的报告 + Instruments / Perfetto 归因（主计划 §6.1 的归因表） |

---

## 10. 你可能还想知道

| 想知道 | 看哪 |
|---|---|
| 配置字段的完整定义与错误码 | [`spec/orchestrator.schema.json`](../../spec/orchestrator.schema.json)、`spec/plan-format.md` |
| `plan.bin` 的字节布局 | [`spec/plan-layout.md`](../../spec/plan-layout.md) |
| 端上 Core 的行为契约 | [`spec/core-abi.md`](../../spec/core-abi.md) |
| 遥测上报了什么（以及**没**上报什么） | [`spec/telemetry-spec.md`](../../spec/telemetry-spec.md) |
| 性能测量口径与阈值 | [`harness/PERF-REPORT-SCHEMA.md`](../../harness/PERF-REPORT-SCHEMA.md) |
| 为什么是"编排"而不是"聚合" | [`docs/adr/ADR-001.md`](../../docs/adr/ADR-001.md) |
| 我们**不做**什么（能力边界） | [`docs/adr/ADR-006.md`](../../docs/adr/ADR-006.md) |

> **一句话**：RO 决定你的 SDK **什么时候**初始化；你的 SDK 照旧做自己的事。
> 接完之后，你的手写 init 调用应该归零。
