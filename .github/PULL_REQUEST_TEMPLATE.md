# 变更说明

<!-- 一句话说清「改了什么、为什么」。关联 issue：Closes #123 -->

## 变更类型

- [ ] 修 bug
- [ ] 新功能
- [ ] 规范变更（`spec/`）
- [ ] 构建 / CI 变更（`.github/`、`scripts/`）
- [ ] 文档
- [ ] 重构（行为不变）

---

## 必答检查清单

### 开源边界（**任一为「是」都会阻断合并**）

- [ ] 本 PR 是否引入了对私有仓的引用？（必须为**否**）
- [ ] 本 PR 是否新增了 DEX / Mach-O 解析能力？（必须为**否**）
- [ ] 本 PR 是否把「经验判断」（初始化耗时、建议触发时机、地区风险、成熟度评分等）
      写进了 `spec/`、`core/` 或 `adapters/`？（必须为**否**）
- [ ] 本 PR 是否新增了指向闭源服务的 URL、路径或 schema 标识符？（必须为**否**）

> 这四条由 CI 机械判定（`scripts/assert-no-*.sh`），本清单只是提前自查。
> 相关命令：`bash scripts/run-all.sh`

### Core 行为与 golden vectors

- [ ] 本 PR 是否改变了 Core 行为？若是，**必须同时更新** `ro/golden/core/vectors.json`
- [ ] 若改变了 Core 行为，是否提升了 `core_abi_version`？
- [ ] 若改变了 `plan.bin` 物理格式，是否提升了 `format_version`？
- [ ] 若新增/复用了 `sdk_id` / `adapter_id`，是否确认**没有复用旧编号**（编号只增不复用）？

### 确定性

- [ ] 本 PR 是否可能影响 `ro-cli build` 的输出字节？
      若是，`scripts/fixtures/` 与 `golden/build/` 是否已同步更新？

### 质量

- [ ] `cargo fmt --all -- --check` 通过
- [ ] `cargo clippy --workspace --all-targets -- -D warnings` 通过
- [ ] `cargo test --workspace` 通过
- [ ] 新增行为有对应测试；失败 / 边界用例也覆盖了

---

## 影响面

<!-- 例如：影响所有 v1 SDK 的初始化顺序 / 仅影响 Android / 仅影响规范文本 -->

## 风险与回滚

<!-- 出问题怎么回滚？plan.bin 是可以热更的，回滚成本多高？ -->
