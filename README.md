# Runtime Orchestrator · `ro`（开源部分）

> 坐在你已有的第三方 SDK（AppsFlyer / AppLovin MAX / OneSignal / Firebase…）之上，
> **统一决定「每个 SDK 什么时候初始化、要不要等用户同意、崩了怎么办、占多少包体」**，
> 并把结果变成 CI 里能卡住发版的硬指标。

```
orchestrator.yaml ──[ro-cli build]──▶ plan.bin（版本化 + hash 绑定）
                                                │
                    ┌───────────────────────────┼───────────────────────────┐
                    ▼                           ▼                           ▼
            Android AAR                   iOS XCFramework              Unity UPM
             (Kotlin)                        (Swift)                (Kotlin + C#)
```

## 这个仓里有什么

| 目录 | 内容 |
|---|---|
| `spec/` | **规范**：YAML schema · plan.bin 字节布局 · 遥测规范 · adapter 接口 · **门闩语义** · SDK 枚举（公开层） |
| `crates/ro-cli` | **薄壳**：`init` `validate` `build` `diff` `apply` `bypass-scan` `perf-gate` `upload` `plan list` |
| `crates/ro-build` | **库**：YAML → IR → `plan.bin`（确定性；变体测试 V1–V8） |
| `crates/ro-scan` | **库**：源码扫描内核（`init` 与 `bypass-scan` 共用） |
| `core/kotlin` `core/swift` `core/typescript` | **端上 Core**：纯函数状态机，**同一份 golden vectors 驱动，输出逐字节一致** |
| `adapters/` | 各 SDK adapter + `adapter-sdk`（第三方厂商套件）+ `conformance`（一致性测试） |
| `golden/build/` | **字节契约**向量（YAML → plan.bin） |
| `golden/core/` | **行为契约**向量（plan → 期望动作序列） |
| `fixtures/` `harness/` | 绕过检测语料 · perf 测量宿主（android / ios） |
| `docs/adr/` | 选型决策记录，每条附「复议条件」 |

### `spec/` 里有什么

| 文件 | 回答什么问题 |
|---|---|
| [`orchestrator.schema.json`](spec/orchestrator.schema.json) | YAML 的合法形状与默认值（`consent.onTimeout` 默认 `deny`） |
| [`core-abi.md`](spec/core-abi.md) | Core 的**唯一权威**：数据结构 · 调度算法（§5.1）· 宿主义务（§5.2） |
| [`c-abi.md`](spec/c-abi.md) | Swift Core 对外的 **C ABI 契约**（`ro_core_*`）：符号清单 · 缓冲约定 · 线程安全 · 版本协商 |
| [`crash-handler.md`](spec/crash-handler.md) | **native 崩溃信号处理器契约**：崩溃现场格式 · 摘要算法 · 宿主义务与顺序 · async-signal-safe 约束 |
| [`gate-semantics.md`](spec/gate-semantics.md) | 同意门闩的**可执行行为规范**：超时 / 未知 / 拒绝 / 撤销 × 默认策略 × 降级动作 |
| [`gate-whitelist.json`](spec/gate-whitelist.json) | 扫描器的**合规 init 形态白名单**（机器可读，`bypass-scan` 直接消费） |
| [`plan-layout.md`](spec/plan-layout.md) · [`plan-format.md`](spec/plan-format.md) | `plan.bin` 的字节布局 · YAML→IR 映射 · 12 个错误码 |
| [`telemetry-spec.md`](spec/telemetry-spec.md) | 遥测的 31 字段闭集 · 8 事件闭集 · 去重与隐私 |
| [`adapter-interface.md`](spec/adapter-interface.md) | 适配器契约 · **SPI 单一真源** · conformance 套件 |
| [`sdk-enum.json`](spec/sdk-enum.json) · [`adapter-enum.json`](spec/adapter-enum.json) | 编号表（指纹库 v1） |
| [`upload-protocol.md`](spec/upload-protocol.md) | `ro-cli upload` 的协议（端点与鉴权全部配置化） |

## 三条正交调度维度

```yaml
sdks:
  - id: max
    trigger: firstFrame      # 时间：何时可以执行
    requires: [consent, login] # 状态：必须先满足什么业务状态
    dependsOn: [appsflyer]   # 顺序：必须排在谁之后
```

`trigger` / `requires` / `dependsOn` **互不替代**。依赖图在**构建期**解析并做环检测
（`E006`），拓扑序固化进 `plan.bin`——Core 因此保持**零分配**的纯函数。

## 30 秒上手

```bash
cargo install --path crates/ro-cli

ro-cli init                      # 扫工程依赖 → 生成 orchestrator.yaml 模板
ro-cli validate orchestrator.yaml
ro-cli build orchestrator.yaml --out plan.bin
```

## 设计约束（不可协商）

| # | 规则 | 强制方式 |
|---|---|---|
| 1 | 开源二进制里**物理上不存在** DEX / Mach-O 解析器 | CI 断言 1（符号表 + strings 扫描） |
| 2 | 端上二进制里**不得有任何"我们的判断"**，只有机制 | CI 断言 2（字符串表扫描） |
| 3 | 本仓**永不引用** `ro-cloud` | CI 断言 3（源码树扫描） |
| 4 | 所有发布产物**必须签名 + 带构建来源证明** | CI 中签名校验失败即阻断发布 |
| 5 | 每个发布产物**声明自己的环境需求**，且**不因别的产物的构建环境而发不出去** | `release-targets.json` + CI 门禁 `check-release-plan.sh` |

### 发布产物的环境需求

发布矩阵不是「四个 CLI + 一个 iOS 包」这么一句带过的事 ——
每个产物**需要哪些工具链、在哪种 runner 上构建**，写在
[`release-targets.json`](release-targets.json) 里：

| 产物 | runner | 需要 | 构建 job |
|---|---|---|---|
| `ro-cli-linux-x64` | ubuntu-latest | rust | `build` |
| `ro-cli-macos-arm64` | macos-latest | rust | `build` |
| `ro-cli-macos-x64` | macos-latest | rust | `build` |
| `ro-cli-windows-x64` | windows-latest | rust | `build` |
| `RoCoreC.xcframework` | macos-latest | rust · **xcode** · swiftpm | `xcframework` |

**规则**：某一类产物的构建环境**不得**成为其它产物发布的前置条件。
翻译成人话：**Windows 的 `ro-cli` 不需要 Xcode**，macOS 的 XCFramework 也不需要 MSVC。

> 这条曾经真的被违反过：`collect` job 写着 `needs: [build, xcframework]` 且没有 `if`，
> 于是 macOS 上 Xcode 一坏，**Windows 的产物也发不出去** —— Windows 机器上根本没装 Xcode。
> 现在 `collect` 的 `if: always() && needs.build.result == 'success'` 让 iOS 构建成为**软依赖**：
> 建成时它进校验和与 SLSA provenance；建不成时 CLI 照发（流水线仍然红，因为 iOS 包确实没打出来）。
>
> 这条不变量由 `scripts/check-release-plan.sh` 机械守着 ——
> 它读的是**文本**，所以在 Windows 开发机上也能跑（**检查**不需要 Xcode，**构建**才需要）。

## 许可

Apache-2.0，见 [`LICENSE`](LICENSE) 与 [`NOTICE`](NOTICE)（含商标与能力边界声明）。

## 相关文档

- 完整技术方案与 12 个月任务清单 → 主计划 `runtime-orchestrator-m0-m5-plan.md`
- 面向销售与客户 POC 的产品说明 → `ro-game-product-sheet.md`
- 选型决策 → [`docs/adr/`](docs/adr/)
