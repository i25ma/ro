# RO Plan Format v1（`format_version = 1`）

> **本文件是 `orchestrator.yaml` → `plan.bin` 的可执行级规范。**
> 同一份 YAML 必须永远产出**逐字节相同**的 `plan.bin`——这是整个方案可 diff、可缓存、可审计的前提。
>
> **物理编码**（plan.bin 的逐字节布局）见 [`plan-layout.md`](plan-layout.md)。
> **配置文件的 JSON Schema** 见 [`orchestrator.schema.json`](orchestrator.schema.json)。
> **端上行为契约**见 [`core-abi.md`](core-abi.md)。

---

## 1. 构建流水线（9 步）

`ro-cli build` 的全部工作。**只有第 1–5 步可能失败**；第 6–9 步按构造就不会失败。

| # | 步骤 | 输入 → 输出 | 失败码 |
|---|---|---|---|
| 1 | `parse` | YAML 文本 → 原始文档 | `E002` 未知字段 |
| 2 | `resolve` | 文档 → 合并后的文档（继承展开） | `E006` `E007` `E008` |
| 3 | `validate` | 合并文档 → 带默认值的 IR | `E001` `E003` `E004` `E005` `E009` `E010` `E011` `E012` |
| 4 | `topo` | IR → 拓扑序的 IR | `E006`（依赖图成环） |
| 5 | `canonical` | IR → 规范化 IR | — |
| 6 | `encode` | IR → 静态段字节 | — |
| 7 | `hash` | `static_hash = sha256(static_bytes)` | — |
| 8 | `plan_id` | `plan_id = uuidv5(NS_RO, static_hash)` | — |
| 9 | `assemble` | HEADER + 静态段 + 动态段 → `plan.bin` | — |

> **拓扑排序在构建期做，不在 Core 里做**：拓扑排序需要队列与邻接表 → 分配内存 → 会破坏 Core 的「零分配」约束。
> 构建期把拓扑序**固化进 `plan.bin` 的条目顺序**，Core 只需线性扫描。
> **Core 不排序、不检测环。**

---

## 2. YAML → IR 字段映射表

| YAML 路径 | IR 字段 | 类型 | 默认值 | 校验 |
|---|---|---|---|---|
| `version` | `version` | u32 | **必填**，只接受 `1` | `E001` |
| `extends` | — | string | 无 | 相对路径；`E001` / `E007` / `E008` |
| `budgets.coldStartP95Ms` | `budgets.cold_start_p95_ms` | u32 | `2000` | `E004` |
| `budgets.initBudgetMs` | `budgets.init_budget_ms` | u32 | `350` | `E004` + `E011` |
| `budgets.sizeBudgetKb` | `budgets.size_budget_kb` | u32 | `300` | `E004` |
| `budgets.initTimeoutMs` | `budgets.init_timeout_ms` | u32 | `300` | `E004` + `E011` |
| `consent.mode` | `consent.mode` | enum | `att` | `E003` |
| `consent.timeoutMs` | `consent.timeout_ms` | u32 | `800` | `E004` |
| `consent.onTimeout` | `consent.on_timeout_deny` | bool | `deny` | **锁定**，`E003` |
| `consent.onDeny` | `consent.on_deny` | bool | `skip` | **锁定**，`E003` |
| `consent.onRevoke` | `consent.on_revoke` | bool | `skip` | **锁定**，`E003` |
| `sdks[].id` | `id` → `sdk_id` | string → u32 | **必填** | `E009` |
| `sdks[].adapter` | `adapter` → `adapter_id` | string → u32 | 该 sdk 的首个适配器 | `E010` |
| `sdks[].priority` | `priority` | u32 | `100` | `E004`（范围 `0..999`） |
| `sdks[].trigger` | `trigger` | enum | `firstFrame` | `E003` |
| `sdks[].requires[]` | `requires` → `requires_mask` | list → u32 位掩码 | `[]` | `E005` |
| `sdks[].dependsOn[]` | `depends_on` → `deps_mask` | list → u32 位掩码 | `[]` | `E005` / `E009` / `E006` |
| `sdks[].conditionTimeoutMs` | `condition_timeout_ms` | u32 | `0` | `E004` |
| `sdks[].onConditionTimeout` | `on_condition_timeout` | enum | `skip` | `E003` / `E005` |
| `sdks[].onMainThread` | `on_main_thread` | bool | `false` | `E001` |
| `sdks[].timeoutMs` | `timeout_ms` | u32 | `budgets.initTimeoutMs` | `E004` |
| `sdks[].enabled` | `enabled` | bool | `true` | `E001` |

### 2.1 三个正交维度（**不要混为一谈**）

| 维度 | YAML 字段 | 编码 | 回答的问题 |
|---|---|---|---|
| **时间** | `trigger` | u32（0..3） | **什么时候**可以初始化 |
| **状态** | `requires` | u32 位掩码（bit0=consent, bit1=login） | **什么条件**满足后才可以 |
| **顺序** | `dependsOn` | u32 位掩码（bit N = sdk_id N） | **谁必须先**初始化 |

> 三者**互相正交**：一个 SDK 可以「首帧后、登录后、且在推送 SDK 之后」初始化——三者同时成立。

### 2.2 三个**不可配置**的安全默认

| 字段 | 锁定值 | 理由 |
|---|---|---|
| `consent.onTimeout` | `deny` | 超时按拒绝处理——**安全侧不能被配置掉** |
| `consent.onDeny` | `skip` | 拒绝即跳过 |
| `consent.onRevoke` | `skip` | 撤销即立刻停 |

写入其它值 → `E003`。**这不是「建议」，是硬锁**——合规门闩如果可配置，就等于没有门闩。

另有一条**交叉锁**：`requires` 含 `consent` 时，`onConditionTimeout` **只能是 `skip`**
（否则合规超时可以「照样初始化」）→ `E005`。

---

## 3. 继承（`extends`）

| 规则 | 说明 |
|---|---|
| **单继承** | 一个文件最多一个 `extends` |
| **可链式** | `base` → `team` → `game`，**最大深度 8**（`E008`） |
| **相对路径** | 必须是相对路径且用正斜杠（`E001`）——**绝对路径被拒绝**，因为构建结果不得依赖机器上的文件位置 |
| **标量字段** | 子覆盖父 |
| **`sdks` 数组** | **按 `id` 合并**，逐字段深合并；子独有的条目追加到末尾 |
| **列表字段**（`requires` / `dependsOn`） | **整体替换，不做并集** |

### 3.1 为什么列表字段是「整体替换」

并集会把父配置的依赖关系**隐式传染**给子配置：

```yaml
# base.yaml
sdks:
  - id: max
    dependsOn: [appsflyer]     # 父：MAX 必须在归因之后
# game.yaml
sdks:
  - id: max
    dependsOn: [onesignal]     # 子：只依赖推送
```

并集语义下 `max` 会依赖 `[appsflyer, onesignal]`——**子配置明明只想改这一条，却多出一条依赖**。
整体替换的语义是「子说了就算」。

### 3.2 合并发生在校验之前

合并**可能造出非法结果**（例如父的 `requires:[consent]` + 子的 `onConditionTimeout:init_anyway`）。
所以顺序永远是：**解析 → 展开继承 → 校验 → 拓扑排序**。
校验跑在**合并后**的结果上，跑一次。

---

## 4. 错误码（`E001`–`E012`，冻结契约）

> **错误码与出错路径是冻结的**；人类可读的消息文案可以随时改。

| 码 | 名称 | 含义 | 典型触发 |
|---|---|---|---|
| `E001` | `SCHEMA_INVALID` | 类型错误 / 缺必填字段 / 非法路径 | 缺 `version`；`extends` 用绝对路径 |
| `E002` | `UNKNOWN_FIELD` | 出现了 schema 未定义的字段 | 拼错字段名 |
| `E003` | `ENUM_INVALID` | 枚举值非法 | `trigger: whenever`；覆盖被锁定的 `onTimeout` |
| `E004` | `RANGE_INVALID` | 数值越界 | `priority: 1000`；负数 |
| `E005` | `DEPENDENCY_INVALID` | 依赖声明非法 | `dependsOn` 自依赖 / 重复；`requires` 重复条件；`consent` + `init_anyway` |
| `E006` | `CYCLE_DETECTED` | 成环 | **依赖图成环** / **继承链成环** |
| `E007` | `INHERIT_NOT_FOUND` | `extends` 目标不存在 | 路径写错 |
| `E008` | `INHERIT_DEPTH_EXCEEDED` | 继承链超过 8 层 | 继承层太深 |
| `E009` | `SDK_ID_UNKNOWN` | `sdk_id` 不在枚举里 | `id: definitely_not_an_sdk`；`dependsOn` 指向未知 sdk |
| `E010` | `ADAPTER_MISSING` | 适配器缺失或与 `id` 不匹配 | 拼错 artifact；把 android 适配器给了 ios 的 sdk |
| `E011` | `BUDGET_CONFLICT` | 预算互相矛盾 | `initBudgetMs < initTimeoutMs` |
| `E012` | `DUPLICATE_SDK_ID` | 合并后出现重复 `id` | 同名 sdk 写了两遍 |

### 4.1 诊断结构

```jsonc
{
  "code": "E005",              // 冻结的错误码
  "path": "sdks[0].requires[1]", // 出错位置（点号路径）
  "file": "orchestrator.yaml", // 出错文件
  "line": 7,                   // 1-based，0 = 未知
  "column": 5,                 // 1-based，0 = 未知
  "message": "duplicate condition `consent`",   // 文案可改
  "actual": "consent",         // 出错时的值（可选）
  "suggestion": "each condition may appear only once"  // 可操作建议（可选）
}
```

`path` 用**点号路径**而不是 YAML 片段——它对人和对工具都更好用，且不依赖 YAML 的键序。

---

## 5. 确定性规范化（8 条规则）

> **「语义等价」的判定标准**：两份 YAML 若**解析后规范化结果相同**，则必须产出**字节完全相同**的 `plan.bin`。
> 允许的差异：注释、缩进、键顺序、显式写默认值 vs 省略默认值、等价写法。

| # | 规则 | 反例（会导致不确定性） |
|---|---|---|
| 1 | `sdks` 按**拓扑序**排列；**同一拓扑层内**按 `(priority, sdk_id)` 升序稳定排序 | 用 HashMap 遍历顺序输出 |
| 2 | 全部枚举映射为固定数值 | 输出枚举名字符串 |
| 3 | 全部字符串字段转数值 ID | 输出 adapter 名字符串 |
| 4 | 未显式给出的字段填**规范默认值** | 区分「未设置」与「设为默认值」 |
| 5 | 布尔统一为 0/1 | 输出 `true` / `false` 文本 |
| 6 | 不输出注释、空白、键顺序 | 保留原 YAML 的键序 |
| 7 | 不输出任何路径、时间戳、机器信息、随机值 | 把 `extends` 的相对路径写进去 |
| 8 | 数值一律十进制整数，禁止浮点 | 浮点格式化差异 |

### 5.1 拓扑排序的确定性

Kahn 算法，但**就绪集是一个全序** `(priority, sdk_id)` 排序的集合。
「随便取一个入度为 0 的节点」会让输出依赖容器遍历顺序——那会直接毁掉整个方案赖以成立的字节可复现性。

**依赖优先于优先级**：`dependsOn` 是硬约束，`priority` 只在同一拓扑层内排序。

### 5.2 变体测试 V1–V8

| 变体 | 变更 | 期望 |
|---|---|---|
| V1 | 增删注释 | sha256 **相同** |
| V2 | 改缩进（2 空格 → 4 空格） | sha256 **相同** |
| V3 | 调换同级键顺序 | sha256 **相同** |
| V4 | 显式写出所有默认值 | sha256 **相同** |
| V5 | `sdks` 数组顺序打乱 | sha256 **相同**（规范化会重排） |
| V6 | `extends` 改用不同的相对路径写法 | sha256 **相同**（路径不落盘） |
| V7 | 在不同机器 / 不同时间 / 不同 TZ 构建 | sha256 **相同** |
| V8 | 单个字段改动（如 priority 10→11） | sha256 **必须不同** |

> **V8 是反向对照**——防止「规范化过头，把所有输入都映射成同一份输出」的**假确定性**。
> 只测 V1–V7 的话，一个「把所有输入都编译成同一个 plan」的 bug 会全部通过。

> **V6 的一处实现说明**：规范原文写「绝对路径 vs 相对路径」，但 `extends` **拒绝绝对路径**（`E001`）——
> 这是有意的：构建结果不得依赖机器上的文件位置。V6 因此实测的是「**同一个文件的另一种相对路径写法**」
> （如 `./base.yaml` vs `./shared/../base.yaml`）。绝对路径在**语法层**就被拒绝，不存在「同样结果」可比。

### 5.3 跨平台确定性的硬指标

| 指标 | 要求 |
|---|---|
| 同机重复 | 同一 YAML 连续 build 10 次 → 字节完全一致 |
| 跨平台 | linux / macos / windows 三个平台对同一 input → **同一 sha256** |
| 跨环境 | 不同工作目录、不同 TZ、不同 locale、不同 `HOME` → 同一 sha256 |

---

## 6. 物理编码摘要

完整定义见 [`plan-layout.md`](plan-layout.md)。要点：

| 段 | 内容 |
|---|---|
| **HEADER** | 96 字节：`magic(4)` + `format_version(2)` + `core_abi_version(2)` + `flags(4)` + 4×u32 偏移/长度 + `plan_id(16)` + `static_hash(32)` + 保留(20) |
| **静态段** | 10×u32 头部（条目数、同意门闩、预算）+ 每条目 **11×u32** |
| **动态段** | 条目数 + 每条 **6×u32** 的可热更旋钮（`trigger` / `priority` / `enabled` / `conditionTimeoutMs`） |

- **全部小端**；**不使用 C struct 布局**——按字段顺序紧凑排列，跨语言不会因 ABI 对齐产生差异。
- **静态段一旦发布即不可被云端改写**；云端只能改动态段（见 [`upload-protocol.md`](upload-protocol.md) §7）。

---

## 7. CLI 契约

### 7.1 子命令

| 子命令 | 用途 | 运行位置 |
|---|---|---|
| `ro-cli init` | 扫工程依赖 → 生成 YAML 模板 | 本地 |
| `ro-cli validate` | 校验（继承解析、枚举、**依赖图环检测**、预算冲突） | CI |
| `ro-cli build` | YAML → `plan.bin`（确定性） | CI |
| `ro-cli diff a.bin b.bin` | 人类可读的二进制 diff | 本地 / CI |
| `ro-cli apply` | 把 plan 应用到工程（写 assets / 打包产物） | CI |
| `ro-cli bypass-scan` | 绕过门闩检测（**源码文本级**） | CI |
| `ro-cli perf-gate` | 性能闸门（冷启动 / 包体 / 内存） | CI |
| `ro-cli upload` | 打包产物 → 上传 → 拉结论 → 展示 | 本地 / CI |
| `ro-cli plan list` | 列出 plan 内的 SDK / 编排摘要 | 本地 |

### 7.2 通用选项

```
--format <text|json>   诊断输出格式（默认 text）
-h, --help
-V, --version
```

### 7.3 `ro-cli build`

```
ro-cli build [OPTIONS] <input.yaml>

  --out <path>        输出 plan.bin 的路径（默认写 stdout）
  --format <fmt>      诊断输出格式：text（默认）| json
  --strict            把 warning 升级为 error（CI 用）
  --no-inherit        忽略 extends（仅调试）
  --print-ir          打印规范化后的 IR（调试）
  --print-plan        打印 plan 的可读摘要（调试）
  --sha256            打印产物的 sha256（CI 跨平台比对用）
```

### 7.4 输出流契约

- **默认**：二进制 → `stdout`；诊断 → `stderr`。
- **`--format json`**：诊断 → `stdout`；此时**必须**配合 `--out`（二进制不能再走 stdout），**否则退出码 2**。

### 7.5 退出码（冻结）

| 码 | 含义 |
|---|---|
| `0` | 成功 |
| `1` | **校验失败**（配置或产物不对） |
| `2` | **IO 错误**（文件缺失、不可读、网络不通） |
| `3` | 内部错误（本工具的 bug） |

> **`build` 的退出码就是 CI 门禁**：非 0 → 阻断合并。没有第三种状态。
>
> 区分 `1` 与 `2` 的意义：CI 看到 `1` 知道是**配置写错了**（人的问题），看到 `2` 知道是**环境坏了**（基础设施问题）——
> 两者的重试策略完全不同。

### 7.6 CI 集成契约（写进客户接入文档）

- `ro-cli build` 的**退出码即门禁**。
- 诊断走 `--format json` → 可被 CI 解析并渲染成 PR 评论。
- 建议同时输出 `plan.bin` 的 sha256 → 跨平台比对（§5.3）。

---

## 8. 版本与兼容规则

| 版本号 | 含义 | 何时递增 | 端上行为 |
|---|---|---|---|
| `format_version` | **plan.bin 物理格式** | 字段增删、段布局变化 | 不匹配 → 拒绝整个 plan → **fail-safe 降级** |
| `core_abi_version` | **Core 逻辑契约**（事件枚举、状态语义、条目字段含义） | 加事件 / 改字段语义 / 改触发时机 | 不匹配 → 拒绝整个 plan → **fail-safe 降级** |
| `spec_version` | 遥测规范版本 | 事件目录或字段字典变化 | 服务端按版本解析，未知字段**忽略而非报错** |

- 两者**独立递增**，不要求同步。
- 端上遇到未知的 `format_version` / `core_abi_version` → **绝不猜测、绝不部分加载**，一律走 fail-safe 降级路径
  （退化为「全部手动初始化」）。

### 8.1 当前版本

| 版本 | 值 |
|---|---|
| `format_version` | `1` |
| `core_abi_version` | `3`（`RoState` 增加了 `skipped_mask` 与 `triggered_mask`） |
| `spec_version`（遥测） | `1.7` |

> **`core_abi_version = 3` 是定稿值**：`v2` 曾是未发布草稿（仅 `requires: login` 扩展）。
> 「被依赖方被跳过 → 依赖方连带跳过」这条语义需要一个**跨事件传递**的 `skipped_mask`，
> 而 v2 的 `RoState` 装不下它。本项目尚未发布，因此**一次性定到 3**。

---

## 9. 测试向量

```
golden/build/
  v001_minimal/
    input.yaml          # 输入
    expect.sha256       # 期望 plan.bin 的 sha256（单行）
    expect.json         # 期望的诊断输出（--format json 的完整 stdout）
  ...
  variants/             # 语义等价变体（V1–V8）
    v001_comments/
      input.yaml
      expect.sha256     # 必须与父目录的 expect.sha256 相同
  errors/
    e005_consent_init_anyway/
      input.yaml
      expect.json       # 期望的 E005 诊断
    e006_dependency_cycle/
      input.yaml
      expect.json       # 期望的 E006 诊断（须含环路径）
```

> **`golden/build/` 与 `golden/core/` 是两套不同的制品，必须分目录**：
> - `golden/build/` → 消费者是 `ro-build`，冻结的是 **YAML → plan.bin 的字节级契约**；
> - `golden/core/` → 消费者是 Kotlin / Swift / TypeScript 三份 Core，冻结的是 **调度行为契约**（plan → 动作序列）。
>
> 二者的输入格式、断言方式、生命周期都不同，混在一个目录会让 CI 无法区分「字节变了」与「行为变了」。

### 9.1 必备向量清单

| 类别 | 至少覆盖 |
|---|---|
| 正常 | 最小配置 / 全量字段 / `extends` 合并 / `requires:[login]` / 条件超时 / 多 sdk 优先级 / **`dependsOn` 依赖图 → 拓扑序 → 确定性字节** |
| 继承 | 单层 / 链式 / 覆盖父字段 / 数组按 id 合并 / **列表字段 `dependsOn` 整体替换语义** / 合并后新增环 |
| 错误 | `E001`–`E012` **每码至少 1 个向量**（`E006` 必须包含**依赖图成环**与**继承链成环**两种） |
| 确定性 | V1–V8 全套变体 |
| 跨平台 | 同一 input 在 linux / macos / windows 上产出**同一 sha256** |

### 9.2 期望值是**机器生成**的

`expect.sha256` / `expect.json` 不是手抄的——由测试在 **blessing 模式**下写出：

```
RO_BLESS=1 cargo test -p ro-build --test golden_build
```

这样一次行为变更会表现为**一次失败的测试 + 一个 diff**，而不是一个被悄悄更新的哈希文件。
