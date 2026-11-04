# RO `plan.bin` 物理布局 v1（`format_version = 1`）

> **本文件定义 `plan.bin` 的逐字节布局。** 实现者必须能照着它写出编解码器。
> 逻辑布局与字段语义见 [`core-abi.md`](core-abi.md)；CLI 契约见 [`plan-format.md`](plan-format.md)。
>
> **两条总原则**
> 1. **统一小端**（x86 / ARM / iOS / Android 均为小端 → 端上零成本）
> 2. **HEADER 定长定偏移，段用紧凑 u32 流**——段里**不使用 C struct 内存布局**
>    （Kotlin / TypeScript 无法保证与 C 相同的 padding）

---

## 1. 文件总览

```
┌──────────────────────────────────────────────────────┐
│ HEADER (96 bytes)                                    │
├──────────────────────────────────────────────────────┤
│ STATIC 段  (static_len bytes)  —— 随包发布，hash 锁定 │
├──────────────────────────────────────────────────────┤
│ DYNAMIC 段 (dynamic_len bytes) —— 可热更，可缺省      │
└──────────────────────────────────────────────────────┘
```

| 字段 | 偏移 | 大小 | 值 |
|---|---|---|---|
| `static_offset` | 12 | u32 | 恒为 **96** |
| `static_len` | 16 | u32 | 静态段字节数 |
| `dynamic_offset` | 20 | u32 | `96 + static_len` |
| `dynamic_len` | 24 | u32 | 动态段字节数（可为 0） |

> **静态段与动态段之间没有对齐填充**——`dynamic_offset == 96 + static_len`，字节紧邻。

---

## 2. HEADER（96 bytes，定长定偏移）

| 偏移 | 大小 | 字段 | 说明 |
|---:|---:|---|---|
| 0 | 4 | `magic` | 固定 `"ROPL"`（0x52 0x4F 0x50 0x4C） |
| 4 | 2 | `format_version` | u16 = **1**（plan.bin 物理格式版本） |
| 6 | 2 | `core_abi_version` | u16 = **3**（Core 逻辑契约版本，见 `core-abi.md`） |
| 8 | 4 | `flags` | u32 = 0（reserved） |
| 12 | 4 | `static_offset` | u32 = 96 |
| 16 | 4 | `static_len` | u32 |
| 20 | 4 | `dynamic_offset` | u32 |
| 24 | 4 | `dynamic_len` | u32 |
| 28 | 16 | `plan_id` | uuidv5(NS_RO, static_hash) 的 16 字节 |
| 44 | 32 | `static_hash` | sha256(static 段字节) |
| 76 | 20 | `reserved` | 全 0 |
| | **96** | | **合计 4+2+2+4+4+4+4+4+16+32+20 = 96** |

### 2.1 端上加载规则（fail-safe，不可协商）

1. 校验 `magic` + `format_version` + `core_abi_version` → 任一不匹配 → **整个 plan 拒绝**
2. 校验 `static_hash` 与包内静态段一致 → 不一致 → **整个 plan 拒绝**
3. 以上任一失败 → **降级为「全部手动初始化」**（客户的老路径兜底），**绝不允许崩溃**
4. 动态段可缺省（首次启动云端还没下发）→ 按静态段正常工作
5. 动态段只允许修改 `trigger` / `priority` / `enabled` / `condition_timeout_ms`；
   **任何试图修改静态段的请求一律拒绝并告警**

### 2.2 `plan_id` 的 uuidv5

- 命名空间 `NS_RO` 固定为：`6b 61 9d e0 8f 3a 4c 2b 9d 6e 1a 7f 4c 5d 8e 3a`
- 名字 = `static_hash` 的 32 字节原始值（**不是 hex 字符串**）
- **不得随机生成**——同一份 YAML 必须产出同一个 `plan_id`

---

## 3. STATIC 段（紧凑 u32 流）

**先 10 个 u32 的段头，然后 `entry_count` 条 entry。**

### 3.1 段头

| 相对偏移 | 字段 | 类型 | 说明 |
|---:|---|---|---|
| 0 | `entry_count` | u32 | ≤ 32 |
| 4 | `consent_mode` | u32 | 0=att 1=cmp 2=manual |
| 8 | `consent_timeout_ms` | u32 | ≤ 2147483647（见 §3.3.1） |
| 12 | `on_timeout_deny` | u32 | 恒为 1（安全默认，不可配置） |
| 16 | `on_deny` | u32 | 恒为 0（skip） |
| 20 | `on_revoke` | u32 | 恒为 0（skip） |
| 24 | `budget_cold_start_p95_ms` | u32 | 不进 ABI → 不判取值域（见 §3.3.4） |
| 28 | `budget_init_ms` | u32 | ≤ 2147483647（见 §3.3.1） |
| 32 | `budget_size_kb` | u32 | 不进 ABI → 不判取值域（见 §3.3.4） |
| 36 | `budget_init_timeout_ms` | u32 | 不进 ABI → 不判取值域（见 §3.3.4） |
| 40 | | | **entry 数组起点** |

### 3.2 Entry（每条固定 11 个 u32 = 44 bytes）

| 相对偏移 | 字段 | 类型 | 说明 |
|---:|---|---|---|
| 0 | `sdk_id` | u32 | ∈ [0,31] |
| 4 | `adapter_id` | u32 | ∈ [0,31]（`spec/adapter-enum.json`） |
| 8 | `priority` | u32 | 0–999（见 §3.3.2） |
| 12 | `trigger` | u32 | 0=consent 1=firstFrame 2=idle 3=manual |
| 16 | `requires_mask` | u32 | bit0=consent，bit1=login |
| 20 | `on_main_thread` | u32 | 0/1 |
| 24 | `timeout_ms` | u32 | ≤ 2147483647（见 §3.3.1） |
| 28 | `condition_timeout_ms` | u32 | ≤ 2147483647（见 §3.3.1）；0 = 不等待 |
| 32 | `on_condition_timeout` | u32 | 0=skip 1=init_anyway |
| 36 | `deps_mask` | u32 | **bit N = 依赖 `sdk_id` N**（见 §3.3.5） |
| 40 | `flags` | u32 | bit0 = enabled |

> **entry 的存放顺序 = 拓扑序**（依赖优先；同层内按 `(priority, sdk_id)` 升序）。
> Core 因此**无需运行时排序**（拓扑排序需要分配内存，会破坏零分配约束）。

> **`deps_mask` 编码的是 `sdk_id` 数值，不是数组下标。**
> Core 用 `deps_mask & executed_mask` 判断被依赖方是否已完成；
> 用 `deps_mask & skipped_mask` 判断被依赖方是否已被跳过（→ 连带跳过）。

### 3.3 取值域（解码器必须逐条判定 —— 超出取值域 → **整份拒绝**）

> **为什么取值域也是契约**：§2.1 的「任何一处对不上 → 整份拒绝」**不只**管
> magic / 版本 / hash —— **取值域同样是「对不上」**。
> 一个字段超出它的取值域，端上就没有确定的语义 → **必须整份拒绝**，
> **绝不允许**「截断」「取低位」「按默认值兜底」。
> （「兜底」是最坏的一种：端上看起来正常，客户完全看不出发生了什么。）

#### 3.3.1 毫秒类字段的上界 = **2147483647**（2^31 − 1）

| 字段 | 位置 | 上界 |
|---|---|---|
| `consent_timeout_ms` | 静态段头 slot 2 | 2147483647 |
| `budget_init_ms` | 静态段头 slot 7 | 2147483647 |
| `timeout_ms` | entry slot 6 | 2147483647 |
| `condition_timeout_ms` | entry slot 7 | 2147483647 |
| `condition_timeout_ms` | override slot 5（**仅当 bit3 置位**） | 2147483647 |

**为什么是这个数，而不是「一个业务上界」**：

- 物理字段是 **u32**（0 … 4294967295），而 Core ABI（`core-abi.md` §5.1）里
  这些字段全是 `uint32_t` —— **本规范不动 Core ABI**。
- 端上承载方式不同：Kotlin 用**有符号 `Int`**（`PlanLoader` 的 `toInt()`），
  TypeScript 用 `number`（无符号语义），Swift 用 `UInt32`。
  → **同一串字节，Kotlin 读成负数、另两端读成正数** —— 这就是**跨端数值差**。
- 上界取 **2^31 − 1** 恰好是「**有符号 32 位能承载的最大值**」：
  1. 恰好消除 Kotlin 的负数（值不再被截断成负）；
  2. 恰好让边界值本身能被 Kotlin **如实承载**（不必「拒绝一个本该合法的值」）；
  3. **不引入任何业务上界** —— 「超时最多 5 分钟」是**业务选择**，
     写进线格式等于**替客户做决定**；本规范的职责是**保证各端解出同一个值**。

> ⚠️ **「没写上界」不等于「无限制」** —— 它是「**上界没写下来**」，
> 而**没写下来的上界，各端会各自猜**（这一条就是这么变成跨端差的）。

#### 3.3.2 `priority` 的取值域 = **[0, 999]**

`priority` ∈ [0, 999]（真源：`spec/orchestrator.schema.json` 的
`sdks[].properties.priority.maximum`）。

**这不是一条新规则** —— §3.2 一直写着 0–999，`ro-build` 也一直按 0–999 校验；
**只是端上解码器一直漏判**（三端都漏）。本轮把它补上 =
**补既有规范**，不是改合同。

#### 3.3.3 动态段的覆盖值：**mask 门控**

一条 override 里，**只有 `field_mask` 置位的字段**才是「生效的值」。
→ **只对置位的字段判取值域**；未置位的槽位里放什么都无所谓（端上不会读它）。

> 这与服务端的判定**同口径**（服务端的覆盖值校验也是 mask 门控）。
> **两端口径必须一致** —— 否则「服务端放行、端上拒绝」就成立。

#### 3.3.4 不进 ABI 的槽位

静态段头还有 3 个槽位（`budget_cold_start_p95_ms` / `budget_size_kb` /
`budget_init_timeout_ms`）**不进 Core ABI** → **不参与 Core 的任何计算**
→ 端上**不判**它们的取值域（判了也没有判定方：没有消费方的东西，
判它的取值域只会凭空造出一条「拒绝」分支）。

#### 3.3.5 `deps_mask`：**没有保留位** → 端上**不判**它

`deps_mask` 是 u32，bit N = 依赖 `sdk_id` N，而 `sdk_id ∈ [0,31]`
（真源：`spec/sdk-enum.json` 的 `max_sdk_id`）→ **它的 32 位每一位都对应某个
合法 `sdk_id`** → **不存在「保留位」** → **「未知位」在 u32 里不可表达**。

> 对照 `requires_mask`：它只有 2 个合法位（bit0=consent / bit1=login），
> 其余 30 位是**保留位** → 保留位必须判（否则三端对同一串字节给出不同答案）。
> `deps_mask` **不是这一类**。

**因此端上不判 `deps_mask`**：没有可判的「未知位」。

**「依赖指向一个不在计划里的 `sdk_id`」也不是非法输入** ——
它是 Core 层的**既定行为**（`core-abi.md` §5.1：被依赖方不在计划里 → **一直 pending**）
→ 解码器**不校验存在性**。

> 这条已由冻结向量 `p041_accept_deps_mask_pointing_to_a_missing_sdk` 钉住：
> 将来任何一端自作主张加上「`deps_mask` 必须指向计划内的 SDK」→ 那条向量当场变红。

---

## 4. DYNAMIC 段（紧凑 u32 流，可缺省）

### 4.1 段头

| 相对偏移 | 字段 | 类型 |
|---:|---|---|
| 0 | `override_count` | u32 |

### 4.2 Override（每条固定 6 个 u32 = 24 bytes）

| 相对偏移 | 字段 | 类型 | 说明 |
|---:|---|---|---|
| 0 | `sdk_id` | u32 | 被覆盖的 SDK |
| 4 | `field_mask` | u32 | bit0=trigger，bit1=priority，bit2=enabled，bit3=condition_timeout_ms |
| 8 | `trigger` | u32 | 仅当 bit0 置位时有效 |
| 12 | `priority` | u32 | 仅当 bit1 置位时有效；此时须 ∈ [0,999]（§3.3.2） |
| 16 | `enabled` | u32 | 仅当 bit2 置位时有效（0/1） |
| 20 | `condition_timeout_ms` | u32 | 仅当 bit3 置位时有效；此时须 ≤ 2147483647（§3.3.1） |

### 4.3 动态段规则（端上强制）

- 只允许覆盖 `field_mask` 中**置位**的字段
- **任何试图覆盖 `sdk_id` / `adapter_id` / `requires_mask` / `deps_mask` / `consent_*` / `budget_*` 的请求 → 整段拒绝并告警**
  （这些在静态段，改了就要重新提审）
- 动态段缺失（云端还没下发）→ 按静态段正常工作
- **置位字段的取值域也要判**（§3.3.3）：`priority` ∈ [0,999]、
  `condition_timeout_ms` ≤ 2147483647 —— **与服务端同口径**

---

## 5. 逻辑 → 物理的映射（**不是一一对应**）

| 逻辑字段（`core-abi.md`） | 物理编码 | 变换 |
|---|---|---|
| `requires_consent` + `requires_login` | `requires_mask` | **两个 u32 合并为一个位掩码**（bit0 / bit1） |
| `RoSdkEntry`（无 adapter 字段） | `adapter_id` | **新增字段**：adapter 归属由 `sdk_id` 推导后显式写入 |
| `RoSdkEntry.enabled` | `flags` bit0 | **位化**：0/1 → bit0 |
| `RoSdkEntry`（无 flags 字段） | `flags` | `flags` 除 bit0 外其余位 reserved |
| `RoSdkEntry.deps_mask` | `deps_mask` | **直接对应** |
| `RoPlan`（无 on_deny / on_revoke / budgets） | `on_deny` / `on_revoke` / `budget_*` | **物理段比逻辑结构多 6 个 u32** |
| entries 数组 | entries 数组 | **顺序由 `(priority, sdk_id)` 改为拓扑序** |

> ⚠️ **不要按 C 结构体逐字段对齐来写编解码器**——那正是本文件明令禁止的。
> **逻辑 ≠ 物理**，这是最重要的一句话。

---

## 6. 确定性要求（CI 有回归测试锁定）

| 要求 | 反例（禁止） |
|---|---|
| 输出与输入路径无关 | 把绝对路径写进 plan |
| 输出与机器无关 | 写入 hostname、CPU 架构、CI runner ID |
| 输出与时间无关 | 写入构建时间戳、git commit hash（→ 放**外部** manifest，不进 plan） |
| key 顺序固定 | 用 YAML 解析器的原始顺序 |
| 浮点一律禁止 | 全部用整数毫秒 / 字节 |
| 稳定排序 | 拓扑序；同层内 `(priority, sdk_id)` |
| 无随机 ID | `plan_id` 由 `static_hash` 派生（uuidv5），不是随机生成 |

### 6.1 规范化 8 规则（`ro-build` 的 canonical 步骤）

| # | 规则 | 反例（会导致不确定性） |
|---|---|---|
| 1 | `sdks` 按**拓扑序**排列；**同一拓扑层内**按 `(priority, sdk_id)` 升序稳定排序 | 用 HashMap 遍历顺序输出 |
| 2 | 全部枚举映射为固定数值 | 输出枚举名字符串 |
| 3 | 全部字符串字段转数值 ID | 输出 adapter 名字符串 |
| 4 | 未显式给出的字段填**规范默认值** | 区分"未设置"与"设为默认值" |
| 5 | 布尔统一为 0/1 | 输出 `true` / `false` 文本 |
| 6 | 不输出注释、空白、键顺序 | 保留原 YAML 的键序 |
| 7 | 不输出任何路径、时间戳、机器信息、随机值 | 把 `extends` 的相对路径写进去 |
| 8 | 数值一律十进制整数，禁止浮点 | 浮点格式化差异 |

### 6.2 变体测试 V1–V8

| 变体 | 变更 | 期望 |
|---|---|---|
| V1 | 增删注释 | sha256 **相同** |
| V2 | 改缩进（2 空格 → 4 空格） | sha256 **相同** |
| V3 | 调换同级键顺序 | sha256 **相同** |
| V4 | 显式写出所有默认值 | sha256 **相同** |
| V5 | `sdks` 数组顺序打乱 | sha256 **相同**（拓扑排序会重排） |
| V6 | `extends` 改用绝对路径 vs 相对路径 | sha256 **相同**（路径不落盘） |
| V7 | 在不同机器 / 不同时间 / 不同 TZ 构建 | sha256 **相同** |
| V8 | 单个字段改动（如 priority 10→11） | sha256 **必须不同** |

> **V8 是反向对照**——防止"规范化过头，把所有输入都映射成同一份输出"的假确定性。

### 6.3 跨平台硬指标

> 客户在 **Windows runner** 与 **macOS runner** 上对**同一份 YAML** build 出的 `plan.bin`，
> **sha256 必须完全相同**。
>
> 这条过了，确定性设计才算真正闭环；这条挂了，Android 与 iOS 会跑在不同配置上，且 CI 缓存互相污染。

---

## 7. 版本兼容规则

| 版本号 | 含义 | 何时递增 | 端上行为 |
|---|---|---|---|
| `format_version` | **plan.bin 物理格式** | 字段增删、段布局变化 | 不匹配 → 拒绝整个 plan → fail-safe 降级 |
| `core_abi_version` | **Core 逻辑契约**（事件枚举、状态语义、entry 字段含义） | 加事件 / 改字段语义 / 改触发时机 | 不匹配 → 拒绝整个 plan → fail-safe 降级 |

- 两者**独立递增**，不要求同步
- 端上遇到未知版本 → **绝不猜测、绝不部分加载**，一律走 fail-safe 降级路径

### 7.1 2026-11-05：加取值域上界，**为什么两个版本号都不动**

本轮给毫秒类字段补了上界（§3.3.1）、给 `priority` 补了端上判定（§3.3.2）。
按上表看，「改字段语义」似乎该升 `core_abi_version` —— **但这里不升**，理由如下：

| 判据 | 结论 |
|---|---|
| 字段有没有增删、段布局有没有变 | **没有** → `format_version` 保持 **1** |
| `core_abi_version` 管的是「事件枚举 / 状态语义 / entry 字段含义」 | 毫秒字段的**含义**（一个时长）**没变**；变的是**取值域**，而取值域的补齐是**把「已写下的约束」落到端上**（`priority`）或**消掉一个跨端读数差**（毫秒字段） |
| 受影响的字节在野外存不存在 | `priority > 999` 的字节**本来就违反 §3.2**（写它的地方是 bug）；毫秒字段 ≥ 2^31 的字节**本来就已被 Kotlin 端读成负数**（即**本来就是坏的**） |
| 升 `core_abi_version` 的代价 | 端上一旦只认新版本，**服务端在发的旧 plan.bin 全部被拒** → 所有客户端**降级为「全部手动初始化」**，直到服务端重发。代价与「修一个畸形输入的判定」**完全不成比例** |

→ **两个版本号都不动**。这是一次**取值域的补齐**，不是线格式的变更；
但它**改了端上行为**（原先照常加载的畸形输入现在整份拒绝），
所以它**必须**同步改三端 + 冻结向量 + 三方对账 —— 一项都不能少。

> ⚠️ **「不升版本号」不等于「不用改三端」** ——
> 取值域一变，端上行为就变，而端上行为是**跨端一致性问题**，
> 不是「某端自己决定的事」。
