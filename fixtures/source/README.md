# `fixtures/source/` — 文本级 bypass 检测语料

> **本目录是 `ro-cli bypass-scan`（源码文本级）的测试语料。**
> 扫描器的规则表由 [`spec/sdk-enum.json`](../../spec/sdk-enum.json) 的 `init_anchors` 驱动；
> 本目录只提供**输入样本**与**期望结论**，扫描器实现不在本目录。
>
> **本目录的期望值已用真实实现（`ro-cli bypass-scan`）逐文件核对过**，
> 核对方式与结果见 §6。

---

## 1. 语料布局

```
fixtures/source/
  README.md              ← 本文件：语料说明与验收规则
  manifest.json          ← 机器可读的期望清单（CI 与扫描器消费）
  compliant/             ← 走门闩的 init 调用 → 期望 0 findings
  bypass/                ← 绕过门闩的 init 调用 → 期望 100% 被标记
  edge/                  ← 刁钻样本 → 逐文件枚举期望
```

| 目录 | 含义 | 期望结论 |
|---|---|---|
| `compliant/` | 初始化请求**交给 RO**，源码里不出现第三方 SDK 的 init 调用 | `clean`（0 findings） |
| `bypass/` | 直接调用锚点方法（`Application.onCreate` / `didFinishLaunchingWithOptions` 等），没有走门闩 | `flagged`（每个文件 ≥1 finding） |
| `edge/` | 文本里**出现**锚点形态、但**不是**调用；或调用被封装 / 被标记 deprecated / 命中判定规则的边界 | 逐文件枚举（见 §4） |

**文件数**：compliant 7 · bypass 8 · edge 9 · **合计 24 个语料文件**。

---

## 2. 语料里用的 RO 侧 API 约定

语料中出现的 RO 自身 API 名字（`RoOrchestrator.instance` / `ROOrchestrator.shared`，
`install` / `onConsent` / `onLoginChanged` / `init` / `gate`）是**本语料的书写约定**，
用于表达"初始化请求交给 RO"这一语义。

> **扫描器不得把 RO 自己的 API 当成命中。** 锚点只覆盖 `spec/sdk-enum.json` 里
> 第三方 SDK 的 `symbol` + `method` 组合，`RoOrchestrator` / `ROOrchestrator` 不在其中。
> 若扫描器把 `RoOrchestrator.instance.init(...)` 判成命中，那它一定是在按简单名 `init` 匹配——
> 那会立刻把 `compliant/` 全打成误报。

---

## 3. 验收规则

| # | 规则 | 判定 | v1 现状 |
|---|---|---|---|
| **R1** | `compliant/` 目录 **0 findings** | 逐文件断言 `expected == "clean"` 且 findings = 0 | ✅ 已满足 |
| **R2** | `bypass/` 目录 **100% 文件被标记** | 逐文件断言 `expected == "flagged"` 且 findings ≥ 1 | ✅ 已满足 |
| **R3** | `edge/` 目录**逐文件**满足枚举期望 | 见 §4 | ✅ 已满足 |
| **R4** | finding 必须**定位到调用点**（不是 import 行、不是注释、不是字符串字面量） | finding 的行号落在锚点调用表达式所在行 | ✅ 已满足 |
| **R5** | `target_sdk` 必须与 `spec/sdk-enum.json` 的 `sdk_id` 对齐 | finding 的 `sdk_id` 等于 manifest 里该文件的 `target_sdk` | ✅ 已满足 |
| **R6** | 锚点匹配必须**跨调用链** | `AppsFlyerLib.getInstance().init(...)` 要命中 | ✅ 已实现 |
| **R7** | 注释与字符串字面量必须被 **mask** 掉 | 注释 / 字符串里的锚点形态不产生 finding | ✅ 已实现 |
| **R8** | v1 按**简单类名**匹配 → 同名不同包**会被命中** | `edge/SameSimpleNameOtherPackage.kt` 判 flagged | ⚠️ 已知误报来源 |
| **R9** | v1 要求方法名后紧跟 `(` → Swift **尾随闭包不命中** | `edge/IosTrailingClosureMax.swift` 判 clean | ⚠️ 已知漏检来源 |

> **R4 是本语料真正的价值所在**。只报"这个文件有问题"没有用——
> 客户要的是「哪一行、哪个 SDK、绕过还是合规」。
>
> **R8 / R9 是本语料暴露出来的两条能力边界**：一个产生**误报**，一个产生**漏报**。
> 它们不是本语料的失败，是 v1 文本级扫描器（ADR-006）的固有局限——
> 语料的价值在于**把它们钉在可回归的位置**，而不是假装它们不存在。

### `expected` 的精确定义

| 值 | 定义 |
|---|---|
| `clean` | 该文件**产生 0 条 finding** |
| `flagged` | 该文件**至少产生 1 条 finding**（verdict 可以是 `bypass` 或 `suspect`） |

> `flagged` **不区分 verdict**，这是刻意的：v1 的 verdict 会随门闩标识启发式变化
> （见 §4 的 `IosDelegateGateTokenQuirk.swift`），而「这个文件有没有被发现」是稳定契约。
> 每个文件的具体 verdict 写在 `manifest.json` 的 `note` 里。

---

## 4. 逐文件期望

### `bypass/`（8 个 · 全部期望 flagged）

| 文件 | target_sdk | verdict（v1 实测） |
|---|---:|---|
| `LegacyAppsFlyerApplication.kt` | 0 | `bypass` |
| `LegacyMaxInit.kt` | 1 | `bypass` |
| `LegacyOneSignalInit.kt` | 2 | `bypass` |
| `LegacyFirebaseAnalyticsInit.java` | 3 | `bypass` |
| `LegacyBrazeInit.kt` | 6 | `bypass` |
| `IosLegacyAppsFlyerDelegate.swift` | 0 | `bypass` |
| `IosLegacyOneSignalDelegate.swift` | 2 | `suspect`（见 §4.2） |
| `IosLegacyMaxDelegate.swift` | 1 | `suspect`（见 §4.2） |

### `edge/`（9 个）

| 文件 | 期望 | verdict | 探的是什么 |
|---|---|---|---|
| `CommentedOutInit.kt` | `clean` | — | **注释里的调用不算调用**；同时覆盖「只有 import 没有调用」 |
| `StringLiteralInit.kt` | `clean` | — | **字符串字面量里的调用形态不算调用** |
| `KDocMention.kt` | `clean` | — | **KDoc 提及不算调用** |
| `ImportOnlyAnchor.kt` | `clean` | — | **只有 symbol 没有 method**（`getInstance()` 而非 `init`）不算命中；import 行本身不算命中 |
| `IosTrailingClosureMax.swift` | `clean` | — | **Swift 尾随闭包（无括号）不被 v1 命中** → 已知**漏检**来源（R9） |
| `SameSimpleNameOtherPackage.kt` | `flagged` | `bypass` | **同名不同包**（`com.example.push.OneSignal`）：v1 只按简单类名匹配 → 已知**误报**来源（R8） |
| `WrapperDelegation.kt` | `flagged` | `bypass` | **封装不是豁免**：调用被包一层业务方法，仍必须被标记 |
| `DeprecatedStillCalled.kt` | `flagged` | `bypass` | **`@Deprecated` 不是豁免**：deprecated 代码照样进包执行 |
| `IosDelegateGateTokenQuirk.swift` | `flagged` | `suspect` | **verdict 降级**：`AppDelegate` / `UIApplicationDelegate` 里的 `gate` 子串被判成门闩标识 |

### 4.2 两条 verdict 降级说明（重要）

v1 的「附近是否有门闩标识」判定是**裸子串匹配**，令牌表含 `gate`。
而 UIKit 的类型名 `AppDelegate` / `UIApplicationDelegate` 里恰好含有 `gate`：

```
final class AppDelegate: NSObject, UIApplicationDelegate {
    ...
    OneSignal.initialize(self)     // ← 上方 8 行内有 "gate" → verdict = suspect
```

后果：**iOS 侧的业务文件里，真实绕过可能被降级成 `suspect`**。
而在默认的 `--fail-on bypass` 语义下，`suspect` **不会**让 CI 失败。

> 这正是「文本级扫描只能发现明显绕过、不能证明门闩不可绕过」的具体体现
> （ADR-006）。把门闩标识改为**整词匹配**（并排除 `*Delegate` 这类类型名）即可消除，
> 本语料的 `IosDelegateGateTokenQuirk.swift` 会立刻从 `suspect` 变成 `bypass`——
> **那一刻语料失败是提醒，不是事故。**

---

## 5. 能力边界（必须写进验收说明）

> **合成语料只能证明功能正确性，证明不了「误报率 < 2%」。**

- 本目录的 24 个文件是**我们自建的合成样本**，覆盖的是**规则表本身**
  （锚点匹配、跨调用链、注释 / 字符串剥离、简单名匹配、门闩标识启发式）。
- 主计划 T2.4 / T6.1 的验收标准是「误报率 < 2%」。
  **误报率是相对真实代码库的比例**，只有拿真实客户工程跑才能测出来。
  合成语料无论多少个，都**无法**证明一个比例指标——
  我们写 1000 个负样本能让「合成集误报率 = 0%」，但那对真实工程没有任何预测力。
- 本目录里已经能看到这个道理：`SameSimpleNameOtherPackage.kt` 是**合成**的误报样本，
  它在真实工程里的对应物数量才是误报率的分子。
- 真实语料（真机产物、真实客户工程）**不放在本仓库**：
  ① 客户产物不可再分发；② 真实语料含第三方 SDK 二进制与商业信息。
  它们留在私有仓的私有语料目录，由服务端扫描链路测量误报率。
- **因此 T2.4 / T6.1 的验收必须写成两段**：
  ① **功能正确性** = 本目录（合成语料）检出率 100%、误报 0；
  ② **误报率 < 2%** = 真实语料测量，且**必须在验收说明里注明「该指标不由本目录证明」**。
  否则该验收标准不可达成。

---

## 6. CI 接线注意事项

> ⚠️ **本目录里含有**故意的**绕过样本**。对整个仓库跑 `bypass-scan` 时，
> 它必然报出 findings——**这不是缺陷，是语料的用途**。

因此：

| 场景 | 正确做法 |
|---|---|
| 全仓扫描（找客户代码里的绕过） | `ro-cli bypass-scan --path . --fail-on never`，并**排除本目录**；或只扫 `app/` / `src/` 等业务目录 |
| 跑本语料的回归 | 逐文件比对 `manifest.json` 的 `expected`（或按目录扫：`compliant/` 必须 0 findings；`bypass/` 必须 ≥1 finding/文件） |
| 客户工程 | 永远只扫客户自己的业务目录——**不要把 SDK 适配器目录算进去**（适配器层就是被门闩保护的那一层，扫描器按路径把它们判为 `compliant`） |

### 核对方式（本目录的期望值是怎么验出来的）

```bash
# 1) 扫描本目录，拿到逐条 finding
ro-cli bypass-scan --path fixtures/source --format json --report-out /tmp/scan.json

# 2) 逐文件比对：
#    findings = 0        → 该文件 expected 应为 "clean"
#    findings >= 1       → 该文件 expected 应为 "flagged"
#    并核对 finding.sdk_id 与 manifest 的 target_sdk 一致
```

---

## 7. 语料里覆盖到的锚点

| sdk_id | SDK | Android 锚点 | iOS 锚点 | 本目录覆盖 |
|---:|---|---|---|---|
| 0 | AppsFlyer | `com.appsflyer.AppsFlyerLib#init` | `AppsFlyerLib#start` | bypass(双端) / edge(封装) / edge(简单名) |
| 1 | AppLovin MAX | `com.applovin.sdk.AppLovinSdk#initializeSdk` | `ALSdk#startWithCompletionHandler` | bypass(双端) / edge(尾随闭包) |
| 2 | OneSignal | `com.onesignal.OneSignal#init` | `OneSignal#initialize` | bypass(双端) / edge(简单名·降级) / edge(deprecated) |
| 3 | Firebase Analytics | `com.google.firebase.analytics.FirebaseAnalytics#getInstance` | `FIRAnalytics#configure` | bypass（Android，Java 语料） |
| 4 | Crashlytics | `com.google.firebase.crashlytics.FirebaseCrashlytics#getInstance` | — | — |
| 5 | Adjust | `com.adjust.sdk.Adjust#init` | `Adjust#initSdk` | — |
| 6 | Braze | `com.braze.Braze#initialize` | — | bypass（Android） |
| 7 | Amplitude | `com.amplitude.Amplitude#initialize` | — | — |
| 8 | Unity Ads | `com.unity3d.ads.UnityAds#initialize` | — | — |

> **未覆盖的锚点不是遗漏，是优先级**：v1 的 4 个 managed SDK（AppsFlyer / MAX / OneSignal / Firebase Analytics）
> 已全覆盖；其余 5 个属于 advisory 覆盖，可在需要时按同一模板补语料。
> **锚点表本身以 [`spec/sdk-enum.json`](../../spec/sdk-enum.json) 为准**——
> 若枚举表新增了锚点，本目录需要同步补语料，否则新锚点等于**没有回归保护**。

---

## 8. 语料维护约定

1. **新增 SDK 锚点时，同步补 `bypass/` 至少 1 条 + `edge/` 至少 1 条**（否则新锚点没有回归保护）。
2. **语料只放合成样本**：不得放入真实客户代码、真实产物、或第三方 SDK 二进制。
3. **语料文件保持"小而真实"**：每个文件模拟一种真实工程里会遇到的写法，
   不要为了凑数量复制粘贴同一个文件。
4. **manifest.json 是唯一期望来源**：README 里的表是给人看的，CI 读 `manifest.json`。
5. **改动扫描器的判定逻辑（锚点匹配 / mask / 门闩标识启发式）后，必须重跑本语料**——
   本目录存在的意义就是**让那种改动立刻显形**。
6. **门禁与常驻变异自检**：`crates/ro-scan/tests/fixture_corpus.rs` 逐条断言 manifest 并检查未登记 fixture；其中 `the_gate_rejects_every_manifest_mutation` 每次 `cargo test` 都向内存 manifest 副本注入 6 类已知漂移（各须恰好产生 1 个问题并点名理由）+ 1 条 note-only 对照，防止门禁本身退化成空转。
