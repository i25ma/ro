# RO 适配器开发模板（adapter-sdk）

> 复制这个目录 → 改名 → 填 4 处 TODO → 你就有了一个合规的 RO 适配器。
>
> 目标：**新增一个适配器 ≤2 人天**（主计划 T3.7 的验收标准）。

---

## 1. 目录结构

```
adapter-sdk/
├── build.gradle.kts                       # artifact 命名 + SDK 依赖 + 假 SDK source set
├── README.md                              # 本文件
└── src/
    ├── main/kotlin/com/ro/adapter/template/
    │   ├── TemplateAdapter.kt             # 适配器骨架（8 处 TODO）
    │   └── TemplateRegistration.kt        # 注册片段
    ├── stub/kotlin/com/ro/stub/template/
    │   └── ExampleSdk.kt                  # 假 SDK（只在编译期可见，不进产物）
    └── test/kotlin/com/ro/adapter/template/
        └── TemplateAdapterTest.kt         # 自测骨架
```

---

## 2. 分步清单（镜像 spec §9）

### 步骤 0 · 准备（**不计入人天**，但需要协调）

- [ ] 确认 SDK 的 **真实** 初始化入口（符号 + 方法签名 + 官方文档链接）。
- [ ] 确认该入口 **是否要求主线程**（这是 C2 的依据，必须真机验证）。
- [ ] 确认 SDK init **需要哪些参数**（devKey / appId / 上下文对象）。

### 步骤 1 · 登记 SDK（**10 分钟**，需要维护 spec 的人配合）

- [ ] 在 [`spec/sdk-enum.json`](../../spec/sdk-enum.json) 追加一条：
  - `sdk_id`：取 **下一个** 未使用的编号（**只增不改，永不复用**）；
  - `id` / `display_name` / `category`；
  - `managed` / `requires_consent_by_default`；
  - `coordinates`（maven / cocoapods 坐标）；
  - `init_anchors`：Android 与 iOS 各一条（`platform` / `symbol` / `method` / `signature`）。
- [ ] 记录 **两端的初始化锚点**——conformance 会拿它和适配器声明做自动比对。

### 步骤 2 · 登记 adapter（**10 分钟**）

- [ ] 在 [`spec/adapter-enum.json`](../../spec/adapter-enum.json) 追加 **两条**（android + ios）：
  - `adapter_id`：取下一个未使用编号；
  - `artifact`：`ro-adapter-<sdk>-<platform>`；
  - `sdk_id`：指向步骤 1 拿到的编号；
  - `platform`：`android` / `ios`。

### 步骤 3 · 实现适配器（**约 1 人天**）

- [ ] 复制本模板目录 → 改名（模块名 = artifact 名）。
- [ ] `build.gradle.kts`：
  - [ ] `base { archivesName.set("ro-adapter-<sdk>-<platform>") }`；
  - [ ] `compileOnly(<真实 SDK 坐标>)` 替换 `compileOnly(files(sdkStub.output))`；
  - [ ] 删除 `src/stub/` 目录（真实接入不再需要假 SDK）。
- [ ] `TemplateAdapter.kt` → 改成你的类名，逐条填 TODO：
  - [ ] **TODO 1** `sdkId`；
  - [ ] **TODO 2** `requiresMainThread`（写清理由 + 真机验证结论）；
  - [ ] **TODO 3** `adapterId`；
  - [ ] **TODO 4** artifact 名；
  - [ ] **TODO 5** `sdkKey`；
  - [ ] **TODO 6** `entryPointSymbol` / `entryPointSignature`（必须与 spec 一致，否则 C1 失败）；
  - [ ] **TODO 7** `init()` 里的 5 条红线自查；
  - [ ] **TODO 8** 换成 SDK 的真实初始化调用。
- [ ] 密钥 / appId 一类配置：**构造期注入**（`RoAdapter` 接口没有配置参数）。
- [ ] 异常处理：SDK 抛异常时包装成 `RoAdapterException`，原始异常放进 `cause`。

### 步骤 4 · 写测试（**约 0.5 人天**）

- [ ] 复制 `TemplateAdapterTest.kt`，覆盖 6 条：
  - [ ] `sdkId` / `adapterId` / artifact 名；
  - [ ] `requiresMainThread`；
  - [ ] `init()` 确实调用了 SDK 入口；
  - [ ] `init()` **没有** 调用 SDK 之外的入口；
  - [ ] SDK 抛异常时异常能穿出适配器（cause 链保留原始异常）；
  - [ ] 重复 `init()` 不崩（C7）。
- [ ] 跑 conformance：
  ```bash
  gradle -p ro/adapters :conformance:roTest
  ```
- [ ] 逐条走 [`conformance/MANUAL-REVIEW.md`](../conformance/MANUAL-REVIEW.md) 的人工清单。

### 步骤 5 · 接入编排方案（**约 0.5 人天**）

- [ ] 在客户 `orchestrator.yaml` 里加一条 `sdks[]` 记录（`trigger` / `requires` / `dependsOn`）。

### 步骤 6 · 构建与真机验证（**约 0.5 人天**）

- [ ] `ro-cli validate` → `ro-cli build` → 真机跑一次完整发版链路；
- [ ] 真机验证：该 SDK 的功能与 **直连** 接入 **无差异**；
- [ ] 抓包验证（需要的话）：未获同意时，追踪类 SDK 的请求数 = 0。

---

## 3. 工时估算（诚实的）

| 步骤 | 内容 | 估算 | 前提 |
|---|---|---|---|
| 1–2 | 登记 SDK + adapter | **10 分钟** | 需要 spec 维护者配合 |
| 3 | 实现适配器 | **约 1 人天** | 已知道初始化入口与参数 |
| 4 | 写测试 + 跑 conformance + 人工清单 | **约 0.5 人天** | — |
| 5 | 接入 `orchestrator.yaml` | **约 0.5 人天** | — |
| 6 | 构建 + 真机验证 | **约 0.5 人天** | 有真机 |
| **合计** | | **约 2 人天** | |

**什么会让它超过 2 人天**（请提前识别）：

| 风险 | 影响 |
|---|---|
| SDK 的初始化入口 **异步** 且需要回调才能确认成功 | 需要额外设计（v1 接口只有 `init()`，不适合长等待的 SDK） |
| SDK 初始化 **必须** 在主线程 | `requiresMainThread = true`，且宿主要为此付出首帧代价（要在真机量化） |
| SDK 需要 **多个** 初始化步骤（先 A 后 B） | v1 接口不支持；要在适配器内部串起来，**不得** 因此引入第二个门闩 |
| SDK 的初始化 **依赖别的 SDK** | 违反 C6；只能通过 `dependsOn` 在编排方案里表达 |
| SDK 初始化需要 **异步等待**（超过 `timeoutMs`） | 需要把「等结果」放到 SDK 自己的回调里，适配器 **不等待** |
| 密钥 / 配置 **不是** 构造期可得的 | 需要宿主在运行时注入（`RoAdapter` 接口没有配置参数） |

---

## 4. 常见坑

| 坑 | 后果 | 怎么避 |
|---|---|---|
| 在适配器里写 `if (consentGranted)` | **第二个门闩**，撤回同意时状态不一致，遥测说谎 | 门闩写进 `orchestrator.yaml` 的 `requires` |
| 在适配器里读 `System.currentTimeMillis()` | 调度语义被复制一份，不可观测 | 用 `trigger` 表达时间语义 |
| 忘了删 `src/stub/` | 替身类可能被误打进产物 | 步骤 3 的删除项 |
| `entryPointSignature` 与 spec 写得不一样 | conformance **C1 失败** | 直接复制 spec 里的字符串 |
| `adapter_id` 复用了旧编号 | 老 `plan.bin` 的数值静默错位 | 只取 **下一个** 未使用编号 |
| 反射注册适配器 | 「未使用的 SDK 不进包」不可验证 + 吃掉冷启动预算 | 用显式 `when` 映射（零反射） |
| 把异常吞掉（`catch {}`） | 宿主以为成功，遥测说谎 | 包装成 `RoAdapterException` 并抛出 |

---

## 5. 提交前自检

```bash
# 1) 编译 + 全部单测 + conformance
gradle -p ro/adapters build

# 2) 只跑 conformance（含静态扫描）
gradle -p ro/adapters :conformance:roTest

# 3) 人工清单
#    打开 ro/adapters/conformance/MANUAL-REVIEW.md，逐条勾
```
