# `docs/onboarding/` — 客户接入文档

> **本目录是面向客户工程师的接入文档。** 目标是：一个**没参与过开发**的工程师，
> 按文档在 **≤1 小时**内完成接入（主计划 T5.3 的验收标准）。

---

## 今天能走到哪一步

> ⚠️ **接入链路目前只通了一半。** 这一句放在最前面，是为了不让客户照着 §2 装完
> 才发现端上 Core 装不上。

| 环节 | 状态 |
|---|---|
| 装 `ro-cli`（§1.1） | ✅ **可用** —— 仓根有在线安装器，Linux / macOS / Windows 各一份 |
| 写 `orchestrator.yaml` → 编译 `plan.bin`（§2） | ✅ **可用** —— `ro-cli validate` / `build` 都是真实子命令 |
| 扫掉手写 init 调用（§6 / §8） | ✅ **可用** —— `ro-cli bypass-scan` 是真实子命令 |
| **把端上 Core 装进 App**（§1） | ⚠️ **一半** —— **Android ✅ 已产出**（随 tag 发布的 AAR + Maven 布局包，坐标 `com.ro.core:ro-core-android:0.1.0`）；**iOS ❌ 未产出**（XCFramework 至今没有任何流水线产出它） |
| **把适配器装进 App**（§1） | ❌ **还不行** —— 适配器**源码**在仓里，但**没有**发布成 AAR / XCFramework |
| 装一次编排器、喂同意与登录态（§3 / §4 / §5） | ❌ **还不行** —— 那层 **v1 对外门面**（单例 + `install()`）当前版本还没提供 |

## 文档清单

| 文件 | 读者 | 何时用 |
|---|---|---|
| [`quickstart-5min.md`](quickstart-5min.md) | 客户端工程师 | **从这里开始**。5 分钟读完，覆盖 Android 与 iOS 的完整接入链路 |
| [`unity.md`](unity.md) | 客户端工程师（Unity） | Unity 工程的接入链路。**编排计划与原生接入完全一样**，差异只在「原生胶水要手动放进 `Assets/Plugins/`」与「适配器用 C# 写」 |

> **Unity 不是另一套产品**：同一份 `orchestrator.yaml`、同一份 `plan.bin`、
> 同一套门闩语义。Unity 侧多出来的只有 **原生胶水的安装** 与 **适配器的写法**。

---

## 接入模型（先理解这一段，文档会省一半时间）

RO 接管的是「**SDK 什么时候被初始化**」，不是「SDK 做什么」。

```
orchestrator.yaml  ──[ro-cli build]──▶  plan.bin  ──▶ 打进包（assets / Resources）
                                                        │
宿主 Application / AppDelegate                        │
   ① Orchestrator.install(...)          ───────────────┘
   ② 把同意结果喂给门闩（onConsent）
   ③ 把登录状态喂给门闩（onLoginChanged）
   ④ 触发源：firstFrame / idle / manual
```

**你要做的**：把 ①②③④ 接上，然后把**手写的 SDK init 调用删掉**。
**RO 不做的**：不改你的业务逻辑、不碰你的埋点、不动 SDK 的上报时机。

> ⚠️ **接入时最容易漏的一步**：把原来的 SDK init 调用**删掉**。
> 只加依赖不删旧代码，等于绕过了门闩——这正是 `ro-cli bypass-scan` 要检出的东西，
> 它会让你的 CI 直接失败。

---

## 接入后的自检清单

| # | 检查项 | 怎么查 | 需要真机？ |
|---|---|---|---|
| 1 | 配置合法 | `ro-cli validate orchestrator.yaml` | ❌ |
| 2 | plan 编译成功 | `ro-cli build orchestrator.yaml --out plan.bin` | ❌ |
| 3 | 源码里没有绕过门闩的 init 调用 | `ro-cli bypass-scan --path <工程目录>` → **0 findings** | ❌ |
| 4 | plan.bin 真的进了包 | 解包 apk / .app，确认 `assets/plan.bin` 存在 | ⚠️ 需要构建产物 |
| 5 | 未同意时追踪类 SDK **零请求** | mitmproxy / Charles 抓包 | ✅ **需要真机** |
| 6 | 冷启动没有变慢 | `ro-cli perf-gate`（见 `harness/`） | ✅ **需要真机 + 设备农场** |
| 7 | 崩溃隔离生效 | 注入一个必崩 SDK → 游戏存活 | ✅ **需要真机** |

---

## 文档边界

| 本目录**有** | 本目录**没有** |
|---|---|
| 接入步骤、代码片段、自检清单 | 完整 API 参考（随 SDK 包发布） |
| 合规注意事项（ATT / CMP / 撤回同意） | 商务条款与定价 |
| 真机步骤的明确标注 | 真机上的性能基线数字（本环境**没有真机**，见 `harness/*/README.md`） |
| 故障排查的常见症状 | 客户侧的定制开发 |

> **关于性能数字**：接入文档里**不会**出现"接入后冷启动下降 XX ms"这类结论。
> 那些数字必须来自客户自己设备上的实测报告（`ro-cli perf-gate`），
> 我们不替客户承诺我们没在他机器上量过的东西。
>
> **唯一的例外**：Android 的**包体增量**有一个可引用的测量口径（合成探针 App + R8，
> 见 [`quickstart-5min.md`](quickstart-5min.md) §1.2）——它**带着口径**一起给，
> 并写明那是**一次性测量**、不是承诺。

---

## 反馈

接入过程中卡住的地方，请提 issue——**你的卡点就是文档的 bug**。
文档里每一条"这一步必须真机"的标注，都是因为我们自己也踩过。
