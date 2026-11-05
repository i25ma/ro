# 人工评审清单（Manual Review Checklist）

> 自动化只覆盖 **C1 / C2 / C3 / C7**（见 [`README.md`](README.md)）。
> 下面这些 **必须由人看**，静态扫描只能给出文本级近似。
>
> **每个适配器都要走一遍。** 评审人签字前不要认为该适配器已通过 conformance。

---

## A. C2 · `requiresMainThread` 真机复核

> 自动化只校验「声明值 == 评审基线」。**基线本身** 必须真机验证。

- [ ] 在 **真机**（低配机优先）上验证：把 `requiresMainThread` 声明为 `false` 时，
      宿主把 init 放到工作线程，SDK **初始化成功**（无 `CalledFromWrongThread` 之类异常）。
- [ ] 验证 SDK 初始化后功能可用（归因回调 / 广告请求 / 推送注册 / 事件上报）。
- [ ] 记录实测结论：**SDK 版本、机型、结论**。
- [ ] 若结论是「必须在主线程」→ 改声明为 `true`，并同步更新 conformance 的评审基线。

| 适配器 | 声明 | 真机结论 | 评审人 / 日期 |
|---|---|---|---|
| `ro-adapter-appsflyer-android` | false | | |
| `ro-adapter-appsflyer-ios` | false | | |
| `ro-adapter-max-android` | false | | |
| `ro-adapter-max-ios` | false | | |
| `ro-adapter-onesignal-android` | false | | |
| `ro-adapter-onesignal-ios` | false | | |
| `ro-adapter-firebase-analytics-android` | false | | |
| `ro-adapter-firebase-analytics-ios` | false | | |
| `ro-adapter-crashlytics-android` | false | | |

---

## B. C4 · init 不自行判断同意状态（**硬红线**）

- [ ] `init()` 的完整实现里 **没有** 任何同意状态相关的分支。
- [ ] 适配器 **没有** 持有同意状态提供器（例如 `() -> Boolean` 形式的依赖）。
- [ ] 「用户撤回同意」的处理路径：确认由 **RO Core** 产出 `ACTION_SKIP_SDK`，
      而 **不是** 适配器内部的某个 `if`。
- [ ] 若适配器实现了 `RoConsentHook`：
  - [ ] 钩子实现里 **没有任何** `if` / `when` / 布尔判断；
  - [ ] 钩子只做 **转发**，且转发目标在该 SDK 版本里 **确实存在**
        （没有就退化为 no-op，同样合规）；
  - [ ] 钩子 **不会** 触发初始化。
- [ ] 全局搜索：适配器所在模块里没有第二个同意状态来源。

---

## C. C5 · init 不读系统时钟做业务判断

- [ ] `init()` 里没有 `System.currentTimeMillis` / `SystemClock` / `Date` / `Instant.now` 等。
- [ ] 「距上次初始化多久」这类语义 **没有** 被写进适配器（应该写进 `orchestrator.yaml` 的 `trigger`）。
- [ ] 适配器 **没有** 用 `timeoutMs` 做超时判断（超时由宿主中断）。

---

## D. C6 · init 内不调用其它 SDK

- [ ] `init()` 里只出现了 **本 SDK** 的符号。
- [ ] 适配器 **没有** 依赖另一个适配器的产物（适配器之间无依赖关系）。
- [ ] 顺序依赖只通过 `orchestrator.yaml` 的 `dependsOn` 表达。

---

## E. 其它红线（spec §5.1 / §6）

- [ ] init **之外** 没有触发网络请求（SDK init 自身必然可能发请求，那是 SDK 的行为）。
- [ ] 适配器 **没有** 持有跨会话的可变状态（连续失败计数 / 熔断属于宿主的持久化层）。
- [ ] 适配器 **没有** 自己切线程（`requiresMainThread` 只是声明）。
- [ ] 异常路径：SDK 抛异常时，适配器包装成 `RoAdapterException` 且保留 `cause`；
      宿主捕获后该 SDK **本会话不再重试**。
- [ ] 重复调用 `init()` 不会崩（宿主保证只调一次，但适配器重复调用必须安全）。

---

## F. 包体与依赖

- [ ] 该适配器是 **独立 artifact**，宿主不依赖它时它不进包体。
- [ ] 真实接入时 **没有** 残留 `stubs` 依赖（`compileOnly` 已换成真实坐标）。
- [ ] 适配器 artifact 里 **没有** 混入第三方替身类。

---

## G. 结论

- [ ] 我已确认：**自动化只覆盖 C1/C2/C3/C7**，C4/C5/C6 的语义部分由本清单覆盖。
- [ ] 我已确认：**通过 conformance 不等于不存在门闩绕过**（文本级扫描的固有边界）。

评审人：__________　日期：__________　适配器：__________
