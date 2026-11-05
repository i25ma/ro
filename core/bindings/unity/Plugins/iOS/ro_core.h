// =============================================================================
// RO Core —— **C ABI 声明**（`spec/c-abi.md`）
//
// ## 这是本 ABI 的 **唯一声明真源**
//
//   * `core/swift/include/ro_core.h`              —— 本文件；
//   * `core/bindings/unity/Plugins/iOS/ro_core.h` —— 本文件的 **逐字节副本**。
//
// 两份必须 **逐字节相同** —— 由 `core/swift/tools/check_c_abi.py` 断言。
// 改了这里，必须同步改 Swift 的 `@_cdecl` 导出与 Unity 的转发层。
//
// ## 为什么手写而不让 Swift 生成
//
// `@_cdecl` 只导出 **符号**，不导出 **声明**。而跨语言 ABI 里
// **不能用 struct**：Swift `struct` 的内存布局不保证与 C 一致
// （对齐、字段顺序、尾部填充都可能不同）。
// 因此本 ABI **只用基本类型**，并把复合数据拆成 **int 数组**。
//
// ## 约定
//
//   * 所有函数 **绝不 trap**：非法输入 → 返回 `-1`（或 `0`），不崩、不越界。
//   * 错误文本与 `plan_id` 都写进 **调用方提供的缓冲区**（**不返回裸指针**）。
//   * `session` 句柄从 **1** 开始；`0` = 失败 / 无效。
//   * 字符串一律 **ASCII**（错误信息用英文）。
//
// ## 版本协商
//
// `ro_core_abi_version()` 返回 **本文件的函数签名版本**。
// 宿主应在建立会话前核对它：不一致就 **拒绝建会话**，
// 而不是带着不匹配的签名去调（那会静默地读到错位的参数）。
// =============================================================================

#ifndef RO_CORE_H
#define RO_CORE_H

#include <stdint.h>

/// C ABI 版本号。
///
/// 管的是 **本文件的函数签名**（函数集合 + 每个签名的形状）。
///
/// ⚠️ 与 `spec/core-abi.md` 的 `core_abi_version`（= 3）是 **两个版本号**，
/// **各自独立演进**：
///
/// | 改了什么 | 升哪个 | 连带后果 |
/// |---|---|---|
/// | C ABI（新增函数 / 改签名） | **本宏** | plan.bin **不动**，冻结向量 **不动** |
/// | 调度行为（枚举 / `RoState` / 算法） | `core_abi_version` | plan.bin 头变，冻结向量 **全失效** |
///
/// 两者曾经「恰好都是 3」，那是 **巧合**，不是约定 ——
/// 门禁曾把两者强制相等，于是「加一个只读 getter」也被迫升 plan 契约版本、
/// 作废全部冻结向量。2026-11-04 起门禁把两者 **拆成两条独立断言**。
#define RO_CORE_ABI_VERSION 5

#ifdef __cplusplus
extern "C" {
#endif

/// 取 C ABI 版本号（运行时版本协商）。
///
/// - Returns: 版本号（当前是 `RO_CORE_ABI_VERSION`，即 5）。
int32_t ro_core_abi_version(void);

/// 解码 plan.bin 并建立会话。
///
/// - Parameters:
///   - plan: `plan.bin` 的字节（**不要求 NUL 结尾**）；`NULL` = 失败。
///   - planLen: `plan` 的字节数；`<= 0` = 失败。
/// - Returns: 会话句柄（**从 1 开始**递增）；`0` = 失败。
///   失败原因写进 **全局错误槽** —— 用 `ro_core_last_error(0, ...)` 读。
int64_t ro_core_session_create(const uint8_t *plan, int64_t planLen);

/// 销毁会话（**幂等**）。
///
/// - Parameters:
///   - session: 会话句柄；`0` → 直接返回（不是错误）。
void ro_core_session_destroy(int64_t session);

/// 调用 Core 求值（`spec/core-abi.md` §3 的 **唯一入口**）。
///
/// - Parameters:
///   - session: 会话句柄；**未知句柄** → 返回 `-1`。
///   - event: 事件编号（core-abi.md §4.1）；**不参与判定**，非法值退化为 firstFrame。
///   - nowMs: 当前时刻（毫秒）；**不参与判定**，负数按 0 处理。
///   - consentState: 0=unknown 1=granted 2=denied。
///   - loginState: 0=unknown 1=logged_in 2=logged_out。
///   - executedMask: 已执行过的 sdk_id 位图；**只取低 32 位**（core-abi.md §5.5）。
///   - skippedMask: 已被跳过的 sdk_id 位图；**只取低 32 位**（core-abi.md §5.5）。
///   - triggeredMask: 已到达的 trigger 位图
///     （bit0=consent bit1=firstFrame bit2=idle bit3=manual）。
///   - outActions: 调用方提供的输出缓冲；**每条动作 3 个 int**：
///     `action` / `sdk_id` / `reason`。
///   - outCapacity: `outActions` 的 **int 个数**（不是字节数）。
/// - Returns: 写入的动作条数；`0` = 无动作；
///   `-1` = 失败（未知句柄 / 缓冲为空 / 容量非正）。
int32_t ro_core_session_evaluate(int64_t session,
                                  int32_t event,
                                  int64_t nowMs,
                                  int32_t consentState,
                                  int32_t loginState,
                                  int64_t executedMask,
                                  int64_t skippedMask,
                                  int32_t triggeredMask,
                                  int32_t *outActions,
                                  int32_t outCapacity);

/// 取条目数。
///
/// - Parameters:
///   - session: 会话句柄；未知句柄 → 返回 `-1`。
/// - Returns: 条目数。
int32_t ro_core_session_entry_count(int64_t session);

/// 取条目表（**每条 6 个 int**）。
///
/// - Parameters:
///   - session: 会话句柄；未知句柄 → 返回 `-1`。
///   - outEntries: 调用方提供的输出缓冲；**每条 6 个 int**：
///     `sdk_id` / `adapter_id` / `trigger` / `requires` / `on_main_thread` / `timeout_ms`
///     （`requires` 的 bit0 = 需要同意，bit1 = 需要登录）。
///   - outCapacity: `outEntries` 的 **int 个数**（不是字节数）。
/// - Returns: 写入的条目条数；`0` = 无条目；
///   `-1` = 失败（未知句柄 / 缓冲为空 / 容量非正）。
int32_t ro_core_session_entries(int64_t session,
                                 int32_t *outEntries,
                                 int32_t outCapacity);

/// 取 `plan_id`（**16 字节原始值**，不是十六进制文本）。
///
/// - Parameters:
///   - session: 会话句柄；未知句柄 → 返回 `-1`。
///   - outBytes: 调用方提供的缓冲；**至少 16 字节**。
///   - capacity: `outBytes` 的字节数；`< 16` → 返回 `-1`。
/// - Returns: 写入的字节数（正常是 16）；`-1` = 失败。
int32_t ro_core_session_plan_id(int64_t session, uint8_t *outBytes, int32_t capacity);

/// 取同意模式：0=att 1=cmp 2=manual。
///
/// - Parameters:
///   - session: 会话句柄；未知句柄 → 返回 `2`（manual，**安全默认**）。
int32_t ro_core_session_consent_mode(int64_t session);

/// 取 init 总预算（毫秒）。
///
/// - Parameters:
///   - session: 会话句柄；未知句柄 → 返回 `0`。
int32_t ro_core_session_init_budget_ms(int64_t session);

/// 取最近一次失败的原因（**ASCII**）。
///
/// - Parameters:
///   - session: `0` → 读 **全局错误槽**（建会话失败等「没有句柄」的错误写在这里）；
///     非 0 → 读该会话自己的错误槽；**未知句柄** → 返回 `-1`。
///   - outBytes: 调用方提供的缓冲；文本以 **NUL 结尾**，
///     超过 `capacity - 1` 字节会被 **截断**。
///   - capacity: `outBytes` 的字节数；`<= 0` → 返回 `-1`。
/// - Returns: 写入的文本字节数（**不含** NUL）；`-1` = 失败。
int32_t ro_core_last_error(int64_t session, uint8_t *outBytes, int32_t capacity);

/// 取同意等待超时（毫秒）。
///
/// 供宿主实现「同意等待计时器」用（`spec/gate-semantics.md` §5.5）：
/// 宿主的 plan 数据 **全部来自原生桥**（它不自己解析 plan.bin），
/// 所以「同意还没到，等到什么时候为止」这个上限 **只能**从这里取。
///
/// - Parameters:
///   - session: 会话句柄；未知句柄 → 返回 `0`（**不计时**）。
/// - Returns: 同意等待上限（毫秒）；`0` = **不计时**
///   （与 `condition_timeout_ms` 的 `0` 同约定）。
/// - Note: 值域是 `u32`；**超过 `INT32_MAX` 的按 `INT32_MAX` 截断**（不取模）——
///   取模会得到负数，而负数在宿主侧表示「不计时」，那是 **静默的语义反转**。
int32_t ro_core_session_consent_timeout(int64_t session);

// ---------------------------------------------------------------------------
// 遥测（**宿主层**）
//
// 这组符号把 **编排事实** 交给 Swift 侧的 `RoUnityTelemetry` 门面，
// 由后者产出 **规范格式** 的事件（遥测规范 §3 / §4）。
//
// ⚠️ **它不是 Core 的一部分**：Core 是纯函数调度器，而遥测要分配、要加锁、
//    要发网络请求。它之所以住在这套 ABI 里，是因为 **Unity 的 iOS 通路
//    只能走 C ABI** —— `.mm` 是 Objective-C，而 Swift 门面不是 `@objc`
//    （见 `spec/c-abi.md` §10）。
//
// ## 文本怎么传
//
// **显式长度**，且 **不要求 NUL 结尾**（与 `ro_core_session_create` 的 `plan`
// 同一口径）：
//
//   * 长度 `<= 0` → **不提供**（空串与 `NULL` 指针都归到这一档）；
//   * 文本一律 **ASCII**；
//   * 调用方 **必须** 保证缓冲区至少有 `len` 个可读字节 ——
//     本 ABI **不** 替调用方做越界检查（那是调用方的 bug，不是本层能兜的）。
//
// ## 布尔与三态怎么传
//
// C ABI 里 **没有** `bool`（宽度不定）：一律用 `int32_t`，`0` = 否，`1` = 是。
// **可为 nil** 的三态用 `-1` 表示「**不提供**」（见 `coldStart`）。
//
// ## 负值怎么办
//
// | 情形 | 处理 |
// |---|---|
// | `sdkId < 0`（事件发射类） | **不发事件**，返回 `0` —— `sdk_id` 是 **身份字段**，报一个错的比不报更糟 |
// | `sdkId == -1`（`budget_exceeded`） | **没有** 关联的 SDK（字段不存在） |
// | `coldStart == -1` | 字段 **不存在** |
// | 其它数值参数为负 | 按 `0` 处理（不产生越界语义） |
//
// ## 「已转交」是什么意思
//
// 返回 `1` 只表示 **已把编排事实交给原生侧** —— **不代表** 事件一定被产出
// （那由原生侧的遥测子系统判定：会话未装上、队列满了、事件被丢弃……）。
// 返回 `0` 表示 **根本没转交**（遥测未装上 / 参数非法）。
// ---------------------------------------------------------------------------

/// 遥测是否已装上。
///
/// - Returns: `1` = 已装上；`0` = **未装上**（遥测 **默认关闭**）。
int32_t ro_core_telemetry_is_installed(void);

/// 装上遥测（**宿主显式开启**）。
///
/// - Parameters:
///   - endpoint: 接收端点（**必须由宿主给出** —— 本 ABI **没有** 默认端点，
///     也 **绝不** 隐式上报）。字节数 `<= 0` → 失败。
///   - platform: 平台（`android` / `ios` / `web` / `pc`）。字节数 `<= 0` → 失败。
///   - appVersion: App 版本号（`ro.session.start` 的必填字段）。
///     字节数 `<= 0` → 失败。
///   - coldStart: 本次会话是否冷启动。`-1` = **不提供**（字段不存在），
///     `0` = 否，`1` = 是。
///   - deviceClass: 设备档位分档。字节数 `<= 0` → **不提供**（字段不存在）。
///   - sdkVersions: `sdk_id → 版本号` 的打包表（编码见下）。
///     字节数 `<= 0` → **空表**（不是失败）。
/// - Returns: `1` = 装上成功；`0` = 失败（**遥测保持关闭**）。
///
/// ### `sdkVersions` 的编码
///
/// **小端**；重复若干条记录，每条 =
///
/// | 偏移 | 类型 | 含义 |
/// |---|---|---|
/// | 0 | `int32` | `sdk_id`（`< 0` = 无效，**该条被跳过**） |
/// | 4 | `int32` | 版本号字节数 `n`（`>= 0`） |
/// | 8 | `uint8[n]` | 版本号（ASCII） |
///
/// 记录 **不** 对齐填充；解析器按上面的偏移 **逐条** 走。
/// 尾部不足一条完整记录 → **整条丢弃**（不猜、不越界）。
int32_t ro_core_telemetry_install(const uint8_t *endpoint, int32_t endpointLen,
                                  const uint8_t *platform, int32_t platformLen,
                                  const uint8_t *appVersion, int32_t appVersionLen,
                                  int32_t coldStart,
                                  const uint8_t *deviceClass, int32_t deviceClassLen,
                                  const uint8_t *sdkVersions, int32_t sdkVersionsLen);

/// 卸下遥测（**幂等**；没装上就直接返回）。
void ro_core_telemetry_uninstall(void);

/// `ro.session.start`（遥测规范 §3.2.1）。
///
/// - Returns: `1` = 真的产出了会话声明；`0` = **没有**（遥测没装上）。
int32_t ro_core_telemetry_session_start(void);

/// `ro.sdk.init.begin`。
///
/// - Parameters:
///   - sdkId: SDK 编号。
///   - trigger: 触发源（`core-abi.md` §4.1 的位序）。
///   - priority: 调度优先级（0–999）。
///   - requiresConsent: `1` = 该 SDK 声明了 `requires: [consent]`；`0` = 没有。
/// - Returns: `1` = **已转交**原生侧；`0` = **没转交**
///   （遥测未装上，或 `sdkId` 非法——见下面的「负值怎么办」）。
int32_t ro_core_telemetry_sdk_init_begin(int32_t sdkId, int32_t trigger,
                                          int32_t priority, int32_t requiresConsent);

/// `ro.sdk.init.end`。
///
/// - Parameters:
///   - sdkId: SDK 编号。
///   - durationMs: 耗时（毫秒）。`< 0` → 按 `0` 处理。
///   - result: 结果码（`ok` / `timeout` / `exception` / `native_crash`）。
///     字节数 `<= 0` → **不提供**。
///   - resultDetail: 细节。字节数 `<= 0` → **不提供**。
/// - Returns: `1` = **已转交**原生侧；`0` = **没转交**。
int32_t ro_core_telemetry_sdk_init_end(int32_t sdkId, int32_t durationMs,
                                        const uint8_t *result, int32_t resultLen,
                                        const uint8_t *resultDetail, int32_t resultDetailLen);

/// `ro.sdk.init.skipped`。
///
/// - Parameters:
///   - sdkId: SDK 编号。
///   - reason: 原因码（`core-abi.md` §4.3）。
///   - consentState: 当时的同意状态（`0=unknown 1=granted 2=denied`）。
///   - businessState: 同意 **业务态**
///     （`granted` / `denied` / `revoked` / `unknown`）。
///     字节数 `<= 0` → **不提供** → 由 `consentState` 派生。
///
/// > ⚠️ **为什么要多这一个槽**：Core 的三值 **测不出**「撤回」
/// > （`spec/gate-semantics.md` §2.3：撤回 ≡ 拒绝），
/// > 而 skip 事件 **必须** 报得出 `consent_state=revoked`（不变量 G-7 的后半段）。
/// - Returns: `1` = **已转交**原生侧；`0` = **没转交**。
int32_t ro_core_telemetry_sdk_init_skipped(int32_t sdkId, int32_t reason,
                                            int32_t consentState,
                                            const uint8_t *businessState, int32_t businessStateLen);

/// `ro.consent.state`。
///
/// - Parameters:
///   - consentState: 同意状态（`0=unknown 1=granted 2=denied`）。
///   - consentSource: 同意来源（`0=att 1=cmp 2=manual`）。
///   - reason: 原因。字节数 `<= 0` → **不提供**。
///   - businessState: 同意 **业务态**。
///     字节数 `<= 0` → **不提供** → 由 `consentState` 派生。
/// - Returns: `1` = **已转交**原生侧；`0` = **没转交**。
int32_t ro_core_telemetry_consent_state(int32_t consentState, int32_t consentSource,
                                         const uint8_t *reason, int32_t reasonLen,
                                         const uint8_t *businessState, int32_t businessStateLen);

/// `ro.budget.exceeded`。
///
/// - Parameters:
///   - budgetKind: 预算种类（遥测规范 §3 的 `budget_kind`）。
///     字节数 `<= 0` → **不提供**。
///   - actual: 实际值。
///   - limit: 上限值。
///   - sdkId: 相关的 SDK 编号；`-1` = **没有**。
/// - Returns: `1` = **已转交**原生侧；`0` = **没转交**。
int32_t ro_core_telemetry_budget_exceeded(const uint8_t *budgetKind, int32_t budgetKindLen,
                                           int32_t actual, int32_t limit, int32_t sdkId);

/// `ro.session.end`（遥测规范 §3.2.2 / §3.2.3）。
///
/// - Parameters:
///   - totalInitMs: Σ 同会话全部 `ro.sdk.init.end.duration_ms`。
///   - sdkCount: `result = ok` 的 SDK 个数。
///   - deferredCount: 从未被调度的 enabled SDK 个数。
/// - Returns: `1` = 真的产出了会话结束事件；`0` = **没有**。
///
/// > ⚠️ `partial` **不由调用方传**：它只能在「试发之后」才判得出来，
/// > 因此由 **原生侧** 的遥测子系统自己判（规范 §3.2.2 的顺序 ②）。
int32_t ro_core_telemetry_session_end(int32_t totalInitMs, int32_t sdkCount,
                                      int32_t deferredCount);

/// 冲一次队列（**不**强制）。
///
/// P1 的「攒够 5 条」规则因此在每条事件之后都会被检查一次；
/// 「10 秒」规则需要宿主 **周期** 调用本函数。
void ro_core_telemetry_flush(void);

#ifdef __cplusplus
}
#endif

#endif /* RO_CORE_H */
