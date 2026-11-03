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
#define RO_CORE_ABI_VERSION 4

#ifdef __cplusplus
extern "C" {
#endif

/// 取 C ABI 版本号（运行时版本协商）。
///
/// - Returns: 版本号（当前是 `RO_CORE_ABI_VERSION`，即 4）。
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

#ifdef __cplusplus
}
#endif

#endif /* RO_CORE_H */
