# 客户端形态档案（Client Profiles v1）

> **本文件描述「游戏客户端可以长成什么样」，以及 RO 在每种形态下的行为。**
> 它是 **事实参考**，不是推荐清单，也不是营销材料。
>
> - 上游权威：[`spec/core-abi.md`](../spec/core-abi.md) §2 / §4 / §5（调度语义）
> - 门闩语义：[`spec/gate-semantics.md`](../spec/gate-semantics.md)（同意的四态与降级）
> - 遥测边界：[`spec/telemetry-spec.md`](../spec/telemetry-spec.md) §7.2（明确禁止采集）
>
> **冲突时以 `core-abi.md` 为准。** 本文件 **不新增** 调度语义。

---

## 1. 适用范围与所有权

| 谁 | 拥有什么 | 不拥有什么 |
|---|---|---|
| **RO Core** | 「这个 SDK 现在该不该初始化」的**判定** | 登录态的采集、同意弹窗、账号系统 |
| **宿主执行层** | 登录态 / 同意态的**采集与翻译**、超时计时、状态迁移 | 调度算法 |
| **适配器** | 把「初始化」翻译成具体 SDK 调用 | **绝不** 判断同意状态（[`spec/adapter-interface.md`](../spec/adapter-interface.md) §5.1） |

> **红线**：全仓只有 **一个** 门闩持有者，就是宿主。
> 第二个门闩不会有统一的撤销 / 重试语义。

**本文件描述的两种「状态源」**：

| 状态源 | 影响的维度 | 宿主必须实现的最小契约 |
|---|---|---|
| **登录态来源** | `requires: [login]` | 一次「三值状态」推送 |
| **同意态来源** | `requires: [consent]` | 一次「三值状态」推送 |

两者都只传 **状态**，不传任何身份信息（见 §6）。

---

## 2. 状态的三值闭集

Core 侧只有三值（`core-abi.md` §2）：

| 登录态 | 值 | 含义 |
|---|---|---|
| `unknown` | 0 | 还在等（不知道） |
| `logged_in` | 1 | 已登录 |
| `logged_out` | 2 | 已登出 / **等不到了** |

| 同意态 | 值 | 含义 |
|---|---|---|
| `unknown` | 0 | 还没表态（含超时） |
| `granted` | 1 | 已同意 |
| `denied` | 2 | 已拒绝 **或** 已撤销（Core 侧同义，`gate-semantics.md` §2.3） |

> ⚠️ **`logged_out` 是超时信号，不是「用户真的登出了」**。
> 宿主无法区分这两者（`core-abi.md` §5.3 末段的已知简化）。
> 区别只体现在 `on_condition_timeout` 的策略上。

---

## 3. 登录态来源形态（4 种）

> **共同点**：四种形态最终都只做同一件事——把一个 `Int` 推给
> `RoLoginSource.onLoginChanged(state: Int)`（`core/kotlin/.../core/login/RoLoginSource.kt`）。
> **RO 不关心状态是怎么来的**，只关心它什么时候到、是什么值。

### 3.1 L1 —— 客户自有账号系统回调

**客户实现**：`CallbackLoginSource(downstream: RoLoginSource)`，在 **自己的登录 / 登出回调** 里调 `onLoginChanged(state)`。

```kotlin
val source = CallbackLoginSource(coordinator)
// 客户的登录成功回调里：
source.onLoginChanged(RoLoginState.LOGGED_IN)
// 客户的登出回调里（**必须**）：
source.onLoginChanged(RoLoginState.LOGGED_OUT)
```

| | |
|---|---|
| **RO 需要宿主提供** | 登录成功与 **登出** 两次推送 |
| **RO 不需要** | 账号 ID、token、昵称、头像、任何账号字段 |
| **忘记上报的后果** | **漏报登出** → `login_state` 停在 `logged_in`，`requires: [login]` 的 SDK 在登出后 **仍保持已初始化**；`executed_mask` 保证它 **不会** 被二次初始化，也 **不会** 被重新初始化到登出后的账号上下文里 |

### 3.2 L2 —— token 存在性观察者

**客户实现**：`TokenPresenceProbe.hasSessionToken(): Boolean` —— **只回答有 / 无**；
并在凭据变化时调 `TokenPresenceLoginSource.refresh()`。

```kotlin
val source = TokenPresenceLoginSource(coordinator, object : TokenPresenceProbe {
    override fun hasSessionToken(): Boolean = myAccount.hasSession()
})
source.refresh()   // 凭据变化时调一次
```

| | |
|---|---|
| **RO 需要宿主提供** | 「现在有没有会话凭据」的答案（布尔）+ `refresh()` 的调用时机 |
| **RO 不需要** | token **本身**、token 的内容、token 的有效期、刷新方式 —— 凭据 **永远留在客户那边** |
| **忘记上报的后果** | `refresh()` 不调 → 状态停在旧值；**探针说「有」但实际已失效** → RO 认为已登录 → `requires: [login]` 的 SDK 在凭据失效后仍保持已初始化 |

> ⚠️ 这个形态的**正确性完全依赖探针**。RO 拿不到 token，因此 **无法** 自己发现凭据失效。

### 3.3 L3 —— 宿主轮询

**客户实现**：`LoginStateProvider.currentLoginState(): Int`，宿主在自己的定时器里调 `PolledLoginSource.poll()`。

```kotlin
val source = PolledLoginSource(coordinator, object : LoginStateProvider {
    override fun currentLoginState(): Int =
        if (myAccount.isSignedIn) RoLoginState.LOGGED_IN else RoLoginState.LOGGED_OUT
})
source.poll()   // 定时器里调
```

| | |
|---|---|
| **RO 需要宿主提供** | 状态查询接口 + **轮询周期**（由宿主定，RO 不定） |
| **RO 不需要** | 轮询的实现细节、账号系统的任何内部状态 |
| **忘记上报的后果** | `poll()` 不调 → 状态 **永远是初始值** `unknown` → `requires: [login]` 的 SDK **永远 pending**（不会初始化）；轮询周期过长 → 状态滞后，SDK 初始化被推迟到下一个轮询点 |

> ⚠️ 轮询周期直接决定 `requires: [login]` 的 SDK **晚多久**才初始化。
> 它是 **延迟**，不是 **失败**。

### 3.4 L4 —— 宿主推送状态

**客户实现**：直接实现 `RoLoginSource`（`fun onLoginChanged(state: Int)`），
在状态变化时推给 RO。

```kotlin
// 客服代登录 / 运营后台推送 / 跨端账号状态同步：
coordinator.onLoginChanged(RoLoginState.LOGGED_IN)
```

> **RO 侧的中枢 `RoLoginCoordinator` 本身就是这个形状**（它实现 `RoLoginSource`）。
> L1 / L2 / L3 的 `downstream` 通常就是它。

| | |
|---|---|
| **RO 需要宿主提供** | 一次三值状态推送 |
| **RO 不需要** | 状态是怎么算出来的（客户自己知道） |
| **忘记上报的后果** | 同 L1：**漏报登出** → `login_state` 停在 `logged_in` |

### 3.5 四种形态的对比

| 形态 | 客户要写的代码 | 状态延迟 | RO 侧入口 |
|---|---|---|---|
| **L1** 账号系统回调 | `CallbackLoginSource` + 两次调用 | 实时 | `RoLoginSource.onLoginChanged` |
| **L2** token 观察者 | `TokenPresenceProbe` + `refresh()` | 取决于客户何时 refresh | `RoLoginSource.onLoginChanged` |
| **L3** 宿主轮询 | `LoginStateProvider` + 定时 `poll()` | **轮询周期** | `RoLoginSource.onLoginChanged` |
| **L4** 宿主推送 | 实现 `RoLoginSource` | 实时 | `RoLoginSource.onLoginChanged` |

> **归一化与超时由 RO 统一做**，与形态无关：
> `RoLoginCoordinator` 只认三个合法值，其余一律按 `unknown` 处理
> （`RoLoginCoordinator.normalize`）。

---

## 4. 同意态来源形态（按平台）

> **共同点**：三种形态最终都只做同一件事——把一个 `Int` 推给编排器的同意入口。
> 门闩回升（「先拒绝 → 后同意」要能热生效）是 **宿主的义务**，
> 编排器已经实现（`RoOrchestrator.onConsentChanged`），**来源侧不要重复实现**。

### 4.1 iOS —— ATT（App Tracking Transparency）

| | |
|---|---|
| **来源** | `ATTrackingManager.requestTrackingAuthorization` 的回调 |
| **RO 需要宿主提供** | 授权结果（`.authorized` → `granted`；其余 → `denied`） |
| **调用** | `RoCoreHost.RoOrchestrator.onConsentChanged(state: RoConsentState)`（Swift）／ Android 侧对应 `com.ro.core.host.RoOrchestrator.onConsentChanged(consentState: Int)` |
| **RO 不需要** | IDFA、归因回执、任何 ATT 的原始 payload |
| **忘记上报的后果** | `consent_state` 停在 `unknown` → `requires: [consent]` 的 SDK **全部被跳过**（reason `consent_unknown`）；表现为「归因 SDK 永远不跑」 |

> ⚠️ **iOS 的系统 API 无法被 hook** —— `requestTrackingAuthorization` 必须由客户调用，
> RO 只能 **消费结果**。

### 4.2 Android —— CMP / UMP

| | |
|---|---|
| **来源** | Google UMP 或自研 CMP 的同意回调 |
| **RO 需要宿主提供** | 同意结果（`granted` / `denied`） |
| **调用** | `com.ro.core.host.RoOrchestrator.setConsent(consentState)`（等价于 `onConsentChanged`）；或经 `RoTriggers.onConsentChanged(consentState)` |
| **RO 不需要** | CMP 的 IAB TCF 字符串、同意字符串的原文 |
| **忘记上报的后果** | 同上：`unknown` → 追踪类 SDK **全部被跳过** |

### 4.3 手动（游戏内开关）

| | |
|---|---|
| **来源** | 游戏设置页的开关 |
| **RO 需要宿主提供** | 开关状态 |
| **调用** | `com.ro.core.host.RoOrchestrator.onConsentChanged(consentState: Int)`（`RoConsentState.GRANTED` / `RoConsentState.DENIED`） |
| **RO 不需要** | 开关的 UI、默认值、存储位置 |
| **忘记上报的后果** | 同上 |

> ⚠️ **「撤回」不是「拒绝」，走另一个入口**
> --------------------------------------------------------
> 设置页里「用户把已经给过的同意收回」= **revoked**，**不是** denied
> （[`spec/gate-semantics.md`](../spec/gate-semantics.md) §5.4）：
>
> | | 拒绝（denied） | **撤回（revoked）** |
> |---|---|---|
> | Core 侧 | `denied(2)` | `denied(2)`（**同义**） |
> | 遥测 `state` | `denied` | **`revoked`** |
> | 已初始化的 SDK | 没什么可停的 | **要停**（适配器收到 `onConsentDenied()`） |
>
> **调用**：`com.ro.core.host.RoOrchestrator.onConsentRevoked()`（Kotlin）
> ／ `RoCoreHost.RoOrchestrator.onConsentRevoked()`（Swift）。
>
> 拿「拒绝」冒充撤回 → **已初始化的 SDK 不会被停用**（合规事故），
> 而且事后归因会把「撤回」算成「拒绝」。
>
> ⚠️ **Unity（C#）宿主暂时没有这个入口** —— C ABI 的 `consent_state` 只有三值，
> 「撤回」在那一层**无法表达** → 等 C ABI 的合同决定。

### 4.4 「请求同意」的方向

RO 可以 **发起** 请求（但不能自己弹窗）：

```kotlin
com.ro.core.host.RoOrchestrator.requestConsent()   // 调用宿主注入的 consentRequester 钩子
```

未注入钩子时 **什么都不做**（不崩溃）。

### 4.5 撤回同意（revoked）

**撤回必须上报**，否则已初始化的追踪类 SDK 会继续跑。

| 步骤 | 动作 | 归属 |
|---|---|---|
| 1 | `consent_state` 置 `denied(2)`，遥测记 `state=revoked` | 宿主 |
| 2 | 对该 SDK 调用适配器的 `onConsentDenied()` | 宿主 |
| 3 | **适配器只转发**，不自行判断 | 适配器 |

> ⚠️ **RO 不保证「SDK 立刻停止发送数据」** —— 那取决于第三方 SDK 有没有提供停用 API。
> RO 保证的是：**RO 自己不再发起新的初始化**，且**已初始化的 SDK 收到了停用通知**。
> 适配器未实现该 hook → **no-op，仍然合规**（`gate-semantics.md` §5.4）。

---

## 5. 兼容矩阵

### 5.1 登录来源形态 × trigger × requires

前提：计划里某个 SDK 的 `requires` 只可能取 `[consent]` / `[login]` / `[]` 三种组合之一
（`spec/orchestrator.schema.json`）。下表给出 **期望结果**。

| 登录来源形态 | trigger | requires | 期望结果 |
|---|---|---|---|
| L1 / L4（实时推送） | `firstFrame` | `[login]` | 登录先到 → 首帧后初始化；登录后到 → **登录那一刻**初始化（trigger 是闩锁） |
| L1 / L4 | `firstFrame` | `[]` | 首帧后初始化，与登录态无关 |
| L1 / L4 | `manual` | `[login]` | 手动触发 **且** 已登录 → 初始化；否则 pending |
| L2（token 观察者） | 任意 | `[login]` | `refresh()` 的那一刻生效；未 refresh 前状态是旧值 |
| L2 | 任意 | `[login]` + `on_condition_timeout: init_anyway` | 同上；但超时后（`logged_out`）→ **直接初始化**，跳过 trigger 检查 |
| L3（轮询） | 任意 | `[login]` | **在下一个轮询点**生效；轮询周期 = 初始化延迟上限 |
| L3 | 任意 | `[login]` + `on_condition_timeout: init_anyway` | 同上；且轮询周期过长时，`RoLoginCoordinator` 的超时可先把它推到 `logged_out` → 直接初始化 |
| 任意 | 任意 | `[]` | **与登录态完全无关** —— 这是最省事的一种 |
| 任意 | 任意 | `[consent]` | **与登录态完全无关**；只看同意态 |

> **四种形态对 RO 的调度行为没有差别** —— 差别只在「状态什么时候到」。
> T3.9 的验收标准「≥3 种来源可注入，注入后调度行为一致」指的就是这件事。

### 5.2 trigger × requires（与登录来源无关的部分）

| trigger | requires | 条件满足时 | 条件不满足时 |
|---|---|---|---|
| `consent` | `[consent]` | 同意 **且** 该 trigger 到达 → 初始化 | 同意未到 → **跳过**（reason `consent_denied` / `consent_unknown`），**不再检查 trigger** |
| `consent` | `[login]` | 登录 **且** 同意事件到达 → 初始化 | 登录未到 → pending |
| `firstFrame` | `[login]` | 首帧 **且** 登录 → 初始化 | 登录未到 → pending（**不会**被跳过） |
| `idle` | `[login]` | 空闲 **且** 登录 → 初始化 | 登录未到 → pending |
| `manual` | `[login]` | 手动 **且** 登录 → 初始化 | 登录未到 → pending |
| 任意 | `[]` | 对应 trigger 到达 → 初始化 | trigger 未到 → pending |

> ⚠️ **`requires: [login]` 永不产出 skip**（除了依赖方被跳过时的连带跳过）。
> 登出 ≠ 永久拒绝：用户可能稍后再登录。
> 唯一例外是 `on_condition_timeout: init_anyway` —— 但它只在
> `login_state = logged_out` 时生效（`core-abi.md` §5.3）。

### 5.3 「宿主忘记上报」的完整后果表

| 忘记的事 | `state` 停在哪 | 后果 | 可观测 |
|---|---|---|---|
| 忘记上报 **同意** | `consent_state = unknown` | `requires: [consent]` 的 SDK **全部跳过**，永不初始化 | `ro.sdk.init.skipped`，reason `consent_unknown(2)` |
| 忘记上报 **同意撤回** | `consent_state = granted` | 已初始化的追踪类 SDK **继续运行**（RO 不知道） | **无** —— 这是最隐蔽的一种 |
| 忘记上报 **登录成功** | `login_state = unknown` | `requires: [login]` 的 SDK **永远 pending** | 无 init 事件；遥测里看不到 `ro.sdk.init.skipped`（pending 不是 skip） |
| 忘记上报 **登出** | `login_state = logged_in` | `requires: [login]` 的 SDK 在登出后 **仍保持已初始化** | 无 |
| 忘记上报 **首帧** | `triggered_mask` 缺 bit1 | `trigger: firstFrame` 的 SDK 永不初始化 | 无 |
| 忘记 `RoLoginCoordinator.tick()` | `login_state = unknown` | 等待超时 **永远不发生** → `init_anyway` 策略也救不了（它要 `logged_out` 才触发） | 无 |

> **「pending」与「skip」的区别**很重要：`pending` **不产生** `ro.sdk.init.skipped` 事件
> （`core-abi.md` §5.4）。所以「某个 SDK 一直不初始化」在遥测里 **看不到任何跳过事件**——
> 只能靠对比「计划里有、事件里没有」来发现。

---

## 6. RO **永不** 索取的东西

| 类别 | 具体 | 为什么是 API 层面就传不进来 |
|---|---|---|
| 用户标识 | `user_id` / `account_id` / 昵称 / 邮箱 / 手机号 | `RoLoginSource.onLoginChanged(state: Int)` —— 入参只有 `Int` |
| 凭据 | token / 密码 / 刷新码 / session key | L2 形态只暴露 `hasSessionToken(): Boolean` —— **只有布尔** |
| 设备标识 | `device_id` / `advertising_id` / IDFA / GAID / OAID | `spec/telemetry-spec.md` §7.2 明确禁止采集 |
| 网络标识 | IP 地址 | 同上（传输层可由网关记录，**SDK 侧不得携带**） |
| 敏感数据 | 位置 / 通讯录 / 短信 / 通话记录 / 原始崩溃堆栈 | 同上（崩溃只允许 `stack_digest` 哈希） |

> 「不是不主动上报，而是 **API 层面就传不进来**」——
> 想传也传不了，因此不存在「某天不小心把 id 塞进遥测」的可能。

**登录相关的遥测负载里只有枚举状态**（`login_pending` 等 reason 码），没有别的。

---

## 7. 本文件的事实来源

| 说法 | 出处 |
|---|---|
| 登录态三值、`logged_out` 的含义 | `core/kotlin/src/main/kotlin/com/ro/core/RoEnums.kt`（`RoLoginState`） |
| 同意态三值 | 同上（`RoConsentState`） |
| 四种登录来源形态与它们的接口 | `core/kotlin/src/main/kotlin/com/ro/core/login/RoLoginSource.kt` |
| 归一化、条件超时、`login_pending` 上报 | `core/kotlin/src/main/kotlin/com/ro/core/login/RoLoginCoordinator.kt` |
| 同意入口与门闩回升 | `core/kotlin/src/main/kotlin/com/ro/core/host/RoOrchestrator.kt` |
| 触发源门面 | `core/kotlin/src/main/kotlin/com/ro/core/trigger/TriggerSource.kt` |
| 空闲触发不许占主线程 | `core/kotlin/src/main/kotlin/com/ro/core/trigger/IdleTriggerSource.kt` |
| 调度判定与 skip/pending 的区别 | `spec/core-abi.md` §5.1 / §5.4 |
| 同意四态与撤回后的停用 | `spec/gate-semantics.md` §2 / §5.4 / §6 |
| 禁止采集清单 | `spec/telemetry-spec.md` §7.2 |

---

## 8. 尚未落地的部分

| # | 事项 | 现状 |
|---|---|---|
| 1 | **Swift / iOS 侧的登录来源形态** | `core/swift/Sources/` 下 **没有** 与 Kotlin `login/` 对应的包。Swift 侧目前只有 `RoOrchestrator.onLoginChanged(state: RoLoginState)` 这个 **push 入口** —— 即 **L4** 形态可用，L1 / L2 / L3 需要客户自己写一层。 |
| 2 | **Unity 绑定侧的来源形态** | `core/bindings/unity/` 只提供 `RoCallbackLoginSource`（对应 **L1**）与 `RoCallbackConsentSource`；L2 / L3 在 Unity 侧尚未提供现成实现。 |
| 3 | **「用户登出」与「等待超时」的区分** | `core-abi.md` §5.3 记录的 v1 已知简化：两者都是 `logged_out`。要区分必须给 `RoState` 加字段并升 `core_abi_version`。 |
