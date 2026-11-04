# `@ro/cocos` —— Cocos Creator 3.x 的 JS 层绑定

> **一行接入 / H5 场景零原生桥。**
> 零运行时依赖、零构建步骤（直接发 TypeScript 源码）。

这个包把 RO 的「按需初始化 SDK」能力接进 Cocos 游戏：
**什么时候初始化哪个 SDK** 由 RO 的 Core 决定（跨端一致的那份纯函数），
**怎么初始化** 由你写的适配器决定。

---

## 快速上手

```ts
import { createRo, loadPlan, RoConsentState } from "@ro/cocos";

// ① 解码 plan.bin（失败 → 整份拒绝，绝不部分加载）
const loaded = loadPlan(bytes);

// ② 建运行期（plan 传 null = 降级为「全部手动初始化」的老路径）
const ro = createRo({
  plan: loaded.ok ? loaded.loaded.plan : null,
  adapterIds: loaded.ok ? loaded.loaded.adapterIds : [],
  adapters: [ga4Adapter, fbAdapter],
});

// ③ 把游戏事件接进来
ro.onConsentChanged(RoConsentState.GRANTED);
ro.onFirstFrame();
```

### 接上 Cocos 生命周期

```ts
import { director, Director, game } from "cc";
import { attachCocos } from "@ro/cocos";

attachCocos(ro, {
  onFirstFrame:  (cb) => director.once(Director.EVENT_AFTER_DRAW, cb),
  onSceneLoaded: (cb) => director.once(Director.EVENT_AFTER_SCENE_LAUNCH, cb),
  onFrame:       (cb) => { game.frameMove = cb; },
});
```

> ⚠️ **本包不 `import "cc"`** —— `cc` 只在 Cocos 运行时里存在，npm 上没有这个包；
> 一旦静态 `import "cc"`，本包在纯 Node（单测 / CI）里就**根本加载不了**。
> → 折中：**由你把 Cocos 的 API 注入进来**。代价是多写几行样板，
> 收益是本包在**任何**环境都能被加载与测试。

### 写一个适配器

```ts
import type { RoAdapter, RoAdapterContext } from "@ro/cocos";

const ga4Adapter: RoAdapter = {
  sdkId: 0,                                   // 与 plan.bin 里的 sdk_id 对应
  init(context: RoAdapterContext) {
    // context.trigger / context.reason / context.timeoutMs / context.nowMs
    gtag("config", "id", "G-XXXX");
  },
};
```

> ⚠️ **Core 只决定「要不要初始化」**，具体怎么初始化是适配器的事
> （`spec/core-abi.md` §5.4：Core 的输出只有 init / skip 两种动作）。
> 适配器抛异常 / 返回被拒绝的 Promise **不会**带崩宿主 —— 会被吞掉并记日志。

---

## 目录

| 文件 | 职责 |
|---|---|
| `src/plan.ts` | `plan.bin` 的**严格**解码器（任何一处对不上 → 整份拒绝） |
| `src/sha256.ts` | 纯 TypeScript 的 SHA-256（**不依赖 `node:crypto`**） |
| `src/plan-vectors.ts` | 冻结向量的解码 + 规范化（snake_case） |
| `src/budget.ts` | init 预算执行器（**宿主职责**；与 Kotlin / Swift 同口径） |
| `src/orchestrator.ts` | 宿主编排器（`spec/core-abi.md` §5.2 的**六条**宿主义务 + **两个**否决点） |
| `src/cocos.ts` | Cocos 生命周期胶水（**由你注入 `cc` 的 API**） |
| `src/types.ts` | 对外类型 |
| `tools/plan-runner.ts` | **开发期**工具（CI 的跨端对账用）—— 不是运行期代码 |
| `test/*.test.ts` | 单测 |

> ⚠️ **为什么 runner 在 `tools/` 而不是 `src/`**：
> `src/` 是**要被游戏加载**的代码 —— 那里的每一条 import 都必须**浏览器安全**。
> runner 要读写文件、用 `process.argv` → 放 `tools/`，`src/` 就保持 100% 浏览器安全，
> 而门禁可以**无例外地**扫 `src/`（有例外就等于没有）。

---

## 三条硬约束

### ① 「H5 场景零原生桥」

`src/` 里**不许**出现 `node:*`、`require(`、`process.*`、Cocos 的 `cc` 模块。
这一条由 `scripts/check-cocos-binding.sh` 的 `package` 轮**机械守卫**。

> ⚠️ **为什么 SHA-256 要自己写**：
> `plan.bin` 的静态段 hash 必须在**端上**校验（`spec/plan-layout.md` §2.1 第 2 条）。
> 用 `node:crypto` 的话：**浏览器 / H5 没有它** → 打包直接失败；
> `crypto.subtle` 是**异步**的，而且**只在安全上下文（HTTPS / localhost）**存在
> → 明文 HTTP 的 H5 页面直接没有它。
> → 自己写一份同步的纯 TS 实现，**到处都能跑**
> （本包有与 Node `crypto` 对拍的测试 —— 见 `test/sha256.test.ts`）。

### ② 「整份拒绝，绝不部分加载」

`plan.bin` 的解码是**严格**的：任何一处对不上（magic / 版本 / hash / 条数 /
枚举值 / 掩码……）→ **整份拒绝**，返回 `{ ok: false, reason }`，
**绝不部分加载** —— 半份计划比没有计划更危险
（它会让一部分 SDK 被编排、另一部分被漏掉，而客户完全看不出发生了什么）。

降级路径由**宿主**决定：`plan` 传 `null` → 运行期**什么都不做**
（`ro.isDegraded === true`），游戏走「全部手动初始化」的老路径。

### ③ `tick()` 不调就永远不会超时

「用户一直没登录」这件事**没有任何推送**，只能靠轮询发现
（`spec/core-abi.md` §5.3.1）→ 宿主必须**≤ 1 秒调一次 `tick()`**。
`attachCocos` 已经按 1 秒节流了；但**游戏暂停时帧回调不跑** → 计时也会停
（「暂停时该不该超时」是业务决策，本包不替宿主做）。

---

## 计划从哪来

`plan.bin` 的字节布局见 [`spec/plan-layout.md`](../../../spec/plan-layout.md)，
冻结向量见 [`golden/plan/`](../../../golden/plan/README.md)。

⚠️ **本包与 `@ro/core` 之间用的是「仓库内相对路径」import**
（`../../../typescript/src/abi.ts`），**不是** npm 依赖 ——
因为本包是 `private: true`、**从仓内消费**。
若将来要真发布到 npm，两个选项：(a) 改成 npm workspace + `"@ro/core": "*"` 依赖；
(b) 把 ABI 常量**内联**进本包。
→ 在此之前，这条路径由门禁**钉死**（改路径 → 门禁报红）。

---

## 怎么跑

```bash
cd core/bindings/cocos
node --test "test/*.test.ts"     # 单测
node tools/plan-runner.ts --vectors ../../../golden/plan/vectors.json --out /tmp/out.jsonl
```

门禁（**跨端对账 + 包契约 + 变异自检**）：

```bash
bash scripts/check-cocos-binding.sh
```

---

## 状态

| 项 | 状态 |
|---|---|
| `plan.bin` 严格解码器 | ✅ 与 Python 参考编码器逐条对账 |
| 宿主编排器（**六条**宿主义务 + **两个**否决点） | ✅ 有单测逐条钉住 |
| Cocos 生命周期胶水 | ✅ 有单测 |
| **init 预算闸门**（`init_budget_ms` 消费 + 预算耗尽否决 + `min(条目超时, 剩余预算)`） | ✅ 已接上（与 Kotlin / Swift 同口径） |
| Kotlin / Swift 两端的 plan 解码向量断言 | ⏳ **未做**（已知会红：Swift 的解码器与 Kotlin 的差集**比 6 项更宽** —— 见 `scripts/PLAN-RUNNER-CONTRACT.md` §6） |
| 遥测子系统（JS 侧） | ⏳ 未做 —— 与 Kotlin 端一致，同意等待超时**不改变任何 Core 判定**（规范 §5.2 第 7 行自己写明） |
| 熔断 / 远程策略 / SDK 禁用注册表 | ⏳ 未做（那是**宿主**的能力，不是 Core 的） |
