# `golden/core/` — 跨端行为契约向量

> **本目录是 Kotlin / Swift / TypeScript 三份 Core 实现之间的唯一行为契约。**
> 三端必须跑同一份 `vectors.json`，输出**逐字节相同**。CI 有一致性 job（`scripts/check-golden.sh`）。

## 格式

`vectors.json` 是一个数组，每个元素是一个**向量**（vector）。

<!-- 真源块：这四行是「当前规模」的唯一出处。
     别的文档要讲规模 → 引用本块，不要自己复述数字（复述 = 多一份真源 = 迟早漂）。
     三行都由 `tools/gen_core_vectors.py --check` 逐个核对，写错一个数字当场报红。 -->
> **当前规模**：41 个向量 / 101 条用例
> **闩锁冲突**：3 条用例
> **故意非法向量**：4 个向量

（T1.4 要求用例数 ≥60；实际条数由 `--check` 的契约自检把关，**下限只写在生成器一处**。）
本文件由 `ro/tools/gen_core_vectors.py` 生成——该脚本内含一份**参考实现**，
并用它**反向校验**已冻结的用例，因此行为与向量不会漂移。

> ⚠️ **「参考实现 ↔ 冻结向量」的一致性此前从来没有被任何 CI 检查过** ——
> 于是「改了参考实现却没改向量」这类漂移会**静默**通过（三端仍然彼此一致 →
> 门禁全绿 → 但契约已经和规范脱节）。
> 现在 `scripts/check-golden.sh` 的 **⓪ 层**闭合它，同时闭合：
>
> - **契约自检**：用例数 ≥ 100；**Core 可产出的 action / reason 闭集**
>   （见下）；四类边界（空 plan / 非法 plan / 环依赖 / 预算溢出）覆盖；
> - **文档计数漂移探测**：文档里出现的**向量数 / 用例数 / 闩锁冲突数 /
>   故意非法向量数**必须与真源一致（写法见上：带标签或带限定词，
>   否则无法判定那个数字说的是哪一族）；
> - 配 **12 条变异**自检（`ro/tools/selftest_core_vectors.py`；它自己会打印 `12/12 全中`）
>   证明这些断言**真的会红** —— 其中 **2 条是负向对照**：
>   无关的「12 条用例」（别的自检的条数）与历史增量**不许**被误报成漂移。
>   ⚠️ **会误报的门禁比没有门禁更坏** —— 被人忽略的门禁，连真漂移也一起放过。

### `covers`：这个向量锁的是哪一类边界

```jsonc
{
  "id": "v035_budget_exhausted_by_host",
  "covers": ["budget_exhausted"],   // ← 显式声明它覆盖哪一类边界
  "plan": { /* ... */ },
  "cases": [ /* ... */ ]
}
```

类别名由**向量自己声明**，不靠 id 里含某个子串 —— 改 id 不该让覆盖检查悄悄失效；
而「该声明却漏了」会当场报红（缺哪一类会点名）。

### ⚠️ Core 只产出 `action ∈ {1,2}` 与 `reason ∈ {1,2,7,8,9,10,11}`

`reason` 的完整枚举里有 3 / 4 / 5 / 6，但按
[`spec/core-abi.md`](../../spec/core-abi.md) §4 的**归属表**，它们**归宿主**：

| reason | 归属 | 为什么 Core 不产出 |
|---|---|---|
| `login_pending(3)` | 宿主 | Core 对「等登录」只保持 pending，不产出动作 |
| `budget(4)` | 宿主（T4.1 预算执行器） | **预算判定在宿主，不在 Core** |
| `circuit_open(5)` | 宿主（T4.3 Health Guard） | 熔断状态在宿主持久化，不在 plan 里 |
| `disabled(6)` | 宿主 | `enabled: false` 的 entry 被直接跳过，连 skip 都没有 |

→ **把 `budget(4)` 写进 Core 的 `expect` = 把规范说不存在的行为冻进契约。**
所以「预算溢出」在 Core 层只能冻成它的**可观测形态**：宿主耗尽预算后把该 SDK
标记进 `skipped_mask`，Core 于是幂等不重复上报，而**依赖它的 SDK 连带跳过**
（`reason = depend_blocked(7)`）—— 见 `v035_budget_exhausted_by_host`。

契约自检会**机械**拦住越界的 `reason`（闭集之外 → 报红并点名）。

```jsonc
{
  "id": "v001_consent_gate",
  "description": "一句话说明这组用例在锁什么语义",
  "plan": {
    // 逻辑 RoPlan，字段名与 spec/core-abi.md 的 C 结构体**同名**（snake_case）
    "entries": [
      {
        "sdk_id": 0,                 // 预定义枚举，见 spec/sdk-enum.json
        "priority": 10,
        "trigger": 0,                // 0=consent 1=firstFrame 2=idle 3=manual
        "requires_consent": 1,       // 0/1
        "requires_login": 0,         // 0/1
        "on_main_thread": 0,         // 0/1
        "timeout_ms": 200,
        "condition_timeout_ms": 0,
        "on_condition_timeout": 0,   // 0=skip 1=init_anyway
        "deps_mask": 0,              // bit N = 依赖 sdk_id N
        "enabled": 1                 // 0=禁用（不产出任何动作，连 skip 都不产出）
      }
    ],
    "entry_count": 1,                // 必须等于 entries.length（故意非法的向量除外，见下）
    "consent_mode": 0,               // 0=att 1=cmp 2=manual
    "consent_timeout_ms": 800,
    "on_timeout_deny": 1,
    "init_budget_ms": 350
  },
  "cases": [
    {
      "name": "consent granted -> init appsflyer",
      "state": {
        "consent_state": 1,          // 0=unknown 1=granted 2=denied
        "login_state": 0,            // 0=unknown 1=logged_in 2=logged_out
        "executed_mask": 0,          // u64 位图
        "skipped_mask": 0,           // u64 位图
        "triggered_mask": 1          // bit0=consent bit1=firstFrame bit2=idle bit3=manual
      },
      "event": 0,                    // 0=consent 1=firstFrame 2=idle 3=manual 4=loginChanged
      "now_ms": 0,
      "expect": [
        { "action": 1, "sdk_id": 0, "reason": 8 }
      ]
    }
  ]
}
```

### 故意非法的向量

有些向量**故意**违反结构规则——它们锁定的是 Core「遇到非法输入绝不崩溃、
绝不部分加载」这条行为：

```jsonc
{
  "id": "v017_illegal_entry_count",
  "deliberately_illegal": true,   // ← 显式声明「这个向量就是非法的」
  "plan": { "entries": [ /* 1 条 */ ], "entry_count": 99, /* ... */ },
  "cases": [ { "name": "...", "expect": [] } ]
}
```

带这个标记的向量：

- **必须**有至少一条用例；
- **每条用例的 `expect` 必须为空数组**——非法 plan 只能产出空动作集；
- `scripts/check-spec-consistency.sh` 会**跳过**它本该检查的结构规则
  （`entry_count` 与 `entries.length` 是否相等、`sdk_id` 是否在枚举表内），
  改为检查上面这两条**反向**规则。

> **端上实现注意**：`plan.entry_count` 必须取自 JSON 的 `plan.entry_count`，
> **不能用 `entries.count` 代替**——否则 `v017` 这条用例会静默失效：
> Core 正是靠 `entry_count > 32` 判定非法输入。

### 断言

- `expect` 是**动作序列**，顺序必须与 Core 的输出顺序**完全一致**
- Core 的输出顺序 = `plan.entries` 的数组顺序（**拓扑序**），Core **不重排**
- 每个动作比较 `(action, sdk_id, reason)` 三元组
- `expect` 为空数组 = 期望**不产出任何动作**（pending）
- 宿主在调用前把 `bit(event)` 置入 `triggered_mask`；本文件的 `state.triggered_mask` 已包含它

### 枚举速查

| 枚举 | 取值 |
|---|---|
| `event` | 0=consentChanged 1=firstFrame 2=idle 3=manual 4=loginChanged |
| `action` | 0=none 1=initSdk 2=skipSdk 3=report |
| `reason` | 0=none 1=consentDenied 2=consentUnknown 3=loginPending 4=budget 5=circuitOpen 6=disabled 7=dependBlocked 8=triggerConsent 9=triggerFirstFrame 10=triggerIdle 11=triggerManual |
| `trigger` | 0=consent 1=firstFrame 2=idle 3=manual |

> 完整定义见 [`spec/core-abi.md`](../../spec/core-abi.md)。

## 与 `golden/build/` 的区别

| | `golden/build/` | 本目录 `golden/core/` |
|---|---|---|
| 冻结什么 | **字节契约**：YAML → `plan.bin` | **行为契约**：plan → 动作序列 |
| 消费者 | `crates/ro-build` | 三份 Core 实现 |
| 断言 | sha256 + 诊断 JSON | 动作三元组序列 |
| 目录 | 每个向量一个目录 | 单个 `vectors.json` |
