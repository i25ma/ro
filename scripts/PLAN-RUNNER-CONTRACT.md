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
⚠️ 已知会红的点：Swift 的 `PlanLoader` **没有**校验
`requires_mask` 的未知位，以及 `sdk_id` / `adapter_id` / `trigger` /
`on_condition_timeout` / `consent_mode` 的取值范围 ——
即 Kotlin 会**整份拒绝**的畸形输入，Swift 会**照常加载**。
→ 补实现时会把这份差异**逐条列出来**，由合同决定「改 Swift」还是「改规范」。
