# RO Telemetry Spec v1.7（`spec_version = 1.7`）

> **本文件是 RO 端上遥测的公开合同附件。** 客户按它可验证「你们的 SDK 报了什么、没报什么」——
> 直接支撑 ADR-006 的「可证明的边界」。
>
> 规范级别：v1（随端上 SDK 版本发布）。事件目录的变更必须走 [§9 兼容性](#9-兼容性)。
>
> **本规范只描述"报什么"（事件与字段），不描述"怎么报"（传输细节）**——传输见 [§6](#6-传输与可靠性)，
> 但只描述行为契约，不绑定具体 HTTP 客户端实现。

> **v1.7 变更**：**首次定义线格式**（[§6.5](#65-线格式wire-format)）——
> 每条事件在 JSON 里是 **一个平铺的对象**，请求体是 **裸数组** 或 **`{"events": [...]}`**。
> 同时把 `spec_version` 落到线上（每条事件都带），并明确 **`severity` 不上线**。
> **事件目录不变**（仍是 8 个事件），**字段字典不变**（仍是 33 个字段）。
>
> **为什么升版本**：此前规范只描述「报什么」，**从未规定「怎么排版」**——
> 这是「明确**此前未定义**的既有事件语义」，按 [§9](#9-兼容性) 属 minor。
>
> **为什么必须改（这是真事故，不是洁癖）**：服务端的事实契约是**平铺**的
> （顶层就是字段），而两端各自的传输层此前产出的却是**互不相同**的嵌套形态：
> Android 发 `{"event_type", …, "severity": …, "payload": {…}}`，
> iOS 发 `{"events": [{"event_id", …, "fields": {…}}]}`。
> 结果是：**服务端一条都收不了** —— 嵌套键不在可接受键集合里被丢弃，
> 顶层的 `session_id` / `t_mono` / `t_wall` 又不在，服务端按必填校验**整批拒收**。
>
> **为什么此前没人发现**：§3 的字段字典对账只查**字段名集合**，
> 从不查**键在哪一层**；也没有「客户端请求体 → 服务端解码」的端到端对账。
> **集合闭合 ≠ 形状闭合。**
>
> **补 `spec_version` 必须先定形状、再加键**：它此前被记成「待补的缺口」，
> 但补它要**每条事件多一个键** —— 在一个**还没定义**的格式上加键，加完仍然互不兼容。
> 因此本次**先定线格式（§6.5）**，**再补 `spec_version`**，顺序不能反。
>
> **v1.6 变更**：把 **会话上下文字段**（`platform` / `app_version` / `cold_start` / `device_class`）
> 加到 `ro.sdk.init.begin` / `ro.sdk.init.end` / `ro.sdk.init.skipped` 的**可选字段**列
> （见 [§2](#2-事件目录封闭集合8-个) 与 [§2.4](#24-会话上下文的携带者)）。
> **事件目录不变**（仍是 8 个事件），**字段字典不变**（仍是 33 个字段）。
>
> **为什么升版本**：**新增携带者** = 同一批字段在更多事件上出现 = **合同条款变更**，
> 属 [§9](#9-兼容性) 的 minor 变更。
> **不允许在不改版本号的情况下改事件目录的可选字段列**——
> 因为「哪些字段出现在哪类事件上」正是客户按本规范做校验时用的那条规则。
>
> **改的是什么**：改的是「**哪个事件带哪些字段**」，不是「**有哪些字段**」。
> `platform` / `app_version` / `cold_start` / `device_class` 这 4 个字段**此前就存在**、
> 此前就挂在 `ro.session.start` 上——本次只是让它们**也**出现在 init 事件上。
>
> **为什么必须改**：这 4 个字段此前**只有** `ro.session.start` 一个携带者，
> 而 `ro.session.start` 是 **P2**（**会话末才 flush**，见 [§6.1](#61-分级队列)）。
> 后果是：`ro.sdk.init.*` 这族 **P1** 事件到服务端时**一条会话上下文都不带**——
> 而 P1 恰恰是**最先到**、**最不会被丢**的那一族。
> 于是服务端拿到的 `ro.sdk.init.end` 无法回答「这次 init 发生在哪个平台、
> 哪个 App 版本、是不是冷启动、什么机型」——
> 而**冷启动 p95** 与**按机型分档**正是成熟度库要算的指标（见闭源仓的成熟度服务数据模型）。
>
> **改完之后**：init 事件**自带**宿主与设备上下文，服务端**不必跨事件拼装**，
> 也不必依赖「`ro.session.start` 侥幸没被丢」。

> **v1.5 变更**：新增 **两个可选字段** —— `sdk_version`（被初始化的那个第三方 SDK 的版本号）
> 与 `host_engine`（宿主引擎：`unity` / `cocos` / `native`）。
> 两者挂在 `ro.sdk.init.begin` / `ro.sdk.init.end` / `ro.sdk.init.skipped` 上
> （见 [§3](#3-字段字典33-个字段闭集)）。
> **事件目录不变**（仍是 8 个事件），**字段字典 31 → 33**。
>
> **为什么升版本**：新增字段 = [§9](#9-兼容性) 的 minor 变更，
> **不允许在不改版本号的情况下新增字段**。
>
> **这两个字段解决什么问题**：要判断「同一个 SDK 在哪个版本、哪种宿主里更慢」，
> 就必须能观测到 **SDK 版本** 与 **宿主引擎**——
> 而 `platform` 只有 `android` / `ios` / `web` / `pc`，
> 分不出「同一个 SDK 在 Unity 里更慢」这种结论。
>
> **为什么挂 `ro.sdk.init.*` 而不是 `ro.session.start`**：init 事件是 **P1**，
> 只要有 SDK 被调度就一定会发；把「宿主上下文」挂在这族事件上，
> **每条 init 事件都自带宿主与版本上下文**，服务端不必跨事件拼装。
>
> **v1.4 变更**：把 `stack_digest` 的 **算法** 写死并给出**冻结向量**
> （见 [§3.1](#31-stack_digest-的算法与冻结向量)）；同时把 [§7.2](#72-明确禁止采集) 的
> 隐私口径 **精确化**（区分「不进入遥测上报」与「不落盘」）。
> **事件目录与字段字典一字未改**（仍是 8 个事件 / 31 个字段）。
>
> **为什么升版本而字段集合没变**：
> - `stack_digest` 此前只写「哈希摘要」——**算法、输出格式、输入编码全是欠定的**。
>   欠定的字段不是合同，是一句注释：客户无法按它验证，两端也无法保证一致。
> - §7.2 此前写「❌ 原始崩溃堆栈」——**范围过宽**，字面上连「原始堆栈落在设备本机」
>   也禁掉了，而那正是客户离线排查崩溃的唯一依据。现精确为「**不进入遥测上报**」。
>
> 两条都是 **既有规则的字节级编码 / 范围澄清**，属 [§9](#9-兼容性) 允许的 minor 变更。
>
> **v1.3 变更**：把两处**此前未定义**的语义写死，**事件目录与字段字典一字未改**
> （仍是 8 个事件 / 31 个字段）：
> - §2.2.1 **reason 的终局性** —— `login_pending` 是闭集里**唯一**一个**非终局**的 reason；
>   它表示「宿主停止等待登录态」的诊断信号，**不**表示「该 SDK 被决定不初始化」。
> - §2.3 **登录态的可观测性边界** —— 登录态**不**作为独立遥测事件，
>   登录维度唯一的可观测点是 `ro.sdk.init.skipped(reason = login_pending)`。
>
> **为什么升版本而字段集合没变**：这两条都是**合同条款**，不是实现细节 ——
> 客户按本规范验证「你们报了什么」，条款此前欠定就会让验证无据。
> 语义被**明确**（而不是被**修改**）属于 §9 允许的 minor 变更。
>
> **v1.2 变更**：§5 新增 **§5.1 幂等键的规范编码** —— 把 `event_id` 的**字节编码**、
> **哈希算法**、**截断长度**、**输出格式**写死，并给出**冻结向量**。
> v1.1 只规定了输入**顺序**，**没规定字节编码**，导致三份实现各写各的（见 §5.1 的告警框）。
> 除本条外，v1.2 与 v1.1 内容一致。

---

## 1. 命名空间与所有权

事件命名空间：`ro.<domain>.<name>`，全小写下划线。

| 命名空间 | 归属 | 谁产生 |
|---|---|---|
| `ro.session.*` | RO | RO 独占 |
| `ro.sdk.*` | RO | RO 独占 |
| `ro.consent.*` | RO | RO 独占 |
| `ro.budget.*` | RO | RO 独占 |
| 任何业务语义（`install` / `purchase` / `revenue` / `ad_impression` / `level_up` …） | **业务侧或对应 SDK** | **RO 严禁上报** |

### 1.1 所有权条款（越界即违约）

1. RO **不上报任何业务语义事件**，不代业务侧转述、不聚合、不推断。
2. RO **不修改任何第三方 SDK 的上报时机**、不拦截、不重试、不合并其事件。
3. RO **不做业务归因**（install 归因、revenue 归因属 MMP 职责）。
4. RO 的事件与业务事件若在语义上重叠（例如 `ro.sdk.init.end` 与业务侧自报的「SDK 初始化完成」），
   **由 RO 负责去重**：RO 侧按 [§4](#4-去重规则) 抑制；业务侧自报的事件**不属于 RO 的管辖范围**，
   但会在接入文档中提示客户自行去除。
5. 服务端 Collector **只做去重 / 时序对齐 / 完整性校验 / 冲突提示**，**不做事件合并决策**。

> **第 5 条是硬约束**：Collector 的实现里不允许出现"合并两条事件"的代码路径。
> 它只能标记，不能决策。

---

## 2. 事件目录（封闭集合，8 个）

> **封闭集合** = 除下表 8 个之外，RO 不得产生任何 `ro.*` 事件。
> 新增事件类型必须升规范版本号（见 [§9](#9-兼容性)）。

| event_type | severity | 触发时机 | 必填字段 | 可选字段 |
|---|---|---|---|---|
| `ro.session.start` | info | 会话上下文建立后 | `session_id`, `seq`, `t_mono`, `t_wall`, `platform`, `app_version` | `cold_start`, `device_class`, `variant_id` |
| `ro.sdk.init.begin` | info | 调用 SDK init **之前** | `session_id`, `seq`, `t_mono`, `t_wall`, `sdk_id`, `trigger`, `priority` | `requires_consent`, `attempt`, `variant_id`, `sdk_version`, `host_engine`, `platform`, `app_version`, `cold_start`, `device_class` |
| `ro.sdk.init.end` | info | SDK init **返回后** | `session_id`, `seq`, `t_mono`, `t_wall`, `sdk_id`, `duration_ms`, `result` | `result_detail`, `variant_id`, `sdk_version`, `host_engine`, `platform`, `app_version`, `cold_start`, `device_class` |
| `ro.sdk.init.skipped` | warn | 决定不初始化（**`login_pending` 除外** —— 它是**非终局**的诊断事件，见 §2.2.1） | `session_id`, `seq`, `t_mono`, `t_wall`, `sdk_id`, `reason` | `consent_state`, `variant_id`, `sdk_version`, `host_engine`, `platform`, `app_version`, `cold_start`, `device_class` |
| `ro.sdk.circuit.open` | error | 熔断打开 | `session_id`, `seq`, `t_mono`, `t_wall`, `sdk_id`, `consecutive_failures`, `fault_domain` | `stack_digest` |
| `ro.consent.state` | info | 同意状态变更 | `session_id`, `seq`, `t_mono`, `t_wall`, `state`, `source` | `reason` |
| `ro.budget.exceeded` | warn | 预算超限 | `session_id`, `seq`, `t_mono`, `t_wall`, `budget_kind`, `actual`, `limit` | `sdk_id` |
| `ro.session.end` | info | 会话上下文销毁前 | `session_id`, `seq`, `t_mono`, `t_wall`, `total_init_ms`, `sdk_count` | `deferred_count`, `partial` |

### 2.1 severity 的含义

| severity | 端上行为 | 服务端行为 |
|---|---|---|
| `info` | 常规上报 | 常规入库 |
| `warn` | 常规上报 | 常规入库 + 计数告警 |
| `error` | **P0 优先级，立即发送** | 常规入库 + 触发熔断告警流程 |

### 2.2 `result` 与 `reason` 的关系

- `result` 只出现在 `ro.sdk.init.end`，描述 **init 调用本身的结果**：
  `ok` / `timeout` / `exception` / `native_crash`。
- `reason` 只出现在 `ro.sdk.init.skipped`，描述 **为什么没初始化**：
  `consent_denied` / `consent_unknown` / `login_pending` / `budget` / `circuit_open` / `disabled` / `depend_blocked`。
- 两者**不同时出现**：要么 init 了（报 begin/end），要么没 init（报 skipped）。

> **`reason` 与 Core ABI 的 reason 码一一对应**——见 [`core-abi.md`](core-abi.md) §4.3。
> Core 产出的 reason 数值直接映射为本节的小写枚举名，映射表是**恒等映射**（数值 1 ↔ `consent_denied`，……，数值 7 ↔ `depend_blocked`）。

#### 2.2.1 reason 的终局性（v1.3 新增 · **必读**）

`ro.sdk.init.skipped` 这个**事件名**自带一个隐含承诺：「这个 SDK 被**决定不初始化**」。
但 `reason` 闭集里**有一个取值不承载这个承诺** —— 它是**非终局**的。

| reason | 终局性 | 含义 | 同一会话内该 SDK 之后还可能 init 吗 |
|---|---|---|---|
| `consent_denied` | **终局** | 用户明确拒绝同意 | 否（除非同意回升，见 `gate-semantics.md` §6.2） |
| `consent_unknown` | **终局** | 同意状态未知或超时（安全默认按拒绝处理） | 否（除非同意回升） |
| `budget` | **终局** | 预算耗尽 | 否 |
| `circuit_open` | **终局** | 该 SDK 已被熔断 | 否 |
| `disabled` | **终局** | 该 SDK 被配置关掉（`enabled: false`） | 否 |
| `depend_blocked` | **终局** | 被依赖方被跳过 → 连带跳过 | 否（除非同意回升） |
| **`login_pending`** | **非终局** | 宿主**停止等待登录态**时的诊断信号 | **是** |

> **`login_pending` 为什么是非终局的**：Core 对「等登录」只保持 **pending**、**不产出任何动作**
> （[`core-abi.md`](core-abi.md) §5.1 第 c 步 / §5.3）——登出 ≠ 永久拒绝，用户可能稍后再登录。
> 因此这条 `skipped` **不是**「这个 SDK 被决定不初始化」的结论，而是
> 「**宿主等不到登录、停止等待了**」的**诊断事件**。
>
> **可观测后果**：同一 `session_id` 内，同一个 SDK 在一条
> `ro.sdk.init.skipped(reason = login_pending)` **之后仍可能出现**
> `ro.sdk.init.begin` / `ro.sdk.init.end`。
> 这与 [`gate-semantics.md`](gate-semantics.md) §6.5「跳过事件可以重复出现」是**同一条规则的两个面**：
> 遥测的去重规则（§5 的 L3 层）只约束 **`init` 至多一次**，**不约束 `skipped`**。
>
> **谁产出它**：`login_pending(3)` 是**宿主产出**的 reason（`core-abi.md` §5.4），
> Core **永远不产出**它。端上由登录态协调器在**等待超时**时产出（`core-abi.md` §5.3）。
>
> **它带什么**：负载只有 `sdk_id` 与 `reason` 两个枚举值 ——
> **没有 user id / token / 邮箱**（RO 不持有用户标识）。

### 2.3 登录态的可观测性边界（v1.3 新增）

**结论：登录态不作为独立遥测事件上报。** 事件目录永远是 **8 个**，`ro.login.*` 这一族**不存在**。

| 问题 | 答案 |
|---|---|
| 登录态有没有独立事件？ | **没有**。RO 不产生任何 `ro.login.*` 事件。 |
| 登录态会不会以字段形式出现？ | **不会**。§3 的 33 个字段里没有任何一个承载登录态（`state` 是**同意态**，不是登录态）。 |
| 登录维度怎么归因？ | 只有一个出口：`ro.sdk.init.skipped` 的 `reason = login_pending`（**只含枚举，不含任何标识**）。 |

**为什么登录态不进遥测**：

1. **登录态是用户维度状态。** 「这个用户登录了没有」即使写成枚举，也是**用户属性**。
   RO 的立场是「**消费**登录态作为调度条件」，不是「**观测**账号生命周期」——
   把登录态变成周期性上报的事件，等于 RO 开始持续披露用户状态，
   与 §7.2 的隐私立场、以及主计划 §2.6.6「RO 不持有任何用户标识」冲突。
2. **主计划没有要求它。** T3.9 的验收标准 ④ 只要求「RO 端上**不携带任何用户标识**」，
   **没有**要求「登录态必须作为遥测事件上报」。
3. **诊断上没有缺口。** 登录维度唯一需要归因的问题是
   「等不到登录 → 该 SDK 没初始化」——它已由 `reason = login_pending` 覆盖；
   登录成功后的初始化照常产生 `ro.sdk.init.begin` / `ro.sdk.init.end`，
   客户用自己的账号系统数据对一下时间戳即可。

**因此**：`ro.sdk.init.skipped(reason = login_pending)` 是**登录维度唯一的可观测点**。

> ⚠️ **这条边界是闭集的一部分**：任何人往 Kotlin / Swift 的事件枚举里加第 9 个
> `ro.*` 事件（哪怕叫 `ro.login.state`），`scripts/check-telemetry-wire.sh` 的
> **事件目录对账**都会当场报红 —— 规范 ↔ Kotlin ↔ Swift 三方必须一致，
> 且事件数必须**恰好是 8**。
> 真要加，必须先升规范版本、并同步服务端闭集（见 §9 与 §10）。

### 2.4 会话上下文的携带者（v1.6 新增）

**结论：会话上下文（`platform` / `app_version` / `cold_start` / `device_class`）
既挂在 `ro.session.start` 上，也挂在 `ro.sdk.init.begin` / `ro.sdk.init.end` /
`ro.sdk.init.skipped` 上。两处都是权威来源，取值必须一致。**

| 事件 | 级别 | 是否携带会话上下文 |
|---|---|---|
| `ro.session.start` | **P2** | ✅ 携带（`platform` / `app_version` 必填，`cold_start` / `device_class` 可选） |
| `ro.sdk.init.begin` | **P1** | ✅ 携带（四个都是**可选**） |
| `ro.sdk.init.end` | **P1** | ✅ 携带（四个都是**可选**） |
| `ro.sdk.init.skipped` | **P1** | ✅ 携带（四个都是**可选**） |

#### 2.4.1 为什么 init 事件也要带（而不是只靠 `ro.session.start`）

| | `ro.session.start`（P2） | `ro.sdk.init.*`（P1） |
|---|---|---|
| 发送时机 | **会话末** flush | 攒够 **5 条** 或 **10 秒** |
| 进程被系统杀死时 | **可能永远不发** | 已攒够批次就发；未满批次则随下次启动补报（§6.2） |
| 服务端最先拿到的是谁 | ❌ 不是它 | ✅ **是它** |

> **一句话**：**先到服务端的那些事件，此前恰恰是唯一不带上下文的一族。**
> 这不是「多报几个字段」的美化问题，而是**服务端算不出指标**的问题——
> `cold_start` 到不了服务端，冷启动 p95 就无从谈起。

#### 2.4.2 值从哪来：宿主在**构造期注入一次**

四个字段的值由宿主提供，端上**不推断**。注入点是 **Telemetry 客户端的构造期**，
且**一次注入、全会话复用**——这是「两处取值必须一致」的落地方式：
如果宿主在每次发事件时各传一份，就出现了**两个真源**，迟早会漂。

| 字段 | 谁提供 | 端上拿不到时 |
|---|---|---|
| `platform` | 宿主（`android` / `ios` / `web` / `pc`） | **字段不存在** |
| `app_version` | 宿主（App 版本号） | **字段不存在** |
| `cold_start` | 宿主（本次会话是否为冷启动） | **字段不存在** |
| `device_class` | 宿主（设备档位分档，**不含任何设备标识**） | **字段不存在** |

> **「字段不存在」而不是空串、不是 `"unknown"`** —— 与 `variant_id` / `device_class` /
> `sdk_version` / `host_engine` 同一套规矩（见 §3）。
> 服务端据此区分「**端上不知道**」与「**端上知道但值为空**」。
>
> **`ro.session.start` 的 `platform` / `app_version` 仍是必填**：
> 本次变更**只增加携带者**，**不删字段、不改必填性、不改语义**
> （见 [§9](#9-兼容性)）。若宿主连 `platform` / `app_version` 都没提供，
> `ro.session.start` 依然**不合法**（服务端按必填校验拒收，见 §9.1）。

#### 2.4.3 服务端以哪一份为准

**以 `ro.session.start` 上的那份为准**——它是会话的**第一条**事件，天然是「会话声明」；
init 事件上的那份是**冗余副本**，用于让 init 事件自解释。

- 服务端按 `session_id` 归并会话，**以会话声明为准**填充会话维度；
- init 事件上的副本与声明**不一致**时 → **记冲突并告警**，**不做合并决策**
  （与 §1.1 第 5 条、§5.3 同一条纪律：Collector 只标记，不决策）；
- 声明**缺失**（`ro.session.start` 没到）→ 用 init 事件上的副本**兜底**，
  并把该会话标记为「上下文来自 init 副本」。

> **为什么这条要写进规范**：此前「会话上下文挂在哪」只体现在事件目录表的**一列**里，
> 而「以哪份为准」「不一致怎么办」**没有任何条款**——
> 合同只说了「报什么」，没说「**两份不一样时信谁**」。
> 端上实现各自选一边，服务端各自拼装，结果就是**口径漂移**。

---

## 3. 字段字典（33 个字段，闭集）

| 字段 | 类型 | 含义 |
|---|---|---|
| `session_id` | string(36) | 本次会话唯一 ID，**不跨会话复用** |
| `seq` | uint32 | 会话内**全局单调序号**，从 0 递增，不跳号 |
| `t_mono` | uint64 | 单调时钟（进程启动后 ms）——会话内排序用 |
| `t_wall` | uint64 | UTC wall clock（ms）——跨会话/跨设备关联用 |
| `sdk_id` | uint32 | SDK 枚举编号（与 [`sdk-enum.json`](sdk-enum.json) 一致） |
| `sdk_version` | string(32) | **被初始化的那个**第三方 SDK 的版本号（如 `8.2.1`）。宿主在接入时提供「`sdk_id` → 版本号」对照，端上按 `sdk_id` 查表填入；**查不到时本字段不存在**（不是空串、不是 `"unknown"`） |
| `trigger` | enum | `consent` / `first_frame` / `idle` / `manual` |
| `priority` | uint32 | 调度优先级（0–999）；仅用于解释排序，**不表示执行时刻** |
| `requires_consent` | bool | 该 SDK 是否声明了 `requires: [consent]`（**声明值**，非当时的同意结果） |
| `attempt` | uint32 | 第几次尝试初始化（首次为 1；**当前实现恒为 1**，为重试机制预留） |
| `duration_ms` | uint32 | init 调用耗时（毫秒） |
| `result` | enum | `ok` / `timeout` / `exception` / `native_crash` |
| `result_detail` | string(128) | `result` 非 `ok` 时的**简短补充说明**（如异常类名）；`ok` 时不上报 |
| `reason` | enum | `consent_denied` / `consent_unknown` / `login_pending` / `budget` / `circuit_open` / `disabled` / `depend_blocked` |
| `consent_state` | enum | 当时的同意状态，取值同 `state`（`granted` / `denied` / `revoked` / `unknown`） |
| `state` | enum | `granted` / `denied` / `revoked` / `unknown` |
| `source` | enum | `att` / `cmp` / `manual` |
| `fault_domain` | enum | `java` / `objc` / `native` |
| `consecutive_failures` | uint32 | 连续失败次数（熔断判定依据） |
| `stack_digest` | string(64) | 崩溃堆栈的**哈希摘要**：`lowercase_hex(SHA-256(崩溃栈文本的 UTF-8 字节))`，**恰好 64** 个小写十六进制字符；**无崩溃栈时本字段不存在**（不是空串）。**仅摘要，不含原始堆栈**。算法与冻结向量见 [§3.1](#31-stack_digest-的算法与冻结向量) |
| `budget_kind` | enum | `init_total` / `cold_start` / `size` / `memory` |
| `actual` | uint32 | 实际值（毫秒 / KB / 字节，按 `budget_kind` 解释） |
| `limit` | uint32 | 预算上限（同上） |
| `total_init_ms` | uint32 | 本次会话累计初始化耗时 |
| `sdk_count` | uint32 | 本次会话成功初始化的 SDK 数量 |
| `deferred_count` | uint32 | 本次会话结束时**仍处于 pending**（未初始化）的 SDK 数量 |
| `partial` | bool | 本次会话数据是否**不完整**（`seq` 有空洞 / 有事件未能补报） |
| `platform` | enum | `android` / `ios` / `web` / `pc` |
| `host_engine` | enum | 宿主引擎：`unity` / `cocos` / `native`。由宿主绑定层给出（Unity 绑定给 `unity`，原生给 `native`）；**宿主没有声明时本字段不存在**（不是空串、不是 `"unknown"`） |
| `app_version` | string(32) | App 版本号 |
| `cold_start` | bool | 本次会话是否为冷启动 |
| `device_class` | string(32) | 设备档位分档（**不含任何设备标识**） |
| `variant_id` | string(64) | **实验变体标识**（如 `exp_2026q3_sku_b`）。⚠️ 必须是**分组名**，**不得包含用户标识，也不得是用户 id 的哈希**（否则等同于采集用户标识，违反 §6）。未参与实验时**不上报此字段** |

> **字段闭集是本规范作为合同附件的前提**：本表覆盖全部 33 个字段，与 [§7](#7-隐私与合规)
> 的采集清单**一一对应**。不允许出现"字典里有、采集清单里没有"或反之的字段。
>
> **新增字段 = 规范版本 minor+1**（见 [§9](#9-兼容性)），**不允许在不改版本号的情况下新增字段**。

> #### v1.5 新增的两个字段：都是「宿主注入」型的可选字段
>
> | 字段 | 谁提供 | 端上拿不到时 |
> |---|---|---|
> | `sdk_version` | 宿主在接入时提供「`sdk_id` → 版本号」对照（一个 SDK 一个版本） | **字段不存在** |
> | `host_engine` | 宿主绑定层（Unity 绑定给 `unity`，原生给 `native`） | **字段不存在** |
>
> **「字段不存在」而不是空串、不是 `"unknown"`**：这与 `variant_id` / `device_class`
> 的规矩完全一致（见 §3 的 `variant_id` 条目）。
> 服务端据此区分「**端上不知道**」与「**端上知道但值为空**」——
> 前者是数据缺失，后者是事实。两者混为一谈时，聚合层会把缺失当成 0。
>
> **为什么这两个字段不是「一等必填字段」**：它们的值**只有宿主知道**，
> 端上无从推断。写进必填列会让「宿主没声明」直接变成**整条事件被拒收**——
> 那等于用合同逼迫所有宿主必须提供 SDK 版本表，而版本表是**接入期的一次性配置**，
> 不是运行时必然存在的事实。

> #### v1.6 的变更只动「携带者」，不动字段本身
>
> `platform` / `app_version` / `cold_start` / `device_class` 这 4 个字段的
> **类型、含义、必填性一律不变**。本次变更只有一件事：
> **给它们增加携带者**（见 [§2.4](#24-会话上下文的携带者)）。
>
> | 字段 | 类型 | 此前携带者 | v1.6 起携带者 |
> |---|---|---|---|
> | `platform` | enum | `ro.session.start`（**必填**） | + `ro.sdk.init.begin` / `end` / `skipped`（**可选**） |
> | `app_version` | string(32) | `ro.session.start`（**必填**） | + `ro.sdk.init.begin` / `end` / `skipped`（**可选**） |
> | `cold_start` | bool | `ro.session.start`（可选） | + `ro.sdk.init.begin` / `end` / `skipped`（可选） |
> | `device_class` | string(32) | `ro.session.start`（可选） | + `ro.sdk.init.begin` / `end` / `skipped`（可选） |
>
> **字段字典的闭集仍是 33 个**——本次**没有新增任何字段**，
> 只是让已有的字段出现在更多事件上。

### 3.1 `stack_digest` 的算法与冻结向量

`stack_digest` 的取值 = **`lowercase_hex(SHA-256(崩溃栈文本的 UTF-8 字节))`**，
输出**恰好 64 个小写十六进制字符**。

| # | 规则 | 说明 |
|---|---|---|
| 1 | **算法 = SHA-256**（FIPS 180-4） | 不是别的哈希；换算法 = 换字段语义 |
| 2 | **输出 = 小写十六进制，恰好 64 字符** | SHA-256 的十六进制长度正好是 64，**不做截断** |
| 3 | **输入 = 崩溃栈文本的 UTF-8 字节** | 不是「堆栈对象」的某种序列化，是**字节** |
| 4 | **无崩溃栈时本字段不存在** | 不是空串、不是 64 个 `0`（与 `TelemetryPayload`「没值的可选字段完全不存在」同一条规矩） |
| 5 | **被摘要的输入必须跨 ASLR 稳定** | 见下面的告警框 |

> #### ⚠️ 第 5 条是 **合同条款**，不是实现建议
>
> `stack_digest` 的**全部价值**在于「**同一个崩溃在不同运行、不同设备上摘要相同**」——
> 服务端靠它把成千上万次崩溃归并成「一类崩溃」。
>
> Android / iOS **永远开着 ASLR**：同一个 `.so` 每次运行的加载基址都不一样。
> 如果被摘要的输入里含**绝对地址**，每次崩溃的摘要都不同 →
> **摘要退化成随机数** → 归并失效 → 这个字段白报。
>
> 因此端上实现 **必须** 把地址换算成 **「模块名 + 相对偏移」** 再摘要
> （如 `libfoo.so+0x1234`），**不得** 把绝对地址、时间戳、pid、线程 id、模块全路径
> 喂进摘要。
>
> 崩溃现场文件的具体格式见 [`spec/crash-handler.md`](crash-handler.md)；
> 其文件头为 `ro-crash-scene 1`，其中被摘要的那一段以 `ro-crash-stack 1` 开头。

**冻结向量**（真源：[`golden/crash/digest_vectors.txt`](../golden/crash/digest_vectors.txt)）：

| 向量 | 被摘要的输入（UTF-8；`\n` 表示换行） | `stack_digest` |
|---|---|---|
| `v1` | `ro-crash-stack 1 sdk_id=7 signal=11` | `13e1b0201d9a381a24a7548f0241cdf606311e1c6c9e8016bb518ddbb701863e` |
| `v2` | `ro-crash-stack 1\nsdk_id 7\nsignal 11\ncode 1\nfault libfoo.so+0x3c4560\nframes 2\nframe 0 libfoo.so+0x1234\nframe 1 libbar.so+0x5678\n` | `7d5c7cafe7752d1f195d42e97230c9d57cdd48559c84257076e6b1994886172c` |
| `v3` | `ro-crash-stack 1\nsdk_id -1\nsignal 6\ncode 0\nfault unknown\nframes 1\nframe 0 unknown\n` | `2dd66b9a8c9c369de8aae461104891eb61a17a683cfc28c9841b5e6f319df223` |

**谁在断言**：Kotlin 端 `RoStackDigest` / C 端 `ro_crash_digest`（`core/android-native`）/
Python 端 `hashlib` —— **三方各自读同一份向量文件**并断言。
任何一端改了算法，它这一侧立刻红。

> 这组断言是**跨端一致**的那根钉子：只断言「确定性」与「互异性」的测试
> **证不了**两端算出同一个值——它们各自自洽，却可能一直不一致。

---

## 4. 时序与时间基准

### 4.1 双时间戳是强制项

| 时钟 | 定义 | 用途 | 为什么必须有 |
|---|---|---|---|
| `t_mono` | 进程启动后的单调毫秒（Android: `SystemClock.uptimeMillis()`；iOS: `mach_absolute_time` 换算） | **同一会话内**事件排序 | 不受用户改系统时间影响；同毫秒内用 `seq` 定序 |
| `t_wall` | UTC wall clock 毫秒 | **跨会话 / 跨设备**关联 | 唯一的跨会话可比基准 |

> ⚠️ **只允许报一个时间戳的实现不合规。** 只报 wall clock → 改系统时间即破坏排序；
> 只报 mono → 跨会话无法与业务 SDK 的事件关联。

**双时钟的唯一归属**：时钟基准属于 **Telemetry 子系统**（主计划 T1.8），
宿主执行层（T1.5）**不得**再实现一套时钟——两处实现必然漂移。

### 4.2 排序规则（服务端与客户端统一）

1. 同一 `session_id` 内：先按 `t_mono` 升序；`t_mono` 相同时按 `seq` 升序。
2. `seq` 在**同一会话内严格连续**，客户端保证不跳号、不复用。
3. `t_wall` **仅用于跨会话聚合**，不用于会话内排序。

### 4.3 `seq` 连续性 = 数据完整性

- 服务端检测到 `seq` 空洞 → 该会话标记 `partial = true`，并记录缺失区间。
- `ro.session.end` 的 `partial` 字段汇总本次会话是否完整。
- **客户可查询「数据完整率」**——这是本规范的对外承诺项。

### 4.4 会话上下文的唯一归属

`session_id` + 全局 `seq` 的生成与持有属于 **Telemetry 子系统**（主计划 T1.8），
宿主执行层**只负责把动作转发过去**。宿主不得自行分配 `seq`——否则两处序号空间会冲突。

---

## 5. 去重规则

| 层 | 机制 | 规则 | 实现要求 |
|---|---|---|---|
| **L1 语义** | 命名空间隔离 | RO 只产生 `ro.*`；业务事件由业务侧/对应 SDK 产生 | 规范硬约束，不可配置 |
| **L2 协议** | **确定性幂等键** | `event_id = hash(session_id ∥ sdk_id ∥ event_type ∥ seq)`，**字节编码见 §5.1** | **禁止随机 UUID**（重试会生成新 ID，去重失效）；**三端必须逐字节一致** |
| **L3 运行时** | 状态机 | 同一 `session_id` 内，同一 `sdk_id` 的 `init` **只执行一次、只上报一次**；被竞争 trigger 抢占时只发 `ro.sdk.init.skipped`（`reason=disabled`），**不发** `init.begin` | 状态存于内存，随会话销毁 |

### 5.1 幂等键的规范编码（跨端必须逐字节一致）

§5 的 L2 规则只写了 `event_id = hash(session_id ∥ sdk_id ∥ event_type ∥ seq)`。
「∥」是**顺序拼接**，但**拼接用的字节编码、哈希算法、截断长度、输出格式**都没写 ——
而这些恰恰是**跨端必须逐字节一致**的部分。

> ⚠️ **历史缺陷（v1.2 修复）**：v1.1 只规定了输入**顺序**，**没规定字节编码**。
> 结果是三份实现各写各的：
>
> | 实现 | 编码 | 输出 |
> |---|---|---|
> | Android（Kotlin） | `0x00` 分隔符 + `sdk_id` i32be + `seq` i64be | SHA-256 前 16 字节 → 32 hex |
> | iOS（Swift） | 长度前缀 + FNV-1a 64 | 16 hex |
> | 服务端兜底 | 长度前缀，**顺序是 session→type→sdk→seq**，`sdk_id` 编码成十进制文本 | 完整 SHA-256 → 64 hex |
>
> 三份实现**各自自洽**、各自测试全绿，**却从不产生相同的 `event_id`** ——
> 因为没有任何一条测试断言「两端对同一组输入给出同一个值」。
> 这种缺陷靠人 review 抓不住（每份实现单独看都对），只有把三份实现放到同一组冻结输入上才暴露。

**规范参数**（下表是**机器可读**的：`scripts/lib/event_id.py` 直接解析它，见 §10）：

| 参数 | 取值 |
|---|---|
| 摘要算法 | SHA-256（FIPS 180-4） |
| 截断字节数 | 16（前 128 位） |
| 输出编码 | 小写十六进制 |
| 输出长度 | 32 个字符 |
| 字段顺序 | `session_id` → `sdk_id` → `event_type` → `seq` |
| `session_id` 编码 | `u32be(字节数)` ‖ UTF-8 字节 |
| `sdk_id` 编码 | `i32be`（`-1` = 本事件不属于任何 SDK） |
| `event_type` 编码 | `u32be(字节数)` ‖ UTF-8 字节 |
| `seq` 编码 | `u32be` |

记 `S = UTF-8(session_id)`、`T = UTF-8(event_type)`，则

```text
E        = u32be(len(S)) ‖ S ‖ i32be(sdk_id) ‖ u32be(len(T)) ‖ T ‖ u32be(seq)
event_id = lowercase_hex( SHA256(E)[0..16] )
```

- `u32be(n)`：4 字节大端无符号整数；`i32be(n)`：4 字节大端**有符号**整数。
- `len(S)` 是 **UTF-8 字节数**，不是字符数。
- `‖` 是字节拼接。
- 字段的**取值范围**见 §3：`seq` 是 `uint32`，`sdk_id` 是 `uint32`（可缺省）。
  编码与字段类型一一对应 —— 哈希输入是协议字段的**忠实编码**，不是它的再解释。
- `sdk_id` 在协议里是「可缺省」的 `uint32`；编码里用 `i32be(-1)` 表示「缺省」，
  这样一个固定宽度的字段就能同时表达「有值」与「无值」。

**为什么用长度前缀而不是分隔符**：`session_id` 与 `event_type` 都是变长字符串，
用 `0x00` 之类的分隔符**无法自定界** —— 字段值里出现分隔符就会歧义
（`("ab", "c")` 与 `("a", "bc")` 会撞成同一个输入）。
长度前缀让 `E` **自定界**：任何一组四元组都对应唯一的字节串，
因此**不依赖 `event_type` 取值闭集**就已经无歧义。

**为什么截断到 16 字节**：128 位对遥测量级（单会话事件数 ≪ 2⁶⁴）碰撞概率可忽略，
而 32 个十六进制字符比 64 个省一半带宽。

**`sdk_id = -1` 的含义**：会话级事件（`ro.session.*` / `ro.consent.*` / `ro.budget.*`）
不属于任何 SDK，用 `-1` 表示。真实 `sdk_id` 恒在 `[0, 31]`，**不会**与 `-1` 撞。

**跨端必须一致**：Kotlin 端、iOS 端、服务端兜底三份实现，对同一组输入
**必须给出同一个 `event_id`**。冻结向量见 §10 的
[`golden/telemetry/event_id_vectors.txt`](../golden/telemetry/event_id_vectors.txt)，
三端各自断言它。

### 5.2 重试语义

- 传输失败 → 用**同一个 `event_id`** 重试。
- 服务端按 `event_id` 唯一索引幂等落库，重复直接丢弃。
- 客户端 outbox 中一条记录在发送确认前**不得被覆盖**。

### 5.3 服务端冲突提示（非合并）

- Collector 检测到不同 SDK 在时间窗内上报了语义重叠的业务事件 → 在会话元数据上标
  `possible_duplicate: [{sdk_a, sdk_b, window_ms}]`。
- **Collector 不做合并、不做去重决策**——合并口径属业务决策。

---

## 6. 传输与可靠性

### 6.1 分级队列

| 级别 | 事件 | 发送时机 | 落盘 |
|---|---|---|---|
| **P0** | `ro.sdk.circuit.open` | **立即** | ✅ 必须 |
| **P1** | `ro.sdk.init.*` | 攒够 **5 条** 或 **10 秒**（先到者） | ✅ 必须 |
| **P2** | `ro.session.start` / `ro.session.end` / `ro.consent.state` / `ro.budget.exceeded` | 会话末 flush | ✅ 必须 |

> `ro.sdk.init.skipped` 归 **P1**（与 `ro.sdk.init.*` 同级）——它是 `init` 的一个结局，
> 不是会话级事件。

### 6.2 持久化 outbox（必需，不是优化项）

- Android 进程随时可能被系统回收 → 纯内存队列必然丢数据。
- 实现：固定大小**环形缓冲**（建议 4KB），事件按序追加。
- 发送顺序：**先落盘 → 满足条件才发 → 收到确认才清**。
- **下次启动时先补报**未发事件（携带原 `session_id` 与原 `seq`）。
- 补报时 `session.partial` 依据补报结果回填。

### 6.3 传输层（可插拔）

| 模式 | 说明 |
|---|---|
| `http`（默认） | 批量 POST + gzip；失败指数退避重试；携带 `event_id` 保证幂等 |
| `endpoint`（私有化） | 客户自有端点；证书由客户自管；数据不出境 |
| `off` | `RO_TELEMETRY=off` 或构建期开关；**SDK 功能完全不受影响**，仅失去云端数据 |

### 6.4 离线与弱网

- 无网络时事件留在 outbox，不做特殊处理。
- 缓冲满时**按优先级丢弃**（先丢 P2，再丢 P1，**P0 永不丢**），并在下次 `ro.session.start`
  携带 `dropped_count`。

> ⚠️ **`dropped_count` 是本规范 v1.1 的一个已知缺口**：它出现在 §6.4 的行为描述里，
> 但**不在 §3 的 33 字段字典中**，因此端上**不得**上报该字段。
> 它是 v1.2 的候选字段——**在规范升版前，实现里必须注释掉相关代码路径**。

### 6.5 线格式（wire format）

> **v1.7 新增**：此前 §6.3 只规定「批量 POST + gzip」，**从未规定 JSON 的形态**。
> 结果两端各写各的（见 §6.5.6），服务端一条都收不了。本节把形态钉死。

#### 6.5.1 一条事件 = 一个**平铺**的 JSON 对象

**顶层就是事件本体** —— 没有 `payload` / `fields` / `data` 之类的嵌套信封：

```json
{
  "event_id": "75daf1f26cc086a7b9a298d16f7204d1",
  "spec_version": "1.7",
  "event_type": "ro.sdk.init.end",
  "session_id": "s-1",
  "seq": 0,
  "t_mono": 12345,
  "t_wall": 1760000000000,
  "sdk_id": 0,
  "duration_ms": 120,
  "result": "ok"
}
```

- **顶层键** = 传输层字段（`event_id` / `spec_version` / `event_type`）
  \+ 该事件**实际携带**的规范字段
  （[§2](#2-事件目录封闭集合8-个) 的必填列 ∪ 有值的可选列）。
- **可选字段没值就不出现** —— 不是空串、不是 `null`、不是 `"unknown"`
  （见 [§3](#3-字段字典33-个字段闭集)）。
- **顶层不得出现嵌套对象**：值只能是字符串 / 整数 / 布尔。

#### 6.5.2 `severity` 不上线

[§2](#2-事件目录封闭集合8-个) 事件目录表里的 `severity` 列是**目录元数据**，**不是上报字段**：
它**不在** [§3](#3-字段字典33-个字段闭集) 的 33 字段字典里，服务端也不接受它。
端上**不得**把它写进 JSON —— 写了会被服务端**丢弃并点名**。

#### 6.5.3 请求体 = 裸数组 或 `{"events": [...]}`

- 一批 = 一个 JSON **数组**，元素是 §6.5.1 的事件对象。
- 请求体可以是 **裸数组** `[...]`，也可以是 **`{"events": [...]}`** ——
  **服务端两种都接受**（§6.3 的传输层可插拔，端上可能只发裸数组）。
- 端上**默认发裸数组**。

#### 6.5.4 `spec_version` 的值

- 每条事件都带 `"spec_version"`，值 = **本规范的版本号**（当前 `1.7`）。
- 服务端按 [§9.1](#91-端上--服务端版本协商) 的规则处理：**缺失 = 按最旧兼容**，不拒收。

#### 6.5.5 冻结向量

线格式的**字节级**约定由
[`golden/telemetry/wire_format_vectors.txt`](../golden/telemetry/wire_format_vectors.txt) 冻结：
Kotlin / Swift / 服务端三份实现**各自断言同一份向量**
（与 [§5.1](#51-幂等键-event_id) 的 `event_id` 向量同一套路）。

#### 6.5.6 为什么必须写这一节（事故记录）

| | 规范说 | 服务端要 | Android 此前实际发 | iOS 此前实际发 |
|---|---|---|---|---|
| 每条事件 | **没写** | 平铺 | `{event_type, event_id, severity, payload:{…}}` | `{event_id, session_id, seq, event_type, fields:{…}}` |
| 请求体 | 没写 | 裸数组 或 `{"events":[…]}` | 裸数组 | `{"events":[…]}` |

逐条推演后果：

- **Android**：`payload` / `severity` 不在服务端的可接受键集合 → **丢弃并点名**；
  顶层没有 `session_id` → 按必填校验**拒收**。
- **iOS**：顶层缺 `t_mono` / `t_wall`（它们在 `fields` 里）→ **整批拒收**；
  `fields` 键同样被丢弃并点名。

而**两端彼此也不相同**。之所以长期没人发现：
§3 的字段字典对账只查**字段名集合**，从不对账**键在哪一层**，
也没有「客户端请求体 → 服务端解码」的端到端对账。
**集合闭合 ≠ 形状闭合。**

---

## 7. 隐私与合规

### 7.1 采集字段总清单（**除以下之外不得采集任何其他字段**）

| 类别 | 字段 |
|---|---|
| 会话 | `session_id`, `seq` |
| 时间 | `t_mono`, `t_wall` |
| 编排 | `sdk_id`, `sdk_version`, `trigger`, `priority`, `requires_consent`, `attempt`, `duration_ms`, `result`, `result_detail`, `reason`, `consent_state`, `budget_kind`, `actual`, `limit`, `total_init_ms`, `sdk_count`, `deferred_count`, `partial` |
| 上下文 | `platform`, `host_engine`, `app_version`, `cold_start`, `device_class`, `state`, `source` |
| 故障 | `fault_domain`, `consecutive_failures`, `stack_digest`（**仅哈希摘要，不含原始堆栈**） |
| 实验 | `variant_id`（**仅在客户注入 `variantProvider` 且返回非 null 时上报**） |

> 本清单与 [§3](#3-字段字典33-个字段闭集) 的字段字典一一对应。**字段集合不闭合 = 合同条款缺失。**

### 7.2 明确禁止采集

- ❌ 用户标识：`user_id` / `account_id` / `device_id` / `advertising_id` / `IDFA` / `GAID` / `OAID`
- ❌ IP 地址（传输层可由网关记录，**SDK 侧不得携带**）
- ❌ 位置、通讯录、短信、通话记录
- ❌ 原始崩溃堆栈 **进入遥测上报**（遥测里只允许 `stack_digest` 哈希）

> #### ⚠️ 「不进入遥测上报」 ≠ 「不落盘」
>
> 端上 **允许** 把 **原始回溯地址**（崩溃现场文件）写进 **设备本机**，
> 供客户用 **自己版本的符号表离线符号化**。
> 那份文件：
>
> - **绝不进入遥测上报**；
> - **绝不上传** —— RO **没有** 任何把它传出设备的代码路径；
> - 只留在设备上，由客户按自己的节奏取走（端上实现见 `core/android-native/`）。
>
> 遥测侧 **永远** 只有 `stack_digest`（摘要，算法见 [§3.1](#31-stack_digest-的算法与冻结向量)）。
>
> **为什么必须留一份原始回溯在设备上**：
> 摘要 **不能** 还原出崩溃点。遥测是 **聚合** 的、**延迟** 的、**可能丢** 的，
> 它回答不了「这一次崩在哪一行」。
> 「不出问题就没人看，出问题却查不了」是最不能接受的结局 ——
> 而这条禁令的口径如果写成「原始堆栈一律不准存在」，
> 就会把客户唯一的排查依据也一并禁掉。

### 7.3 商店申报义务

- 接入文档提供 checklist：RO 采集字段需填入 **App Store Privacy 问卷** 与 **Google Play Data Safety 表**。
- 「SDK 列表」本身通常不构成个人信息，但**必须在隐私政策中披露**（它反映 App 的技术栈，审核会问）。
- 提供 `off` 模式供隐私敏感客户使用。

### 7.4 数据驻留

- 公有云：按区域路由，采集端点与存储同区。
- 私有化：数据完全不出客户环境。

---

## 8. 实验变体（A/B）规范（v1.1 新增）

**RO 能做的是「编排方案 A/B」**：同一个版本内，不同变体下发**不同的 SDK 编排方案**
（哪些 SDK、什么时机、什么预算），从而对比「变现方案 × 冷启动 × 留存」的权衡。

> 例：变体 A = MAX 延迟到 `idle`；变体 B = Unity Ads 延迟到 `firstFrame` → 对比两组的
> 广告收入、ARPU、冷启动 p95、次日留存。
>
> **这是 Firebase Remote Config 等实验平台做不到的**——它们改数值与开关，但**不接管 SDK 生命周期**。

### 8.1 分工边界（不可越界）

| 谁做 | 做什么 |
|---|---|
| **客户侧**（Firebase 条件实验 / 灯塔 / Statsig / DataTester / 自研） | **分桶（把用户分到变体）+ 统计显著性** |
| **RO** | **按变体下发不同的编排方案** + **产出按变体切分的编排指标** |

> **RO 绝不内置任何实验平台集成**（不对接 Firebase 条件实验 / 灯塔 / Statsig / DataTester 的 API）。
> 客户自行用**一个回调**把分组结果注入 RO 即可（3 行代码）。
> 理由：对接每家实验平台是持续的维护债，而客户那 3 行代码本来就要写。

### 8.2 端上接口

```kotlin
// 客户自行实现：把"当前用户属于哪个变体"告诉 RO
Orchestrator.setVariantProvider {
    myExperimentPlatform.currentVariantFor(userId)   // 返回 "exp_2026q3_sku_b" 或 null
}
```

- 回调**只读、可选、惰性调用**；未设置或返回 null → 不上报 `variant_id`。
- **RO 不做分桶**，也**不缓存分桶结果**——每次需要时问客户，避免与客户平台口径漂移。

### 8.3 两条硬性正确性要求

1. **分组稳定性由客户保证**：同一用户每次启动必须落在同一组。
   → 因为 RO 的配置影响 **SDK 初始化时机**；若分组漂移，同一用户这次广告 SDK 早 init、
   下次晚 init，**收入差异无法归因到变体，实验直接失效**。
   → 客户侧须基于稳定标识（user id 哈希）分桶；**RO 侧只消费结果，绝不自建分桶**。
2. **变体标识不得含用户标识或可反推身份的哈希**（见 §7.2 与 §3 的 `variant_id` 条目）。

### 8.4 实验设计的统计陷阱

变体之间若冷启动相差 80ms，留存差异会**污染**实验结论——你测的「换 SDK 值不值」，
实际同时测到了「慢 80ms 掉多少留存」。

→ RO 同时产出**变体维度的收入指标**与**变体维度的冷启动 / 崩溃归因指标**，能把两个效应分开看。

---

## 9. 兼容性

| 变更类型 | 允许 | 版本号 |
|---|---|---|
| 新增**可选**字段（如 v1.1 的 `variant_id`、v1.5 的 `sdk_version` / `host_engine`） | ✅ | minor |
| **新增携带者** —— 已有字段在**更多事件**上出现（不删字段、不改必填性、不改语义）<br>（如 v1.6 的 `platform` / `app_version` / `cold_start` / `device_class` 挂到 `ro.sdk.init.*`） | ✅ | minor |
| 新增事件类型 | ✅（需更新本规范的事件目录） | minor |
| 明确既有规则的**字节级编码**（如 v1.2 的 `event_id` 编码） | ✅（不改变字段集合与语义） | minor |
| **首次明确线格式**（此前只描述行为、从未规定 JSON 形态；如 v1.7 的 §6.5） | ✅（不改变字段集合 / 事件目录 / 触发时机） | minor |
| 明确**此前未定义**的既有事件语义（不改变字段集合 / 事件目录 / 触发时机）<br>（如 v1.3 的 `login_pending` 终局性、登录态不作为独立事件） | ✅ | minor |
| **删除**字段或事件 | ❌ | —— |
| 修改字段语义 / 枚举值含义 | ❌ | —— |
| 修改事件触发时机 | ❌ | —— |
| **删除携带者**（让某个已有字段不再出现在某个事件上） | ❌ | —— |

> **「新增携带者」为什么是 minor 而不是补丁级**：字段的**集合**没变，
> 客户端与服务端对「有哪些字段」的理解也没变；
> 变的是「**哪类事件会带它**」。
> 端上按旧版本实现（只带 `ro.session.start` 的那份）是**合法的**——
> 服务端对**缺失**的副本本就按兜底处理（见 [§2.4.3](#243-服务端以哪一份为准)）。
>
> **但反向不兼容**：端上按新版本实现（带副本），
> 而服务端仍按旧口径解析 → 旧服务端会把副本当**未知字段**。
> 所以**服务端必须先支持**，再让端上发——
> 这正是 [§9.1](#91-端上--服务端版本协商) 的版本协商存在的理由。

**弃用流程**：字段标记 deprecated → 保留 ≥2 个 minor 版本 → 标注 `deprecated: true` 继续上报 → 到期移除。

### 9.1 端上 / 服务端版本协商

- 端上 SDK 上报 `spec_version`（如 `1.7`）。
- 服务端按版本解析；遇到未知字段**忽略而非报错**（前向兼容）。
- 端上支持的最低服务端版本写在发布说明中。

> #### ✅ v1.7 起：`spec_version` **已上报**
>
> 此前（≤ v1.6）Kotlin / Swift 两端**都不发送**该字段 ——
> 「服务端按版本解析」这条机制**一直是休眠的**，服务端分不清客户端用的是哪版规范。
> v1.7 起两端每条事件都带 `"spec_version"`（见 [§6.5.4](#654-spec_version-的值)）。
>
> **补它的顺序不能反**：**先定线格式**（[§6.5](#65-线格式wire-format)），**再加这个键** ——
> 否则是在一个**还没定义**的格式上加键，加完仍然互不兼容。
>
> **向后兼容**：该字段在服务端是**可选**的（缺失按最旧兼容处理，不拒收），
> 老客户端不带、新客户端带，服务端按「有则用、无则按最旧兼容」处理即可。

---

## 10. 机器可读产物

本规范的机器可读形式：

| 文件 | 内容 |
|---|---|
| [`orchestrator.schema.json`](orchestrator.schema.json) | 计划文件 schema（**不是**遥测 schema） |
| [`golden/telemetry/event_id_vectors.txt`](../golden/telemetry/event_id_vectors.txt) | **`event_id` 冻结向量**（§5.1）—— Kotlin / Swift / 服务端三份实现各自断言它 |
| [`golden/telemetry/wire_format_vectors.txt`](../golden/telemetry/wire_format_vectors.txt) | **线格式冻结向量**（§6.5）—— Kotlin / Swift / 服务端三份实现各自断言它 |

> ⚠️ **v1.7 更正**：此前本节指向闭源仓的 `services/collector/schema/telemetry-event.schema.json`
> —— **该文件不存在**（那是 Go 时代的路径，Collector 迁到 Rust crate 之后没有跟上）。
> 服务端的事实契约是 Collector 里的事件结构与解码器；
> **端上可依赖的公开契约**是本文件的 [§6.5](#65-线格式wire-format) 线格式条款
> \+ 上面那份冻结向量。
>
> 这正是「**公开合同指向死链接**」的代价：那一行让「线格式在哪定义」这个问题
> **在公开仓里没有答案** —— 于是两端各写各的（见 [§6.5.6](#656-为什么必须写这一节事故记录)）。
