# `harness/ios/` — iOS 冷启动测量宿主

> **本目录是 iOS 侧的**测量内核**：用 `XCTApplicationLaunchMetric` + Instruments 采样测冷启动 p95 / TTID，
> 产出 [`../PERF-REPORT-SCHEMA.md`](../PERF-REPORT-SCHEMA.md) 定义的 JSON——
> **与 Android 侧完全同一份 schema**，这是 `ro-cli perf-gate` 能用一套代码吃两端报告的前提。

---

## 1. 模块结构

```
harness/ios/
  README.md                 ← 本文件
  thresholds.yaml           ← 闸门阈值（唯一来源，CLI 读它）
  ColdStartLaunchTests.swift  ← XCTest：XCTApplicationLaunchMetric，30 次冷启动
  PerfReportWriter.swift    ← 把样本写成 schema v1 的 JSON（与 Android 侧逐字等价）
```

**它是独立的 XCTest target**（`com.apple.product-type.bundle.ui-testing` 或普通 unit-test target），
**不是** app target 的一部分——被测 App 是客户工程，通过 `RO_APP_BUNDLE_ID` 指定。

---

## 2. 测量口径

| 项 | 取值 | 依据 |
|---|---|---|
| 指标 | `XCTApplicationLaunchMetric`（进程创建 → 应用可交互） | 主计划 T0.5 |
| 迭代次数 | **30** | 主计划 T0.5；与 Android 侧严格对齐 |
| 启动方式 | 每次迭代前 `app.terminate()` → `app.launch()`（真冷启动） | — |
| 逐次值来源 | `.xcresult` → `xcrun xcresulttool` 导出逐次 measurement（秒 → 毫秒） | — |
| 输出 | `$RO_PERF_OUT/perf-ios.json` | schema v1 |

### Instruments 采样（与 XCTest 互补）

XCTest 给的是**端到端启动耗时**；Instruments 给的是**过程分解**（谁在抢首帧）。
两者在 RO 里的分工：

| 手段 | 回答什么 | 用在哪 |
|---|---|---|
| `XCTApplicationLaunchMetric` | 冷启动 p50 / p95（门禁用） | CI 门禁 |
| Instruments `App Launch` 模板 | 哪些 SDK 贡献了多少 ms（**归因表**） | 主计划 T0.6 的《基线归因表 v1》 |

```bash
# 冷启动过程采样（30 次循环由脚本驱动，单次采样看分解）
xcrun xctrace record \
  --template 'App Launch' \
  --device 'iPhone 12' \
  --launch -- <app-path> \
  --output app-launch.trace

# 从 trace 里取各 SDK 的 init 耗时 → 填主计划 §6.1 的归因表
xcrun xctrace export --input app-launch.trace --xpath '/trace-toc/run[@number="1"]/data/table[@schema="os-signpost"]' > signpost.json
```

> **Instruments 采样结果不直接进 perf-gate**——它是**归因**数据（哪个 SDK 拖慢了多少），
> 不是**门禁**数据（整体冷启动是多少）。两者混在一起会让门禁数字失去意义。

---

## 3. 跑法

```bash
# 真机（门禁口径必须用真机；模拟器只能冒烟）
xcodebuild test \
  -project Game.xcodeproj \
  -scheme GamePerf \
  -destination 'platform=iOS,name=iPhone 12,OS=17.5' \
  -resultBundlePath build/perf/game.xcresult \
  RO_APP_BUNDLE_ID=com.example.game \
  RO_PERF_OUT=build/perf

# 导出逐次值 → 写 JSON → 交给 CLI 判定
xcrun xcresulttool get --path build/perf/game.xcresult --format json > build/perf/raw.json
ro-cli perf-gate \
  --report build/perf/perf-ios.json \
  --thresholds harness/ios/thresholds.yaml
```

**非 macOS 环境的行为**（主计划 §2.2.2(f)）：

```
$ ro-cli perf-gate --platform ios
error: iOS performance gate requires macOS with Xcode.
  detected: linux-x86_64, xcodebuild not found
  hint: run this job on a macOS runner (e.g. macos-14).
        Android gate works on any platform with the Android SDK.
```

**必须给可执行的提示，不能 panic，也不能假装通过**——一个在 Linux 上"通过"的 iOS 门禁
比没有门禁更危险。

---

## 4. 真机 vs 模拟器

| | 真机 | 模拟器 |
|---|---|---|
| 能否用于门禁 | ✅ | ❌（只能冒烟） |
| 数字代表性 | 高 | 低（无真实磁盘 / CPU 竞争 / 温度） |
| 成本 | 需要设备农场 | 免费 |

> 主计划 T1.10 的验收写的是「**20 台设备**」。没有设备农场时，
> iOS 侧只能出「单机冒烟数据」，**不能作为 p95 结论**。

---

## 5. 样本与统计（必须与 Android 侧一致）

| 统计量 | 方法 |
|---|---|
| p50 | 偶数个样本取中间两个的算术平均 |
| **p95** | **nearest-rank**：`sorted[ceil(0.95 * n) - 1]`（n = 30 → 第 29 个） |
| mean | 算术平均 |
| variance_pct | 样本标准差（n-1）/ 均值 × 100 |

`PerfReportWriter.swift` 与 `PerfReportWriter.kt` 是**同一套算法的两份实现**——
这是有意的：两端都要能在本地独立跑，共享一份代码反而会引入额外的构建依赖。
**一致性由 schema + 本节的公式保证，不由"共享代码"保证**（见 schema §3）。

---

## 6. 阈值（`thresholds.yaml`）

`thresholds.yaml` 是**扁平 `key: value` 映射**——`ro-cli perf-gate` 按字符串键取值，
嵌套结构会被判为「阈值必须是数值」。

| 键 | 值 | 来源 |
|---|---|---|
| `cold_start_p95_delta_ms` | **8** | 主计划 T1.10 / §6.2（冷启动增量 ≤8ms p95） |
| `cold_start_p50_delta_ms` | 8 | 与 p95 同口径（主计划未单列） |
| `package_size_delta_kb` | **150** | 主计划 T1.10 / §6.2（iOS 二进制增量 ≤150KB） |
| `memory_peak_delta_mb` | 8 | ⚠️ 主计划未规定数值 → 与 CLI 内置默认值一致，**首次真机测量后必须校准** |
| `failure_margin_pct` | 5 | ⚠️ **v1 的 `perf-gate` 尚未应用**（见 `PERF-REPORT-SCHEMA.md` §4.1 缺口 1） |
| `cold_start_p95_ms` | 2000 | 主计划 §6.2 绝对预算；⚠️ **v1 门禁只比增量，不读绝对值**（§4.1 缺口 2） |
| `ttid_ms` | 400 | 产品说明 §3.1（iOS 感知可交互 ≤400ms）；同样 v1 未参与判定 |

---

## 7. 本环境限制（必须如实说明）

> ⚠️ **真机测量仍然做不了 —— 缺的是设备，不是工具。**
>
> | 条件 | 状态（2026-12-27） |
> |---|---|
> | macOS | ✅ 15.6.1（darwin 24.6.0 · arm64） |
> | Xcode | ✅ **26.3（17C529）**，`/Applications/Xcode-26.3.0.app`（与 26.2 并存，**未改 `xcode-select`**） |
> | `xctrace` / `xcresulttool` | ✅ 随 Xcode 26.3 可用 |
> | **物理 iOS 设备** | ❌ **没有** —— 缺这一项，真机口径的测量一条都做不了 |
> | 客户 release 包 | ❌ 没有（不影响本目录：它测的是仓里的宿主 App） |
>
> 因此：
> - 模拟器上可以跑通**整条测量链**（`harness/ios/run-acceptance.sh` 一条命令），
>   包括 30 次冷启动的逐次样本导出与 `ro-cli perf-gate` 判定；
> - 但模拟器的数字**不能**作为 p50 / p95 结论（无真实磁盘 / CPU 竞争 / 温度），
>   也不能满足主计划 T1.10 的「20 台设备」口径；
> - 所以：**任何 iOS 冷启动数字在接上真机之前都不得出现在对外材料里**。
>
> 主计划 M0 的出口标准「归因工具链可重复产出数据」**只能在有真机的 CI 上验收**。

---

## 8. 与其它部分的关系

| 关联 | 说明 |
|---|---|
| `harness/PERF-REPORT-SCHEMA.md` | 输出契约（**先读**） |
| `harness/android/` | Android 侧同一 schema 的实现 |
| `crates/ro-cli`（`perf-gate` 子命令） | 阈值判定与 CI 门禁（T4.2）——**与本目录是同一份代码** |
| 主计划 §6.1 | 基线归因表模板（Instruments 采样的落点） |
| 主计划 T1.10 | 性能与体积基线（M1 末卡死） |
