# Golden Runner 契约（Kotlin / Swift / 后续 TypeScript）

> **本文件是端上 Core 与 CI 之间的接口契约。**
> 实现方（`core/kotlin`、`core/swift`、`core/typescript`）只需实现本文档描述的
> 「golden runner」，`scripts/check-golden.sh` 就能自动完成跨端逐字节比对。
> **不要在 CI 里写死任何一份实现的具体调用方式**——CI 只依赖下面这条契约。

---

## 1. 为什么要有 runner

三份 Core 实现（Kotlin / Swift / TypeScript）共享唯一的行为契约
`golden/core/vectors.json`。但 CI 不能直接跑 Kotlin/Swift 的单元测试来比对，
因为：

- 三端的测试框架、运行方式、语言运行时都不同；
- 单元测试的输出格式各不相同，无法直接 diff；
- 端上实现尚未落地时，CI 必须是绿的。

因此约定：**每份实现提供一个最小的「golden runner」**——一个可执行的命令，
读入向量文件、跑自己的 Core、输出一份**规范化文本**。比对就退化成一次 `diff`。

---

## 2. Runner 命令

| 实现 | 命令 | 工作目录 |
|---|---|---|
| Kotlin | `./gradlew --quiet --console=plain goldenRun --args="--vectors <VECTORS> --out <OUT>"` | `core/kotlin` |
| Swift | `./build/debug/ro-golden-runner --vectors <VECTORS> --out <OUT>` | `core/swift` |
| TypeScript | `node src/golden-runner.ts --vectors <VECTORS> --out <OUT>` | `core/typescript` |

> TypeScript 侧 **没有构建步骤** —— Node 从 22.18 起默认开启 **类型擦除**
> （type stripping），`.ts` 可以直接跑。因此命令里是 `src/` 而不是 `dist/`。
> 它的**运行时依赖为零**（`package.json` 的 `dependencies` 是空的），
> devDependency 只有 `typescript` 与 `@types/node`（类型检查用）。

参数（各端一致）：

| 参数 | 含义 |
|---|---|
| `--vectors <path>` | `golden/core/vectors.json` 的绝对路径 |
| `--out <path>` | 规范化输出的写入路径（文件不存在则创建，覆盖则覆写） |

> 路径一律用**绝对路径**传入，避免工作目录差异导致找不到文件。
>
> ⚠️ 三端的 runner **都额外支持 `--latch-event`**（默认**关闭**）——
> 它的用途见下面第 3 节的「闩锁口径」。

## 3. Runner 行为

1. 读入 `--vectors` 指定的 JSON（结构见 `golden/core/README.md`）；
2. **构造 plan 时，`entry_count` 必须取自 JSON 的 `plan.entry_count` 字段，
   绝不能用 `entries.count` 代替。** 这不是细节：语料里有**故意非法**的向量
   （`v017_illegal_entry_count` 声明 99 却只有 1 个条目），Core 正是靠
   `entry_count > 32` 判定「非法输入 → 返回空动作集」。用 `entries.count`
   代替会让这条用例静默失效——非法 plan 会被当成合法 plan 处理，
   **而 CI 不会报错**。
   同理，`plan.entries` 的条目顺序必须**原样保留**（它是拓扑序，Core 不重排）。
3. **对每个 vector 的每个 case**：
   - 按 `case.state` 构造 `RoState`；
   - **闩锁口径**：`triggered_mask` **直接用 `case.state.triggered_mask` 的值**，
     **不要**自己 OR 上 `bit(case.event)`；
   - 以 `case.event` / `case.now_ms` / `case.state` 调用自己的 Core 入口；
   - 收集返回的动作序列；
4. 按下面第 4 节的格式写入 `--out`；
5. 以退出码 `0` 结束。

> **闩锁口径为什么不是「OR 上 `bit(event)`」**：
> 冻结向量**已经把宿主的闩锁状态烘焙进 `case.state.triggered_mask`**，
> 而有几条用例故意用 `triggered_mask = 0` 表达「这个 trigger 还没到」。
> 若 runner 再无条件 OR 上 `bit(event)`，就会把「trigger 还没到」误当成「trigger 已到」，
> 从而 **产出本不该产出的 INIT**，与 `expect` 不符。
>
> ⚠️ **冲突面有多大是算出来的，不是写死的** ——
> 具体条数见 [`golden/core/README.md`](../golden/core/README.md) 的**真源块**
> （「闩锁冲突」那一行），由 `tools/gen_core_vectors.py --check` 逐个核对；
> 三端测试各自**独立实算**（同一条用例跑两次 Core、取差集），
> 再与 runner 报告的条数对账。
>
> 参考实现（`ro/tools/gen_core_vectors.py`，冻结向量的生成者）**不设置这个位**，
> 且它能复现全部冻结用例 —— 所以三端一律 **默认按向量的 `triggered_mask` 原样使用**，
> 把「是否由 runner 代劳置位」交给一个显式开关 `--latch-event`（**默认关闭**）。
>
> ⚠️ **各端口径必须一致**，否则 `scripts/check-golden.sh` 的逐字节比对会失败。

> **Runner 不负责判定对错**。「期望值」由 `vectors.json` 里的 `expect` 负责；
> runner 只负责如实输出「我的实现算出了什么」。比对由 CI 做。

## 4. 规范化输出格式

**每行一个 case**，格式固定：

```
<vector_id>/<case_name>: <action>,<sdk_id>,<reason> | <action>,<sdk_id>,<reason> | ...
```

规则：

| 规则 | 说明 |
|---|---|
| 字段顺序 | 固定 `action,sdk_id,reason`，**不得**增删字段 |
| 字段值 | 一律**数值**（不是枚举名字）：`action` ∈ [0,3]、`sdk_id` ∈ [0,31]、`reason` ∈ [0,11] |
| 分隔符 | 多个动作用 `空格 + 竖线 + 空格`（` | `）连接 |
| **怎么分开用例名与动作** | 用 **最后一个** 冒号 —— `<case_name>` 里 **可能含冒号**（例如 `logged out -> pending (a logout must not skip it either: the user may log in later)`），而动作部分（`a,s,r | a,s,r`）**永远不含冒号**。⚠️ 因此 **不能**假设「整行只有一个冒号」 |
| 无动作 | 该行冒号后为空（行尾不留空格），例如 `v001_consent_gate/already executed -> no action:` |
| 行尾 | `LF`（`\n`），文件末尾**保留**最后一个换行符 |
| 行顺序 | 与 `vectors.json` 中 vector / case 的**数组顺序完全一致**，不排序、不分组 |
| 编码 | UTF-8，不带 BOM |
| 空行 | 不输出空行 |

示例（`golden/core/vectors.json` 的前两条 case）：

```
v001_consent_gate/consent granted -> init appsflyer: 1,0,8
v001_consent_gate/consent denied -> skip with reason consent_denied: 2,0,1
```

## 5. 一致性判定

- CI 跑各端 runner，用 `diff`（字节级）比对各份输出；
- 不一致 → CI 失败，并打印**第一处不同的行号与内容**；
- **Kotlin 或 Swift** runner 缺失 → CI 打印 SKIP 并通过（端上实现由并行工作流交付，
  落地后无需改动 CI 即刻生效）；
- **TypeScript** runner 缺失 → 只少比一端（其余端照常比对），并打印说明
  这一端由哪个 CI job 闭合 —— 不能因为「少一端」就让整项变成跳过。

## 6. 自检建议

实现方在本地可以用下面的方式自测（不依赖 CI）：

```bash
scripts/check-golden.sh
```

脚本会自动定位各端的 runner 并完成比对。

TypeScript 端还可以单独跑自己的那一份：

```bash
cd core/typescript
node src/golden-runner.ts --vectors ../../golden/core/vectors.json --out /tmp/ts.out
```

它**必须**与 Kotlin / Swift 的输出逐字节相同（**行数 == 向量文件里的用例数** —— 不写死条数，
条数是向量文件说了算）。
