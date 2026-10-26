# `golden/core/` — 跨端行为契约向量

> **本目录是 Kotlin / Swift / TypeScript 三份 Core 实现之间的唯一行为契约。**
> 三端必须跑同一份 `vectors.json`，输出**逐字节相同**。CI 有一致性 job（`scripts/check-golden.sh`）。

## 格式

`vectors.json` 是一个数组，每个元素是一个**向量**（vector）。
**当前规模：26 个向量 / 64 条用例**（T1.4 要求 ≥60 条）。
本文件由 `ro/tools/gen_core_vectors.py` 生成——该脚本内含一份**参考实现**，
并用它**反向校验**已冻结的用例，因此行为与向量不会漂移。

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
