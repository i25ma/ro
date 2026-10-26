# Phase 1 任务矩阵（M0–M5 · 47 个任务）

> **本表是 Phase 1（M0–M5）47 个任务的公开摘录**：任务名与依赖派生自主计划 §4.1，
> **产物路径**写的是本仓（`ro`）里对应的位置，**状态**是可核对的事实陈述。
>
> 主计划全文在内部工作区的私有 `doc/` 目录，不随公开仓发布——见 [`README.md`](README.md)。

- **快照日期**：2026-10-26
- **对应主计划**：v2.7 §4.1
- **任务总数**：47（T0.x 11 · T1.x 10 · T2.x 6 · T3.x 9 · T4.x 5 · T5.x 6）

---

## 状态图例

| 状态 | 含义 |
|---|---|
| **`已实现`** | 产物已在本仓落地，且验收要点可被直接检查 |
| **`部分实现`** | 骨架或部分产物已落地，**验收尚未闭环** |
| **`未开始`** | 快照时本仓内无对应产物（并行推进中，或尚未排到） |
| **`受阻（需真机或客户）`** | **本环境无法完成验收**：需要真机 / 真实客户 SDK 二进制 / Xcode 或 Android SDK / cosign 签名 / 客户签署 |

> **只有 `已实现` 计入完成。** `部分实现` 与 `未开始` 都**不算**做完了；
> `受阻（需真机或客户）` 是**环境限制**，不是"做不了"——这些任务的设计是成立的，
> 只是**验收证据必须来自真机或客户侧**，本环境拿不到就不标完成。

**分布**：已实现 4 · 部分实现 11 · 未开始 15 · 受阻 17。

---

## M0（W1–W2）· 基线、选型与骨架

| ID | 任务 | 里程碑 | 依赖 | 本仓产物路径 | 状态 |
|---|---|---|---|---|---|
| T0.1 | 完成 D1–D6 六项决策并记录到 ADR | M0 | — | `docs/adr/ADR-001.md` … `ADR-010.md`、`docs/adr/README.md` | **已实现** |
| T0.2 | 建立开源仓与私有仓骨架（含 §2.7.2 断言 1/2/3 作为 CI 作业） | M0 | T0.1 | `LICENSE`、`NOTICE`、`CONTRIBUTING.md`、`spec/`、`crates/`、`core/`、`adapters/`、`golden/`、`fixtures/`、`harness/`、`docs/` | **部分实现** |
| T0.3 | CI 基建：双端构建 + PR 门禁 + 产物归档 | M0 | T0.2 | `.github/workflows/ci.yml`、`codeql.yml`、`release.yml` | **部分实现** |
| T0.4 | Android 归因工具链（Macrobenchmark → p50/p95/TTID JSON） | M0 | T0.3 | `harness/android/ColdStartBenchmark.kt`、`harness/android/PerfReportWriter.kt`、`harness/android/thresholds.yaml` | **受阻（需真机或客户）** |
| T0.5 | iOS 归因工具链（XCTApplicationLaunchMetric + Instruments → JSON） | M0 | T0.3 | `harness/ios/ColdStartLaunchTests.swift`、`harness/ios/PerfReportWriter.swift`、`harness/ios/thresholds.yaml` | **受阻（需真机或客户）** |
| T0.6 | 采集现状基线表（2 款试点游戏的逐 SDK 归因） | M0 | T0.4,T0.5 | 产物为《基线归因表 v1》，**含客户信息，不入公开仓** | **受阻（需真机或客户）** |
| T0.7 | 冻结 `orchestrator.yaml` schema v1（含 `requires: login` 与 `dependsOn`） | M0 | T0.1 | `spec/orchestrator.schema.json` | **已实现** |
| T0.8 | 冻结 `ro-cli build` 可执行级规范（映射表 / 继承 / 12 错误码 / 物理编码 / 变体测试 V1–V8） | M0 | T0.7 | `spec/plan-layout.md`、`spec/plan-format.md`（待补）、`crates/ro-build/`、`golden/build/`（待补） | **部分实现** |
| T0.9 | `ro-cli` 骨架 + `init`/`validate`/`build`/`bypass-scan` 四个子命令（三平台产物） | M0 | T0.8,T0.11 | `crates/ro-cli/src/`（四个子命令已实现）、`crates/ro-scan/src/`、`fixtures/source/` | **部分实现** |
| T0.10 | 风险与依赖确认：2 家试点客户书面确认参与 | M0 | T0.1 | 内部记录，**不入公开仓** | **受阻（需真机或客户）** |
| T0.11 | SDK / adapter 枚举表 v1（＝指纹库 v1） | M0 | T0.7 | `spec/sdk-enum.json`、`spec/adapter-enum.json` | **已实现** |

---

## M1（W3–W4）· Core 调度引擎

| ID | 任务 | 里程碑 | 依赖 | 本仓产物路径 | 状态 |
|---|---|---|---|---|---|
| T1.1 | 冻结 Core ABI（`RoPlan` / `RoState` / `RoAction` + 事件与原因码枚举） | M1 | T0.7 | `spec/core-abi.md` | **已实现** |
| T1.2 | Core 纯函数实现（Kotlin）：trigger 判定 + 门闩 + 条件依赖 + 顺序依赖 + `executed_mask` 幂等 | M1 | T1.1 | `core/kotlin/` | **未开始** |
| T1.3 | Core 纯函数实现（Swift），与 Kotlin 逐字节一致 | M1 | T1.2 | `core/swift/` | **未开始** |
| T1.4 | Golden vectors 套件（跨端共享，≥60 用例） | M1 | T1.2 | `golden/core/vectors.json` | **部分实现** |
| T1.5 | 宿主执行层：读 `plan.bin` → 装配 → 转发事件 | M1 | T1.1 | `core/kotlin/`、`core/swift/` | **未开始** |
| T1.6 | 宿主执行层：线程调度 + 主线程切换 + 超时中断 + 异常隔离 | M1 | T1.5 | `core/kotlin/`、`core/swift/` | **未开始** |
| T1.7 | 触发源：`firstFrame`（Choreographer / CADisplayLink）/ `consent` / `manual` / `idle` | M1 | T1.5 | `core/kotlin/`、`core/swift/` | **未开始** |
| T1.8 | Telemetry 端上子系统（8 项：事件生成器 / 双时钟 / 会话上下文 / 去重 / 分级队列 / outbox / 幂等键 / 传输层 + `variant_id`） | M1 | T1.6 | `spec/telemetry-spec.md`（已就位）、端上实现（待补） | **部分实现** |
| T1.9 | 服务端 Collector：幂等去重 + 时序对齐 + `seq` 完整性校验 + 冲突提示 | M1 | T1.8 | **产物在私有仓，不在本仓** | **未开始** |
| T1.10 | 性能与体积基线（AAR ≤120KB / 二进制 ≤150KB / 冷启动 ≤8ms p95 / 20 台设备） | M1 | T1.8 | `harness/`（测量内核已就位） | **受阻（需真机或客户）** |

---

## M2（W5–W6）· Consent Gate

| ID | 任务 | 里程碑 | 依赖 | 本仓产物路径 | 状态 |
|---|---|---|---|---|---|
| T2.1 | iOS ATT 集成：`requestConsent()` + 状态迁移 + 门闩事件上报 | M2 | T1.3,T1.5 | `core/swift/` | **受阻（需真机或客户）** |
| T2.2 | Android CMP 集成：`setConsent(state)` + 门闩事件上报 | M2 | T1.2,T1.5 | `core/kotlin/` | **受阻（需真机或客户）** |
| T2.3 | 门闩语义：超时 / 未知 / 拒绝 / 撤销四态的默认策略与降级动作 | M2 | T2.1,T2.2 | `core/` + 行为规范文档 | **未开始** |
| T2.4 | 把门闩语义作为**白名单**喂给扫描器（复用 T0.9 的 `bypass-scan`，不另起扫描逻辑） | M2 | T2.1,T0.9 | `fixtures/source/`（24 个语料 + `manifest.json`，**已与真实 `ro-cli bypass-scan` 逐文件核对一致**） | **部分实现** |
| T2.5 | 网络层验证：未同意时追踪类 SDK 零请求（mitmproxy / Charles 抓包） | M2 | T2.1,T2.2 | 验收证据为抓包记录，**不入公开仓** | **受阻（需真机或客户）** |
| T2.6 | 门闩 + 调度器集成测试（拒绝 → 跳过 → 正常启动 → 改选热生效） | M2 | T2.3,T2.5 | `core/` 集成测试 | **受阻（需真机或客户）** |

---

## M3（W7–W8）· 宿主适配 + 前 3 个 SDK 适配器

| ID | 任务 | 里程碑 | 依赖 | 本仓产物路径 | 状态 |
|---|---|---|---|---|---|
| T3.1 | Unity Adapter：`RuntimeInitializeOnLoadMethod` 挂载 + IL2CPP 桥（JNI / ObjC） | M3 | T1.5 | `core/bindings/unity/` | **未开始** |
| T3.2 | 原生 Android Adapter（供 Cocos / 自研使用） | M3 | T1.5 | `adapters/adapter-api/`（适配器接口已就位，**可在无 Android SDK 环境下编译**）、`adapters/stubs/` | **部分实现** |
| T3.3 | AppsFlyer 适配器（含 ATT 门闩集成） | M3 | T2.1,T3.1 | `adapters/adapters/ro-adapter-appsflyer-android/`、`.../ro-adapter-appsflyer-ios/`（代码已就位） | **受阻（需真机或客户）** |
| T3.4 | AppLovin MAX 适配器 | M3 | T2.2,T3.1 | `adapters/adapters/ro-adapter-max-android/`、`.../ro-adapter-max-ios/`（代码已就位） | **受阻（需真机或客户）** |
| T3.5 | OneSignal 适配器 | M3 | T3.1 | `adapters/adapters/ro-adapter-onesignal-android/`、`.../ro-adapter-onesignal-ios/`（代码已就位） | **受阻（需真机或客户）** |
| T3.6 | Firebase Analytics 适配器 | M3 | T3.1 | `adapters/adapters/ro-adapter-firebase-analytics-android/`、`.../ro-adapter-firebase-analytics-ios/`（代码已就位） | **受阻（需真机或客户）** |
| T3.7 | 适配器规范文档 + 适配器 SDK 模板工程（新增一个 ≤2 人天） | M3 | T3.3–T3.6 | `adapters/adapter-sdk/`、`adapters/conformance/`、`adapters/testkit/`、`spec/adapter-interface.md` | **部分实现** |
| T3.8 | 双端真机兼容测试（低配机优先：Android ≤4GB RAM / iPhone ≤iPhone XR 档） | M3 | T3.3–T3.6 | 测试脚本与报告，**不入公开仓** | **受阻（需真机或客户）** |
| T3.9 | 登录态来源抽象（`onLoginChanged(state)`，≥3 种来源可注入） | M3 | T1.5,T2.1,T2.2 | `core/`、`spec/` 客户端形态档案 | **未开始** |

---

## M4（W9–W10）· 预算闸门 + 崩溃隔离

| ID | 任务 | 里程碑 | 依赖 | 本仓产物路径 | 状态 |
|---|---|---|---|---|---|
| T4.1 | 运行时预算执行器：init 累计预算 + 单项超时 + 预算耗尽降级 | M4 | T1.5 | `core/` | **未开始** |
| T4.2 | CI 性能闸门：`ro-cli perf-gate` 子命令 + 阈值判定 + CI 门禁（冷启动 / 包体 / 内存） | M4 | T0.4,T0.5 | `harness/PERF-REPORT-SCHEMA.md`、`harness/android/thresholds.yaml`、`harness/ios/thresholds.yaml`、`crates/ro-cli/src/cmd_perf.rs` | **部分实现** |
| T4.3 | Health Guard：Java/OC 异常隔离 + 单 SDK 熔断 + 降级动作 | M4 | T1.3 | `core/` | **未开始** |
| T4.4 | Native crash 熔断：检测 + 上报 + 下次启动禁用该 SDK | M4 | T4.3 | `core/` | **未开始** |
| T4.5 | 远程降级与开关（云端下发 kill-switch，≤60s 生效） | M4 | T1.5 | 端上客户端在 `core/`；**下发服务在私有仓** | **未开始** |

---

## M5（W11–W12）· 真机验证 + 商业化准备

| ID | 任务 | 里程碑 | 依赖 | 本仓产物路径 | 状态 |
|---|---|---|---|---|---|
| T5.1 | 2–3 个真实游戏接入 RO（试点，跑通完整发版周期） | M5 | T3.3–T3.9,T4.1–T4.5 | 客户工程，**不入公开仓** | **受阻（需真机或客户）** |
| T5.2 | 效果归因报告：试点接入前 vs 接入后对比（p50 / p95 / 包体 / crash-free） | M5 | T5.1 | 报告含客户数据，**不入公开仓** | **受阻（需真机或客户）** |
| T5.3 | 接入文档：5 分钟快速接入指南 + API 参考 + 故障排查 + 客户侧签名校验片段 | M5 | T5.1 | `docs/onboarding/quickstart-5min.md`、`docs/onboarding/README.md` | **部分实现** |
| T5.4 | 云端控制台 v0：策略下发 + 性能看板 + 告警 + 运行期内容通道客户端接口 | M5 | T1.5,T4.5 | 端上内容通道接口在 `core/`；**控制台在私有仓** | **未开始** |
| T5.5 | 定价模型与商务材料（1 页定价说明） | M5 | T5.4 | **含商务信息，不入公开仓** | **受阻（需真机或客户）** |
| T5.6 | v1 复盘 + v2 范围确定（哪些假设被证伪、v2 是否做多商店出包编排） | M5 | T5.1–T5.5 | 复盘文档，**含内部信息，不入公开仓** | **未开始** |

---

## 受阻任务一览（为什么标受阻）

| 任务 | 缺什么 | 谁能解 |
|---|---|---|
| T0.4 / T0.5 / T1.10 | Android SDK + 物理设备 / macOS + Xcode + 物理设备 | 设备农场 CI（主计划 M0/M1 的前置条件） |
| T0.6 / T0.10 | 2 家试点游戏的 release 包 + 书面确认 | 商务（PM） |
| T2.1 / T2.2 / T2.5 / T2.6 | Xcode / Android SDK + 设备 + 抓包环境 | 同上 |
| T3.3 – T3.6 | 真实第三方 SDK 二进制 + 真机（字节码断言与抓包验证）——**适配器代码已就位，缺的是验收证据** | 适配器 owner + 真机环境 |
| T3.8 | 低配真机（Android ≤4GB RAM / iPhone ≤iPhone XR 档） | 设备农场 |
| T5.1 / T5.2 | 2–3 个真实游戏 + 完整发版周期 | 商务 + 客户 |
| T5.5 | 客户付费意向（LOI 或付费试用） | 商务 |

> **「受阻」指的是验收证据拿不到，不是设计不成立。** 例如 T3.3–T3.6 的适配器代码已经在仓里，
> 但「未同意时 `AppsFlyerLib.init` 未被调用」这条断言需要真实 SDK 二进制 + 真机 + 字节码检查，
> 本环境一样都给不了——**没有证据就不标完成**。
>
> T0.9 还有一处环境依赖：发布产物的 **cosign 签名 + SLSA provenance** 需要
> Sigstore 的 OIDC 凭据与 CI secret，本环境不具备——**签名校验就绪前不得发布产物**
> （ADR-007 硬规则 3）。

---

## 与主计划的关系

- 本表是**摘录**，不是主计划的替代品；**冲突时以主计划为准**。
- 任务名、依赖、里程碑归属派生自 **主计划 §4.1**；
  受阻判定依据 **主计划 §4.1 的验收标准列**与本环境的实际能力。
- 涉及工时、编制、定价、客户名的一切内容**不在本表**——见 [`README.md`](README.md) §1。
