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
| ② | **跨端对账**：TS 解码器解出来的结果 ↔ 本目录的 `expect` |
| ③ | **plan 布局常量四方对账**：Python 参考实现 ↔ Kotlin ↔ Swift ↔ TypeScript |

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
  ⚠️ 已知会红的点：Swift 的 `PlanLoader` **没有**校验
  `requires_mask` 的未知位、`sdk_id` / `adapter_id` / `trigger` /
  `on_condition_timeout` / `consent_mode` 的取值范围 ——
  也就是说 Kotlin 会**整份拒绝**的畸形输入，Swift 会**照常加载**。
  → 补断言时会把这份差异**逐条列出来**，由合同决定「改 Swift」还是「改规范」。
- **`plan_id` 目前全是 16 个零字节** —— 规范说它应当是
  `uuidv5(NS_RO, static_hash)`，但**端上不校验**（只读出）→ 不影响解码。
