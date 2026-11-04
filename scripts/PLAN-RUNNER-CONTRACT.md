# Plan Runner 契约（`plan.bin` 解码器 ↔ CI）

> **本文件是 `plan.bin` 解码器与 CI 之间的接口契约。**
> 实现方（TypeScript / Kotlin / Swift 三份）只需实现本文档描述的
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
| Kotlin | `./gradlew --quiet --console=plain planRun --args="--vectors <VECTORS> --out <OUT>"` | `core/kotlin` |
| Swift | `.build/debug/ro-plan-runner --vectors <VECTORS> --out <OUT>` | `core/swift` |

> TypeScript 侧 **没有构建步骤** —— Node 从 22.18 起默认开启 **类型擦除**
> （type stripping），`.ts` 可以直接跑。因此命令里是 `tools/` 而不是 `dist/`。
> 它的**运行时依赖为零**（`package.json` 的 `dependencies` 是空的）。
>
> Kotlin / Swift 侧**有构建步骤**（Gradle / SwiftPM）→ 产物要先构建出来。
> ⚠️ **Swift 的产物名由 product 决定**（`ro-plan-runner`），target 名 `RoPlanRunner`
> 只决定源码目录 → 二进制落在 `core/swift/.build/debug/ro-plan-runner`
> （Windows 上多一个 `.exe`）。
> ⚠️ **三份实现的 runner 归谁跑**：`scripts/lib/plan_runner.sh` 是**唯一实现**
> （「怎么把某一端的 runner 跑起来」只有一份）；两个调用方 ——
> `scripts/check-cocos-binding.sh`（跑本机跑得了的所有端 + **端际互比**）与
> `scripts/check-plan-vectors.sh --only <端>`（在**该端自己的 CI 作业**里跑那一端）。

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
4. **22 条拒绝分支每一条都要被覆盖过** —— 少一条 = 那一族畸形输入**没人验证过**；
5. `--report` **可以给多份**（`--report A --report B`）：每份各自与 `expect` 对账之后，
   **各份之间再逐条互比**（`kind` / `plan` / `adapter_ids` / `plan_id` / `static_hash`
   必须相等；`reason` 的**全文不比** —— 契约 §4：各端措辞不同，契约只管关键词）。
   ⚠️ **为什么还要互比**：只比「报告 vs 期望」抓不到「**两端一致地错**」——
   而那正是本仓反复踩的形状（各端各写各的解码器、各自测试全绿，却解出不同的计划）。

> ⚠️ **为什么不让 runner 自己比**：
> 那样「比较逻辑」与「解码逻辑」住在同一处 → 一处写错 = 一起绿；
> 而且 `expect` 是 snake_case、端上是 camelCase —— 放在**独立于端**的一侧做，
> 比较逻辑只有**一份**，且那份是**独立于端上实现**的。

---

## 6. 端上实现：2026-11-04 已补齐（Swift + Kotlin）

⚠️ **本节原先记的是「待补」，而且把差距记小了**（记成 10 条，实际是 **22 条里差 15 条**）。
2026-11-04 三端对齐已落地 → 下面改成**落地后的现状**。

### 6.1 Swift 解码器：已与 Kotlin / TS 逐条对齐

`core/swift/Sources/RoCoreHost/PlanLoader.swift` 已重写：

- **22 条拒绝分支按 Kotlin 的顺序逐条执行**（`tools/gen_plan_vectors.py` 把顺序当契约）；
- **补齐 6 项取值域校验**（`consent_mode` / `sdk_id` / `adapter_id` / `trigger` /
  `requires_mask` 未知位 / `on_condition_timeout`）—— 原来这些畸形输入 Swift **照常加载**；
- **补齐 7 项段长 / 越界 / 自洽校验**（`static_len_too_small` / `static_segment_overflow` /
  `dynamic_offset` / `dynamic_segment_overflow` / `static_len_mismatch` /
  `dynamic_len_mismatch` / `dynamic_too_short`）；
- **`dynamic_unknown_sdk` 改为整份拒绝**（合同裁决：改 Swift，**不改规范、不改向量**）——
  原来这里是「静默忽略并计数」，是**全链路唯一的例外**
  （服务端在上传时就 409 拒了 → 这个分歧在真实链路上本就走不到）；
- **错误类型拆到分支专属粒度**：既有 9 个 case **一字未动**（不删不改名，避免破坏调用方），
  新增 14 个专属 case → 每个分支都能**唯一**识别；
  另加 `branchId`（= 向量里的 `expect.branch`）与 `reason`（格式 `<branchId>: <中文理由>`，
  后半段含向量 `reason_contains` 关键词）→ **runner 不再需要额外的映射层**；
- **`entry_count` 口径统一为「解析出的条目数」**（与 Kotlin / TS 同口径）；
- **数组切片全部改走带边界检查的 `slice(_:from:to:)`** → 越界一律变成可捕获的
  `PlanLoadError`，不再有 **precondition failure（进程 trap）** 的路径
  → 满足 `plan-layout.md` §2.1「绝不允许崩溃」。

### 6.2 Kotlin 解码器：符号溢出已修

`core/kotlin/src/main/kotlin/com/ro/core/host/PlanLoader.kt` 的 `readU32` 改为返回**无符号** `Long`
→ u32 ≥ 2^31 不再读成负数 → 那 6 项 `>= 上界` 的判定恢复有效；
长度算术（`40 + 44 * entryCount` / `4 + 24 * overrideCount`）改到 **Long 域** →
不再回绕 → 长度自洽检查与边界检查不再被绕过；
负的 `entry_count` / `override_count` 现在**一律返回 `Rejected`**，不再让
`ArrayList(负容量)` / `IntArray(负长度)` **抛异常** → 满足「解码器绝不允许抛未捕获异常」。
（TypeScript 端早就把同一事实记在 `plan.ts` 的注释里 —— 那条注释现在**过时了**。）

### 6.3 向量断言：Swift 端已补

`core/swift/Tests/RoCoreHostTests/PlanLoaderVectorTests.swift` **直接读**
`golden/plan/vectors.json`（现场读，不是复制一份），对**每一条**向量逐条断言：
加载成功的逐字段相等、拒绝的 `branchId == expect.branch` 且 `reason` 含 `expect.reason_contains`，
另有一条断言「拒绝分支**全覆盖**且集合与契约相等」。
→ **Swift 端从「零断言」变成逐条全断言**。

### 6.4 constants 轮：已扩容（7 → 17 条），并已补上第三道锚

`tools/check_cocos_binding.py` 的 constants 轮原先只对账 7 个常量 → **现在 17 条**，
新增 `max_sdk_id` / `max_adapter_id` / `requires_mask` 允许位 / `field_mask` 允许位 /
三个枚举上界 / `magic` / `priority_max` / `ms_max`。
→ **Swift 删掉那 6 项校验，现有门禁会红** —— 这是「补齐」可守的前提。
每个新常量在 `tools/selftest_cocos_binding.py` 都有**对应的变异**（红且点名那个常量名）。

✅ **2026-11-05：这条门禁原来的盲区（A4）已经补上** ——
原先 15 条常量**只做跨端互比**，没有「必须等于某个绝对值」的第三道锚 →
**四端同时漂成同一个错值**仍然抓不到。
现在每条常量都要对着 `spec/plan-constants.json` 的**机器可读真源**比
（`sources` 指向规范里的一个 JSON 指针，或 `anchored_by` 指向一份会因值漂移而报红的冻结产物），
而那份真源自己又要对得上它指向的规范字段 → **这才有第三方锚点**。
（Rust 端也进了这张表 —— 它是构建端 + 解码端 + 服务端共用的上界，
它漂了 Rust 自己的测试**照样全绿**。）

### 6.5 两端各一个 plan runner：已落地

`golden/plan/vectors.json` 的**每一条**向量（条数与分支数见 `golden/plan/README.md`
的**真源块** —— **不要在这里复述数字**，复述 = 多一份真源 = 迟早漂）。

| 端 | runner 落在哪 | 命令 |
|---|---|---|
| TypeScript | `core/bindings/cocos/tools/plan-runner.ts`（无构建步骤） | `node tools/plan-runner.ts --vectors <V> --out <O>` |
| Kotlin | `core/kotlin/.../com/ro/golden/PlanRunner.kt`（Gradle `planRun` 任务） | `./gradlew planRun --args="--vectors <V> --out <O>"` |
| Swift | `core/swift/Sources/RoPlanSupport/PlanVectorRunner.swift` + `RoPlanRunner/`（product `ro-plan-runner`） | `.build/debug/ro-plan-runner --vectors <V> --out <O>` |

- **断言侧**：Swift 已补（§6.3），**Kotlin 端也已补**
  （`core/kotlin/src/test/kotlin/com/ro/test/PlanRunnerVectorTest.kt` ——
  逐条复现 + runner 的失败语义）；
- **JSON 写出**：Kotlin 端复用 `com.ro.json.MiniJson`（**解析与写出都有**）；
  Swift 端原本 `MiniJson` **只有解析、没有写出** →
  新写了一个极小 writer，并把 `RoGovern` 里那份**提升**到 `RoGoldenSupport`
  （包里于是**只有一份** JSON writer —— 口径不一致比重复代码更危险）；
- **规范化的唯一真源**仍是 `core/bindings/cocos/src/plan-vectors.ts`：
  三端的报告**字段名与字段顺序**都照它写 → 两端报告可直接互相对账。

### 6.6 门禁接线：已落地（且 CI 里**每端各跑一次**）

- `scripts/lib/plan_runner.sh` —— 「怎么把某一端的 runner 跑起来」的**唯一实现**；
- `scripts/check-cocos-binding.sh` —— 跑本机**跑得了的所有端**（TS 必有；Kotlin 要 JDK 17；
  Swift 要 Swift 工具链），再做**端际互比**；
- `scripts/check-plan-vectors.sh --only <端>` —— 在**该端自己的 CI 作业**里跑那一端：
  `ci.yml` 的 **kotlin core** 作业跑 `--only kotlin`、**swift core** 作业跑 `--only swift`；
- ⚠️ **为什么不能只在 `check-cocos-binding.sh` 里跑**：那道门禁在 CI 的
  **typescript core** 作业里跑 —— 那个作业**既没有 JDK、也没有 Swift 工具链** →
  Kotlin / Swift 那两半在 CI 上**永远是 SKIP** → 「本机跑过了」在 CI 上并不成立。
  → **每一端要在它自己的作业里跑一次**（那两个作业正好各自有各自的工具链）。
- ⚠️ **接线本身必须被断言**：`tools/check_cocos_binding.py` 的 wiring 轮断言
  `ci.yml` 里 `--only kotlin` / `--only swift` **各恰好一处**。
  ⚠️ **这条断言不能住在那两个作业里** —— 接线断了 → 那一步压根不跑 → 断言也不跑
  → **没人发现**。它住在**另一条已经接线**的路径上（`check-cocos-binding.sh`）。

### 6.7 constants 轮：Swift 那 9 格也已纳入

原先 Swift 那 9 格是 `None`（「该端不单独声明」）→ 现在**全部改成抽取式**，
因为 Swift 的 `PlanLoader` 已按 Kotlin 口径补齐那 6 项取值域校验 ——
它们**必须**有一份显式常量（否则那些边界是**内联数字**，改了没人知道、门禁也管不着）。
每个新格子在 `tools/selftest_cocos_binding.py` 都有**对应的变异**
（红且点名那个常量名），外加一条「改名 → 抽不到」的变异。
