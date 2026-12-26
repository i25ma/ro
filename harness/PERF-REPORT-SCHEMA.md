# RO Perf Report Schema v1

> **本文件是 Android 与 iOS 两个性能测量宿主共用的**唯一**输出契约。**
> `ro-cli perf-gate`（主计划 T4.2）读取的就是这份 JSON——**两端产出同一份 schema，不允许各自定义**。

- **schema 版本**：`schema_version = 1`
- **消费方**：`ro-cli perf-gate`（CI 阈值判定 + 门禁）、云端看板（可选上传）
- **产出方**：`harness/android/`（Macrobenchmark）、`harness/ios/`（XCTApplicationLaunchMetric + Instruments）
- **状态**：冻结。字段语义变更必须升 `schema_version`

---

## 1. 完整示例

```json
{
  "schema_version": 1,
  "platform": "android",
  "device": {
    "model": "Pixel 6a",
    "os_version": "Android 14 (API 34)",
    "ram_class": "6gb"
  },
  "metric": "cold_start_p95_ms",
  "samples": [
    { "iteration": 1, "value_ms": 1180.4 },
    { "iteration": 2, "value_ms": 1203.9 }
  ],
  "stats": {
    "count": 30,
    "p50": 1200.0,
    "p95": 1500.0,
    "mean": 1220.0,
    "variance_pct": 4.1
  },
  "baseline": {
    "p50": 1180.0,
    "p95": 1450.0
  },
  "delta": {
    "p50_ms": 20.0,
    "p95_ms": 50.0
  },
  "generated_at": "2026-10-26T00:00:00Z"
}
```

---

## 2. 字段定义

### 2.1 顶层

| 字段 | 类型 | 必填 | 说明 |
|---|---|:-:|---|
| `schema_version` | int | ✅ | 恒为 `1`。`perf-gate` 按此字段选择解析分支 |
| `platform` | string | ✅ | `"android"` \| `"ios"`。**决定 `samples[].value_ms` 的语义**（见 §2.3） |
| `device` | object | ✅ | 测量设备信息，见 §2.2 |
| `metric` | string | ✅ | `"cold_start_p95_ms"` \| `"ttid_ms"` \| `"package_size_kb"` \| `"memory_peak_kb"`，见 §2.3 |
| `samples` | array | ✅ | 原始样本，**按 iteration 升序**；见 §2.4 |
| `stats` | object | ✅ | 样本统计量，**由 samples 推导**，见 §2.5 |
| `baseline` | object | ❌ | 基线统计量；缺省表示"本次无基线可比" |
| `delta` | object | ❌ | 与 baseline 的差值；**缺 `baseline` 时必须缺 `delta`** |
| `generated_at` | string | ✅ | ISO-8601 UTC 时间戳，形如 `2026-10-26T00:00:00Z`（**秒精度**） |

### 2.2 `device`

| 字段 | 类型 | 必填 | 说明 |
|---|---|:-:|---|
| `model` | string | ✅ | 设备型号，例如 `"Pixel 6a"` / `"iPhone 12"`。**归一化到可比粒度**（同型号不同存储/网络版本视为同一型号） |
| `os_version` | string | ✅ | 系统版本，例如 `"Android 14 (API 34)"` / `"iOS 17.5"` |
| `ram_class` | string | ✅ | 内存档位标签，例如 `"4gb"` / `"6gb"` / `"8gb"`。**用于跨设备横向比较的分桶键**；无法判定时填 `"unknown"` |

> **为什么必须有 `device`**：冷启动 p95 与内存峰值强依赖机型与内存档位。
> 没有设备维度的数字无法与历史基线比较，也无法在看板里做归因。

### 2.3 `metric` 的取值与单位

| `metric` | `value_ms` 的语义 | 单位 | 典型产出方 |
|---|---|---|---|
| `cold_start_p95_ms` | **单次冷启动耗时**（进程创建 → 首帧完成）。`stats.p95` 即这条指标本身的 p95 | ms | 两端 |
| `ttid_ms` | Time To Interactive：进程创建 → 内容可交互 | ms | 两端 |
| `package_size_kb` | 产物大小 | **KB** | 构建产物 diff |
| `memory_peak_kb` | 峰值常驻内存 | **KB** | Instruments / `dumpsys meminfo` |

> ⚠️ **单位陷阱**：`metric` 决定 `value_ms` 与 `stats` 各字段的单位。
> `package_size_kb` / `memory_peak_kb` 的 `samples[].value_ms` 字段名保留不变（schema 冻结的代价），
> 但其数值单位是 **KB**。`perf-gate` 必须按 `metric` 解释，不得一律按 ms 处理。
> `stats` 中的 `p50` / `p95` / `mean` 同理。

### 2.4 `samples[]`

| 字段 | 类型 | 必填 | 说明 |
|---|---|:-:|---|
| `iteration` | int | ✅ | 迭代序号，**从 1 开始、连续、不跳号** |
| `value_ms` | number | ✅ | 该次迭代的测量值。**保留 1 位小数**（Android） / 2 位（iOS）皆可，但**同一份报告内精度必须一致** |

**样本数**：冷启动类指标 **固定 30 次**（主计划 T0.4 / T0.5 验收：连续 30 次冷启动）。
`package_size_kb` / `memory_peak_kb` 的样本数由测量方式决定（通常为 1）。

> **样本必须落盘**：只报 `stats` 会让「这 30 次里有没有异常值」无法事后审计。
> `stats` 是 `samples` 的**确定性函数**——任何人拿 `samples` 重算都必须得到完全相同的 `stats`。

### 2.5 `stats`

| 字段 | 类型 | 必填 | 说明 |
|---|---|:-:|---|
| `count` | int | ✅ | 样本数，必须等于 `samples.length` |
| `p50` | number | ✅ | 中位数 |
| `p95` | number | ✅ | **nearest-rank**（见 §3） |
| `mean` | number | ✅ | 算术平均 |
| `variance_pct` | number | ✅ | 变异系数 = 样本标准差 / 均值 × 100（%），保留 1 位小数 |

> **`variance_pct` 的验收含义**：主计划 T0.4 要求「重复测量方差 < 10%」。
> **v1 的 `perf-gate` 尚未读这一项**（见 §4.1 缺口 3）——
> 在它被接入门禁之前，**方差是否达标要由人看报告**，
> 不能拿一个方差 30% 的数字去卡发版。

### 2.6 `baseline` / `delta`

`baseline` 与 `delta` 都是**可选的**（只测一次、没有对照时，两者都省略）。
**键名随 `metric` 变化**——`ro-cli perf-gate` 按固定键名取值，两边必须一致：

| `metric` | `baseline` 键 | `delta` 键 | `delta` 单位 |
|---|---|---|---|
| `cold_start_p95_ms` | `p50` / `p95` | `p50_ms` / `p95_ms` | ms |
| `ttid_ms` | `p50` / `p95` | `p50_ms` / `p95_ms` | ms |
| `package_size_kb` | `kb` | `kb` | KB |
| `memory_peak_kb` | `mb` | `mb` | **MB**（见下） |

> ⚠️ **内存指标的单位不一致，是 v1 门禁的既有约定**：样本值 `value_ms` 用 **KB**，
> 而 `delta.mb` 用 **MB**。这是 `perf-gate` 当前读取的键名，
> schema 在此**如实记录**，以免两份文档各说各话。统一单位需要升 `schema_version`。

**规则**：

1. `baseline` 与 `delta` **都是可选的**。只测一次、没有对照时，两者都省略。
2. `delta` 的各键**由 `stats` 与 `baseline` 推导**，不得独立填写——必须满足
   `delta.p95_ms == stats.p95 - baseline.p95`（容差 0.5ms）与
   `delta.p50_ms == stats.p50 - baseline.p50`（容差 0.5ms）；
   `delta.kb` / `delta.mb` 同理。
3. **有 `baseline` 必有 `delta`；有 `delta` 必有 `baseline`**。
4. `baseline` 必须来自**同一台设备、同一 `metric`、同样的样本数**——否则 delta 无意义。
   跨设备比较通过 `device` 维度的看板做，**不通过 baseline/delta 做**。
5. 只写 `metric` 对应的键；**不要写不属于该 `metric` 的 delta 键**
   （多余的键会被门禁忽略，但会让报告的含义变模糊）。

---

## 3. 统计方法（必须逐字实现）

### 3.1 p95：nearest-rank on 30 samples

```
n = samples.length                      # 冷启动固定为 30
rank = ceil(0.95 * n)                  # n = 30 → rank = 29
p95  = sorted(samples)[rank - 1]        # 升序排序后取第 29 个（1-indexed）
```

| n | rank | 取第几个（1-indexed） |
|---:|---:|---:|
| 30 | 29 | 29 |
| 20 | 19 | 19 |
| 1 | 1 | 1 |

> **为什么用 nearest-rank 而不是线性插值**：
> ① **可手算、可复核**——客户在 issue 里贴一行数就能核对，不需要跑代码；
> ② **不产生样本里不存在的值**——插值出的 p95 可能是一个从未测到过的数字；
> ③ **两端实现必须逐位一致**——Kotlin 与 Swift 的插值实现可能有末位差异，
>   nearest-rank 是纯整数下标，跨端无歧义。
>
> ⚠️ **不得改用其它分位数算法**（线性插值 / 中位数平均 / Excel 的 `PERCENTILE.INC`）。
> 改了就是两个平台的数字对不上，门禁结论也会跟着漂。

### 3.2 p50

样本数为偶数时取**中间两个值的算术平均**（`n = 30` → 第 15 与第 16 个的平均）。
样本数为奇数时取正中值。

### 3.3 mean 与 variance_pct

```
mean   = sum(samples) / n
stdev  = sqrt( sum((x - mean)^2) / (n - 1) )     # 样本标准差（n-1）
variance_pct = stdev / mean * 100
```

---

## 4. `ro-cli perf-gate` 如何消费这份 JSON

> **CLI 子命令 + 阈值判定 + CI 门禁三者是同一份代码**（主计划 T4.2），
> 与本目录的测量宿主是**同一份实现的两个入口**——不允许另起一套。

```
ro-cli perf-gate --report perf-android.json --thresholds harness/android/thresholds.yaml
```

**判定流程（v1 实现的事实）**：

```
for report in reports:
    1. 读取 report.delta（没有 delta 的指标直接跳过，并记入 skipped）
    2. 按固定映射比较：
         delta.p95_ms → 阈值 cold_start_p95_delta_ms
         delta.p50_ms → 阈值 cold_start_p50_delta_ms
         delta.kb     → 阈值 package_size_delta_kb
         delta.mb     → 阈值 memory_peak_delta_mb
    3. observed <= limit 即通过；任一不通过 → fail build
```

**退出码**：`0` = 全部通过；`1` = 至少一项超阈值；`2` = 输入不合法（schema 不匹配 / 文件缺失 / 阈值文件解析失败）。

### 4.1 三处缺口的现状（**如实记录，别当成已生效**）

| # | 缺口 | 现状 | 影响 |
|---|---|---|---|
| 1 | **失败余量未应用** | 阈值文件里的 `failure_margin_pct` **不生效** —— 门禁认的键是 `margin_pct`，两个名字对不上 | 阈值就是判定线，没有 5% 的噪声缓冲。要生效就得**改键名**（那会让增量判定线从 8ms 变成 8.4ms）→ 属判定口径变更，不是纯 bug 修复，留给 T4.2 收口时定 |
| 2 | ~~绝对阈值未比较~~ | ✅ **2026-12-27 已闭合**。原先平台阈值文件写的是 `cold_start_p95_ms`，而 CLI 认的是 `cold_start_p95_abs_ms` → **这一项从未被读**；再加上 CLI 用 `f64::MAX` 当「未设上限」的哨兵（它是**有限的**！）→「没配就不判」那道检查**从不生效** → 每次绝对检查都拿 1.797e308 当阈值**恒过**。现在：键名对齐 + 哨兵改成 `INFINITY` + 平台文件给出 `cold_start_p95_abs_ms: 2000` → **主计划 §6.2 的 ≤2000ms 预算真的在把关** | 已闭合。**教训**：一份看着「配过了」的阈值，如果键名对不上实际读取方，它就只是一行注释 |
| 3 | ~~报告可信度未参与判定~~ | ✅ **2026-12-27 已闭合**。CLI 一直读 `stats.variance_pct`，但平台阈值文件**整个替换**了内置默认值 → `variance_pct_max`（≤10%）被悄悄丢掉 → 判定时拿 `inf` 去比 → **恒过**。现在阈值文件改为**覆盖**语义 → 方差预算回到生效状态 | 已闭合。**教训**：「平台文件覆盖默认值」是文档里写着的语义，实现没跟上 —— 这类缺口不会自己暴露，只会在某天被人当成「本来就宽松」 |

> 这三条是本目录（测量侧）与 `perf-gate`（判定侧）之间的接口缺口，
> 已在此登记，避免两份文档各说各话。补齐它们属于 T4.2 的收口工作。

---

## 5. 变更规则

| 变更 | 是否需要升 `schema_version` |
|---|---|
| 新增**可选**字段 | 否 |
| 新增**必填**字段 | **是** |
| 修改字段语义 / 单位 / 统计方法 | **是**（且必须同步改本文件与两端实现） |
| 删除字段 | **是** |

> **两端产出的 JSON 必须能被同一个 `perf-gate` 读**——这是本 schema 存在的唯一理由。
> 任何一端想加字段，必须先在这里加，再改那一端。
