# RO C ABI（`ro_core_*`）

> **本文件是 RO Swift 端对外的 C ABI 契约。**
> Swift Core（`core/swift/Sources/RoCoreKit`）的类型是 **纯 Swift**
> （`public struct` / `public enum`，没有 `@objc`），**不能** 被 ObjC / C / Rust
> 之类的调用方直接使用；本 ABI 用 `@_cdecl` 导出 **裸 C 符号**，
> 让这些调用方 **不必** 写任何 Swift 胶水。
>
> **行为契约不在本文件** —— 调度语义、枚举值、掩码位数一律以
> [`core-abi.md`](core-abi.md) 为准：
>
> * **唯一入口**的语义见 `core-abi.md` §3；
> * 枚举值见 `core-abi.md` §4；
> * 调度算法见 `core-abi.md` §5.1；
> * 掩码位数（**高位必须为 0**）见 `core-abi.md` §5.5。
>
> 本文件只定义 **「怎么从 C 调」**，不定义 **「调完会怎样」**。

---

## 1. 设计约束

| 约束 | 含义 |
|---|---|
| **只用基本类型** | 参数与返回值只能是 `int32_t` / `int64_t` / `uint8_t`（及其指针）。**绝不用 struct**（理由见 §6） |
| **不返回裸指针** | 文本与二进制数据都写进 **调用方提供的缓冲区**（理由见 §5） |
| **绝不 trap** | 任何非法输入 → 返回 `-1`（或 `0`），**不崩溃、不越界、不写超出容量的字节** |
| **句柄从 1 开始** | `0` 保留给「失败 / 无效」 |
| **ASCII 文本** | 错误信息一律英文 ASCII（调用方常用 `PtrToStringAnsi` 一类接口读取） |
| **只依赖 `core-abi.md`** | 本 ABI **不**新增任何行为；它只是 `core-abi.md` 的 **传参外壳** |

> ⚠️ **本 ABI 与 `core_abi_version` 是两回事**：
> `core_abi_version`（= 3）管的是 **plan.bin 的逻辑契约**；
> 本 ABI 的版本（`RO_CORE_ABI_VERSION` = 5）管的是 **本文件的函数签名**。
> 两者 **各自独立演进** ——
>
> | 改了什么 | 升哪个 | 连带后果 |
> |---|---|---|
> | C ABI（新增函数 / 改签名） | **本 ABI 的版本** | plan.bin **不动**，冻结向量 **不动** |
> | 调度行为（枚举 / `RoState` / 算法） | `core_abi_version` | plan.bin 头变，冻结向量 **全失效** |
>
> 2026-11-04 之前，门禁把两者 **强制相等**（见 §9）——
> 于是「加一个只读 getter」也被迫升 plan 契约版本、作废全部冻结向量。
> 现在门禁把它们 **拆成两条独立断言**（见 §9）。

---

## 2. 符号清单

**声明真源**：[`core/swift/include/ro_core.h`](../core/swift/include/ro_core.h)
（逐字节复制到 `core/bindings/unity/Plugins/iOS/ro_core.h`）。

| C 符号 | Swift 侧 | 一句话语义 |
|---|---|---|
| `ro_core_abi_version` | `roCoreAbiVersion() -> Int32` | 取 ABI 版本号（**版本协商**） |
| `ro_core_session_create` | `roCoreSessionCreate(_:_:) -> Int64` | 解码 plan.bin 并建会话 |
| `ro_core_session_destroy` | `roCoreSessionDestroy(_:)` | 销毁会话（**幂等**） |
| `ro_core_session_evaluate` | `roCoreSessionEvaluate(_:_:_:_:_:_:_:_:_:_:) -> Int32` | 调用 Core 求值 |
| `ro_core_session_entry_count` | `roCoreSessionEntryCount(_) -> Int32` | 条目数 |
| `ro_core_session_entries` | `roCoreSessionEntries(_:_:_:) -> Int32` | 条目表 |
| `ro_core_session_plan_id` | `roCoreSessionPlanId(_:_:_:) -> Int32` | `plan_id`（16 字节原始值） |
| `ro_core_session_consent_mode` | `roCoreSessionConsentMode(_) -> Int32` | 同意模式 |
| `ro_core_session_consent_timeout` | `roCoreSessionConsentTimeout(_) -> Int32` | 同意等待上限（毫秒） |
| `ro_core_session_init_budget_ms` | `roCoreSessionInitBudgetMs(_) -> Int32` | init 总预算（毫秒） |
| `ro_core_last_error` | `roCoreLastError(_:_:_:) -> Int32` | 最近一次失败的原因（ASCII） |
| `ro_core_telemetry_is_installed` | `roCoreTelemetryIsInstalled() -> Int32` | 遥测是否已装上 |
| `ro_core_telemetry_install` | `roCoreTelemetryInstall(_:_:_:_:_:_:_:_:_:_:_:) -> Int32` | 装上遥测 |
| `ro_core_telemetry_uninstall` | `roCoreTelemetryUninstall()` | 卸下遥测（幂等） |
| `ro_core_telemetry_session_start` | `roCoreTelemetrySessionStart() -> Int32` | `ro.session.start` |
| `ro_core_telemetry_sdk_init_begin` | `roCoreTelemetrySdkInitBegin(_:_:_:_:) -> Int32` | `ro.sdk.init.begin` |
| `ro_core_telemetry_sdk_init_end` | `roCoreTelemetrySdkInitEnd(_:_:_:_:_:_:) -> Int32` | `ro.sdk.init.end` |
| `ro_core_telemetry_sdk_init_skipped` | `roCoreTelemetrySdkInitSkipped(_:_:_:_:_:) -> Int32` | `ro.sdk.init.skipped` |
| `ro_core_telemetry_consent_state` | `roCoreTelemetryConsentState(_:_:_:_:_:_:) -> Int32` | `ro.consent.state` |
| `ro_core_telemetry_budget_exceeded` | `roCoreTelemetryBudgetExceeded(_:_:_:_:_:) -> Int32` | `ro.budget.exceeded` |
| `ro_core_telemetry_session_end` | `roCoreTelemetrySessionEnd(_:_:_:) -> Int32` | `ro.session.end` |
| `ro_core_telemetry_flush` | `roCoreTelemetryFlush()` | 冲一次队列 |

---

## 3. 参数语义

### 3.1 `ro_core_abi_version(void) -> int32_t`

返回 `RO_CORE_ABI_VERSION`（当前 `5`）。无参数。

### 3.2 `ro_core_session_create(const uint8_t *plan, int64_t planLen) -> int64_t`

| 参数 | 语义 |
|---|---|
| `plan` | `plan.bin` 的字节（**不要求 NUL 结尾**）。`NULL` → 失败 |
| `planLen` | `plan` 的字节数。`<= 0` → 失败 |

- 返回 **会话句柄**（**从 1 开始**递增）；`0` = 失败。
- 失败原因写进 **全局错误槽**（见 §3.10 的 `session == 0` 语义）。
- 内部走 `PlanLoader.load(data:)`：**严格解码**，任何结构性问题都 **整体拒绝**
  （绝不部分加载，见 `plan-layout.md` §2.1）。

### 3.3 `ro_core_session_destroy(int64_t session) -> void`

- **幂等**：`session == 0` 或未知句柄 → 直接返回，不报错。

### 3.4 `ro_core_session_evaluate(...) -> int32_t`

这是 `core-abi.md` §3 的 **唯一入口** 的 C 包装。

| 参数 | 语义 |
|---|---|
| `session` | 会话句柄。**未知句柄** → 返回 `-1` |
| `event` | 事件编号（`core-abi.md` §4.1）。**不参与判定**；非法值退化为 `firstFrame` |
| `nowMs` | 当前时刻（毫秒）。**不参与判定**；负数按 `0` 处理 |
| `consentState` | `0=unknown 1=granted 2=denied` |
| `loginState` | `0=unknown 1=logged_in 2=logged_out` |
| `executedMask` | 已执行过的 `sdk_id` 位图。**只取低 32 位**（`core-abi.md` §5.5） |
| `skippedMask` | 已被跳过的 `sdk_id` 位图。**只取低 32 位**（同上） |
| `triggeredMask` | 已到达的 trigger 位图（`bit0=consent bit1=firstFrame bit2=idle bit3=manual`） |
| `outActions` | 调用方提供的输出缓冲；**每条动作 3 个 int**：`action` / `sdk_id` / `reason` |
| `outCapacity` | `outActions` 的 **int 个数**（**不是**字节数） |

- 返回 **写入的动作条数**；`0` = 无动作；`-1` = 失败（未知句柄 / 缓冲为空 / 容量非正）。
- 写入条数上限：`min(actions.count, min(32, outCapacity / 3))`。
- 动作三元组的语义见 `core-abi.md` §4.2 / §4.3；**输出顺序 = `plan.entries` 的数组顺序**
  （Core 不重排）。

### 3.5 `ro_core_session_entry_count(int64_t session) -> int32_t`

- 返回条目数；未知句柄 → `-1`。

### 3.6 `ro_core_session_entries(int64_t session, int32_t *outEntries, int32_t outCapacity) -> int32_t`

| 参数 | 语义 |
|---|---|
| `outEntries` | 调用方提供的输出缓冲；**每条 6 个 int** |
| `outCapacity` | `outEntries` 的 **int 个数** |

每条 6 个 int 的含义：

| 下标 | 含义 |
|---|---|
| 0 | `sdk_id` |
| 1 | `adapter_id` |
| 2 | `trigger`（`0=consent 1=firstFrame 2=idle 3=manual`） |
| 3 | `requires`：**bit0 = 需要同意**，**bit1 = 需要登录** |
| 4 | `on_main_thread`（0/1） |
| 5 | `timeout_ms` |

- 返回 **写入的条目条数**；`0` = 无条目；`-1` = 失败。
- 写入条数上限：`min(entries.count, min(32, outCapacity / 6))`。

### 3.7 `ro_core_session_plan_id(int64_t session, uint8_t *outBytes, int32_t capacity) -> int32_t`

- 写出 **16 字节原始 `plan_id`**（**不是**十六进制文本——文本化是调用方的事，
  见 Unity 的 `.mm` 转发层）。
- `capacity < 16` → `-1`。
- 返回 **写入的字节数**（正常是 `16`）；`-1` = 失败。

### 3.8 `ro_core_session_consent_mode(int64_t session) -> int32_t`

- `0=att 1=cmp 2=manual`；未知句柄 → `2`（manual，**安全默认**）。

### 3.9 `ro_core_session_init_budget_ms(int64_t session) -> int32_t`

- init 总预算（毫秒）；未知句柄 → `0`。

### 3.10 `ro_core_last_error(int64_t session, uint8_t *outBytes, int32_t capacity) -> int32_t`

| 参数 | 语义 |
|---|---|
| `session` | `0` → 读 **全局错误槽**；非 `0` → 读该会话自己的错误槽；未知句柄 → `-1` |
| `outBytes` | 调用方提供的缓冲；文本以 **NUL 结尾**，超过 `capacity - 1` 字节 **截断** |
| `capacity` | `outBytes` 的字节数；`<= 0` → `-1` |

- 返回 **写入的文本字节数**（**不含** NUL）；`-1` = 失败。
- **全局错误槽** 收的是「没有句柄的错误」（典型：建会话失败）。

### 3.11 `ro_core_session_consent_timeout(int64_t session) -> int32_t`

- 同意等待上限（毫秒）；未知句柄 → `0`。
- `0` = **不计时**（与 `condition_timeout_ms` 的 `0` 同约定）。

**它为什么存在**：宿主实现「同意等待计时器」时，需要知道「同意还没到，
等到什么时候为止」（`gate-semantics.md` §5.5）。
而宿主的 plan 数据 **全部来自原生桥**（它不自己解析 `plan.bin`）——
所以这个上限 **只能** 从本 ABI 取。Kotlin / Swift 端能直接读 `plan`，
不需要这一条；**Unity（C#）端需要它**。

- 值域是 `u32`；**超过 `INT32_MAX` 的按 `INT32_MAX` 截断**（不取模）——
  取模会得到负数，而负数在宿主侧表示「不计时」，那是 **静默的语义反转**。

### 3.12 遥测这一组（`ro_core_telemetry_*`）

这一组把 **编排事实** 交给 Swift 侧的 `RoUnityTelemetry` 门面，
由后者产出 **规范格式** 的事件（遥测规范 §3 / §4）。

> ⚠️ **它不是 Core 的一部分**：Core 是纯函数调度器，而遥测要分配、要加锁、
> 要发网络请求。它住在这套 ABI 里，是因为 **Unity 的 iOS 通路只能走 C ABI**
> —— `.mm` 是 Objective-C，而 Swift 门面不是 `@objc`（见 §10）。

#### 文本怎么传

**显式长度**，且 **不要求 NUL 结尾**（与 `ro_core_session_create` 的 `plan` 同一口径）：

| 长度 | 含义 |
|---|---|
| `<= 0` | **不提供**（空串与 `NULL` 指针都归到这一档） |
| `> 0` | 前 `len` 个字节就是文本（一律 **ASCII**） |

调用方 **必须** 保证缓冲区至少有 `len` 个可读字节 —— 本 ABI **不** 替调用方
做越界检查（那是调用方的 bug，不是本层能兜的）。

#### 布尔与三态怎么传

C ABI 里 **没有** `bool`（宽度不定）：一律用 `int32_t`，`0` = 否，`1` = 是。
**可为 nil** 的三态用 `-1` 表示「**不提供**」。

#### 负值怎么办

| 情形 | 处理 |
|---|---|
| `sdkId < 0`（事件发射类） | **不发事件**，返回 `0` —— `sdk_id` 是 **身份字段**，报一个错的比不报更糟 |
| `sdkId == -1`（`budget_exceeded`） | **没有** 关联的 SDK（字段不存在） |
| `coldStart == -1` | 字段 **不存在** |
| 其它数值参数为负 | 按 `0` 处理（不产生越界语义） |

#### 「已转交」是什么意思

返回 `1` 只表示 **已把编排事实交给原生侧** —— **不代表** 事件一定被产出
（那由遥测子系统判定：没装上、队列满了、事件被丢弃……）。
返回 `0` 表示 **根本没转交**（遥测没装上 / 参数非法）。

#### 逐个符号

| 符号 | 参数 | 返回 |
|---|---|---|
| `ro_core_telemetry_is_installed` | 无 | `1` = 已装上；`0` = **未装上**（默认关闭） |
| `ro_core_telemetry_install` | 见下 | `1` = 装上成功；`0` = 失败（**遥测保持关闭**） |
| `ro_core_telemetry_uninstall` | 无 | `void`（**幂等**） |
| `ro_core_telemetry_session_start` | 无 | `1` = 真的产出了会话声明 |
| `ro_core_telemetry_sdk_init_begin` | `sdkId` / `trigger` / `priority` / `requiresConsent` | `1` = 已转交 |
| `ro_core_telemetry_sdk_init_end` | `sdkId` / `durationMs` / `result` / `resultDetail` | `1` = 已转交 |
| `ro_core_telemetry_sdk_init_skipped` | `sdkId` / `reason` / `consentState` / `businessState` | `1` = 已转交 |
| `ro_core_telemetry_consent_state` | `consentState` / `consentSource` / `reason` / `businessState` | `1` = 已转交 |
| `ro_core_telemetry_budget_exceeded` | `budgetKind` / `actual` / `limit` / `sdkId` | `1` = 已转交 |
| `ro_core_telemetry_session_end` | `totalInitMs` / `sdkCount` / `deferredCount` | `1` = 真的产出了会话结束事件 |
| `ro_core_telemetry_flush` | 无 | `void` |

`ro_core_telemetry_install` 的参数：

| 参数 | 语义 |
|---|---|
| `endpoint` | 接收端点（**必须由宿主给出** —— 本 ABI **没有** 默认端点，也 **绝不** 隐式上报）。长度 `<= 0` → 失败 |
| `platform` | 平台（`android` / `ios` / `web` / `pc`）。长度 `<= 0` → 失败 |
| `appVersion` | App 版本号（`ro.session.start` 的必填字段）。长度 `<= 0` → 失败 |
| `coldStart` | `-1` = **不提供**；`0` = 否；`1` = 是 |
| `deviceClass` | 设备档位分档。长度 `<= 0` → **不提供**（字段不存在） |
| `sdkVersions` | `sdk_id → 版本号` 的打包表（编码见下）。长度 `<= 0` → **空表**（不是失败） |

`sdkVersions` 的编码：**小端**；重复若干条记录，每条 =

| 偏移 | 类型 | 含义 |
|---|---|---|
| 0 | `int32` | `sdk_id`（`< 0` = 无效，**该条被跳过**） |
| 4 | `int32` | 版本号字节数 `n`（`>= 0`） |
| 8 | `uint8[n]` | 版本号（ASCII） |

记录 **不** 对齐填充；解析器按上面的偏移 **逐条** 走。
尾部不足一条完整记录 → **整条丢弃**（不猜、不越界）。

> ⚠️ `businessState`（`sdk_init_skipped` / `consent_state` 的第 4 个槽）
> **不提供**（长度 `<= 0`）→ 由 `consentState` 派生；
> 给了就 **优先于** 派生名 —— Core 的三值 **测不出**「撤回」
> （`gate-semantics.md` §2.3），而遥测侧 **必须** 区分（不变量 G-7）。

---

## 4. 错误码约定

| 返回值 | 含义 |
|---|---|
| `-1` | **失败**：未知句柄 / 空指针 / 容量非正 / 缓冲太小 |
| `0` | 「**没有结果**」：无动作、无条目、建会话失败（句柄 `0`） |
| `> 0` | 写入的条数 / 字节数 |

> **约定**：**失败一律用 `-1`**，`0` 只表示「合法但没有东西」。
> 这样调用方可以用 `if (result < 0)` 一句话区分「出错」与「没结果」。

---

## 5. 为什么用 **调用方提供的缓冲区**，而不是返回指针

1. **生命周期说不清**：返回 `char *` / `uint8_t *` 时，谁负责释放？什么时候失效？
   跨语言（尤其 Swift ↔ C ↔ C#）时，**调用方无法知道**它该不该 `free`——
   于是要么泄漏，要么提前释放后被读（悬垂指针）。
2. **所有权无法表达**：C 没有 RAII。一个「返回的缓冲区」要么由库分配（那调用方得管释放），
   要么由库指向内部静态存储（那它 **下一次调用就被覆盖**，并发调用还会互相踩）。
   两种都必须在文档里写死约定 —— 而 **约定靠文档，靠不住**。
3. **缓冲区方案没有这些歧义**：所有权天然属于调用方，容量由调用方说了算，
   实现方 **写不超** `capacity` 就不会出事。
4. **它同时解决了「变长返回」**：动作条数、条目条数都是变长的，
   调用方按 **最大可能**（`32` 条）分配缓冲，函数返回 **实际写入条数**。

> **Unity 侧的一个例外**：`ro_unity_plan_id` / `ro_unity_last_error` 仍返回 `const char *`，
> 但那是 **Unity 的 C# 接口**（`Marshal.PtrToStringAnsi` 要指针），不是本 ABI。
> 那一层的指针指向 **内部静态缓冲区**，**下一次调用会被覆盖**——
> 调用方必须 **立刻** 拷贝走。

---

## 6. 为什么 **不用 struct**

1. **布局不保证一致**：Swift `struct` 的内存布局（字段顺序、对齐、尾部填充）
   **不保证** 与 C `struct` 一致。Swift 官方明确不承诺 `MemoryLayout` 与 C ABI 对齐。
   跨语言传 struct = **赌** 布局恰好一致。
2. **没有 `sizeof` 契约**：C 侧要 `sizeof(RoXxx)`，Swift 侧要 `MemoryLayout<T>.size`，
   两边不一致时 **编译期看不出来**（除非手写断言），运行期读到错位数据。
3. **版本演进会碎**：给 struct 加一个字段，C 侧不重编译就是 **静默的错位**。
   拆成 **基本类型数组** 后，加字段 = 加一个 int + 升版本，**旧调用方照样能工作**。
4. **本项目的既有纪律**：`plan.bin` 的段就是 **紧凑 u32 流**，不是 C 结构体
   （`plan-layout.md` §1 明令禁止 `unsafeBitCast` 一个 C struct）。
   本 ABI 沿用同一条纪律。

> **代价**：复合数据要拆成 int 数组（动作 3 个、条目 6 个）。
> 这个代价是 **可见的**（调用方看得见），比「静默错位」好得多。

---

## 7. 线程安全约定

| 函数 | 可重入？ | 说明 |
|---|---|---|
| `ro_core_session_create` | ❌（对同一进程串行化） | 建会话要写全局表 |
| `ro_core_session_destroy` | ❌（同上） | 删会话要写全局表 |
| `ro_core_session_evaluate` | ✅ **可重入** | 见下 |
| `ro_core_session_entry_count` / `ro_core_session_entries` / `ro_core_session_plan_id` / `ro_core_session_consent_mode` / `ro_core_session_consent_timeout` / `ro_core_session_init_budget_ms` | ✅ 只读快照 | 取到的是 **拷贝**，之后会话被销毁也不影响 |
| `ro_core_abi_version` | ✅ 纯函数 | |
| `ro_core_last_error` | ✅ 只读快照 | |
| `ro_core_telemetry_*` | ✅ **门面内部串行化** | Swift 侧的 `RoUnityTelemetry` 用 **同一把锁** 串行化全部遥测调用 —— 不只是线程安全：`seq` 的分配 **不是** 原子的，并发发事件会打乱 `seq`（规范 §4.3 要求会话内 `seq` 严格连续不跳号） |

**结论：`ro_core_session_evaluate` 是可重入的。**

- 会话内容（plan / adapterIds / planId / 预算）在建会话后 **不可变**；
- 评估过程调用的是 `RoCore.onEvent` —— **纯函数**（`core-abi.md` §1），
  不持有任何跨调用状态；
- 因此 **同一个会话** 可以被多个线程 **同时** 求值，
  实现上 **不持锁** 地跑评估（锁只保护会话表的增删查）。

**调用方仍须保证**：

- **输出缓冲独占**：同一个 `outActions` / `outEntries` 缓冲不能被两个线程同时写；
- **句柄的有效性**：会话被销毁后，其它线程手里的句柄会变成「未知句柄」→ 返回 `-1`
  （这是 **明确** 的失败，不是未定义行为）。

---

## 8. 版本协商

```c
#define RO_CORE_ABI_VERSION 5   /* include/ro_core.h */
int32_t ro_core_abi_version(void);
```

- 宿主（Unity 的 `.mm`）在 **建会话前** 调用 `ro_core_abi_version()`，
  与编译期看到的 `RO_CORE_ABI_VERSION` 比对；**不一致就拒绝建会话**。
- 为什么 **两个都要**：编译期常量能发现「头文件与桥不匹配」，
  运行时函数能发现「头文件与实际链接进来的库不匹配」（例如换了 XCFramework 版本）。
- **不要** 用「版本号 >= 某个值就算兼容」这种写法：
  本 ABI 的版本是 **整体签名** 的版本，不是逐函数演进的。
- ⚠️ 本版本 **只** 管本 ABI。它与 plan 契约版本（`core_abi_version`）
  **各自独立演进** —— 升它 **不会** 改 plan.bin，**不会** 作废冻结向量。

---

## 9. 四方对账（门禁）

| 参与方 | 位置 |
|---|---|
| Swift 导出 | `core/swift/Sources/RoCoreC/RoCoreC.swift`（`@_cdecl`） |
| C 头（**真源**） | `core/swift/include/ro_core.h` |
| Unity C 头（**副本**） | `core/bindings/unity/Plugins/iOS/ro_core.h` |
| Unity 转发层 | `core/bindings/unity/Plugins/iOS/RoUnityBridge.mm` |

```bash
bash scripts/check-c-abi.sh
```

判定内容（`core/swift/tools/check_c_abi.py`）：

- 两份 C 头 **逐字节相同**；
- 符号名集合 **双向** 相等；
- 每个符号的 **参数个数 / 类别 / 基本类型 / 返回类型** 相同；
- `.mm` 用到了 **全部** C ABI 导出，且 **没有** 调用不存在的符号；
- **两个版本号各自闭合**（**不是**把它们绑在一起）：
  - **C ABI 版本**：C 头 == Swift `roCoreAbiVersion()` == 本文件的 `RO_CORE_ABI_VERSION`；
  - **plan 契约版本**：`core-abi.md`（真源）== `plan-layout.md` ==
    Kotlin == Swift == C# == Rust。

> ⚠️ **为什么是两条**：2026-11-04 之前这里是「C 头 == Swift == `core-abi.md`
> 的 `core_abi_version`」**三方相等** —— 两个 **互不相干** 的版本号被绑在一起。
> 于是「给 C ABI 加一个只读 getter」也被迫升 plan 契约版本、
> 作废全部冻结向量。拆开之后，plan 契约版本 **自己** 的闭合就没人管了 ——
> 所以 §9 必须同时补上第 5 条那条 **六方** 对账，
> 否则就是「拆掉了一道门禁，却没补上门禁」。

> ⚠️ 这道门禁 **不能** 替代编译器：Swift 代码 **能否编译**、
> C 头 **能否被 C / C++ 编译**，仍然只有 CI（macOS runner 上的
> `swift build` / `swift test`）能闭合。

---

## 10. Unity 侧的用法

Unity 工程里 **不再有任何 `.swift` 源文件**：

```
Assets/Plugins/iOS/RoUnityBridge.mm   ← 纯转发层（extern "C" 的 ro_unity_*）
Assets/Plugins/iOS/ro_core.h          ← C 头（与真源逐字节相同）
XCFramework（ro-core-ios）              ← 预编译产物，内含 ro_core_* 符号
```

- `RoUnityBridge.mm` 把 C# 的 `ro_unity_*` **原样转发**给 `ro_core_*`；
  **C# 侧一行都不用改**。
- **遥测**同样走这条链：C# 的 `ro_unity_telemetry_*` → `ro_core_telemetry_*`
  → Swift 的 `RoUnityTelemetry` 门面 → 规范格式事件。
  C# 侧 **不拼** 规范格式事件（那六个字段的归属在遥测子系统，见
  `Runtime/Core/IRoTelemetryForwarder.cs` 的文件头）。
- `ro_unity_plan_id` 把 `ro_core_session_plan_id` 写出的 **16 字节** 转成
  **小写十六进制文本**（C# 侧要的是文本）。
- **失败模式变了**：XCFramework 没链接 → **链接期** 失败，
  而不是「编译通过、运行时才报『原生 Core 不可用』」。

> ⚠️ **尚未闭合的一环：`ro-core-ios` XCFramework 的打包**。
> 上面的第三个文件（预编译 XCFramework）**目前没有任何流水线产出它** ——
> `.github/workflows/release.yml` 只构建 `ro-cli` 的多平台二进制，
> 没有 `xcodebuild -create-xcframework` 这一步。
>
> **这不是本次改造引入的**：旧版那层 Swift 薄壳同样写着
> 「客户必须把 `ro-core-ios` XCFramework 加进 Xcode 工程」——
> **XCFramework 打包是一个先前就存在的欠账**，本次改造只是把
> 「Unity 侧的 `.swift` 编译不确定性」换成了「打包链路缺失」这一个更明确、更早失败的欠账。
>
> **归属**：发布流水线（与 T8.1「多终端 / 多商店产物构建流水线」同一条线）。
> 在 XCFramework 产出之前，**iOS 端无法真机跑通**——
> 但这与本 ABI 的**形状**无关（形状已被 `scripts/check-c-abi.sh` 逐项钉住）。

---

## 11. 变更规则

| 变更 | 允许 | `RO_CORE_ABI_VERSION` |
|---|---|---|
| 新增函数（**追加**在末尾） | ✅ | +1 |
| 改变既有函数的名字 | ❌ | — |
| 改变既有函数的参数个数 / 顺序 / 类型 | ❌ | — |
| 改变既有函数的返回类型 | ❌ | — |
| 改变缓冲区布局（动作 3 个 int、条目 6 个 int） | ❌ | — |
| 改变 `plan_id` 的字节数（16） | ❌ | — |
| 改变错误码约定（`-1` = 失败） | ❌ | — |

> ⚠️ **升 `RO_CORE_ABI_VERSION` 不需要动 `core_abi_version`。**
> 两者是 **两个版本号**（见 §1）：本 ABI 的版本管 **函数签名**，
> `core_abi_version` 管 **plan.bin 的逻辑契约**。
> 只有当改动 **改变了调度行为**（枚举取值 / `RoState` / 调度算法）时，
> 才需要升 `core_abi_version` 并作废冻结向量。
>
> **反过来说**：曾经有一道门禁把两者 **强制相等**，
> 结果「加一个只读 getter」也被迫升 plan 契约版本 ——
> 那是 **门禁的耦合** 造成的浪费，不是 ABI 本身的要求。

改任何一条，都必须 **同时** 更新：

1. `core/swift/Sources/RoCoreC/RoCoreC.swift` 的 `@_cdecl` 导出；
2. `core/swift/include/ro_core.h`；
3. `core/bindings/unity/Plugins/iOS/ro_core.h`（**逐字节副本**）；
4. `core/bindings/unity/Plugins/iOS/RoUnityBridge.mm` 的转发；
5. 本文件；
6. `scripts/check-c-abi.sh` 仍然全绿。

> **行为** 变了 → 那是 `core-abi.md` 的事（升 `core_abi_version` + 更新 golden 向量），
> **不是** 本 ABI 的事。本 ABI 只负责「怎么调」。

> 📌 **2026-11-05：新增 `ro_core_telemetry_*` 这一组**（Unity 的 iOS 遥测出口），
> 本 ABI 的版本 **4 → 5**，plan 契约版本 **不动**（仍是 3），冻结向量 **不动**。
> 这是「新增函数（追加在末尾）」的标准动作（见上表第一行）。
