# Contributing to RO（开源仓）

感谢你愿意为 Runtime Orchestrator 贡献代码。

本仓是 RO 的**开源部分**（Apache-2.0）。闭源部分（字节码扫描器 / SDK 成熟度数据库 /
策略判断）不在本仓内——**这不是疏忽，而是刻意的能力边界**（见 `NOTICE` 与主计划
§2.7 / ADR-006 / ADR-007）。

## 贡献前必读

1. **不要在端上产物里加入任何"我们的判断"**（建议 trigger / 地区风险 / 成熟度评分）。
   端上二进制只允许有**机制**：调度器、门闩、协议。这条由 CI 断言 2 强制（ADR-007 规则 1）。
2. **不要引入任何 DEX / Mach-O 解析能力**。字节码扫描只在服务端。这条由 CI 断言 1 强制
   （ADR-006 规则 2）。
3. **不要引用 `ro-cloud`**。本仓不得 import、不得硬编码其 URL / schema / SDK。
   这条由 CI 断言 3 强制。
4. **规范只加不改**：`spec/` 下的规范走 minor 版本递增，既有字段不删、不改语义。
   事件目录 / 字段字典是封闭集合（见 `spec/telemetry-spec.md`）。

## 开发环境

| 工具 | 版本 | 用途 |
|---|---|---|
| Rust | ≥ 1.80（stable） | `crates/ro-cli` / `ro-build` / `ro-scan` |
| JDK | 17+ | `core/kotlin` |
| Xcode | 15+（macOS） | `core/swift` / `harness/ios` |
| Node | 20+ | `core/bindings/*` 的打包与 TS 侧校验 |

## 必跑的本地检查

```bash
# Rust 侧：全部单测 + 确定性向量 + 错误码向量
cargo test --workspace

# 跨端行为一致性（Kotlin / Swift / TS 跑同一套 golden/core）
./scripts/check-golden.sh

# 开源边界断言（CI 同样会跑）
./scripts/check-boundary.sh
```

## 提交约定

- 每个 PR 至少让 `cargo test --workspace` 与 `core/kotlin` 的测试全绿；
- 涉及端上行为的改动，**必须同时更新 `golden/core/`** 并让三端输出逐字节一致；
- 涉及 `plan.bin` 字节布局的改动，**必须更新 `spec/plan-layout.md` 与 `golden/build/`**，
  并说明是否需要递增 `format_version`；
- 规范类改动请在 PR 描述里写明**兼容性影响**（新增 / 删除 / 改语义）。

## 提交 adapter（第三方 SDK 厂商）

请看 `adapters/adapter-sdk/`。目标是：**从零到发布一个 adapter ≤1 天**。

adapter 上架前必须过 `adapters/conformance/` 的四项检查：

1. 遥测合规（§2.6 规范）
2. 门闩语义正确（未获同意不得初始化追踪类 SDK）
3. 不采集任何用户标识
4. 包体增量在预算内

## 行为契约

任何改动影响调度行为时，请记住三条正交维度：

| 维度 | 字段 | 回答的问题 |
|---|---|---|
| 时间 | `trigger` | 何时可以执行 |
| 状态 | `requires` | 必须先满足什么业务状态 |
| 顺序 | `dependsOn` | 必须排在谁之后 |

详见主计划 §2.2.3.1。
