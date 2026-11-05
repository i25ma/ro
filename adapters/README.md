# RO 适配器层（adapters）

> RO 不认识任何具体 SDK，只认识 [`RoAdapter`](spec/adapter-interface.md) 这一个接口。
> 一个 adapter 把「某个 SDK 的初始化」包成 RO 能统一编排的 **一次调用**。

本目录是 **独立 Gradle 构建**（`settings.gradle.kts` + `build.gradle.kts`），
不依赖 `ro` 的其它构建，也不依赖任何第三方 SDK。

---

## 1. 目录地图

| 路径 | 内容 | 是否进客户端产物 |
|---|---|---|
| `adapter-api/` | 共享接口：`RoAdapter` / `RoContext` / `RoAdapterException` / `RoAdapterFactory` / `RoAdapterDeclaration` / `RoConsentHook` / `RoIosPlatformGuard` | ✅ 进 |
| `adapter-api-ts/` | **TypeScript 版适配器 SPI**（Web 端唯一真源）：`RoAdapter` / `RoAdapterContext` / `RoAdapterRegistry` / `createRoAdapterRegistry` | ✅ 进 |
| `adapters/ro-adapter-<sdk>-<platform>/` | **9 个真实适配器**（4 个 SDK × 2 个平台 + Crashlytics-Android），每个一个独立 artifact | ✅ 进（按需） |
| `adapters-web/` | **Web 端（TypeScript）适配器**：`ro-adapter-ga4-web` / `ro-adapter-facebook-pixel-web` + 编排端到端用例 | ✅ 进（按需） |
| `adapters/registry/` | 构建期生成风格的注册表（`create(adapterId)`，**零反射**） | ✅ 进 |
| `stubs/` | 第三方 SDK 的 **编译期替身** | ❌ **不进**（`compileOnly`） |
| `testkit/` | 零依赖断言 + `main()` 测试运行器 | ❌ 不进 |
| `conformance/` | 一致性套件（C1–C7）+ 静态源码扫描器 + 反面样本 | ❌ 不进 |
| `adapter-sdk/` | 第三方写新适配器的 **模板工程** | 复制后改名 |
| `docs/` | 边界说明、Unity/Cocos 桥接契约 | ❌ 不进 |

---

## 2. 适配器 ↔ SDK ↔ 平台 对照表

编号取自 [`spec/sdk-enum.json`](../spec/sdk-enum.json) 与 [`spec/adapter-enum.json`](../spec/adapter-enum.json)。

| SDK | `sdk_id` | 平台 | `adapter_id` | artifact | 主线程 | 初始化锚点 |
|---|---|---|---|---|---|---|
| AppsFlyer | 0 | Android | **0** | `ro-adapter-appsflyer-android` | ❌ false | `com.appsflyer.AppsFlyerLib#init(Settings, ConversionListener)` |
| AppsFlyer | 0 | iOS | **1** | `ro-adapter-appsflyer-ios` | ❌ false | `AppsFlyerLib#start(Options, completionHandler:)` |
| AppLovin MAX | 1 | Android | **2** | `ro-adapter-max-android` | ❌ false | `com.applovin.sdk.AppLovinSdk#initializeSdk(Context)` |
| AppLovin MAX | 1 | iOS | **3** | `ro-adapter-max-ios` | ❌ false | `ALSdk#startWithCompletionHandler(MediationInitCompletionHandler)` |
| OneSignal | 2 | Android | **4** | `ro-adapter-onesignal-android` | ❌ false | `com.onesignal.OneSignal#init(Context, OneSignalPush)` |
| OneSignal | 2 | iOS | **5** | `ro-adapter-onesignal-ios` | ❌ false | `OneSignal#initialize(_:pushNotification:)` |
| Firebase Analytics | 3 | Android | **6** | `ro-adapter-firebase-analytics-android` | ❌ false | `com.google.firebase.analytics.FirebaseAnalytics#getInstance(Context)` |
| Firebase Analytics | 3 | iOS | **7** | `ro-adapter-firebase-analytics-ios` | ❌ false | `FIRAnalytics#configure()` |

**为什么 `requiresMainThread` 全是 `false`**：

- **AppsFlyer**：init 不触碰 UI、不需要 Looper，放到工作线程可避免阻塞首帧；
- **MAX**：主计划 **T3.4** 明确要求「初始化移出主线程」；
- **OneSignal**：v5 的 init 立即返回，注册/握手由 SDK 自己的后台调度器完成；
- **Firebase Analytics**：`getInstance` / `configure` 触发的是懒初始化（磁盘 I/O）。

> ⚠️ `requiresMainThread` 属于 spec §8 的 **C2**：自动化只能校验「声明值 == 评审基线」，
> **基线本身是否与真机约束相符必须人工在真机复核**（见 [`conformance/MANUAL-REVIEW.md`](conformance/MANUAL-REVIEW.md)）。

### iOS 适配器的形态（重要）

iOS 的 **可交付产物是 Swift 实现**（`ro/core/swift`，由 core owner 负责）。
本仓的 Kotlin iOS 适配器是 **契约锚点**，负责：

1. 固定 `sdk_id` / `adapter_id` / 入口符号与签名 → conformance 能 **自动** 校验「Swift 侧必须实现同一个入口」；
2. 让 iOS 与 Android 复用 **同一套** conformance 规则；
3. 给出可执行的参考实现。

它 **不进 iOS 产物**。iOS 侧的 `RoAdapter` 是 Swift 协议（spec §3.2），字段语义与 Kotlin 端一致。

### Web 端适配器（TypeScript · 主计划 T7.5）

Web 端有**自己的 SPI 与自己的适配器目录**：

| | 位置 | 说明 |
|---|---|---|
| **SPI 唯一真源** | `adapters/adapter-api-ts/` | TypeScript 版 `RoAdapter` / `RoAdapterContext` / `RoAdapterRegistry` —— **对等物**是 Kotlin 的 `adapter-api/`（见 [`spec/adapter-interface.md`](../spec/adapter-interface.md) §3.0 / §3.3） |
| **适配器** | `adapters/adapters-web/ro-adapter-<sdk>-web/` | `ro-adapter-ga4-web`（`sdk_id 9` / `adapter_id 18`）与 `ro-adapter-facebook-pixel-web`（`sdk_id 10` / `adapter_id 19`） |
| **编排端到端用例** | `adapters/adapters-web/test/` | 证明「**初始化时机可编排**」：同一份计划里 GA4 等 `consent`、Facebook 等 `firstFrame` → 同意那一刻只初始化前者，首帧到达才初始化后者 |

**为什么 SPI 要单独一个包，而不放进某个绑定包里**：
把 SPI 放在 Cocos 包里会让「通用 Web 适配器」反过来依赖一个 Cocos 包 ——
**那种依赖方向是错的**。所以 `@ro/cocos` 改为**再导出** `adapter-api-ts` 的那份。

**Web 端与移动端的三处刻意差异**（详见 spec §3.3.2）：

| | Kotlin / Swift | TypeScript / Web |
|---|---|---|
| `requiresMainThread` | 有 | **没有** —— 浏览器是单线程的，「要不要在主线程」由**计划**携带（`plan.bin` 的 `on_main_thread` 位）、由**宿主**读 |
| 超时预算 | 单独参数 | 在 `RoAdapterContext.timeoutMs` 里（**仍然是宿主算好的**，适配器不读时钟） |
| init 失败 | 抛异常 | 抛异常 / 返回 rejected Promise |

**门禁**：`scripts/check-web-adapters.sh`（三方对账 + 适配器红线扫描 + 编排端到端 + **31 条变异自检**）。

---

## 3. artifact 命名规范

```
ro-adapter-<sdk>-<platform>
```

- `<platform>` ∈ `android` | `ios` | `web`
- 名字 **必须** 与 `spec/adapter-enum.json` 里的 `artifact` 完全一致，否则构建期报 `E010 ADAPTER_MISSING`；
- 每个适配器一个独立 artifact（AAR / XCFramework / npm 包）——**未使用的 SDK 不会进入游戏包体**，
  这是 RO「包体增量 ≤120KB」承诺的实现基础。

---

## 4. ⚠️ stub 依赖警告（务必读）

**第三方 SDK 的二进制不可获得、也不可再分发。**
因此本仓的做法是：

- 在 `stubs/` 里写一份 **最小的同名 Kotlin 声明**（例如 `object AppsFlyerLib { fun getInstance(): AppsFlyerLib; fun init(...) }`）；
- 适配器模块用 **`compileOnly(project(":stubs"))`** 引用它。

`compileOnly` 的含义是：

| 维度 | 结果 |
|---|---|
| 编译期 | 替身 **可见**，适配器能正常编译 |
| 打包 | 替身 **不进** 适配器 artifact，也 **不传递给** 下游工程 |
| 运行时 | 真机上由 **真实 SDK** 提供同名类 |

> **替身只是编译期站位符，不是 SDK 的实现，也不代表真实 API 的签名。**
> 真实接入时必须：
> 1. 删除 `stubs/` 模块；
> 2. 把 `compileOnly(project(":stubs"))` 换成真实坐标，例如
>    `compileOnly("com.appsflyer:appsflyer-sdk:<version>")`；
> 3. 以该版本的官方文档为准，核对方法签名与行为。

`stubs/` 里唯一的 **替身专用** API 是 `AppsFlyerLib.relayTrackingState(...)`：
真实 AppsFlyer **没有** 这个方法，它只用来表达「宿主显式同意状态 → 转发给 SDK」这个动作。
真实接入时要么换成该版本实际提供的等价调用，要么删掉它（钩子退化为 no-op，同样合规）。

---

## 5. 怎么加一个新适配器

完整清单见 [`adapter-sdk/README.md`](adapter-sdk/README.md)（镜像 spec §9），要点：

1. 在 `spec/sdk-enum.json` 追加 SDK（**只增不改**，拿新 `sdk_id`）；
2. 在 `spec/adapter-enum.json` 追加两个 adapter（android + ios），拿新 `adapter_id`；
3. 复制 `adapter-sdk/` 模板 → 填 `init()` 实现；
4. 跑 `scripts/check-adapters-conformance.sh`（它会替你核对「目录 ↔ include ↔ 注册表 ↔ `when` 映射 ↔ 枚举表 ↔ 被测清单」**六方一致**，并真跑 conformance）；
5. 在宿主 `orchestrator.yaml` 里加一条 `sdks[]` 记录；
6. `ro-cli validate` → `ro-cli build` → 真机验证。

**预计耗时 ≤2 人天**（详见模板 README 的分项估算）。

**Web / TypeScript 端**走的是**另一条分支**（没有 Gradle、没有构建期生成）：
在 `sdk-enum.json` 追加 SDK（并给它加一条 `platform: "web"` 的初始化锚点）→
在 `adapter-enum.json` 追加 `platform: "web"` 的 adapter →
在 `adapters/adapters-web/` 建包并实现 `RoAdapter`（**从 `@ro/adapter-api` 引入，不许自己定义一份**）→
写单测 → `scripts/check-web-adapters.sh` 绿。
详见 [`spec/adapter-interface.md`](../spec/adapter-interface.md) §9。

---

## 6. 构建与测试

本仓 **不携带 gradle wrapper**（wrapper jar 无法在离线环境可靠生成）。

**Gradle 版本只有一处真源**：[`gradle-version.txt`](gradle-version.txt)（当前 `8.14.3`）。
转发脚本会**校验实际版本与它一致** —— 版本漂了直接报错，而不是「能跑就算」。
（CI 的 `adapters` 作业也从这个文件读版本再装 Gradle，两边不会各跑各的版本。）

用本机 Gradle：

```bash
# Windows
set JAVA_HOME=D:\workspace\learn\ai\.toolchain\jdk-17.0.20.1+1
D:\workspace\learn\ai\.toolchain\gradle-8.14.3\bin\gradle.bat -p ro\adapters build

# 或者用转发脚本（自动找本机 Gradle 与 JDK 17，找不到会给出可操作的报错）
ro\adapters\gradlew.cmd build

# CI 上：没有 RO_GRADLE_HOME / GRADLE_HOME 时，回退到 PATH 上的 `gradle`
RO_GRADLE_HOME=/opt/gradle/8.14.3 ro\adapters\gradlew.sh roTestAll
```

> **Windows 上想要可读的构建日志**（测试输出含中文）：先设 `JAVA_OPTS=-Dfile.encoding=UTF-8`，
> 否则 Gradle **客户端** 会按系统 ANSI 代码页输出，中文会变成乱码。
> ```powershell
> $env:JAVA_HOME='D:\workspace\learn\ai\.toolchain\jdk-17.0.20.1+1'
> $env:JAVA_OPTS='-Dfile.encoding=UTF-8'
> & 'D:\workspace\learn\ai\.toolchain\gradle-8.14.3\bin\gradle.bat' -p ro\adapters build --console=plain
> ```

常用任务：

| 任务 | 作用 |
|---|---|
| `build` | 编译全部模块 + 跑全部 `roTest` |
| `:adapters:<artifact>:roTest` | 跑单个适配器的单测 |
| `:conformance:roTest` | 跑一致性套件 + 静态扫描器测试 |
| `roTestAll` | 显式跑全部模块的 `roTest` |

**测试框架**：不用 JUnit / kotlin-test（两者都要从远端解析，离线不可用）。
统一用 **纯 `main()` 运行器**（`testkit` 模块 + Gradle `JavaExec` 任务 `roTest`），
失败以非 0 退出码结束，Gradle 任务随之失败。

**依赖**：只有 Kotlin stdlib。Kotlin 插件 2.2.10（与本机 Gradle 缓存一致）。

### 6.1 门禁：适配器层 conformance

```bash
scripts/check-adapters-conformance.sh
```

它闭合六件事：

| # | 环节 | 挡住什么 |
|---|---|---|
| ⓪ | **CI 接线**：`ci.yml` 与 `scripts/run-all.sh` 里**各恰好一处**调用它（**注释行不算**） | 接线断了没人会注意到 —— 门禁照样全绿，只是从此不再有 CI 侧的对应 |
| ① | **结构对账（六方）**：磁盘上的适配器模块目录 ↔ `settings.gradle.kts` 的 `include` ↔ 注册表 `registeredAdapterIds` ↔ 注册表 `create()` 的 `when` 映射 ↔ `spec/adapter-enum.json` ↔ conformance 的被测清单 | **模块目录存在却没被 `include`** → gradle 根本不编译它 → 它不在注册表里 → 客户按枚举表配了它就会拿到 `adapter_not_found`；**`when` 与 `registeredAdapterIds` 漂了** → `create()` 能返回一个「注册表说没注册」的适配器 |
| ② | **每个适配器模块都声明了 `mainClass`** | 它的 `roTest` 被 `SKIPPED` → **一个用例都没跑**，而 `roTestAll` 照样 BUILD SUCCESSFUL |
| ③ | **conformance 套件真跑**（通过数 > 0） | 退出码 0 ≠ 跑了检查项 —— **空转不算通过** |
| ④ | **适配器全量测试真跑**，且**每个模块都有真跑过的用例** | 某个模块的用例被删空 / 被 `SKIPPED` → 逃逸 |
| ⑤ | **变异自检**（**22 条**） | 守卫自己全绿 ≠ 它真的会红 —— 注入缺陷 → 每一轮都必须报红**并点名正确的理由** |

> ⚠️ **门禁输出不是 UTF-8**：Windows 上 Gradle 把子进程输出**重编码成控制台代码页**（GBK），
> Linux 上是 UTF-8 → 判定器**逐行容错解码**（UTF-8 → GBK → 替换字符）。
> 解析只认 **ASCII 结构**（`> Task :path:roTest` 与汇总行里的数字位），**不按中文词匹配**。

### 6.2 复现：纯 Android 工程「一行代码接入」（T3.2）

验收标准是「纯 Android 工程一行代码接入；Kotlin/Java 均可用」。
验证工程刻意放在**仓外** —— 验的是「产物能不能被**消费**」，
仓内模块自引自己那种自证没有意义（没人执行的 fixture 会静默腐烂，所以不提交进仓）。

```bash
# 1. 打出四个普通 jar（SPI / 注册表 / 一个适配器 / 第三方 SDK 的编译期替身）
gradle -p ro/adapters :adapter-api:jar :adapters:registry:jar \
       :adapters:ro-adapter-appsflyer-android:jar :stubs:jar
# 产物落在 <module>/build/libs/<artifact>-0.1.0.jar

# 2. 新建一个最小纯 Android 应用工程
#    （AGP 8.7.3 / compileSdk 35 / minSdk 24 / Gradle 8.14.3 / JDK 17）
#    把四个 jar 放进 app/libs/，当**普通依赖**引进来：
#      implementation    libs('adapter-api-0.1.0.jar')
#      implementation    libs('ro-adapter-registry-0.1.0.jar')
#      implementation    libs('ro-adapter-appsflyer-android-0.1.0.jar')
#      testImplementation libs('stubs-0.1.0.jar')
#    —— 不需要任何 RO 专有的 Gradle 插件，也不需要 includeBuild

# 3. 接入方的**全部**适配器代码是一行：
#      Kotlin:  RoAdapterRegistry.create(sdkId = 0, adapterId = 0)
#      Java:   RoAdapterRegistry.INSTANCE.create(0, 0)

# 4. 真跑
gradle :app:assembleDebug :app:testDebugUnitTest
```

**实测结果**（2026-11-05）：`assembleDebug` 成功（APK 848 KB）+ `testDebugUnitTest`
**3 条用例全绿**（Kotlin 2 条 + Java 1 条，含「SDK 初始化锚点确实被调」
与「编号不自洽时返回 `null`，而不是给一个编号错位的适配器」）。

> ⚠️ **顺带验出一条兼容性事实**：适配器 jar 是 **JVM 17 字节码**，
> 而 Android 的 **D8 能直接 dex** → 适配器 artifact 在 Android 侧**不需要**降级到 Java 8/11。

> ⚠️ **口径**：**真机上的真实 SDK 二进制**不在验证范围内（用 `stubs` 顶替）——
> 真机上要换成 `com.appsflyer:appsflyer-sdk:<version>`。那属于 T3.3 的真机验收，不在 T3.2。

---

## 7. 边界与红线

| 谁 | 做什么 |
|---|---|
| **RO Core** | 决定「这个 SDK 现在该不该初始化」——门闩、依赖、预算、trigger |
| **RO 宿主** | 执行动作：切线程、超时、异常隔离、遥测 |
| **适配器** | 只做「怎么初始化这个 SDK」 |
| **第三方 SDK** | 它自己的一切行为 |

适配器 **禁止**：自行判断同意状态 / 在 init 之外发请求 / 读系统时钟做业务判断 /
持有跨会话可变状态 / 调用别的 SDK。

细则与 before/after 代码示例见 [`docs/gate-boundary.md`](docs/gate-boundary.md)。

---

## 8. 相关文档

| 文档 | 内容 |
|---|---|
| [`spec/adapter-interface.md`](../spec/adapter-interface.md) | 适配器契约（唯一真源） |
| [`conformance/README.md`](conformance/README.md) | C1–C7 一致性套件；**哪些自动化、哪些只能人工** |
| [`conformance/MANUAL-REVIEW.md`](conformance/MANUAL-REVIEW.md) | 人工评审清单 |
| [`adapter-sdk/README.md`](adapter-sdk/README.md) | 写新适配器的分步清单与工时估算 |
| [`docs/gate-boundary.md`](docs/gate-boundary.md) | 「Core 决定是否 / 适配器决定怎么」的边界 |
| [`docs/unreal-engine-bridge.md`](docs/unreal-engine-bridge.md) | Unity / Cocos 如何经 JNI / ObjC 触达同一套适配器 API（契约，非实现） |
