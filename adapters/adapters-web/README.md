# RO Web 适配器（`adapters/adapters-web/`）

本目录放**纯 TypeScript 的 Web 端 SDK 适配器**：它们实现 RO 的适配器 SPI
（`adapters/adapter-api-ts/`，全仓唯一真源），把「RO Core 判定现在该初始化了」
翻译成一次第三方 SDK 的初始化调用。

| 包 | 产物名（`spec/adapter-enum.json`） | `sdk_id` | `adapter_id` | 第三方入口 |
|---|---|---|---|---|
| `@ro/adapter-ga4-web` | `ro-adapter-ga4-web` | 9 | 18 | `gtag("config", …)` |
| `@ro/adapter-facebook-pixel-web` | `ro-adapter-facebook-pixel-web` | 10 | 19 | `fbq("init", …)` |

---

## 初始化时机由 RO 编排（**这是这两个适配器存在的理由**）

**适配器不决定什么时候初始化** —— RO Core 决定。

```
RO Core（纯函数）           RO 宿主                        适配器
──────────────────────      ────────────────────          ──────────────────
计划 + 事件                 读门闩 / 依赖 / 预算           init(context)
   ↓                           ↓                             ↓
产出动作序列：              对每个「初始化」动作：           只做**怎么调**：
  · 初始化某个 SDK   ──►     · 查适配器                     · 调一次第三方入口
  · 跳过某个 SDK              · 设超时                       · 不判断该不该调
                             · 捕获异常（隔离 + 上报）
                             · 调 adapter.init(context)
```

具体地说：

- **构造适配器时什么都不做** —— 不调用第三方入口、不碰全局对象、不读时钟。
  `createGa4Adapter()` / `createFacebookPixelAdapter()` 只是捕获参数、构造闭包。
- **唯一的一次第三方调用发生在 `init()` 里**，而 `init()` 只由 RO 宿主调用。
- **触发条件由 Core 判定**（计划里的门闩、依赖、触发源、超时预算），
  适配器**一个字段都不看** —— `RoAdapterContext` 里的触发源 / 预算 / 时刻
  对这两个适配器都是**无用信息**。
- **初始化失败由宿主隔离**：`init()` 抛出的异常会被宿主捕获、记录并上报，
  **不会带崩游戏**（`spec/adapter-interface.md` §4.1）。

> 为什么非得这样切分：若适配器在构造时就调用 SDK，「谁决定初始化时机」就同时
> 落在两个地方 —— RO 的门闩被绕开一半，行为也无法用同一份计划复现。

---

## 怎么用

配套 `@ro/cocos`（Cocos Creator 3.x 的 JS 层绑定）：

```ts
import { createRo } from "@ro/cocos";
import { createGa4Adapter } from "@ro/adapter-ga4-web";
import { createFacebookPixelAdapter } from "@ro/adapter-facebook-pixel-web";

const ro = createRo({
  plan,                                   // loadPlan 的产物（失败则传 null → 降级）
  adapters: [
    createGa4Adapter({ measurementId: "G-XXXXXX" }),
    createFacebookPixelAdapter({ pixelId: "1234567890" }),
  ],
});
```

要点：

- **适配器按 `sdk_id` 匹配**，不是按数组下标 —— 顺序无所谓，多余的适配器会被忽略。
- `plan` 里每个条目的 `adapter_id` 要与 `spec/adapter-enum.json` 一致
  （`loadPlan` 的产物里就有，别手抄）。
- **页面必须自己先加载第三方脚本片段**（gtag.js / fbevents.js）。
  适配器**只调用**它暴露出来的全局入口，**不注入脚本标签**。
  脚本没加载 → `init()` 抛异常 → 宿主隔离并上报，不影响其他 SDK。
- **可以注入作用域**（给测试用）：`createGa4Adapter({ …, scope: fakeScope })`。
  不传时作用域就是页面的全局对象。

两个适配器的行为契约：

| | 调用的第三方入口 |
|---|---|
| `@ro/adapter-ga4-web` | `gtag("config", measurementId)`；带了 `config` 时是 `gtag("config", measurementId, config)`（**参数个数由配置决定**，不传 `undefined`） |
| `@ro/adapter-facebook-pixel-web` | `fbq("init", pixelId)`，随后（`trackPageView` 不为 `false` 时）`fbq("track", "PageView")` —— **顺序固定** |

---

## 它们**不做**什么

这四条是 `spec/adapter-interface.md` §5.1 的硬红线，**两个适配器都严格遵守**：

1. ❌ **不判断用户是否同意** —— 「什么时候初始化」是 RO Core 的职责。
   适配器内部再判一次就等于多了一道门闩，而多出来的门闩没有统一的撤销 / 重试语义。
2. ❌ **不读系统时钟** —— 超时预算由宿主算好后放进 `RoAdapterContext.timeoutMs`，
   适配器不比较时间，也不做任何基于时间的判断。
3. ❌ **不自己发网络请求** —— 只调用页面**已经加载好**的第三方 SDK 全局入口。
   第三方 SDK 自己的网络行为是它的事，不是适配器额外做的。
4. ❌ **不注入脚本标签** —— 第三方脚本片段是**游戏页面**的职责。
   适配器不碰 DOM、不创建元素。

另外两条实现纪律：

5. ❌ **不按 SDK 编号分支** —— `sdk_id` 只作为**一个常量**声明一次；
   绝不写「编号等于某个值就怎样」这种判断（那是排期决策，属于闭源服务端；
   `scripts/assert-no-hardcoded-decisions.sh` 守着这条）。
6. ❌ **不持有跨会话的可变状态** —— 适配器是无状态的。

> 「不注入脚本」这一条为什么重要：脚本注入 = 适配器在**初始化之外**做了事，
> 也就绕开了 RO 的时机控制。RO 要能说「这个 SDK 是在用户同意之后、第 3 帧、
> 预算 120ms 内初始化的」，前提是**除了 `init()`，没有任何别的入口会碰它**。

---

## 「初始化时机可编排」—— 端到端用例在哪

`test/orchestration.test.ts` 是 T7.5 验收标准之二（「初始化时机可编排」）的**直接证据**：
它用**同一份计划**驱动两个适配器，钉住四件事：

1. **同意之前，一个 SDK 都不初始化**（第三方入口调用次数 = 0）；
2. **同一份计划里，不同 SDK 的初始化发生在不同时间点** ——
   GA4 的 trigger 是 `consent`、Facebook 的是 `firstFrame`，
   所以同意那一刻只初始化前者，首帧到达才轮到后者；
3. **幂等**：重复派发同一个事件不会重复初始化；
4. **同意回升**：先拒绝 → 后同意，**仍然能初始化**。

> 它用的是 `@ro/cocos` 里那份**平台无关**的宿主编排器（`RoOrchestrator`），
> 而不是在测试里**再写一份**简化版 ——
> 后者只会证明「测试跟测试自己一致」，
> 而宿主的五条义务恰恰是「时机可编排」**成立的前提**（`spec/core-abi.md` §5.2）。
>
> ⚠️ 这**不**意味着 Web 适配器依赖 Cocos：两个适配器包不 import 任何 Cocos 的东西。

## 门禁

```bash
scripts/check-web-adapters.sh
```

它闭六件事：CI 接线 / 枚举表自洽 / **三方对账**（目录名 ↔ 枚举表 ↔ 源码里的 `sdk_id`）/
**适配器红线扫描**（R1–R5）/ 单测真跑 + 类型检查 / **31 条变异自检**。

---

## 目录结构

```
adapters/adapters-web/
├── README.md
├── package.json          # 编排验证包（不发布）
├── tsconfig.json
├── test/orchestration.test.ts   # **「初始化时机可编排」的端到端用例**
├── ro-adapter-ga4-web/
│   ├── package.json
│   ├── tsconfig.json
│   ├── src/index.ts          # 适配器实现（唯一真源：适配器 SPI 在 adapter-api-ts/）
│   └── test/ga4.test.ts
└── ro-adapter-facebook-pixel-web/
    ├── package.json
    ├── tsconfig.json
    ├── src/index.ts
    └── test/facebook-pixel.test.ts
```

- **零第三方运行时依赖** —— 唯一的依赖是适配器 SPI，且是**纯类型依赖**
  （`import type`），运行时不需要它。
- **类型擦除友好** —— 不使用 `enum` / `namespace` / 构造器参数属性 / 装饰器，
  Node 22.18+ 可直接跑（`.ts` 里只有可擦除的语法）。
- 类型导入一律用 `import type`（`verbatimModuleSyntax`）。

## 本地跑测试 / 类型检查

```bash
# 单测（三个包各跑一次）
cd adapters/adapters-web/ro-adapter-ga4-web        && node --test "test/*.test.ts"
cd adapters/adapters-web/ro-adapter-facebook-pixel-web && node --test "test/*.test.ts"
cd adapters/adapters-web                           && node --test "test/*.test.ts"

# 类型检查（用仓内已装好的 tsc）
node core/typescript/node_modules/typescript/bin/tsc --noEmit -p adapters/adapters-web/ro-adapter-ga4-web/tsconfig.json
node core/typescript/node_modules/typescript/bin/tsc --noEmit -p adapters/adapters-web/ro-adapter-facebook-pixel-web/tsconfig.json
node core/typescript/node_modules/typescript/bin/tsc --noEmit -p adapters/adapters-web/tsconfig.json

# 或者一把梭（门禁：接线 + 对账 + 红线 + 单测 + 类型检查 + 31 条变异自检）
scripts/check-web-adapters.sh
```

> `tsconfig.json` 里的 `typeRoots` 指向 `core/typescript/node_modules/@types` ——
> 因为 `@types/node` 只在那一个包里安装过（它是 `core/typescript` 的开发依赖，
> CI 里 `npm ci` 也会装上），本目录**不引入自己的 `node_modules`**。
