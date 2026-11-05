# RO Core —— TypeScript（第三份实现）

RO 的端上调度 Core 有 **三份**实现：

| 实现 | 位置 | 目标端 |
|---|---|---|
| Kotlin | `core/kotlin` | Android |
| Swift | `core/swift` | iOS |
| **TypeScript** | `core/typescript`（本目录） | Web / 小游戏 / Node 宿主 |

三端共享 **唯一** 的行为契约 `golden/core/vectors.json`，输出必须
**逐字节相同**（由 `scripts/check-golden.sh` 的三端比对负责）。

---

## 1. 为什么是第三份

前两份（Kotlin / Swift）覆盖移动端。Web 与小游戏（`ro-cocos`）没有
Kotlin / Swift 运行时，于是需要一份 **TypeScript** 实现。

**但第三份不等于「照抄一遍」**：TypeScript 端是 **唯一**一份
**同时**要面对下列约束的实现 ——

- **无构建步骤**：Node 从 22.18 起默认开启 **类型擦除**（type stripping），
  `.ts` 可以直接跑。→ 不引入打包器、不产出 `dist/`。
- **运行时依赖为零**：`package.json` 的 `dependencies` 是空的。
  端上 SDK 编排库不该拖进一棵树。
- **位运算是 32 位有符号的**：`1 << 31` 得到 `-2147483648`。
  掩码统一归一到 **无符号 32 位**（`>>> 0`）。

## 2. 布局

```
core/typescript/
├── src/
│   ├── abi.ts            ABI 冻结常量 + 数据形状（契约的镜像）
│   ├── core.ts           纯函数调度器（算法本体）
│   ├── vectors.ts        golden 向量的读取
│   ├── golden-runner.ts  跨端比对用的规范化输出 runner
│   └── index.ts          公共出口
├── test/
│   ├── core.test.ts      语义单测（17 条）
│   └── golden.test.ts    端到端向量断言（8 条，直接读仓里的冻结向量）
├── package.json
├── package-lock.json
└── tsconfig.json
```

## 3. 跑起来

```bash
cd core/typescript

npm ci                 # 只装类型检查工具链（运行时零依赖）
npm test               # 25 条单测
npm run typecheck      # tsc --noEmit
npm run golden -- --vectors ../../golden/core/vectors.json --out /tmp/ts.out
```

> **不需要构建**。`node src/golden-runner.ts` 直接就能跑。

## 4. 门禁

`scripts/check-typescript.sh` 是这一份实现的守门人，它闭合六件事：

| # | 检查 | 为什么 |
|---|---|---|
| ⓪ | `ci.yml` 里**恰好一处**调用了它 | 门禁的价值有一半是「CI 也跑同样的断言」；接线断了没人会注意到 |
| ① | **入口不许强退**：仓里任何 TS 源文件都**不许** `process.exit()` | Windows 上 Node 会在**退出期**踩 libuv 断言（上游 `nodejs/node#56645`）→ **活已经干完却 abort**，退出码 `0xC0000409` 被 Git Bash 显示成 **127** → 门禁**假红**。改用 `process.exitCode` 即可（退出码相同）。**静态**且**不依赖 node** → 没有 node 的机器也受这条约束 |
| ② | **跨端对账**：ABI 枚举常量与 Core 公开成员，TS ↔ Kotlin ↔ Swift 逐条对账 | 「两端都是 3」这件事此前**没有任何检查**保证过 |
| ③ | 单测真跑，且**真实用例数 > 0** | `node --test` 的退出码 0 ≠ 跑了测试；**空测试文件**会被记成「一条通过的测试」 |
| ④ | golden runner 真产出，且行数 == 向量里的用例数 | 只看退出码会被「入口没触发」骗过去（进程以 0 退出但什么也没产出） |
| ⑤ | `tsc --noEmit` | 本机没装 tsc 时**显式 SKIP** 并点名由 CI 闭合 —— 不假装通过。**入口用包内真实入口** `node_modules/typescript/bin/tsc`（不是 `.bin/tsc`）—— 后者是 npm 的**平台相关派生产物**（符号链接 / cmd shim / 普通副本），被拷贝或解引用后它内部那条 `require('../lib/tsc.js')` 的解析基准就变了 → 必然加载失败 |

门禁末尾还会跑 **20 条变异自检**（`tools/selftest_typescript.py`），
逐条证明上面那些断言 **真的会红** —— 门禁自己全绿 ≠ 它真的会红。

> **每条变异都必须与平台无关**：否则它在一端「假绿」、另一端「假红」，
> 两边都会悄悄毁掉这道门禁的可信度。
> **M12**（golden runner 入口失效）最初就踩了这个坑 —— 它重注入的历史缺陷
> **只在 Windows 上显形**（POSIX 上手工拼的 `file://` 恰好拼对）→ 变异在 Linux 上
> 根本不生效 → CI 上判「这条变异没被抓住」。
> **M19** 覆盖「类型检查入口又去依赖 `.bin/tsc` 形态」→
> 自检的临时树会**主动**把 `.bin/tsc` 造成最坏形态（普通副本），
> 让这条性质在任何平台都能被本地基线覆盖。

## 5. 跨端常量为什么用「分组对象」

Kotlin 用 `object RoReason { const val CONSENT_DENIED = 1 }`，
Swift 用 `enum RoReason: UInt32 { case consentDenied = 1 }`，
TypeScript 照抄这个 **结构**：

```ts
export const RoReason = {
  CONSENT_DENIED: 1,
  // ...
} as const;
```

理由是 **机械可对账**：对账脚本可以直接按
「容器名 → 成员名 → 数值」三方比对，**不需要任何名字映射表**。
若改成扁平命名（`REASON_CONSENT_DENIED`），就得维护一张映射表 ——
那张表自己会漂，而且没人会发现。

> 为什么用 `const` 对象而不是 `enum`：
> Node 的类型擦除**只支持「可擦除语法」** —— `enum` / `namespace` /
> 构造器参数属性都不行（它们会改变运行期语义）。
> `tsconfig.json` 的 `erasableSyntaxOnly: true` 把这条纪律 **编译期**钉死。

## 6. 已知的端间差异（**显式登记**，不是漏项）

| 差异 | Kotlin | Swift | TypeScript | 说明 |
|---|---|---|---|---|
| `COUNT` 元常量 | 有 | **无** | 有 | Swift 用 enum 的 case 集合隐含表达「成员总数」 |

对账脚本的规则是：**共同成员必须逐值全等**；
**只在部分端存在的成员，必须在持有它的那一端登记在白名单里**。
白名单在 `tools/check_typescript.py` 的 `END_SPECIFIC_ENUM_MEMBERS` ——
新增端特有成员而不登记 → 门禁报红。

Core 的公开函数也按同一套规则登记：

| 实现 | 公开函数 |
|---|---|
| Kotlin | `onEvent` / `isLegal` / `onEventInto`（零分配缓冲变体） |
| Swift | `onEvent` / `isLegal` / `maskBit` / `triggerBit`（位运算 helper） |
| TypeScript | `onEvent` / `isLegal` |

## 7. 掩码为什么 32 位就够

`executed_mask` / `skipped_mask` 在 plan 里是 u64，但它们的位 **只可能**
对应某个 `sdk_id`（`sdk_id ∈ [0,31]`）—— 所以 **bit 32 以上永远是 0**。
而 Core 的三处掩码判定里，高位要么被 `& bit`（`bit ≤ 2^31`）滤掉，
要么被 `& depsMask`（`depsMask` 是 u32）滤掉 ——
**高位的取值不影响任何一条判定**。

Kotlin 用 `Long`、Swift 用 `UInt64`，本实现用 uint32，
三者的 **可观测行为完全一致**。

## 8. 相关文档

- [`spec/core-abi.md`](../../spec/core-abi.md) —— Core 的冻结契约（ABI 数值在此）
- [`scripts/GOLDEN-RUNNER-CONTRACT.md`](../../scripts/GOLDEN-RUNNER-CONTRACT.md) —— runner 契约
- [`golden/core/README.md`](../../golden/core/README.md) —— 向量文件格式
