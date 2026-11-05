# RO Core ABI v3（`core_abi_version = 3`）

> **本文件是 Kotlin / Swift / TypeScript 三端 Core 之间的唯一行为契约。**
> 任何影响调度行为的改动，必须同时更新 `golden/core/` 并让三端输出**逐字节一致**。
> 逻辑布局与字段语义见主计划 §2.1.1；**物理编码**（plan.bin）见 [`plan-layout.md`](plan-layout.md)。
>
> **版本沿革**：`v2` 曾是未发布草稿值（仅 `requires: login` 扩展）。**`v3` 是定稿值**——
> 因为「被依赖方被跳过 → 依赖方连带跳过」这条语义需要一个跨事件传递的 `skipped_mask`，
> 而 v2 的 `RoState` 装不下它。本项目尚未发布，因此**一次性定到 3**。
>
> **v3 的补充条款（不升版本）**：§5.2.2（宿主否决初始化时**位图怎么记**）、
> §5.3.1（等待登录态超时的**宿主义务**）与
> §5.6（**熔断阈值**）是后补的三条**宿主层**条款——
> 它们**不改枚举取值、不改 `RoState`、不改调度算法**，因此按 §7 **不升 `core_abi_version`**。
>
> ⚠️ **`core_abi_version` 与 C ABI 的 `RO_CORE_ABI_VERSION` 是两个版本号**：
> 本文件的 `core_abi_version`（= 3）管 **plan.bin 的逻辑契约**
> （**写在 plan.bin 的头里**）；`RO_CORE_ABI_VERSION`（= 5）管 **C 函数签名**
> （见 [`c-abi.md`](c-abi.md)）。两者 **各自独立演进** ——
> 给 C ABI 加一个只读 getter **不需要** 升本文件的版本，
> **冻结向量一个字都不动**。门禁已把两者 **拆成两条独立断言**
> （`tools/selftest_c_abi.py` 的 M11 / M12 两条用例盯着这件事）。

---

## 1. 设计约束（不可协商）

| 约束 | 含义 |
|---|---|
| **纯函数** | 相同 `(plan, event, now_ms, state)` → 相同输出序列。Core 内部**不持有任何状态** |
| **零 I/O** | 不读文件、不发网络、不打日志 |
| **零线程** | 不起线程、不用调度器 |
| **零分配** | 不 `new` / 不 `malloc` / 不装箱。**输出写入调用方提供的缓冲区** |
| **零时钟** | 不读系统时钟。`now_ms` 由调用方传入 |
| **不修改入参** | `state` 只读 |
| **不崩溃** | 任何非法输入 → 返回空动作集 + 错误码，**绝不 throw / 绝不 panic** |
| **幂等** | 相同 `state.executed_mask` 下不会重复产出同一 SDK 的 `init_sdk` |

> **为什么拓扑排序不在 Core 里做**：拓扑排序需要分配内存（队列 + 邻接表），会破坏「零分配」。
> 因此**构建期**（`ro-build`）把拓扑序固化进 `plan.bin` 的 entries 顺序，Core 只需线性扫描。

---

## 2. 数据结构（逻辑布局）

三端必须用**等价**结构（Kotlin data class / Swift struct / TS interface）。
**字段语义一致即可，物理内存布局不要求一致**——plan.bin 的物理编码见 `plan-layout.md`。

```c
// ── 跨端统一的 ABI（Kotlin / Swift / TS 全部对齐此结构）────────────
typedef struct {
    uint32_t sdk_id;              // 预定义枚举，对应 adapter
    uint32_t priority;
    uint32_t trigger;             // 0=consent 1=firstFrame 2=idle 3=manual
    uint32_t requires_consent;    // 0/1
    uint32_t requires_login;      // 0/1
    uint32_t on_main_thread;      // 0/1
    uint32_t timeout_ms;          // 单次 init 超时
    uint32_t condition_timeout_ms;// 条件等待超时（0=不等待）
    uint32_t on_condition_timeout;// 0=skip 1=init_anyway（consent 条件禁用）
    uint32_t deps_mask;           // 依赖的其它 sdk_id 位图（bit N = sdk_id N）
    uint32_t enabled;             // 0/1（物理编码为 flags bit0）
} RoSdkEntry;

typedef struct {
    RoSdkEntry entries[32];       // sdk_id ∈ [0,31]
    uint32_t   entry_count;
    uint32_t   consent_mode;      // 0=att 1=cmp 2=manual
    uint32_t   consent_timeout_ms;
    uint32_t   on_timeout_deny;   // 1=超时按拒绝处理（安全默认，不可配置）
    uint32_t   init_budget_ms;
} RoPlan;

// ── 运行期状态：由宿主持有，Core 不持有 ───────────────────────────
typedef struct {
    uint32_t consent_state;   // 0=unknown 1=granted 2=denied
    uint32_t login_state;     // 0=unknown 1=logged_in 2=logged_out
    uint64_t executed_mask;   // 已执行过的 sdk_id 位图（去重）
    uint64_t skipped_mask;    // 已被跳过的 sdk_id 位图   ← v3 新增
    uint32_t triggered_mask;  // 已到达的 trigger 位图    ← v3 新增
                                //   bit0=consent bit1=firstFrame bit2=idle bit3=manual
    uint32_t reserved;
} RoState;

typedef struct {
    uint32_t action;           // 0=none 1=init_sdk 2=skip_sdk 3=report
    uint32_t sdk_id;
    uint32_t reason;           // 见 §4 原因码
    uint32_t reserved;
} RoAction;
```

> **`sdk_id ∈ [0,31]` 是硬约束**：`deps_mask` / `requires_mask` 都是位掩码。
> 枚举表（`spec/sdk-enum.json`）的 `max_sdk_id = 31`。超出需升 `format_version` 并把掩码扩宽为 u64。

---

## 3. 唯一入口

```c
RoAction* ro_on_event(const RoPlan* plan,
                      uint32_t event,       // 见 §5 事件枚举
                      uint32_t now_ms,
                      const RoState* state, // 显式状态，由宿主传入
                      uint32_t* out_count);
```

- **返回的缓冲区由调用方提供**（宿主执行层持有），Core **不分配**。
- `out_count` 必须被写入（即使是 0）。
- `plan == nullptr` 或 `state == nullptr` → 返回 `nullptr` 且 `*out_count = 0`（不崩溃）。
- `entry_count > 32` → 同上（非法输入）。
- 输出的 actions **按 entries 数组顺序**（即拓扑序）排列，**同一数组内不再重排**。

---

## 4. 枚举（数值即 ABI，不得改动既有值）

### 4.1 事件 `event`

| 值 | 名称 | 含义 |
|---|---|---|
| 0 | `EVENT_CONSENT_CHANGED` | 同意状态变化（`state.consent_state` 已更新） |
| 1 | `EVENT_FIRST_FRAME` | 首帧渲染完成 |
| 2 | `EVENT_IDLE` | 主机空闲 |
| 3 | `EVENT_MANUAL` | 业务手动触发 |
| 4 | `EVENT_LOGIN_CHANGED` | 登录态变化（`state.login_state` 已更新） |

### 4.2 动作 `action`

| 值 | 名称 | 含义 |
|---|---|---|
| 0 | `ACTION_NONE` | 无动作 |
| 1 | `ACTION_INIT_SDK` | 请宿主初始化该 SDK |
| 2 | `ACTION_SKIP_SDK` | 决定不初始化该 SDK |
| 3 | `ACTION_REPORT` | 上报一条编排元数据 |

### 4.3 原因码 `reason`

> 与遥测规范的 `reason` 枚举（`spec/telemetry-spec.md`）**一一对应**——
> Core 产出的 reason 直接进入 `ro.sdk.init.skipped` / `ro.sdk.init.end` 事件。

| 值 | 名称 | 何时产生 |
|---|---|---|
| 0 | `REASON_NONE` | 无具体原因（`ACTION_INIT_SDK` 且 trigger 命中时用触发原因代替） |
| 1 | `REASON_CONSENT_DENIED` | 用户明确拒绝同意 |
| 2 | `REASON_CONSENT_UNKNOWN` | 同意状态未知或超时（安全默认按拒绝处理） |
| 3 | `REASON_LOGIN_PENDING` | 等待登录态 |
| 4 | `REASON_BUDGET` | 预算耗尽 |
| 5 | `REASON_CIRCUIT_OPEN` | 该 SDK 已被熔断 |
| 6 | `REASON_DISABLED` | 该 SDK 被禁用（`enabled: false`） |
| 7 | `REASON_DEPEND_BLOCKED` | **被依赖方被跳过 → 连带跳过**（v2.7 新增） |
| 8 | `REASON_TRIGGER_CONSENT` | 因 `trigger: consent` 触发 |
| 9 | `REASON_TRIGGER_FIRST_FRAME` | 因 `trigger: firstFrame` 触发 |
| 10 | `REASON_TRIGGER_IDLE` | 因 `trigger: idle` 触发 |
| 11 | `REASON_TRIGGER_MANUAL` | 因 `trigger: manual` 触发 |

### 4.4 同意模式 `consent_mode`

| 值 | 名称 |
|---|---|
| 0 | `att` |
| 1 | `cmp` |
| 2 | `manual` |

### 4.5 条件超时策略 `on_condition_timeout`

| 值 | 名称 |
|---|---|
| 0 | `skip` |
| 1 | `init_anyway`（**`requires` 含 `consent` 时禁止使用**） |

---

## 5. 调度语义（**唯一权威**）

### 5.0 三条必须先讲清的语义

| 语义 | 结论 | 理由 |
|---|---|---|
| **`trigger` 是"闩锁条件"，不是"瞬时事件匹配"** | trigger 一旦到达就**永久置位**（记在 `state.triggered_mask`），此后每次事件都重新评估 | 「首帧后 + 登录后才初始化」是主用例：若登录发生在首帧之后 5 秒，瞬时匹配会导致该 SDK **永远不初始化** |
| **`triggered_mask` 由宿主维护** | 宿主收到事件 E 时把 `bit(E)` 置入 `state.triggered_mask` 再调 Core | Core 的入参 `state` 是**只读**的；且只有宿主知道"首帧已渲染""进入 idle" |
| **一次调用内的依赖满足用局部掩码** | 本次遍历中已产出 `ACTION_INIT_SDK` 的 SDK，**视为已满足依赖** | 否则"同一事件里 init 的被依赖方"要等到下一个事件才放行依赖方，行为反直觉 |

> **`triggered_mask` 位定义**：`bit0=consent` `bit1=firstFrame` `bit2=idle` `bit3=manual`
> —— 与 `trigger` 枚举**同序**：`trigger` 值 0/1/2/3 → `triggered_mask` 的 bit0/1/2/3。

### 5.1 主算法

```
on_event(plan, event, now_ms, state):
  local_exec   = state.executed_mask     // 本次调用内已"完成"的位
  local_skip   = state.skipped_mask      // 本次调用内已"跳过"的位

  按 entries 数组顺序（即拓扑序）遍历每个 entry：
    a. entry.enabled == 0
         → 不产出动作（既不 init 也不 skip）
    b. (local_exec | state.executed_mask) 含 sdk_id
         → 不产出动作（幂等：已 init 过，不再 init）
    b2. (local_skip | state.skipped_mask) 含 sdk_id
         → 不产出动作（幂等：已跳过过，不再重复上报 skip）
    c. 状态依赖未满足？
         - requires_consent 且 consent_state != granted:
             → ACTION_SKIP_SDK
               reason = (consent_state == denied) ? consent_denied(1) : consent_unknown(2)
               并置 local_skip |= bit(sdk_id)
               ★ 不再检查 trigger（合规优先）
         - requires_login 且 login_state != logged_in:
             → 保持 pending（**不产出动作**）
               ├ login_state == unknown(0)：还在等，继续等
               ├ login_state == logged_out(2)：宿主已给出「等不到了」的信号
               │    ├ on_condition_timeout == init_anyway → ACTION_INIT_SDK
               │    │    reason = 按其 trigger 取 REASON_TRIGGER_*(8..11)
               │    │    ★ 跳过 trigger 检查（第 e 步）
               │    │    并置 local_exec |= bit(sdk_id)
               │    └ on_condition_timeout == skip → 仍然 pending（**不产出 skip**）
               └ 理由：登出 ≠ 永久拒绝。用户可能稍后再登录，
                 若此时产出 skip，该 SDK 就永远不会被初始化了。
    d. 顺序依赖未满足？（deps_mask != 0）
         - (local_exec | state.executed_mask) & deps_mask != deps_mask
             且 (local_skip | state.skipped_mask) & deps_mask == 0
             → 保持 pending（**不产出动作**）：被依赖方尚未执行
         - (local_skip | state.skipped_mask) & deps_mask != 0
             → ACTION_SKIP_SDK，reason = depend_blocked(7)
               并置 local_skip |= bit(sdk_id)
    e. trigger 未到达？
         - state.triggered_mask 未含 bit(entry.trigger)
             → 保持 pending（**不产出动作**）
    f. 以上都满足
         → ACTION_INIT_SDK
           reason = REASON_TRIGGER_CONSENT(8) / _FIRST_FRAME(9) / _IDLE(10) / _MANUAL(11)
           并置 local_exec |= bit(sdk_id)

  返回动作序列（顺序 = entries 数组顺序）
```

### 5.2 宿主必须做的事（**Core 不做，宿主做**）

| 宿主动作 | 时机 |
|---|---|
| 把 `bit(event)` 置入 `state.triggered_mask` | **调用 Core 之前** |
| 收到 `ACTION_SKIP_SDK` 后，把 `bit(sdk_id)` 置入 `state.skipped_mask` | 收到动作之后、下次调用之前 |
| 收到 `ACTION_INIT_SDK` 后，把 `bit(sdk_id)` 置入 `state.executed_mask` | 收到动作之后、下次调用之前 |
| 收到 `ACTION_INIT_SDK` 后，若宿主**否决**了这次初始化（**适配器根本没有被调用**：禁用闸门命中 / 熔断打开 / 预算耗尽 / 适配器未注册），则把 `bit(sdk_id)` **从 `state.executed_mask` 撤回**，并置入 `state.skipped_mask` | 收到动作之后、**执行之后**（详见 §5.2.2） |
| 同意状态从「不可初始化」迁移到 `granted` 时，**清空整个 `state.skipped_mask`** | 调用 Core **之前**，且只在这次迁移发生的那一次 |
| **周期性调用登录态协调器的 `tick()`** | 见 **§5.3.1** —— 这是「等待登录态超时」**唯一**的探测手段；不调用就永远不会超时 |
| **周期性调用编排器的 `tick()`**（同意等待超时） | 见 [`gate-semantics.md`](gate-semantics.md) **§5.5** —— 「等待同意表态超时」的探测手段；不调用就永远发现不了超时。⚠️ 与登录超时不同：**同意超时只影响可观测性**（多一条 `ro.consent.state`），**不改变任何 SDK 的动作** |
| 捕获到崩溃信号时，把这次崩溃记进崩溃熔断器 | 见 **§5.6** —— native 崩溃**必须在信号处理器里**记账（进程要死） |

> **为什么 `skipped_mask` 必须外置**：「被依赖方被跳过 → 依赖方连带跳过」是**跨事件**的语义
> （依赖方在事件 A 被评估时，依赖方可能要到事件 B 才知道它被跳过了）。
> Core 内部无状态，因此这个事实必须由宿主持有并传回。
>
> **替代方案（已否决）**：用 `executed_mask` 的补集推断"被跳过"——**行不通**：
> 被依赖方可能仍在 pending（尚未执行），此时依赖方必须**等**，而不是**跳过**。
> 二者无法用同一个位图区分。

#### 5.2.1 门闩回升：**同意后必须重新可初始化**

`skipped_mask` 是**幂等**的（第 b2 步：已跳过的 SDK 不再产出任何动作）。
若不处理，**「用户先拒绝 → 后同意」会导致该 SDK 在本会话内永远不被初始化**——
这与「用户在设置中改选后**热生效（无需重启）**」直接冲突。

因此：**同意状态迁移到 `granted` 时，宿主必须清空整个 `skipped_mask`，然后重新评估。**

| 步骤 | 动作 |
|---|---|
| 1 | 收到同意事件，`state.consent_state = granted` |
| 2 | `state.triggered_mask` 置 bit0（`consent` trigger 闩锁） |
| 3 | **`state.skipped_mask = 0`（全部 32 位清零）** |
| 4 | 调用 Core 重新评估 |

**为什么是「清空整个」而不是「精确清除同意相关的位」**：
`skipped_mask` 里可能有**四类**位——**同意门闩直接跳过**（reason 1/2）、
**连带跳过**（reason 7 `depend_blocked`）、**宿主否决**（§5.2.2：预算耗尽 /
熔断打开 / 禁用闸门命中 / 适配器未注册）。
前两类在同意回升后**必然**失效；第三类**多半**不变（预算与熔断状态不会因为
用户改了同意而恢复），但清掉它也**无害**——宿主会**再否决一次**，结果与原来一样。
`enabled: false` 的 SDK **根本不产生 skip 动作**（第 a 步），不会在掩码里留下位。
所以「清空整个」与「精确清除」等价，但**不会漏**，也不需要宿主追踪
「每个位当初是因为什么被跳过的」——那是 Core 不产出的信息（§5.4）。

**幂等性不受影响**：`executed_mask` 不变，已初始化过的 SDK 仍不会二次初始化，
「同一会话内同一 SDK 至多初始化一次」保持成立。

> 完整语义（四态 × 默认策略 × 降级动作）见
> [`gate-semantics.md`](gate-semantics.md) §6。

#### 5.2.2 宿主否决初始化：**位图必须记成「跳过」，不是「执行」**

`ACTION_INIT_SDK` 是 Core 的**决定**，不是**结果**。宿主拿到它之后还要过一关：
禁用闸门 → 熔断 → 预算 → 找适配器。**其中任何一关没过，适配器的 `init` 根本不会被调用** ——
这次初始化**没有发生**。

| 情形 | 适配器被调用了吗 | `executed_mask` | `skipped_mask` |
|---|---|---|---|
| 初始化成功 | ✅ | 置位 | 不动 |
| 超时（调用了，等不起） | ✅ | **置位** | 不动 |
| 抛异常（调用了，炸了） | ✅ | **置位** | 不动 |
| 适配器未注册（压根没有实现） | ❌ | **撤回** | **置位** |
| 预算耗尽 | ❌ | **撤回** | **置位** |
| 熔断打开 | ❌ | **撤回** | **置位** |
| 禁用闸门命中 | ❌ | **撤回** | **置位** |

**判据只有一条：适配器的 `init` 有没有被真的调用。**
调用过（哪怕超时 / 抛异常）⇒ 记「已执行」；
**没被调用 ⇒ 记「已跳过」**。

**为什么不能一律记「已执行」**：`skipped_mask` 不只是给客户看的报表，
它是 Core 的**调度输入** —— §5.1 第 d 步拿它判「被依赖方被跳过 → 依赖方连带跳过」。
记错的后果不是报表难看，而是**调度行为反了**：

| 记成 | Core 第 d 步看到 | 后果 |
|---|---|---|
| `executed_mask` | 「被依赖方已就绪」 | **依赖方照常初始化** —— 于是一个**根本没初始化起来**的 SDK 的下游被拉起来了 |
| `skipped_mask` | 「被依赖方被跳过」 | 依赖方拿到 `ACTION_SKIP_SDK(reason = depend_blocked(7))` → **不初始化**，与事实一致 |

> 冻结向量 `v035_budget_exhausted_by_host` 已经把这个口径写死：
> 「宿主耗尽预算并把 sdk 0 标记为 skipped → sdk 0 无动作，
> 其依赖方 sdk 1 被 `depend_blocked(7)` 连带跳过」。
> 三端 Core 早已按这个口径实现 —— **是宿主没有按它回写位图**。本节补上这条宿主义务。

**为什么超时 / 抛异常仍记「已执行」**：那两种情况下适配器**确实被调用了**，
这个 SDK 的初始化机会**已经用掉了**（§1 的幂等约束：同一会话内同一 SDK 至多初始化一次）。
若把它记成「跳过」，同意回升清空 `skipped_mask` 后它会被**再初始化一次** ——
而它的 `init` 已经跑过了。

**执行顺序（重入安全）**：宿主**先**置 `executed_mask`、**再**执行适配器，
执行完才知道成没成；否决了再**撤回**并改记 `skipped_mask`。
之所以要「先置后撤」而不是「执行完再置」，是因为适配器的 `init` 里可能
**同步再触发事件** —— 此时 `executed_mask` 里已经有这一位，
Core 不会重复产出同一个 SDK 的 `init`（§5.1 第 b 步）。

> **撤回不会造成重复初始化**：撤回后这一位落在 `skipped_mask` 里，
> 而 §5.1 第 b2 步对 `skipped_mask` 同样幂等 → 后续事件**不会**再产出这个 SDK 的 `init`。

### 5.3 `on_condition_timeout` 的处理

- `requires` 含 `consent` → **只能是 `skip`**（schema 校验锁定）。同意未满足 → `ACTION_SKIP_SDK`，
  reason = `consent_denied(1)` / `consent_unknown(2)`。**同意条件不存在「超时降级」**——
  同意永远是硬门闩，超时按拒绝处理。
- 仅 `requires: [login]` 且策略为 `init_anyway` → **跳过 trigger 检查**（第 e 步），
  直接产出 `ACTION_INIT_SDK`，reason = 按其 `trigger` 取对应的 `REASON_TRIGGER_*(8..11)`。
- 仅 `requires: [login]` 且策略为 `skip` → **保持 pending**（不产出任何动作）。
  登出**不是**永久拒绝：用户可能稍后再登录，此时产出 skip 会让该 SDK 永远不被初始化。
- 超时计时由**宿主**负责（Core 不读时钟）。宿主在调用前判断是否已超时，
  并用**修改后的 `state`** 表达——唯一的超时信号是 **`login_state = logged_out(2)`**。
  宿主判断「条件超时」与「用户登出」用的是同一个字段，这是 v1 的简化：
  区别只体现在 `on_condition_timeout` 的策略上。

> ⚠️ **v1 的一处已知简化**：宿主无法区分「用户登出」与「等待超时」——两者都是
> `login_state = logged_out`。在 `init_anyway` 策略下，这意味着**用户登出也会触发初始化**。
> 这与该策略的语义一致（「即使登录永远不发生也初始化」），因此可以接受；
> 但若将来需要区分，必须给 `RoState` 加字段并升 `core_abi_version`。

#### 5.3.1 等待登录态超时：**宿主必须周期性调用 `tick()`**（宿主义务）

§5.3 说「超时计时由宿主负责」，但**没说宿主怎么知道超时了**。答案是：**宿主自己定期去看**。

| 事项 | 结论 |
|---|---|
| 谁计时 | **宿主**（Core 不读时钟，见 §1）。 |
| 谁发现超时 | **宿主**——只有宿主会周期性调 `tick()`。 |
| 不调会怎样 | **永远不会超时**。`login_state` 永远停在 `unknown(0)`，`on_condition_timeout = init_anyway` 的降级**永远不触发**。 |
| 调得勤会怎样 | 无害（幂等）——没到时间就是空转。 |
| 建议周期 | **≤ 1 秒**，或与宿主既有的心跳 / 空闲回调合并成同一个 tick。 |
| 什么时候**不**需要调 | `conditionTimeoutMs = 0`（**schema 默认值**，见 `orchestrator.schema.json`）→ **不计时**，此时 `tick()` 是空转。 |

**为什么这条必须写进规范**：`init_anyway` 这条策略**唯一的触发路径**是
「宿主把 `login_state` 改成 `logged_out(2)`」——而**只有超时检查会这么做**。
登录态**推送**路径只在业务侧真的报了登录态时才走；
「用户一直没登录」这件事**没有任何推送**，只能靠 `tick()` 轮询发现。

**等待起点**：从宿主**第一次观察到「处于等待登录态」**的时刻起算 ——
即第一次 `onLoginChanged(unknown)` 或第一次 `tick()`，**取先到者**。
重复上报 `unknown` **不得**重置起点（否则「一直报 unknown」会让超时永远不到）。

> **端上已有实现**：`RoLoginCoordinator.tick()`
> （Kotlin `com.ro.core.login` / Swift `RoLogin`）。两端语义一致：
> `tick()` 只做「检查是否超时」；超时则把状态转成 `logged_out`、通知下游、
> 并为每个 `requires: [login]` 的 SDK 上报一条 `ro.sdk.init.skipped(reason = login_pending)`
> ——**非终局**的诊断事件（见遥测规范 §2.2.1）。
>
> **登录超时计时的宿主义务此前只写在 `docs/client-profiles.md` 的失败模式表里，
> 规范层没有条款**——客户按规范接入就会漏掉它。本节补上这条宿主义务。

### 5.4 Core **不会**产出的 reason

以下 reason 码**不由 Core 产出**，它们属于宿主执行层：

| reason | 归属 | 说明 |
|---|---|---|
| `login_pending(3)` | 宿主 | Core 对「等登录」只保持 pending，不产出动作 |
| `budget(4)` | 宿主（T4.1 预算执行器） | 预算判定在宿主，不在 Core |
| `circuit_open(5)` | 宿主（T4.3 Health Guard） | 熔断状态在宿主持久化，不在 plan 里 |
| `disabled(6)` | 宿主 | **Core 对 `enabled: false` 的 entry 不产出任何动作**（§5.1 第 a 步：连 skip 都没有），因此 Core **永远不可能**产出这个 reason。它由宿主在**枚举计划**时上报——被禁用的 SDK 不会初始化，需要一条事件说明「它是被关掉的，不是跑失败的」 |

> **`disabled(6)` 为什么必须存在**：遥测要能区分「这个 SDK 被配置关掉了」与
> 「这个 SDK 初始化失败了」。没有它，被禁用的 SDK 在报告里**完全消失**，
> 客户会误以为「这个 SDK 根本不存在」。
>
> **为什么 Core 不产出它**：Core 是纯函数，只在**被调用时**评估，
> 而 `enabled: false` 的 entry 在评估中被直接跳过——没有事件就没有产出点。
> 把「枚举计划里哪些 entry 被禁用」交给宿主，与 `budget(4)` / `circuit_open(5)`
> 属于同一类职责划分。

> **`login_pending(3)` 的语义（终局性）**：它是**宿主**在**停止等待登录态**时产出的
> **诊断性** reason，**不**表示「该 SDK 被决定不初始化」。
> Core 对「等登录」只保持 **pending**（§5.1 第 c 步 / §5.3）——登出 ≠ 永久拒绝，
> 用户可能稍后再登录。因此遥测侧 `ro.sdk.init.skipped(reason = login_pending)`
> 是**非终局**事件：同一会话内该 SDK 之后**仍可能**出现
> `ro.sdk.init.begin` / `ro.sdk.init.end`。详见遥测规范 §2.2.1。

同理，`ACTION_REPORT(3)` 也不由 Core 产出——Core 只产出 `init` 与 `skip`。
**Core 的输出只有两种：初始化，或跳过。**

### 5.5 `executed_mask` / `skipped_mask` 的位数

`sdk_id ∈ [0,31]` → 两个掩码各需 32 位即可，**实现可用 u32 或 u64**（高位必须为 0）。
`RoState` 用 u64 是为了给未来扩展留空间；**实现必须忽略高位**。

### 5.6 熔断阈值（宿主执行层 · **两个阈值，都写死**）

§5.4 把 `circuit_open(5)` 归给宿主（Health Guard），但**没写阈值**。
没有阈值，「熔断」就既不可实现、也不可验证——下一个人会自己挑一个数字，
而「挑一个数字」正是本项目反复吃过亏的地方（见 §5.1 的 reason 码恒等映射）。

本节把**两个独立的阈值**写死。它们**都是 3**，但**管的不是一回事**。

| # | 阈值 | 归属组件 | 管什么 | 常量 |
|---|---|---|---|---|
| T-1 | **连续失败阈值 = 3** | Health Guard | **可捕获异常**（init 抛异常 / 返回失败，**进程存活**）连续失败 3 次 → **熔断打开** | `HealthGuard.DEFAULT_FAILURE_THRESHOLD` / `HealthGuard.defaultFailureThreshold` |
| T-2 | **永久熔断阈值 = 3** | 崩溃熔断器 | 同一 SDK **连续崩溃 3 次** → **永久熔断** + 告警（只能由客户手动复位） | `CrashCircuitBreaker.DEFAULT_PERMANENT_THRESHOLD` / `CrashCircuitBreaker.defaultPermanentThreshold` |

#### 5.6.1 native 崩溃：**第 1 次即禁用**，不等阈值

崩溃熔断器对 native 崩溃的处理比 T-1/T-2 更早一步：

| 崩溃类型 | 第 1 次 | 连续第 3 次 |
|---|---|---|
| **可捕获异常**（`fault_domain = java` / `objc`，进程存活） | 记一次失败（由 Health Guard 计数） | 连续失败 ≥ 3 → **熔断打开**（T-1） |
| **native 崩溃**（`fault_domain = native`，**进程直接死**） | **立刻**写「下次启动禁用」+ 上报 `ro.sdk.circuit.open` + 告警 | 连续崩溃 ≥ 3 → **永久熔断** + 告警（T-2） |

**为什么 native 崩溃不能「等 3 次」**：
「连续 3 次才熔断」这条规则的前提是**进程还活着**——
可捕获异常下，第 2 次、第 3 次失败都发生在同一个活着的进程里，计数才能累加。

**native 崩溃下进程直接死**：没有「第 2 次」发生在同一个进程里，
而「第 1 次」本身就意味着**一次冷启动的损失**——用户看到的是**闪退**，
不是「SDK 初始化失败」。所以 native 崩溃**不等阈值**：
**第 1 次就写「下次启动禁用」**，让用户**下一次启动时游戏能正常进入**，
而不是每次启动都闪退。

#### 5.6.2 「下次启动禁用」与「永久熔断」**不矛盾**

| 机制 | 拦得住什么 | 拦不住什么 |
|---|---|---|
| **下次启动禁用**（native 崩溃第 1 次即生效） | **正常路径**的崩溃——不 init 它，它就不会崩 | SDK 在**静态初始化 / 动态库加载**阶段就炸（那时它根本没进 init 流程，禁用拦不住） |
| **永久熔断**（连续 ≥ 3，T-2） | 上面拦不住的那类——计数会一直涨到 3 | —— |

只有「拦不住」的那类崩溃才会让计数涨到 3 → 触发永久熔断 + 告警。
两者是**互补**的，不是重复。

#### 5.6.3 宿主义务

| 宿主动作 | 时机 |
|---|---|
| 在**任何 SDK init 之前**写「本次启动标记」 | 启动时；下次启动发现标记还在 → 说明上次是异常终止 |
| native 崩溃时，**当场**把崩溃现场写进设备本机 | **信号处理器里** —— native 崩溃时进程要死，**记账必须发生在那一刻**（机制见 §5.6.4） |
| **下次启动**消费崩溃现场并调用熔断器的 `recordCrash(...)` | **必须早于** `onLaunch()`（见 §5.6.4） |
| 某 SDK init 成功后调用 `onSuccess(sdk_id)` | init 返回成功之后（清零连续计数与「下次启动禁用」标记） |
| 永久熔断只能由**客户在设置页手动复位**解除 | —— |

#### 5.6.4 native 崩溃的记账时机：**当场落盘，下次启动回放**

native 崩溃时进程 **直接死**。而 `recordCrash(...)` 是 Kotlin 的调用 ——
**信号处理器里调不到 JVM**（调了就是二次崩溃）。

所以「记账必须发生在那一刻」这条宿主义务，在端上被拆成 **两步**：

| 时刻 | 谁做什么 | 落什么 |
|---|---|---|
| **崩溃瞬间**（信号处理器里） | native 层把崩溃现场 **原子写** 进设备本机 | 崩溃现场文件（`sdk_id` / 信号号 / 故障地址 / 回溯帧） |
| **下次启动**（任何 SDK init 之前） | 宿主消费现场 → `recordCrash(...)` → 再 `onLaunch()` | 熔断状态（`consecutive` / `pending_disable` / `stack_digest`） |

> **「当场」落的那份现场文件，就是这一次的「那一瞬间的记账」** ——
> 它是 durable 的（原子写），不是内存里的临时值。

**⚠️ 顺序是合同的一部分**：消费现场 + `recordCrash(...)` 必须 **早于** `onLaunch()`。

| 顺序 | 结果 |
|---|---|
| 先 `recordCrash`，后 `onLaunch` | ✅ 本次启动就禁用该 SDK —— 这正是 T-4.4 的目标 |
| 先 `onLaunch`，后 `recordCrash` | ❌ 禁用 **晚一个启动周期** —— 闪退会连着发生两次才被拦住 |

> 原因：`recordCrash` 写下的是「**下次启动禁用**」标记，
> 而 `onLaunch` 负责 **消费** 这个标记并让禁用 **在本轮生效**。
> 标记写晚了，消费就晚了。

> **端上实现**：`core/android-native/`（native 崩溃信号处理器）；
> **完整合同**：[`spec/crash-handler.md`](crash-handler.md)。

> **端上已有实现**：Kotlin `com.ro.core.govern.CrashCircuitBreaker` /
> Swift `RoGovern.CrashCircuitBreaker`，两端阈值常量都是 `3`，
> 状态机（`consecutive` / `permanent` / `pending_disable`）逐字段对齐。
>
> **遥测**：熔断打开时上报 `ro.sdk.circuit.open`（**P0，立即发送**，
> 必填 `sdk_id` / `consecutive_failures` / `fault_domain`，可选 `stack_digest`——
> **只允许摘要，不允许原始堆栈**，见遥测规范 §7.2）。

---

## 6. 跨端一致性要求

| 要求 | 判定 |
|---|---|
| 同一组 `golden/core/` 输入 | Kotlin / Swift / TS 输出**逐字节相同** |
| 输出比较粒度 | 每个 action 的 `(action, sdk_id, reason)` 三元组序列 |
| 新增行为 | 必须同时新增 golden 用例；**禁止只改实现不改向量** |
| 三端不一致 | CI 立即失败并列出差异位置 |

---

## 7. 变更规则

| 变更 | 允许 | `core_abi_version` |
|---|---|---|
| 新增事件类型 | ✅ | +1 |
| 新增 reason 码 | ✅（只能追加到末尾） | +1 |
| 改变既有枚举值含义 | ❌ | — |
| 改变调度语义 | ❌ | — |
| 新增 `RoState` 字段 | ✅（追加到末尾） | +1 |
| **新增宿主义务 / 澄清既有宿主导则**（不改枚举 / `RoState` / 调度算法） | ✅ | **不变** |
| 改变字段顺序 / 宽度 | ❌ | — |
| 改变动作产出顺序 | ❌ | — |
