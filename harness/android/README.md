# `harness/android/` — Android 冷启动测量宿主

> **本目录是 Android 侧的**测量内核**：用 Jetpack Macrobenchmark 测冷启动 p95 / TTID，
> 产出 [`../PERF-REPORT-SCHEMA.md`](../PERF-REPORT-SCHEMA.md) 定义的 JSON。
> **它只产出数据**——阈值判定与 CI 门禁在 `ro-cli perf-gate`（主计划 T4.2），两者是同一份实现的两个入口。

---

## 1. 模块结构

```
harness/android/
  README.md                 ← 本文件
  thresholds.yaml           ← 闸门阈值（唯一来源，CLI 读它）
  ColdStartBenchmark.kt     ← Macrobenchmark：30 次冷启动
  PerfReportWriter.kt       ← 把样本写成 schema v1 的 JSON
```

**它是一个独立的 Gradle `benchmark` 模块**，不是 app 模块的一部分：

```kotlin
// harness/android/build.gradle.kts（示意）
plugins {
    id("com.android.test")   // ← 必须是 com.android.test，不是 com.android.library
    id("org.jetbrains.kotlin.android")
}
android {
    namespace = "com.ro.harness.android"
    compileSdk = 34
    targetProjectPath = ":app"          // ← 指到被测应用模块
    experimentalProperties["android.experimental.self-instrumenting"] = true
}
dependencies {
    implementation("androidx.benchmark:benchmark-macro-junit4:1.3.3")
    implementation("androidx.test.ext:junit:1.1.5")
}
```

> ⚠️ **不能用 `com.android.library`**。普通 library 模块会被 AAR 优化（未使用的代码被剥掉），
> 测出来的启动时间偏小 —— 这是最常见的「测出来的数好看得不像话」的成因。

---

## 2. 测量口径

| 项 | 取值 | 依据 |
|---|---|---|
| 指标 | `StartupTimingMetric` | 主计划 T0.4 |
| 迭代次数 | **30** | 主计划 T0.4：「连续 30 次冷启动」 |
| 启动模式 | `StartupMode.COLD`（每次迭代前停止进程 + 回桌面） | 真冷启动口径 |
| 编译模式 | `CompilationMode.None()`；**release 包的真实口径应为** `Partial(BaselineProfileMode.Require)` | 否则数字无法与 release 基线比较 |
| 丢弃次数 | 前 3 次（预热 / 磁盘缓存 / dex 优化噪声）；**samples 仍为 30 条** | 见 §4 |
| 输出 | `build/perf/perf-android.json` | schema v1 |

**TTID（可交互时间）**：`StartupTimingMetric` 在 API 29+ 会给出 `timeToFirstFrameNs`；
真正的 TTID 需要 app 侧打 `Trace.beginSection("TTID")` 标记，benchmark 侧用
`TraceSectionMetric` 采集。两者的区别必须在报告里对齐口径，否则数字不可比。

---

## 3. 跑法

```bash
# 连接设备（真机优先；模拟器只能用于冒烟，不能用于门禁）
adb devices

# 跑 30 次冷启动，报告落到 build/perf/perf-android.json
./gradlew :benchmark:connectedAndroidTest \
  -Pandroid.testInstrumentationRunnerArguments.package=com.example.game \
  -Pandroid.testInstrumentationRunnerArguments.annotation=com.ro.harness.android.ColdStartBenchmark

# 交给 CLI 判定（同一份 schema）
ro-cli perf-gate \
  --report build/perf/perf-android.json \
  --thresholds harness/android/thresholds.yaml
```

**建议的 CI 形态**（GitHub Actions，自带 runner + 物理设备农场）：

```yaml
- name: Cold start p95
  uses: reactivecircus/android-emulator-runner@v2   # 或自建设备农场
  with:
    api-level: 34
    arch: x86_64
    script: ./gradlew :benchmark:connectedAndroidTest -Pandroid.testInstrumentationRunnerArguments.package=${{ vars.APP_PACKAGE }}
- name: Perf gate
  run: ro-cli perf-gate --report build/perf/perf-android.json --thresholds harness/android/thresholds.yaml
```

> 设备农场是**真实成本项**（主计划 T1.10 的验收写的是「20 台设备」）。
> 没有设备农场时，只能跑单设备冒烟，**结论不可用于门禁**。

---

## 4. 样本与统计（必须与 iOS 侧一致）

| 统计量 | 方法 |
|---|---|
| p50 | 偶数个样本取中间两个的算术平均 |
| **p95** | **nearest-rank**：`sorted[ceil(0.95 * n) - 1]`（n = 30 → 第 29 个） |
| mean | 算术平均 |
| variance_pct | 样本标准差（n-1）/ 均值 × 100 |

> ⚠️ **不得用线性插值分位数**（`PERCENTILE.INC` 之类）。理由见 schema §3：
> ① 可手算复核；② 不产生样本里不存在的值；③ Kotlin 与 Swift 的插值实现可能有末位差异，
> nearest-rank 是纯整数下标，跨端无歧义。

**丢弃前 3 次的含义**：这 3 次的耗时**不写入 `samples`**，但 `samples.length` 仍为 30
（丢弃 3 次 + 采集 33 次）。`stats.count` 必须等于 `samples.length`。

---

## 5. 阈值（`thresholds.yaml`）

`thresholds.yaml` 是**扁平 `key: value` 映射**——`ro-cli perf-gate` 按字符串键取值，
嵌套结构会被判为「阈值必须是数值」。

| 键 | 值 | 来源 |
|---|---|---|
| `cold_start_p95_delta_ms` | **8** | 主计划 T1.10 / §6.2（冷启动增量 ≤8ms p95） |
| `cold_start_p50_delta_ms` | 8 | 与 p95 同口径（主计划未单列） |
| `package_size_delta_kb` | **120** | 主计划 T1.10 / §6.2（release AAB 增量 ≤120KB） |
| `memory_peak_delta_mb` | 8 | ⚠️ 主计划未规定数值 → 与 CLI 内置默认值一致，**首次真机测量后必须校准** |
| `failure_margin_pct` | 5 | ⚠️ **v1 的 `perf-gate` 尚未应用**（余量语义见 `PERF-REPORT-SCHEMA.md` §4.1 缺口 1） |
| `cold_start_p95_ms` / `ttid_ms` | 2000 / 1500 | 主计划 §6.2 绝对预算；⚠️ **v1 门禁只比增量，不读绝对值**（§4.1 缺口 2） |

> **阈值是配置，不是硬编码**（主计划 T4.2 验收）。改阈值 = 改这个 YAML，不改代码。
> `stats.variance_pct`（重复测量方差 <10%，主计划 T0.4）**目前也未参与门禁判定**（§4.1 缺口 3）——
> 现阶段方差是否达标要由人看报告。

---

## 6. 本环境限制（必须如实说明）

> ⚠️ **本环境无法进行任何真机测量。**
> 缺 Android SDK / NDK、缺 Gradle 依赖缓存、**无物理设备**、无客户 release 包。
>
> 因此：
> - 本目录交付的是**测量内核与阈值配置**，**不是测量结果**；
> - `thresholds.yaml` 里的阈值**尚未被任何一次真实测量验证**，目前只是「配置」；
> - 在接上真机 CI 之前，**任何冷启动数字都不得出现在对外材料或销售话术里**。
>
> 主计划 M0 的出口标准「归因工具链可重复产出数据」**只能在有真机的 CI 上验收**。

---

## 7. 与其它部分的关系

| 关联 | 说明 |
|---|---|
| `harness/PERF-REPORT-SCHEMA.md` | 输出契约（**先读**） |
| `harness/ios/` | iOS 侧同一 schema 的实现 |
| `crates/ro-cli`（`perf-gate` 子命令） | 阈值判定与 CI 门禁（T4.2）——**与本目录是同一份代码** |
| `spec/core-abi.md` | Core 是纯函数 → 测量口径可复现的前提（ADR-003） |
| 主计划 §6.2 | 关键指标定义与建议阈值 |
| 主计划 T1.10 | 性能与体积基线（M1 末卡死） |
