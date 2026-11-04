# Plan Runner 契约（`plan.bin` 解码器 ↔ CI）

> **本文件是 `plan.bin` 解码器与 CI 之间的接口契约。**
> 实现方（当前只有 TypeScript 一份；Kotlin / Swift 待补）只需实现本文档描述的
> 「plan runner」，`scripts/check-cocos-binding.sh` 就能自动完成跨端对账。
> **不要在 CI 里写死任何一份实现的具体调用方式** —— CI 只依赖下面这条契约。

---

## 1. 为什么要有 runner

`golden/plan/vectors.json` 是 `plan.bin` 的**唯一**字节契约。
但各端的解码器：

- 语言不同、测试框架不同、调用方式不同；
- **单元测试的输出格式各不相同，无法直接 diff**；
- 端上实现尚未落地时，CI 必须是绿的。

因此约定：**每份实现提供一个最小的「plan runner」** —— 一个可执行的命令，
读入向量文件、用**自己的**解码器解一遍、输出一份**规范化文本**。
比对就退化成一次 `diff`。

---

## 2. Runner 命令

| 实现 | 命令 | 工作目录 |
|---|---|---|
| TypeScript | `node tools/plan-runner.ts --vectors <VECTORS> --out <OUT>` | `core/bindings/cocos` |

> TypeScript 侧 **没有构建步骤** —— Node 从 22.18 起默认开启 **类型擦除**
> （type stripping），`.ts` 可以直接跑。因此命令里是 `tools/` 而不是 `dist/`。
> 它的**运行时依赖为零**（`package.json` 的 `dependencies` 是空的）。

参数（各端一致）：

| 参数 | 含义 |
|---|---|
| `--vectors <path>` | `golden/plan/vectors.json` 的绝对路径 |
| `--out <path>` | 规范化输出的写入路径（文件不存在则创建，覆盖则覆写） |

> 路径一律用**绝对路径**传入，避免工作目录差异导致找不到文件。

---

## 3. Runner 行为

1. 读入 `--vectors` 指定的 JSON（结构见 `golden/plan/README.md`）；
2. 对**每条**向量：
   - 把 `plan_b64` 解成字节；
   - 用**自己的**解码器解这份字节；
   - 产出下面第 4 节格式的一行；
3. 按下面第 4 节的格式写入 `--out`；
4. 以退出码 `0` 结束。

### 3.1 ⚠️ 输入坏了必须**当场炸**

| 情形 | 行为 |
|---|---|
| 向量文件读不到 / 不是合法 JSON | **退出码 1** |
| `vectors` 数组为空 | **退出码 1** |
| 某条向量缺 `id` / `plan_b64` | **退出码 1** |
| 某条向量的 `plan_b64` 不是合法 base64 | **退出码 1** |

> ⚠️ **不能把坏输入变成「一条拒绝」** ——
> 因为期望值可能**恰好**也是「拒绝」→ 缺陷被静默放过。
> → 「**输入本身坏了**」与「**解码器判它非法**」必须**分得开**。

### 3.2 stdout 契约

**stdout 什么都不输出** —— 规范化结果写进 `--out`；错误信息写 **stderr**。

> 这不是洁癖：CI 里「stdout 有内容」通常是**入口没触发**的信号，
> 而「入口没触发」的退出码是 **0** —— 只看退出码会被骗过去。

---

## 4. 输出格式

**每条向量一行 JSON**（JSON Lines）。一行一个对象：

```json
{"id": "p001_single_entry", "result": { ... }}
```

`result` 的两种形态：

| `kind` | 字段 |
|---|---|
| `loaded` | `kind` / `plan`（snake_case 的逻辑计划）/ `adapter_ids` / `plan_id` / `static_hash` |
| `rejected` | `kind` / `reason`（人类可读的拒绝理由） |

> ⚠️ **字段名一律 snake_case，且与 `golden/plan/vectors.json` 的 `expect` 同形**
> → 比对就退化成一次**结构比较**，不需要任何映射表。
> （映射表自己会漂，而且没人会发现。）

> ⚠️ **`reason` 的全文不是契约** —— 各端自己的措辞不同。
> 契约只是「它含某个关键词」，那个关键词在向量文件的 `reason_contains` 里。

---

## 5. 比对

比对由 `tools/check_cocos_binding.py vectors` 做（不是 runner 自己）：

1. 读 `--out` 的每一行，与向量文件**按 id** 对齐；
2. `loaded` 的逐字段相等；`rejected` 的理由**含** `reason_contains`；
3. **条数必须相等**（且 > 0）——「产出 0 条」与「全部通过」在结果上长得一模一样；
4. **22 条拒绝分支每一条都要被覆盖过** —— 少一条 = 那一族畸形输入**没人验证过**。

> ⚠️ **为什么不让 runner 自己比**：
> 那样「比较逻辑」与「解码逻辑」住在同一处 → 一处写错 = 一起绿；
> 而且 `expect` 是 snake_case、端上是 camelCase —— 放在**独立于端**的一侧做，
> 比较逻辑只有**一份**，且那份是**独立于端上实现**的。

---

## 6. 端上实现待补

Kotlin / Swift 两端**还没有**自己的 plan runner。

⚠️ **已知会红的点（2026-11-04 逐行核实 —— 比早先那份清单更宽）**：
Swift 的 `PlanLoader` 与 Kotlin 的差集**不止**「少几个取值域校验」。
以 `tools/gen_plan_vectors.py` 的 22 条分支为全集逐条核对，差集是：

- **6 项取值域校验缺失**：`consent_mode` / `sdk_id` / `adapter_id` / `trigger` /
  `requires_mask` 未知位 / `on_condition_timeout`；
- **3 项段长与越界的专门校验缺失**：`static_len_too_small` /
  `static_segment_overflow` / `dynamic_too_short` —— Swift 会拒绝，但落到**更泛**的
  错误类型 → **给不出向量要求的关键词**；
- **1 项行为相反**：`dynamic_unknown_sdk` —— Kotlin / TS **整份拒绝**，
  Swift **静默忽略并计数**（`ignoredOverrideCount`）→ 是唯一牵动 spec / 向量 / 三端代码的决策点。
  ✅ **2026-11-04 已裁决：改 Swift**（让 Swift 与另两端同口径**整份拒绝**，
  **不改规范、不改向量**）—— 裁决全文与逐条证据在闭源仓的验收报告里（公开仓不贴闭源仓的内容）。
  理由摘要三条：① 规范**从未写过**「忽略」，也从未写过「这种情形必须整份拒绝」
  → 是 Swift 的单点偏离，用改规范去追认 = 让实现反向定义规范；
  ② 冻结契约 `p017_reject_dynamic_unknown_sdk` 已经写成「拒绝」→ **零计数漂移**
  （方案 B 要动 22 → 21 分支 + 至少 11 处写死的数字 + 翻转 2 条已有测试）；
  ③ **服务端（闭源实现）本身就把这种动态段整份拒绝**（越权 → 409 + 审计留痕）
  → Swift 是**四方**（服务端 / Kotlin / TS / 冻结向量）一致之后的**唯一例外**。
  ⚠️ **本条尚未落地** —— Swift 侧还没改；改完还需要补 **Swift plan runner** 兜底。
- **拒绝理由形态不同**：Kotlin / TS 给中文理由串，Swift 给 typed error
  → 跑 runner 需要一层 `PlanLoadError → reason 关键词` 映射，
  否则 22 条拒绝向量**全部对不上**；
- **校验顺序不同**：Swift 的 `dynamic_offset` 检查提前到 `static_len` 两项之前
  → `tools/gen_plan_vectors.py` 把顺序当契约 → 顺序必须对齐；
- **`entry_count` 取值是第三种口径**：Kotlin / TS 取**解析出的条目数**，
  Swift 原样取文件里的 `entry_count`。

→ 补实现时会把这份差异**逐条列出来**，由合同决定「改 Swift」还是「改规范」。

⚠️ **为什么「补了校验」这件事本身需要门禁**：
`tools/check_cocos_binding.py` 的 constants 轮当前只对账 **7 个常量**
（`format_version` / `core_abi_version` / `header_size` / `static_header_size` /
`entry_size` / `override_size` / `max_entries`）——
**不含** `max_sdk_id` / `max_adapter_id` / 三个枚举上界 / 两个掩码允许位
→ Swift 把这 6 项校验删掉，**现有门禁一条都不会红**。
→ constants 轮必须先扩容（或另立一道），否则「补齐」不可守。

⚠️ **另一端同样要补**：Kotlin / Swift 两端**都没有** plan 解码向量断言
（`golden/plan/vectors.json` 的 26 条向量 = 4 条加载成功 + 22 条整份拒绝，分支全覆盖）
→ 目前**只有 TS 有**（`core/bindings/cocos/test/vectors.test.ts`）。
