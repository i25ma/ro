# `harness/` — 冷启动性能测量宿主

> **本目录是冷启动 p95 的**测量内核**——它是 `ro-cli perf-gate` 的数据来源，不是另一套工具。**
> 测量与判定必须是同一份代码（主计划 T4.2 / §5(a)）。

---

## 目录

| 路径 | 内容 |
|---|---|
| [`PERF-REPORT-SCHEMA.md`](PERF-REPORT-SCHEMA.md) | **两端共用的输出 JSON 契约**（`schema_version = 1`）——先读这份 |
| [`android/`](android/) | Android：Jetpack Macrobenchmark（`ColdStartBenchmark`）+ `thresholds.yaml` |
| [`ios/`](ios/) | iOS：`XCTApplicationLaunchMetric` XCTest + Instruments 采样 + `thresholds.yaml` |

## 三条硬约束

1. **同一份代码**：`harness/` 产出的 JSON 就是 `ro-cli perf-gate` 消费的 JSON。
   **不允许**为了方便另写一个"给 CI 看的简化版"输出——两份数字会漂移。
2. **同一份 schema**：两端产出 [`PERF-REPORT-SCHEMA.md`](PERF-REPORT-SCHEMA.md) 定义的结构，
   字段名、单位、统计方法逐字一致。**统计方法（p95 = nearest-rank）不得各端各写一套**。
3. **阈值是配置，不是代码**：阈值全部在 `thresholds.yaml` 里，闸门读配置，不硬编码。

## 本环境的真实状态（必须写进任何对外材料）

> ⚠️ **本仓库当前环境无法进行真机测量。**
> 缺 Android SDK、缺 macOS / Xcode、无物理设备、无客户 release 包。
> 因此：
> - `harness/` 里交付的是**测量内核与配置**，**不是测量结果**；
> - 两端的 `thresholds.yaml` 是**配置值**（来自主计划的预算），**尚未被任何一次真实测量验证过**；
> - 在接上真机 CI 之前，**任何冷启动数字都不应出现在对外材料里**。
>
> 这是有意为之：主计划的 M0 出口标准要求「归因工具链可重复产出数据」，
> 而这一条**只能在有真机的 CI 上验收**。详见各端 README 的「本环境限制」一节。

## 关联

| 关联 | 说明 |
|---|---|
| 主计划 §6.2 | 关键指标定义与建议阈值（冷启动 p95 ≤2000ms、RO 自身开销 ≤8ms / ≤120KB / ≤150KB） |
| 主计划 T0.4 / T0.5 | 两端测量内核的首次实现（**只出数据**，不出 CLI） |
| 主计划 T4.2 | `ro-cli perf-gate` 子命令 + 阈值判定 + CI 门禁（**同一份代码**） |
| 主计划 T1.10 | 性能与体积基线（M1 末卡死：Android AAB ≤120KB、iOS 二进制 ≤150KB、冷启动 ≤8ms p95） |
| ADR-003 / ADR-004 | Core 纯函数（测量口径可复现的前提）、CLI 用 Rust（无包体约束） |
