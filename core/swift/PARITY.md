# RO Swift Core ↔ core-abi.md §5.1 对照表（PARITY）

> **这份文件是 Swift Core 的主要验证证据。**
>
> ⚠️ **2026-11-04 订正**：本文件早先写着「本机没有 Swift 工具链，因此 Swift 代码无法在本地编译」——
> **这条已经过时**：本机**有** Swift 6.4.1（Windows 版），
> `swift test --package-path core/swift` 能**真的编译并跑完全部测试**。
> 下面的对照表**仍然是**逐行对照的证据（它给出可 grep 的表达式与行号），
> 但**不再**是「本地唯一能做的验证」——
> 现在**本地就能编译、跑单测、跑冻结向量**。
> 详见 §0 与 §5。
>
> | 参考实现 | 位置 | 角色 |
> |---|---|---|
> | `ro/tools/gen_core_vectors.py` → `on_event()` | 第 32–101 行 | **行为仲裁者**（它生成了冻结向量，能复现全部 101 条用例） |
> | `ro/core/kotlin/.../core/RoCore.kt` → `evaluate()` | 第 120–186 行 | **第二参考**（Android 端，与本文件逐行同构） |
> | `ro/golden/core/vectors.json` | 41 向量 / 101 用例 | **冻结契约**（期望值） |
>
> ⚠️ **当规范与参考实现看起来不一致时，以参考实现（= 冻结向量的 `expect`）为准**，
> 规范是 **措辞** 的仲裁者。

---

## §0 环境事实（必须先读）

| 事实 | 影响 |
|---|---|
| ⚠️ **2026-11-04 订正**：本机**有** Swift 工具链（**6.4.1**，Windows 版，`swift.exe` / `swiftc.exe` 都在盘上）。`swift test --package-path core/swift` **能编译并跑完全部测试**（2026-11-04 实测 **210 条全绿**）。本文件早先写的「本机无 Swift 编译器、Swift 代码从未在本地编译或运行过」**已过时** | **编译 / 类型 / 语法这一环现在本地就能闭合**，不必再等 CI。CI 仍然保留 macOS + Linux 的编译，但**本地不再是盲区**。 |
| ⚠️ **2026-11-04 订正**：本机**有 JDK 17**（`D:\workspace\learn\ai\.toolchain\jdk-17.0.20.1+1`），Kotlin 端**能在本地跑**（`:ro-core:test`，2026-11-04 实测 334 条全绿）。本文件早先写的「本机只有 JDK 8」**已过时** | **跨端比对不必再等 CI** —— Kotlin 与 Swift 两端都能本地跑，冻结向量能本地逐条对账。 |
| 本机有 **Python 3.14** | 用来做算法镜像验证（见 §5）。 |

**本地已实际执行的验证**（见 §5）：**Swift 包编译 + 全量单测**（210 条）、
**Kotlin 全量单测**（334 条）、Python 镜像复现**全部**冻结用例、输出格式逐字节符合契约、
SHA-256 镜像与 `hashlib` 完全一致、`git status` 证明只改了 `ro/core/swift/**`。

---

## §1 §5.1 逐步骤对照表

下表左侧是 `core-abi.md` §5.1 的伪代码，右侧是 **Swift 的原样表达式**（可复制粘贴去 grep）。
行号对应 `Sources/RoCoreKit/RoCore.swift`（本文件写成时的行号）。

### 入口（core-abi.md §3）

| 规范 | Swift 表达式 | 行 | 与参考实现的关系 |
|---|---|---|---|
| `ro_on_event(plan, event, now_ms, state, out)` | `public static func onEvent(plan: RoPlan?, event: RoEvent, nowMs: UInt64, state: RoState, into out: inout [RoAction]) -> Bool` | 51–72 | Kotlin：`RoCore.onEvent(plan, event, nowMs, state, out)`（RoCore.kt:63）。**同一个入口**，参数一一对应。 |
| `plan == nullptr` → 返回空 | `guard let plan = plan else { return false }` | 62 | Kotlin：`if (plan == null \|\| state == null) return false`（RoCore.kt:71）。 |
| `entry_count > 32` → 返回空 | `guard isLegal(plan) else { return false }` | 65 | Kotlin：`if (!isLegal(plan)) return false`（RoCore.kt:72）。 |
| 合法性判定 | `plan.entryCount <= maxEntries && plan.entries.count <= 32` | 80 | Python：`if entry_count > 32 or len(entries) > 32: return []`（gen_core_vectors.py:38）。**三者一致**。 |
| 输出写入调用方缓冲 | `out.removeAll(keepingCapacity: true)` … `out.append(...)` | 58, 145… | Kotlin：`out.clear()`（RoCore.kt:70）。Swift 用 `removeAll(keepingCapacity: true)` **保留容量**（不重新分配）。 |

### §5.1 主算法

| §5.1 步骤 | Swift 表达式（原文） | 行 | Python 对应（gen_core_vectors.py） |
|---|---|---|---|
| **首行**：`local_exec = state.executed_mask` | `let executed = UInt32(truncatingIfNeeded: state.executedMask)`<br>`var localExec = executed` | 118, 121 | `executed = state.get("executed_mask", 0)` / `local_exec = executed`（41, 47） |
| **首行**：`local_skip = state.skipped_mask` | `let skipped = UInt32(truncatingIfNeeded: state.skippedMask)`<br>`var localSkip = skipped` | 119, 122 | `skipped = state.get("skipped_mask", 0)` / `local_skip = skipped`（42, 48） |
| **遍历**：按 entries 数组顺序 | `for entry in entries {` | 127 | `for e in entries:`（51） |
| **位**：`bit(sdk_id)` | `let bit = maskBit(sdkId)` | 129 | `bit = 1 << sdk_id`（53） |
| **(a)** `enabled == 0` → 不产出动作 | `if entry.enabled == 0 { continue }` | 132 | `if not e.get("enabled", 1): continue`（56） |
| **(b)** 已执行 → 不产出动作 | `if (localExec \| executed) & bit != 0 { continue }` | 135 | `if (local_exec \| executed) & bit: continue`（60） |
| **(b2)** 已跳过 → 不产出动作 | `if (localSkip \| skipped) & bit != 0 { continue }` | 138 | `if (local_skip \| skipped) & bit: continue`（62） |
| **(c)-1** 同意不满足 → skip | `if entry.requiresConsent != 0 && state.consentState != RoConsentState.granted.rawValue {` | 141 | `if e.get("requires_consent", 0) and consent_state != 1:`（66） |
| **(c)-1** reason = denied ? 1 : 2 | `let reason: UInt32 = (state.consentState == RoConsentState.denied.rawValue)`<br>`    ? RoReason.consentDenied.rawValue`<br>`    : RoReason.consentUnknown.rawValue` | 142–144 | `reason = 1 if consent_state == 2 else 2`（67） |
| **(c)-1** 产出 skip 动作 | `out.append(RoAction(action: RoActionType.skipSdk.rawValue, sdkId: sdkId, reason: reason))` | 145 | `actions.append((ACTION_SKIP, sdk_id, reason))`（68） |
| **(c)-1** 并置 `local_skip` | `localSkip \|= bit` | 146 | `local_skip \|= bit`（69） |
| **(c)-1** ★ 不再检查 trigger | `continue`（同 if 体内） | 147 | `continue`（70） |
| **(c)-2** 登录不满足 | `if entry.requiresLogin != 0 && state.loginState != RoLoginState.loggedIn.rawValue {` | 150 | `if e.get("requires_login", 0) and login_state != 1:`（72） |
| **(c)-2** logged_out + init_anyway → init | `if state.loginState == RoLoginState.loggedOut.rawValue`<br>`    && entry.onConditionTimeout == RoConditionTimeout.initAnyway.rawValue {` | 154–155 | `if login_state == 2 and e.get("on_condition_timeout", 0) == 1:`（75） |
| **(c)-2** reason = 8 + trigger | `reason: RoReason.triggerReason(entry.trigger)` | 158 | `TRIGGER_REASON_BASE + e["trigger"]`（76） |
| **(c)-2** ★ 跳过 trigger 检查 | `continue`（同 if 体内） | 164 | `continue`（78） |
| **(c)-2** 并置 `local_exec` | `localExec \|= bit` | 163 | `local_exec \|= bit`（77） |
| **(c)-2** skip 策略 → 仍然 pending | `continue`（if 体末尾，无动作） | 165 | `continue`（79） |
| **(d)** 依赖未满足 | `let deps = entry.depsMask`<br>`if deps != 0 {` | 169–170 | `deps = e.get("deps_mask", 0)` / `if deps:`（82–83） |
| **(d)** 依赖未满足且未被跳过 → pending | `if (localExec \| executed) & deps != deps {` … `continue` | 171, 184 | `if exec_mask & deps != deps:` … `continue`（86, 91） |
| **(d)** 被依赖方被跳过 → skip(7) | `if (localSkip \| skipped) & deps != 0 {`<br>`    out.append(RoAction(action: RoActionType.skipSdk.rawValue, sdkId: sdkId, reason: RoReason.dependBlocked.rawValue))`<br>`    localSkip \|= bit` | 174–182 | `if skip_mask & deps != 0:` → `actions.append((ACTION_SKIP, sdk_id, 7))` / `local_skip \|= bit`（87–89） |
| **(e)** trigger 未到达 → pending | `if triggered & triggerBit(entry.trigger) == 0 { continue }` | 189 | `if not (triggered & (1 << e["trigger"])): continue`（94） |
| **(f)** 产出 init | `out.append(RoAction(action: RoActionType.initSdk.rawValue, sdkId: sdkId, reason: RoReason.triggerReason(entry.trigger)))` | 192–197 | `actions.append((ACTION_INIT, sdk_id, TRIGGER_REASON_BASE + e["trigger"]))`（98） |
| **(f)** 并置 `local_exec` | `localExec \|= bit` | 199 | `local_exec \|= bit`（99） |
| **返回**：顺序 = entries 数组顺序 | `for entry in entries { … }`（**没有排序**） | 127 | `for e in entries:`（无排序） |

**结论：§5.1 的十个编号步骤（首行 / a / b / b2 / c / d / e / f + 遍历顺序 + 返回顺序）
与 Python 参考实现逐条同构，与 Kotlin 实现逐条同构。**

---

## §2 ⚠️ 两个「看起来都合理、但必须一致」的地方

> 这是 Swift 端 **最容易与 Kotlin 端悄悄分叉** 的两处。两端都必须一样。

### 2.1 `plan.entry_count` 必须来自 JSON —— **不能**用 `entries.count` 代替

| | 写法 | 后果 |
|---|---|---|
| ❌ 错 | `RoPlan(entries: entries, entryCount: UInt32(entries.count))` | `v017_illegal_entry_count`（`entry_count = 99`、`entries` 只有 1 条）会被当成 **合法计划**，Core 会照常产出动作 → 与冻结 `expect`（空动作集）**不符** → 跨端 golden 比对失败。 |
| ✅ 对 | `entryCount = UInt32(truncatingIfNeeded: p["entry_count"]?.uintValue ?? 0)` | 原样透传，Core 靠 `entry_count > 32` 判定非法。 |

**落地位置**：

| 位置 | 代码 |
|---|---|
| `Sources/RoGoldenSupport/GoldenVectors.swift:92` | `let entryCount = UInt32(truncatingIfNeeded: p["entry_count"]?.uintValue ?? 0)` |
| `Sources/RoCoreKit/RoPlan.swift:17–19, 31–42, 54–56` | `entryCount` 在 **完整构造里是必填参数**；便利构造 `init(entries:)` 明确标注「禁止在读文件的路径上使用」。 |
| `Sources/RoCoreKit/RoCore.swift:80` | `plan.entryCount <= maxEntries && plan.entries.count <= 32` —— **两个数都要看**。 |
| `Tests/RoCoreTests/GoldenVectorsTests.swift:95` | `testEntryCountComesFromJsonNotFromEntriesCount` 断言 `entryCount == 99` 且 `entries.count == 1`。 |

**Kotlin 侧同一处**：`core/kotlin/.../golden/GoldenVectors.kt:103` → `entryCount = p.int("entry_count", 0)`。
⚠️ 注意 Kotlin 的 `RoPlan` 有一个 `entryCount = entries.size` 的 **默认参数**——
若哪条路径 **漏传** `entryCount`，Kotlin 会静默退回 `entries.size`，而 Swift 的完整构造 **编译期** 强制必填。
**这是两端的一个不对称点**：Swift 更严格，行为仍一致。

### 2.2 `triggered_mask` 的口径：runner **原样使用**，不代劳置位

| 口径 | 结果 |
|---|---|
| 原样使用 `case.state.triggered_mask`（**两端默认**） | 全部冻结用例吻合。 |
| runner 再 OR 上 `bit(case.event)` | 与冻结 `expect` 冲突的用例**恰恰是那些故意用 `triggered_mask = 0` 表达「trigger 还没到」的**。<br>闩锁冲突：3 条用例 —— **这条数字是算出来的**（`tools/gen_core_vectors.py` 逐条比对「原样掩码」与「OR 上 `bit(event)`」两次运行的结果），由 `tools/gen_core_vectors.py --check` 与 [`golden/core/README.md`](../../golden/core/README.md) 的真源块共同守住。 |

- Swift：`Sources/RoGoldenSupport/GoldenRunner.swift`（默认 `latchEvent = false`），命令行开关 `--latch-event`。
- Kotlin：`core/kotlin/.../golden/GoldenRunner.kt`（默认 `latchEvent = false`），开关同名 `--latch-event`。
- 回归测试：`Tests/RoCoreTests/GoldenVectorsTests.swift` **独立实算**冲突面
  （同一条用例跑两次 Core、取差集），再与 runner 报告的条数逐条对账 ——
  **不写死条数**，因为它是向量一变就变的派生量。
- ⚠️ **别把「`triggered_mask = 0`」等同于「会冲突」**：`v026_three_dimensions/nothing satisfied -> ...`
  同样是 `triggered_mask = 0`，但它**不冲突** —— 冻结 `expect` 是 `[{skip,0,2}]`，
  同意门闩先于 trigger 判定，置不置位都产出同一条 skip。
  （Kotlin / Swift 的 runner 注释此前都把这几条**写死成清单** —— 写死的清单就是这么漂的：
  Swift 侧曾把 `v026` 也算成冲突用例，而 Kotlin 侧写的是另一个数。**现在两边都不写死。**）

---

## §3 手工逐步推演（场景 → 结果）

> 每一行都按 **「输入 → 走哪几步 → 输出」** 写清楚。
> 对应的可执行断言在 `Tests/RoCoreTests/RoCoreBehaviourTests.swift`（括号内为测试函数名）。

| # | 场景 | 输入 | 走过的步骤 | 输出 | 断言 |
|---|---|---|---|---|---|
| 1 | **同意 granted** | entry0(trigger=consent, requires_consent=1)；consent=granted；triggered=0b0001 | a→b→b2→**c 同意满足**→d→**e 命中**→f | `init(sdk0, reason=8)` | `testConsentGrantedProducesInit` |
| 2 | **同意 denied** | 同上；consent=denied | a→b→b2→**c 同意不满足 → skip(1)**（**不再看 trigger**） | `skip(sdk0, reason=1)` | `testConsentDeniedProducesSkipWithReasonOne` |
| 3 | **同意 unknown** | 同上；consent=unknown | 同 #2，reason 取 2 | `skip(sdk0, reason=2)` | `testConsentUnknownProducesSkipWithReasonTwo` |
| 4 | **同意未满足 + trigger 未到** | 同 #2；triggered=0 | c 先于 e → 仍然 skip | `skip(sdk0, reason=1)` | `testConsentFailureSkipsBeforeTriggerCheck` |
| 5 | **登录 pending（unknown）** | entry1(requires_login=1)；login=unknown；triggered=0b0010 | a→b→b2→c 同意通过→**c 登录不满足 → pending** | **无动作** | `testLoginPendingProducesNoAction` |
| 6 | **登录 granted** | 同 #5；login=logged_in | →d→e→f | `init(sdk1, reason=9)` | `testLoginGrantedProducesInit` |
| 7 | **登出（策略 skip）** | 同 #5；login=logged_out | c 登录不满足且策略=skip → **pending（不是 skip！）** | **无动作** | `testLogoutStaysPendingAndDoesNotSkip` |
| 8 | **登出（策略 init_anyway）** | entry1(requires_login=1, on_condition_timeout=1)；login=logged_out；triggered=0 | c → 直接 init，**跳过 e** | `init(sdk1, reason=9)` | `testLogoutWithInitAnywayInitialisesAndSkipsTriggerCheck` |
| 9 | **依赖同趟满足** | entry0(consent 门闩)；entry1(deps=bit0)；consent=granted；triggered=0b0011 | entry0 → f（置 local_exec bit0）→ entry1 → d：`local_exec & deps == deps` **成立** → e → f | `init(sdk0,8)`, `init(sdk1,9)` | `testDependencySatisfiedWithinTheSamePass` |
| 10 | **依赖 pending** | 同 #9，但 sdk0 的 trigger 未到 | entry0 → e 不满足 → pending；entry1 → d：依赖未满足且 **未被跳过** → pending | **无动作** | `testDependencyPendingProducesNoAction` |
| 11 | **跳过传染** | entry0(consent 门闩)；entry1(deps=bit0)；entry2(deps=bit1)；consent=denied | entry0 → c → skip(1)（置 local_skip bit0）→ entry1 → d：依赖未满足 **且** local_skip 命中 → skip(7) → entry2 同理 | `skip(0,1)`, `skip(1,7)`, `skip(2,7)` | `testSkipCascadeProducesDependBlocked` |
| 12 | **跨事件的跳过传染** | 同 #11；`skipped_mask = 0b1`（上一轮跳过过 sdk0） | entry0 → b2 命中 → 不产出；entry1 → d：local_skip 命中 → skip(7) | `skip(sdk1, reason=7)` | `testSkipCascadeAcrossEventsUsesSkippedMask` |
| 13 | **禁用** | entry0(enabled=0) | a → **不产出任何动作（连 skip 都没有）** | **无动作** | `testDisabledSdkProducesNothingAtAll` |
| 14 | **禁用作为依赖方** | entry0(enabled=0)；entry1(deps=bit0) | entry0 → a（**不置 local_skip**）→ entry1 → d：依赖未满足且未被跳过 → **pending** | **无动作** | `testDisabledDependencyLeavesDependentPending` |
| 15 | **trigger 闩锁持续** | entry0(trigger=firstFrame) | ① triggered=0 → e 不满足 → 无动作；② triggered=0b0010 → f → init(9)；③ 再来事件 + executed=bit0 → b 命中 → 无动作 | 0 → 1 条 → 0 条 | `testTriggerLatchIsPersistent` |
| 16 | **四个 trigger 的 reason** | 四个 entry 分别用 trigger=0/1/2/3 | f 的 reason = 8/9/10/11 | `init(0,8)`,`init(0,9)`,`init(0,10)`,`init(0,11)` | `testTriggerReasonMatrix` |
| 17 | **空计划** | `entries = []`，`entry_count = 0` | 合法性通过 → 循环不执行 | **无动作**（返回 `true`） | `testEmptyPlanProducesNoActionButIsLegal` |
| 18 | **entry_count > 32** | `entry_count = 99`，1 条 entry | 入口 `guard isLegal` → **整体拒绝** | **无动作**（返回 `false`） | `testEntryCountAbove32IsRejectedWholesale` |
| 19 | **entries > 32** | 33 条 entry | 入口 `guard isLegal` → **整体拒绝** | **无动作**（返回 `false`） | `testMoreThan32EntriesIsRejectedWholesale` |
| 20 | **输出顺序 = entries 顺序** | entry2(prio=5), entry0(prio=10), entry1(prio=30) | 线性遍历，**不按 priority 重排** | `init(2,9)`, `init(0,9)`, `init(1,9)` | `testOutputOrderFollowsEntriesOrderNotPriority` |

### 3.1 两条与 **文案** 冲突、以 **`expect` 为准** 的冻结向量

| 向量 | 文案说 | 冻结 `expect` | 本实现 |
|---|---|---|---|
| `v021_disabled_dependency` | 「被依赖方被禁用 → 依赖方 **连带跳过**（reason=7）」 | `[]`（**空动作集**） | `[]` —— 禁用 **不置 `local_skip`**，依赖方是 **pending** |
| `v026_three_dimensions/nothing satisfied -> sdk 0 is skipped (consent unknown), sdk 1 waits for login, sdk 2 waits for its dependency` | 「nothing satisfied → **no action**」 | `[{skip, 0, 2}]`（同意 unknown → skip） | 同 `expect` —— 同意门闩 **先于** trigger 判定 |

> ⚠️ **照着文案去「修正」行为就会与冻结向量对不上。**
> `expect` 才是契约（它就是参考实现的输出）。

---

## §4 Swift 可能与 Kotlin 分叉的地方（逐条列明 + 防呆措施）

| # | 风险 | Kotlin 的行为 | Swift 的行为 | 防呆措施 |
|---|---|---|---|---|
| 1 | **`entry_count` 被 `entries.count` 顶替** | `RoPlan` 有 `entryCount = entries.size` 默认参数，漏传会静默退回 | 完整构造 **强制必填** | §2.1；`testEntryCountComesFromJsonNotFromEntriesCount` |
| 2 | **`triggered_mask` 口径** | runner 默认原样使用 | 同（`latchEvent = false`） | §2.2；`testLatchEventFlagConflictsWithExactlyTwoFrozenCases` |
| 3 | **`sdk_id == 31` 的 `1 << 31`** | `1L shl 31`（Long）→ 合法 | `UInt32(1) << 31` → 合法（`UInt32` 位宽 32，shift 31 未越界） | `maskBit` 用 `sdkId < 32` 守卫；`testOutOfRangeSdkIdDoesNotTrap` |
| 4 | **`sdk_id >= 32` 的越界移位** | `1L shl 32` = 0x1_0000_0000（Long 合法），且 **会** 命中掩码第 32 位 | `maskBit` 返回 **0**（不 trap、也没有第 32 位） | §5.5 要求「实现必须忽略高位」，Swift 行为 **更** 合规；非法计划在入口就被整体拒绝，冻结向量不含此情形 |
| 5 | **`~` 与 `!~` 的取反** | Core **完全没用**取反运算（只有 `&`/`\|`） | 同（无 `~`） | Core 无取反 → 该类差异 **不存在**；`HealthGuard` 里的 `~e` 属宿主，不参与行为契约 |
| 6 | **`Int` vs `UInt32` 的符号性** | 全部用 `Int`（有符号） | 全部用 `UInt32`（无符号） | ABI 的字段本来就是 `uint32_t`；所有比较都是「与 0 比」或「相等」，**没有**依赖符号性的表达式；`UInt32(truncatingIfNeeded:)` 显式表达「取低 32 位」 |
| 7 | **移位越界 trap** | Kotlin `1 shl 32`（Int）**回绕**成 `1`（移位量取模 32），`1 shl trigger` 越界会静默变成别的 trigger | Swift `<<` 越界 **直接 trap** | `maskBit` / `triggerBit` 都先判 `< 32`；`testOutOfRangeTriggerDoesNotTrap` |
| 8 | **`8 + trigger` 的溢出** | `TRIGGER_BASE + trigger`（Int）溢出回绕 | 用 `&+`（回绕，不 trap） | `RoReason.triggerReason` 用 `&+`；合法 trigger 只可能 0…3 |
| 9 | **掩码高位（§5.5）** | Kotlin 用 Long，**事实上会**用上第 32…63 位 | Swift **截断到 32 位**（§5.5 明文要求「实现必须忽略高位」） | 冻结向量的掩码都 ≤ 2³¹，两端无差异；`testHighMaskBitsAreIgnored` 锁定 Swift 侧行为 |
| 10 | **`Bool` vs `0/1`** | `requiresConsent != 0`（Int） | `entry.requiresConsent != 0`（UInt32） | 字段存 **裸数值**，比较方式相同；Swift 侧另有 `isEnabled` / `isMainThread` 便捷访问器，**不参与** 算法 |
| 11 | **数组拷贝开销（COW）** | `entries` 是 `Array`（Java 数组） | `entries` 是 Swift `Array`（COW） | Core 只 **读** `plan.entries`，不修改 → 不触发 COW 复制；`let entries = plan.entries` 一次 retain，无分配 |
| 12 | **`Optional` 装箱** | — | Core 的热路径 **没有 Optional**（`guard let plan` 只在入口一次） | `RoAction` 的字段全是 `UInt32`（非 Optional），`reasonCode` / `actionType` 只是只读便捷视图，**不在热路径** |
| 13 | **中间数组 / 字典** | Kotlin 用 `inline` + `sink` 回调避免闭包分配 | Swift 直接 `out.append(...)` 写 **调用方** 的数组 | Core 内 **零** 中间集合；`out` 由调用方持有（宿主可 `reserveCapacity(32)` 预分配） |
| 14 | **`out` 的清空语义** | `out.clear()`（保留容量） | `out.removeAll(keepingCapacity: true)`（保留容量） | 两者都不重新分配 |
| 15 | **顺序：skip 先于 init 的产出** | 同一趟里 skip 与 init 按 entries 顺序混排 | 同 | 两端都是「线性遍历 + 立即产出」 |
| 16 | **非法输入的返回约定** | 返回 `false`，`out` 为空 | 同（`guard` 之前先清空 `out`） | `testNilPlanReturnsFalseWithNoActions` |

---

## §5 本地实际跑过的验证（不含编译）

| 验证 | 手段 | 结果 |
|---|---|---|
| **算法正确性** | `tools/core_mirror.py` —— 把 `RoCore.swift` 的算法 **逐行** 复刻成 Python，跑 **全部 41 向量 / 101 用例** | ✅ **100/100 全部吻合**（`mirror agrees with all 101 cases`） |
| **runner 输出格式** | 同一镜像按 runner 的格式函数生成 `.out`，逐行校验：无尾随空格、每行一个冒号、末尾保留换行符；前两行与契约 §4 的示例 **逐字节相同** | ✅ 通过（22 行空动作行 **均无** 尾随空格） |
| **SHA-256** | `tools/sha256_mirror.py` —— 复刻 `Sources/RoDigest/Sha256.swift`（**独立 `RoDigest` target**：RoCore 禁分配、RoCoreHost 依赖 RoTelemetryKit 会成环），与标准库 `hashlib` 对拍（含 `""`/`"abc"`/56 字节/1000 字节/256 字节边界） | ✅ 8/8 一致 |
| **Core 纯净性** | `Tests/RoCoreTests/CorePurityScanTests.swift` —— 扫描 `Sources/RoCoreKit/*.swift`（去注释/字符串后）禁止 I/O、线程、时钟、`UUID()`、`print`、强解包、任何 `import` | 🔶 **源码层已满足**（人工核对）；**测试需 CI 执行** |
| **改动范围** | `git -C ro status --short` | ✅ 只出现 `ro/core/swift/**` |
| **Swift 编译 / 单测** | `swift test --package-path core/swift` | ✅ **2026-11-04 起本地可跑**（Swift 6.4.1 · 210 条全绿；此前本文件写的是「❌ 本机无工具链，从未执行」——**已过时**） |

### 5.1 镜像与 Swift 的一致性维护规则

`tools/core_mirror.py` 与 `Sources/RoCoreKit/RoCore.swift` **必须同步修改**：
分支结构、比较顺序、位运算一一对应。CI 上 `swift test` 会用 **真正的 Swift** 再跑一遍冻结向量，
因此镜像只是「本地没有编译器时的替身」，**不是** 契约的最终裁判。

---

## §6 已知差异汇总（需要评审者确认的 2 条）

1. **掩码高位**：Swift 按 §5.5 截断到 32 位；Kotlin 用 64 位 Long，**事实上**会用上高位。
   冻结向量不覆盖；建议 **Kotlin 侧也截断**，或在下个 ABI 版本里把这件事写死。
2. **越界 `sdk_id` / `trigger`**：三端在 **非法输入** 上互不相同（Python 任意精度、Kotlin Int 回绕、Swift 守卫）。
   由于非法计划在入口被整体拒绝，**冻结向量无法区分**——这是刻意的：非法输入不是契约的一部分。

> ✅ **已消解**：此前第 3 条「runner 的注释口径」（两端注释写死的冲突条数互不相同）**已经不存在了** ——
> 两端注释都不再写死条数与清单，冲突面改由**实算**得出（§2.2），
> 三端测试各自算一遍并与 runner 对账。
