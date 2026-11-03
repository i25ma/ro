# 门闩语义规范（Consent Gate Semantics v1）

> **本文是「同意门闩」的可执行行为规范**，对应主计划 **T2.3**。
> 它把「超时 / 未知 / 拒绝 / 撤销」四种业务状态，翻译成
> **确定的动作、可观测的事件、可被单测锁定的断言**。
>
> 机器可读部分在 [`gate-whitelist.json`](gate-whitelist.json)，由
> `ro-cli bypass-scan`（**T2.4**）直接消费。
>
> **上游权威**：[`core-abi.md`](core-abi.md) §5.1（调度算法）、§4.3（原因码）。
> 本文**不新增**调度语义，只规定**业务状态 → Core 输入 / 宿主动作 / 遥测**的映射。
> 冲突时以 `core-abi.md` 为准。

---

## 1. 适用范围与所有权

| 谁 | 拥有什么 | 不拥有什么 |
|---|---|---|
| **RO Core**（`core-abi.md` §5.1） | 「在当前状态下该不该初始化这个 SDK」的**判定** | 同意状态的采集、超时计时、撤回后的停用 |
| **宿主执行层** | 同意状态的**采集与翻译**、超时计时、状态迁移、撤回后停用 | 调度算法 |
| **适配器** | 把「初始化」翻译成具体 SDK API 调用 | **绝不自行判断同意状态**（见 `adapter-interface.md`） |

> **红线**：适配器实现里**不得出现任何决定「要不要初始化」的条件分支**。
> 只有一个门闩持有者，就是宿主。第二个门闩没有统一的撤销 / 重试语义。

---

## 2. 状态闭集

### 2.1 业务四态（人话）

| 业务态 | 含义 | 典型来源 |
|---|---|---|
| **granted（已同意）** | 用户明确授权 | ATT 授权 / CMP 同意 / 手动开启 |
| **denied（已拒绝）** | 用户明确拒绝 | ATT 拒绝 / CMP 拒绝 |
| **revoked（已撤销）** | 曾经同意过，之后**撤回** | 设置页改选 / 系统撤销授权 |
| **unknown（未知）** | 还没表态 | 尚未弹窗 / 尚未回调 |

### 2.2 「超时」不是第五个状态

同意**超时**（`consent.timeoutMs` 内没有任何表态）是 **unknown 的一种成因**，
不是一个独立状态：

```
宿主在 consent.timeoutMs 内未收到任何表态 → 按 unknown 处理
```

因此**业务上是五态**（含 granted），**Core 侧只有三值**。

### 2.3 Core 侧三值 ↔ 业务态映射

**Core 的 `state.consent_state` 只有三个值**（`core-abi.md` §2），
因为 Core 只关心「能不能初始化」，不关心「为什么不能」：

| Core 值 | 数值 | 覆盖的业务态 |
|---|---|---|
| `unknown` | 0 | **unknown**（含超时）、**granted 之前** |
| `granted` | 1 | granted |
| `denied` | 2 | **denied**、**revoked** |

> **revoked 在 Core 侧与 denied 同义**。
> 两者都要「不初始化」，Core 无需区分；**区别体现在遥测的 `state` 字段上**
> （见 `telemetry-spec.md` §3：`state` = `granted` / `denied` / `revoked` / `unknown`）。

---

## 3. 状态迁移（**宿主负责**）

```
                 ┌──────────── onConsent(granted) ────────────┐
                 │                                             ▼
  unknown ──────► granted ────── onConsent(denied) ──────► denied
     │  ▲             │                                        │
     │  │             │ onConsent(revoked)                     │
     │  └─────────────┼────────────────────────────────────────┤
     │                ▼                                        ▼
     └────────────► revoked ────── onConsent(granted) ──────► granted
```

| 迁移 | 触发 | 宿主义务 |
|---|---|---|
| → `unknown` | 启动时默认 / 弹窗未表态 | 无（默认值） |
| → `granted` | `onConsent(GRANTED)` | **清空 `skipped_mask`**（§6）+ 置 `triggered_mask` 的 bit0 |
| → `denied` | `onConsent(DENIED)` | 置 `skipped_mask` 的对应位 |
| → `revoked` | `onConsent(REVOKED)` | 置 `skipped_mask` 的对应位 + **停用已初始化的追踪类 SDK**（§5.4） |
| unknown → unknown（超时） | 超过 `consent.timeoutMs` | 置 `skipped_mask` 的对应位；`source` 记 `manual` 或实际来源 |

> **`source` 字段**（遥测 `ro.consent.state` 的 `source`）：
> `att` / `cmp` / `manual`。超时导致的 unknown，其 `source` 记**实际等待的来源**
> （等的是 ATT 就记 `att`），并把 `reason` 记为 `consent_unknown`。
> **超时在遥测里不单列**——它就是 unknown。

---

## 4. 四态 × 默认策略 × 降级动作（**主表**）

| 业务态 | Core 输入 | Core 动作 | reason | `consent.on*` 策略 | 降级动作（宿主） | 可观测事件 |
|---|---|---|---|---|---|---|
| **granted** | `granted(1)` | `ACTION_INIT_SDK` | `8..11`（按 trigger） | — | 按动作执行 init | `ro.sdk.init.begin` → `ro.sdk.init.end` |
| **denied** | `denied(2)` | `ACTION_SKIP_SDK` | `1` `consent_denied` | `onDeny: skip`（**v1 唯一值**） | 不调用 adapter init；**连带跳过依赖方** | `ro.sdk.init.skipped`（`consent_state=denied`） |
| **revoked** | `denied(2)` | `ACTION_SKIP_SDK` | `1` `consent_denied` | `onRevoke: skip`（**v1 唯一值**） | 同 denied **+ 停用已初始化的 SDK**（§5.4） | `ro.sdk.init.skipped`（`consent_state=revoked`） |
| **unknown** | `unknown(0)` | `ACTION_SKIP_SDK` | `2` `consent_unknown` | — | 同 denied | `ro.sdk.init.skipped`（`consent_state=unknown`） |
| **超时** | `unknown(0)` | `ACTION_SKIP_SDK` | `2` `consent_unknown` | `onTimeout: deny`（**v1 唯一值**） | 同 unknown | `ro.sdk.init.skipped`（`consent_state=unknown`）+ **`ro.consent.state`**（`state=unknown` / `reason=consent_unknown`，§5.5） |

> ⚠️ **「`consent_state=revoked` 的 skip 事件」到底什么时候才会出现？**
> ------------------------------------------------------
> Core 的判定顺序是 **同意检查 → 触发器检查**（core-abi §5.1 的 c 步「合规优先，
> 不再检查 trigger」）→ 所以**任何**声明了 `requires: [consent]` 的 SDK，
> 在**第一次事件**就会被跳过；而 `skipped_mask` 是**幂等**的 →
> **已经跳过的 SDK 不会再产生第二条 skip 事件**。
>
> → 那条带 `revoked` 的 skip 事件**只可能出现在「撤回时还处于 pending」的 SDK 上**：
> 撤回发生在第一次事件**之前**，或者该 SDK 的触发器在撤回**之后**才到。
>
> 这不是实现取巧，而是「跳过**幂等**」这条既有语义的必然结果 ——
> 宿主侧要验这条不变量，用例必须按这个时序写。

### 4.1 三条不可配置的默认（**v1 冻结**）

| 键 | 默认值 | 允许值 | 为什么 |
|---|---|---|---|
| `consent.onTimeout` | **`deny`** | **仅 `deny`** | 超时按「没同意」处理。放宽会让「弹窗还没出来 SDK 就跑 了」成为可能——**这是最常见的合规事故**。 |
| `consent.onDeny` | **`skip`** | **仅 `skip`** | 拒绝就是不做。没有「拒绝但还是要初始化」的中间态。 |
| `consent.onRevoke` | **`skip`** | **仅 `skip`** | 撤回比拒绝更严格。 |

> 这三条由 [`orchestrator.schema.json`](orchestrator.schema.json) 的 `enum` **机器锁定**
> （写别的值直接 schema 校验失败），并由 §7 的不变量清单**单测锁定**。
> 将来若要放开（例如「超时降级为 init_anyway」），
> 必须先回答：「那 `requires: [consent]` 的 SDK 会在用户没同意时启动吗？」

### 4.2 安全默认的方向

**默认一律朝「不初始化」偏。**

| 情形 | 宽松选择 | 严格选择（**v1 采用**） |
|---|---|---|
| 状态未知 | 当作 granted（照常初始化） | **当作 denied（跳过）** |
| 超时 | 当作 granted | **当作 denied** |
| 撤销 | 当作 denied | **当作 denied + 停用** |

代价是「同意前 SDK 起得晚」，收益是「用户没同意时 SDK 一定没跑」。
**后者是不可协商的**——这是整个产品存在的理由。

---

## 5. 降级动作细则

### 5.1 跳过（skip）的连带语义

SDK A 被门闩跳过 → **依赖 A 的 SDK B 也被跳过**，reason = `7` `depend_blocked`。
这是**固定语义、不可配置**（`core-abi.md` §5.1 第 d 步）。

### 5.2 不产生 `init` 相关的任何事件

被跳过的 SDK **不产生** `ro.sdk.init.begin` / `ro.sdk.init.end`，
**只产生**一条 `ro.sdk.init.skipped`。跳过不是「初始化失败」。

### 5.3 门闩只对声明了 `requires: [consent]` 的 SDK 生效

**门闩是逐 SDK 生效的**，不是逐计划生效。
同一份计划里，一个 SDK 声明了 `requires: [consent]`、另一个没声明，
**前者跳过、后者照常初始化**是合法且预期的行为。

### 5.4 撤回（revoked）后的停用

若某个追踪类 SDK **已经初始化**，用户随后撤回同意：

1. 宿主把 `consent_state` 置为 `denied(2)`，并记 `state=revoked` 上报遥测；
2. 宿主对该 SDK 调用适配器的 `onConsentDenied()`（`RoConsentHook` 契约）；
3. **适配器只做转发**，不自行判断（`adapter-api` 的红线）；
4. 适配器未实现该 hook → **no-op，仍然合规**（很多 SDK 根本没有停用 API）。

> **落地位置（2026-11-03）**
> ------------------
> · **宿主入口**：`RoOrchestrator.onConsentRevoked()`
>   （Kotlin `com.ro.core.host.RoOrchestrator` / Swift `RoCoreHost.RoOrchestrator`）——
>   它**不是** `onConsentChanged(denied)`：Core 侧两者同义，宿主侧**必须区分**
>   （遥测报 `revoked`，且要停用已初始化的 SDK）。
> · **停用通道**：适配器 SPI 的 `RoConsentHook`
>   （Kotlin `com.ro.adapter.RoConsentHook` / Swift `RoAdapterKit.RoConsentHook`，**两端逐条对应**）。
>   宿主执行器**留住成功初始化的适配器实例** —— 工厂每次 `create` 都给新实例，
>   不留住就找不到「该通知谁」。
> · **业务态真源**：`RoHostConsentState`（两端同名）
>   —— 它把 §2.3 的映射（业务态 → Core 值 / 遥测字符串）**写死在一处**。
>
> ⚠️ **Unity（C#）宿主暂时没有这条入口** ——
> 但 **原因不是「C ABI 表达不了撤回」**（此前那版说明**是错的**）：
> C ABI 的 `consent_state` 只有三值，而 **Core 侧本来就只认三值**
> （`revoked ≡ denied(2)`，§2.3）——
> **Unity 的 C# 宿主自己就持有业务态**（它把 `state.consent_state` 留在 C# 侧，
> 只把 `denied(2)` 传给 Core）→ **「撤回」在这一层是可以表达的**。
>
> 真正缺的是三样：
> ① **C# 适配器的同意钩子**（对齐 Kotlin / Swift 的 `RoConsentHook`）
>    + 宿主**留住成功初始化的适配器实例**（工厂每次 `create` 都给新实例）；
> ② **遥测的 int → string 映射要认第 4 个值 `revoked`**
>    —— `ro.consent.state` 的 `state` 字段**合同本来就允许** `revoked`
>    （`telemetry-spec.md` §3），只是实现里只映射了 0/1/2；
> ③ **本机没有 .NET / Unity 工具链** → 写出来的 C# **无法本地编译**，
>    只能由 Unity CI 编译验证（该作业的**首跑结果尚待确认**）。
>
> → 结论：**这一路不需要改 C ABI 合同**（合同级决定只剩「同意超时」那一路，
> 见 §5.5.4），但**需要 Unity CI 来收口**。

> **RO 不保证「SDK 立刻停止发送数据」**——那取决于第三方 SDK 有没有提供停用 API。
> RO 保证的是：**RO 自己不再发起新的初始化**，且**已初始化的 SDK 收到了停用通知**。

### 5.5 超时的计时责任

**超时计时在宿主**，Core 不读时钟（`core-abi.md` §1）。
宿主在 `consent.timeoutMs` 内未收到表态 → 按 `unknown` 处理（§3）。

#### 5.5.1 什么时候开始等、什么时候结束

| 时刻 | 宿主的动作 |
|---|---|
| **开始等** | 第一次派发事件（首帧 / 空闲 / 手动 / 同意变化）**或**第一次 `tick()`（取先到者）时，**且**计划里真的有**启用的** `requires: [consent]` 的 SDK，**且**同意态仍是 `unknown` → 开始计时 |
| **结束等** | 收到表态（`granted` / `denied` / `revoked`）→ 结束（**不再等第二次**） |
| **结束等** | 超时 → 结束（**本次会话只发生一次**） |

> **同意早就有了答案 → 没有「等」这回事** → 不计时、也不报超时。
>
> 「启用的」这个限定：`enabled: false` 的 SDK 根本不进编排（core-abi.md §5.1 的 a 步），
> 没有 SDK 需要同意 → 同意来不来都无所谓 → 不值得等。
>
> **重复上报 `unknown` 不得重置起点**（与登录态的同一条纪律，core-abi.md §5.3.1 第 ⑦ 条）——
> 否则「一直报 unknown」会让超时**永远不到**。

#### 5.5.2 超时之后宿主**做什么**、**不做什么**

| 做 | 不做 |
|---|---|
| 上报**一条** `ro.consent.state`（`state=unknown` / `source=<att\|cmp\|manual>` / `reason=consent_unknown`） | **不改** Core 的同意值（仍是 `unknown(0)` —— 不变量 G-4） |
| 结束计时（本次会话只发生一次） | **不碰** `skipped_mask`（掩码归 Core，core-abi.md §5.1 第 b2 步） |
| | **不**触发重新评估（超时前后的 Core 判定输入**完全一样**） |

> **为什么超时不改变任何行为**：Core 的判定只看两件事 ——
> **触发器到没到** + **同意值是多少**。超时既不改后者，也不改前者
> → 超时**不可能**改变任何 SDK 的动作。
> 所以超时的**唯一**后果就是那条可观测事件。
>
> 这也解释了 §3 那句「置 `skipped_mask` 的对应位」为什么**不由宿主直接写**：
> 掩码一旦被宿主代写，「跳过是幂等的」这条语义就被破坏了
> （幂等的前提是掩码只由 Core 写）。

#### 5.5.3 谁来发现超时

Core 不读时钟 → 超时只能由**宿主**发现：

- 每次派发事件时**顺带**检查一次（宿主什么都不用做）；
- 宿主也可以**定期**调用 `RoOrchestrator.tick()`
  （与 `RoLoginCoordinator.tick()` 同一个道理）——
  宿主若在等待期间**不再派发任何事件**，只有它能及时发现超时。

> `consent.timeoutMs = 0` = **不计时**（与 `conditionTimeoutMs` 的约定一致）。

#### 5.5.4 落地位置（2026-11-03）

> **计时器**：`RoConsentWait`（两端同名）
> —— Kotlin `com.ro.core.host.RoConsentWait` / Swift `RoCoreHost.RoConsentWait`
> （**两端公开成员逐条对应**，由 `check_platform_parity.py` 钉死）。
>
> **宿主入口**：`RoOrchestrator.tick()`（两端同名）+ 每次派发事件时的顺带检查。
>
> **单测**：Kotlin `HostTest.kt`（3 条）+ Swift `OrchestratorTests.swift`（2 条）——
> 超时报一条 / 同意先到不报 / `timeoutMs = 0` 不计时。

> ⚠️ **Unity（C#）宿主这一路还没写完** ——
>
> **「上限从哪来」已经解决了（2026-11-04）**：
> C ABI 新增了 `ro_core_session_consent_timeout`（只读 getter，返回
> `consent_timeout_ms`，`0` = 不计时），Swift 导出 / C 头 / Unity `.mm` /
> C# 桥（`IRoCoreBridge.GetConsentTimeoutMs` / `RoOrchestrator.ConsentTimeoutMs`）
> **全链已通**。`RO_CORE_ABI_VERSION` 3 → 4，
> 而 **plan 契约版本 `core_abi_version` 保持 3** —— 冻结向量 **未失效**。
> （此前「扩 C ABI 会作废冻结向量」的说法是 **错的**：
> 那源于门禁把两个版本号 **强制相等**，现已拆成两条独立断言。）
>
> **剩下的** 是 C# 侧的 **计时器本体**（`RoConsentWait` 的 C# 版 + `tick()`）——
> 本机 **没有 .NET / Unity 工具链**，写出来的 C# **无法本地编译**，
> 只能由 Unity CI 收口。
> （Unity 的遥测桥**已经**有 `telemetryConsentState(state, source, reason)`，
> 缺的只是计时器。）

---

## 6. 门闩回升规则（**新增的宿主义务**）

### 6.1 问题

`skipped_mask` 是**幂等**的（`core-abi.md` §5.1 第 b2 步）：
一旦某个 SDK 被跳过，后续事件里它**不会再产出任何动作**。
若用户「先拒绝 → 后同意」，该 SDK 在本会话内**永远不会被初始化**。

这与 **T2.6 / T3.9** 的验收标准「用户可在设置中改选并**热生效（无需重启）**」直接冲突。

### 6.2 规则

> **当同意状态从「不可初始化」迁移到 `granted` 时，宿主必须清空整个 `skipped_mask`，
> 然后重新评估。**

| 步骤 | 动作 |
|---|---|
| 1 | 收到 `onConsent(GRANTED)` |
| 2 | `state.consent_state = granted(1)` |
| 3 | `state.triggered_mask` 置 bit0（`consent` trigger 闩锁） |
| 4 | **`state.skipped_mask = 0`（全部 32 位清零）** |
| 5 | 调用 `RoCore.onEvent(...)` 重新评估 |

### 6.3 为什么是「清空整个」而不是「清掉同意相关的位」

`skipped_mask` 里只可能有两类位：

| 来源 | 说明 | 同意回升后是否应清除 |
|---|---|---|
| **同意门闩直接跳过** | reason = `1` / `2` | **应清除** |
| **连带跳过** | reason = `7` `depend_blocked` | **应清除**（其根因是同意门闩） |

`enabled: false` 的 SDK **根本不产生 skip 动作**（`core-abi.md` §5.1 第 a 步），
所以**不会**在 `skipped_mask` 里留下位。

因此「清空整个 `skipped_mask`」与「精确清除」等价，但**不会漏**，
且不需要宿主追踪「每个位当初是因为什么被跳过的」——那是 Core 不产出的信息。

### 6.4 幂等性不受影响

`skipped_mask` 清零后，SDK 会在下一次评估时重新走完整判定：

- 同意已 granted → 第 c 步通过；
- trigger 已闩锁 → 第 e 步通过；
- → 产出 `ACTION_INIT_SDK`。

`executed_mask` **不受影响**：已经初始化过的 SDK 仍然不会二次初始化。
**「同一会话内同一 SDK 至多初始化一次」这条不变量保持成立。**

### 6.5 遥测序列

回升后同一会话内会出现 `skipped` → `init` 的序列，这是**预期的**：

```
ro.sdk.init.skipped  reason=consent_denied  consent_state=denied
ro.consent.state     state=granted
ro.sdk.init.begin    sdk_id=2
ro.sdk.init.end      result=ok
```

> 遥测的去重规则（`telemetry-spec.md` §5 L3）只约束 **`init` 至多一次**，
> **不约束 `skipped`**。跳过事件可以出现多次（每次重新评估都记一条），
> 这对「客户到底在什么状态下跳过了哪些 SDK」的归因是有价值的。

---

## 7. 不变量清单（**必须被单测锁定**）

| # | 不变量 | 锁定位置 | 类型 |
|---|---|---|---|
| G-1 | `consent.onTimeout` 的默认值是 `deny`，且 `deny` 是**唯一**允许值 | `orchestrator.schema.json` 的 `enum` | schema |
| G-2 | `consent.onDeny` 的默认值是 `skip`，且是唯一允许值 | 同上 | schema |
| G-3 | `consent.onRevoke` 的默认值是 `skip`，且是唯一允许值 | 同上 | schema |
| G-4 | 超时 → Core 收到 `unknown(0)`，产出 reason = `2` | golden vectors + Core 单测 | 行为 |
| G-5 | unknown → Core 收到 `unknown(0)`，产出 reason = `2` | golden vectors | 行为 |
| G-6 | denied → Core 收到 `denied(2)`，产出 reason = `1` | golden vectors | 行为 |
| G-7 | revoked → Core 收到 `denied(2)`，产出 reason = `1`；**遥测 `state` 记 `revoked`** | golden vectors + 宿主单测（Kotlin `HostTest.kt` / Swift `OrchestratorTests.swift`：「撤回同意 → 遥测 `state=revoked` + 已初始化的 SDK 收到 `onConsentDenied()`」） | 行为 |
| G-8 | revoked 之后，已初始化的 SDK 收到 `onConsentDenied()` | 宿主单测（同上：执行器留住**成功初始化**的适配器实例，撤回时逐个通知；没实现钩子的适配器 **no-op**） | 行为 |
| G-9 | 同意回升后，`skipped_mask` 被清空，SDK 可重新初始化 | 宿主单测 | 行为 |
| G-10 | 门闩只对声明了 `requires: [consent]` 的 SDK 生效 | golden vectors（`v025_gate_is_per_sdk`） | 行为 |
| G-11 | 被跳过的 SDK 不产生 `init.begin` / `init.end` | 遥测单测 | 行为 |
| G-12 | 依赖方因被依赖方被跳过而跳过时，reason = `7` | golden vectors（`v007` / `v014`） | 行为 |
| G-13 | 同意等待超时 → 上报**一条** `ro.consent.state`（`state=unknown` / `reason=consent_unknown`），且**只报一次**；超时**不改** Core 的同意值 | 宿主单测（Kotlin `HostTest.kt` / Swift `OrchestratorTests.swift`：「同意等待超时 → 报一条 ro.consent.state」+「同意在超时前到达 → 不报超时」+「`timeoutMs = 0` → 不计时」） | 行为 |

> G-4 ~ G-7 的「Core 收到什么值」是**宿主的翻译责任**：
> 宿主把「超时 / 未知」翻译成 `unknown(0)`，把「拒绝 / 撤销」翻译成 `denied(2)`。
> Core 侧**测不出** revoked 与 denied 的区别——那是宿主的账。

---

## 8. 合规 init 形态白名单（**T2.4 的机器可读输入**）

扫描器要能区分「**合规的 init**」与「**绕过门闩的 init**」。
本节定义**什么样的调用形态算合规**；机器可读版本在
[`gate-whitelist.json`](gate-whitelist.json)（**唯一真源**，本文只做解释）。

### 8.1 三层判定

扫描器对每个 init 调用点按**下列顺序**判定，命中即止：

| 层 | 名称 | 判定条件 | 结论 |
|---|---|---|---|
| **R1** | **角色白名单** | 文件路径含 `adapters/` / `adapter/` → 适配器源码<br>文件路径含 `core/` / `runtime/` → RO 运行时 | **compliant** |
| **R2** | **编排器白名单** | 调用点所在语句/块内出现 **RO 编排器强符号**（`RoOrchestrator` / `ROOrchestrator` / `RoAdapterRegistry`） | **compliant** |
| **R3** | **同意状态白名单** | 调用点上方 8 行窗口内出现 **同意状态判定符号**（`isConsentGranted` / `consentGranted` / `RoConsent.GRANTED` / `.granted`） | **compliant** |
| **R4** | **弱信号** | 只出现**泛化**符号（`gate` / `Orchestrator`） | **suspect**（需人工确认） |
| **R5** | 兜底 | 以上都不命中 | **bypass** |

### 8.2 为什么分「强 / 弱」

| 层级 | 符号 | 理由 |
|---|---|---|
| **强** | `RoOrchestrator` / `ROOrchestrator` / `RoAdapterRegistry` | 这些是 **RO 自己的入口**。调用它 = 把决定权交给 RO = 已经过门闩。 |
| **强** | `isConsentGranted` / `consentGranted` / `.granted` | 这是**门闩状态本身的判定**。调用它 = 业务在问门闩，而不是绕过门闩。 |
| **弱** | `gate` / `Orchestrator` | 泛化词，**不能证明**经过了门闩。`AppDelegate`、`propagate` 里都含 `gate` 子串——已按**整标识符**匹配排除（见 `ro-scan` 的 `contains_identifier`）。 |

### 8.3 扫描器**证明不了**的事

本白名单是**文本级**的（ADR-006：v1 无字节码能力）。它**证明不了**：

- 动态调用、反射、间接引用绕过门闩；
- 条件判断本身写错（`if (consentGranted)` 恒真）；
- 门闩符号出现在**无关**的代码路径上。

因此：
- **R2 / R3 判成 compliant 是「未见绕过」的证据，不是「没有绕过」的证明**；
- 每份报告都必须显式声明这一点（`spec/adapter-interface.md` §5.2）。

### 8.4 「合规」的**推荐写法**

> **最佳做法是让扫描器无话可说**：业务代码里**完全不出现 SDK init 调用**，
> 由 RO 编排器驱动（`docs/onboarding/quickstart-5min.md` §6）。
> 这样 R1–R5 全部不命中，报告为 0 findings。
>
> R2 / R3 是给**存量代码过渡期**用的逃生舱，不是推荐写法。

---

## 9. 变更规则

| 变更 | 版本影响 |
|---|---|
| 新增一个业务态 | `core_abi_version` minor+1；`telemetry-spec` 的 `state` 枚举扩展 |
| 放开 `consent.on*` 的允许值 | `format_version` minor+1；**必须**先回答 §4.2 的问题 |
| 新增白名单符号 | `gate-whitelist.json` 的 `version` minor+1（**不改** `core_abi_version`） |
| 调整白名单判定顺序 | `gate-whitelist.json` 的 `version` major+1 |

---

## 10. 相关文档

| 文档 | 关系 |
|---|---|
| [`core-abi.md`](core-abi.md) | **上游权威**——调度算法与原因码 |
| [`telemetry-spec.md`](telemetry-spec.md) | `state` / `reason` / `consent_state` 字段定义 |
| [`orchestrator.schema.json`](orchestrator.schema.json) | `consent.*` 的默认值与 `enum` 冻结 |
| [`gate-whitelist.json`](gate-whitelist.json) | 本文 §8 的机器可读版本 |
| [`adapter-interface.md`](adapter-interface.md) | 适配器契约（`RoConsentHook`） |
| `docs/onboarding/quickstart-5min.md` | 客户侧接入步骤 |
