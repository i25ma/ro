# `golden/plan/` — `plan.bin` 字节布局的冻结向量

> **本目录是 `plan.bin` 的**唯一**行为契约。**
> 权威是 [`spec/plan-layout.md`](../../spec/plan-layout.md)（逐字节布局）；
> 本目录把它**冻成可执行的向量**，各端的解码器必须**逐条复现**。

## 格式

`vectors.json` 里每个元素是一个**向量**（vector）：

```jsonc
{
  "id": "p001_single_entry",          // 按数组位置单调 p001..pNNN
  "description": "一条 entry、无动态段：最平凡的合法计划。",
  "plan_b64": "Uk9QTAEAAw...",        // 一份完整的 plan.bin（base64）
  "expect": {                          // ← **这就是契约**
    "kind": "loaded",                  // loaded（加载成功）/ rejected（整份拒绝）
    "plan": { "entry_count": 1, ... }, // 逻辑计划（snake_case）
    "adapter_ids": [0],
    "plan_id": "00000000000000000000000000000000",
    "static_hash": "6307ede3f11f5672..."
  }
}
```

<!-- 真源块：这两行是「当前规模」的唯一出处。
     别的文档要讲规模 → 引用本块，不要自己复述数字（复述 = 多一份真源 = 迟早漂）。
     两行都由 `tools/gen_plan_vectors.py --check` 逐个核对，写错一个数字当场报红；
     少写一项也会报红 —— 探测器扫不到它 = 死模式（那条断言从此永远不会红）。 -->
> **当前规模**：26 个向量（4 个加载成功 / 22 个整份拒绝）
> **拒绝分支**：22 条字节级分支（每一条都被至少一个向量覆盖）

（本仓没有对 `plan.bin` 向量设「用例数下限」—— 它的下限是**分支全覆盖**，
比「条数 ≥N」强得多：少一条分支 = **那一族畸形输入没人验证过**。）

本文件由 `ro/tools/gen_plan_vectors.py` 生成 —— 该脚本是 `spec/plan-layout.md` 的
**可执行孪生体**（Python 参考**编码器**），并用它**反向校验**已冻结的向量，
因此字节与期望值不会漂移。

## `expect` 的两种形态

| `kind` | 含义 | 校验方式 |
|---|---|---|
| `loaded` | 这份 `plan.bin` **应当被成功解码** | 逻辑计划**逐字段**相等 + `adapter_ids` / `plan_id` / `static_hash` 相等 |
| `rejected` | 这份 `plan.bin` **应当被整份拒绝** | 拒绝理由**含** `reason_contains` 里的关键词 |

> ⚠️ **拒绝理由的全文不是契约** —— 那是各端自己的措辞。
> 契约只是「它会因为**哪一条分支**被拒绝」→ 所以另记一个 `branch` 字段
> （分支 id 的全集见生成器里的 `REJECTION_BRANCHES`）。

> ⚠️ **「整份拒绝，绝不部分加载」是硬要求**（`spec/plan-layout.md` §2.1）：
> 一份计划要么**整份**可用，要么**整份**丢弃 ——
> 半份计划比没有计划更危险（它会让一部分 SDK 被编排、另一部分被漏掉，
> 而客户完全看不出发生了什么）。

## 谁来校验

`scripts/check-cocos-binding.sh`（主计划 T7.3）：

| 轮 | 判什么 |
|---|---|
| ① | **参考实现 ↔ 冻结向量**：`gen_plan_vectors.py --check`（重新生成一遍，逐字段比对） |
| ② | **跨端对账**：**各端**解码器解出来的结果 ↔ 本目录的 `expect`，**并且各端之间再互相对账** |
| ③ | **plan 布局常量四方对账**：Python 参考实现 ↔ Kotlin ↔ Swift ↔ TypeScript |

> ② 的两个调用方：
> - `scripts/check-cocos-binding.sh` —— 跑本机**跑得了的所有端**（TS 必有；
>   Kotlin 要 JDK 17；Swift 要 Swift 工具链），再做**端际互比**；
> - `scripts/check-plan-vectors.sh --only <端>` —— 在**该端自己的 CI 作业**里跑那一端
>   （`ci.yml` 的 kotlin core 作业跑 `--only kotlin`、swift core 作业跑 `--only swift`）。
>
> ⚠️ **为什么端际互比不能省**：只比「报告 vs 期望」抓不到「**两端一致地错**」——
> 而那正是本仓反复踩的形状（各端各写各的解码器、各自测试全绿，却解出不同的计划）。
>
> ⚠️ **怎么跑某一端的 runner** 只有**一份**实现：`scripts/lib/plan_runner.sh`
> （两个调用方共用它 → 不会各写一份然后漂掉）。
>
> runner 的命令行形状见 [`scripts/PLAN-RUNNER-CONTRACT.md`](../../scripts/PLAN-RUNNER-CONTRACT.md)。

> ⚠️ **为什么 ② 要单列一层，而不是「让各端自己测自己」**
> TS 端如果只用「TS 构造器 → TS 解码器」自测，它证明的只是
> 「TS 跟自己一致」—— 而 TS 编码侧的布局理解与 Python 参考编码器**不一致**时，
> 它照样全绿。
> → ② 把 **Python 编码出来的字节**喂给 **TS 解码器**，再拿结果与契约对账。
>
> **这条检查第一次真跑就抓到 4 处真缺陷**（全在参考编码器那一侧）：
> 「`entry_count = 33` 越界」那条向量实际编码的是 `entry_count = 1`
> （`entry_count` 参数**根本没接上**）；
> 「`requires_mask` 含未知位」那条向量实际编码出的是**合法**掩码；
> 另两条的期望关键词与字节**实际命中的分支**对不上。
> → 没有 ② 的话，TS 解码器会被**改成**去迎合错误的期望值。

## 还没覆盖的

- **Kotlin / Swift 两端还没有自己的 plan 解码向量断言**（下一步）。
  ✅ **2026-11-04：Swift 端已补** —— `core/swift/Tests/RoCoreHostTests/PlanLoaderVectorTests.swift`
  **直接读本目录的 `vectors.json`**（不是复制一份），对 26 条向量逐条断言：
  加载成功的逐字段相等、拒绝的 `branchId == expect.branch` 且理由含 `expect.reason_contains`，
  另有一条断言「22 条分支**全覆盖**且集合与契约相等」。
  ✅ **2026-11-04：Kotlin 端也已补** ——
  `core/kotlin/src/test/kotlin/com/ro/test/PlanRunnerVectorTest.kt`
  （26 条向量逐条复现 + runner 的失败语义：用法错 → 2、输入坏了 → 1）。
  ✅ **两端各还有一个 plan runner 可执行程序**（契约 §6.5）：
  Kotlin 的 Gradle `planRun` 任务、Swift 的 `ro-plan-runner` product。

  ⚠️ **本节原先记的差集（10 条）偏小** —— 2026-11-04 逐条实测是 **22 条里差 15 条**：
  - **一致 7 条**：`magic` / `format_version` / `core_abi_version` /
    `static_offset` / `static_hash` / `entry_count` / `field_mask`；
  - **会拒绝但给不出向量关键词 8 条**：`too_short` / `static_len_too_small` /
    `static_segment_overflow` / `dynamic_offset` / `dynamic_segment_overflow` /
    `static_len_mismatch` / `dynamic_too_short` / `dynamic_len_mismatch`
    —— 根因是**错误类型被共用**（`fileTooShort` 覆盖 6 个分支、`badSegmentLayout` 覆盖 3 个）
    → **「一致」的准确数字是 7 条，不是 17 条**；
  - **缺该检查 → 照常加载 6 条**（Swift）：`consent_mode` / `sdk_id` / `adapter_id` /
    `trigger` / `requires_mask` 未知位 / `on_condition_timeout`
    —— 即 Kotlin 会**整份拒绝**的畸形输入，Swift 会**照常加载**；
  - **1 项行为相反**：`dynamic_unknown_sdk` —— Kotlin / TS **整份拒绝**，
    Swift **静默忽略并计数** → ✅ **已裁决：改 Swift**
    （与另两端同口径整份拒绝；**规范与向量都不改**）
    → ✅ **2026-11-04 已落地**：Swift 端已改为整份拒绝。
  - **拒绝理由形态不同**（Swift 给 typed error，另两端给中文理由串）
    → ✅ 已解：Swift 的错误现在自带 `branchId` 与 `reason`（格式 `<branchId>: <中文理由>`），
    **runner 不再需要额外的映射层**；
  - **校验顺序不同**（Swift 的 `dynamic_offset` 与 `static_hash` 各提前 2 位）
    → ✅ 已对齐：Swift 的 22 条检查现按 Kotlin 的顺序执行。
  ⚠️ **另有两处此前没记的缺陷**：Kotlin 的 `readU32` 符号溢出
  （u32 ≥ 2^31 读出负数 → 6 项取值域判定失效 + 长度算术回绕 → 负 `entry_count`
  会让 `ArrayList(负容量)` **抛异常而不是拒绝**）→ ✅ **已修**（改无符号 + Long 算术）；
  Swift 的数组切片越界会 **trap（进程崩溃）**（违反「绝不允许崩溃」）
  → ✅ **已修**（切片全部改走带边界检查的 `slice(_:from:to:)`）。
  ⚠️ **补齐本身需要门禁**：`tools/check_cocos_binding.py` 的 constants 轮
  **不含** `max_sdk_id` / `max_adapter_id` / 三个枚举上界 / 两个掩码允许位
  → Swift 删掉这 6 项校验，**现有门禁一条都不会红**。
  → ✅ **2026-11-04 已补**：constants 轮扩到 **15 条常量**，
  且 **Swift 那 9 格原先是 `None`（"该端不单独声明"）现已全部改成抽取式**
  —— 因为 Swift 端既然做了那 6 项取值域校验，它的边界**必须**是一份显式常量
  （否则是内联数字：改了没人知道、门禁也管不着）。
  每个新格子在 `tools/selftest_cocos_binding.py` 都有**对应的变异**
  （红且点名那个常量名），外加一条「改名 → 抽不到」的变异。
- **`plan_id` 目前全是 16 个零字节** —— 规范说它应当是
  `uuidv5(NS_RO, static_hash)`，但**端上不校验**（只读出）→ 不影响解码。
