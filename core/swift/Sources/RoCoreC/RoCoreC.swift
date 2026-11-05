// =============================================================================
// RO Core —— **C ABI 壳**（`spec/c-abi.md`）。
//
// ## 它解决什么问题
//
// `RoCore` 是 **纯函数调度器**（core-abi.md §3 / §5.1），它的类型是 **纯 Swift**
// （`public struct` / `public enum`，没有 `@objc`）——**没有**任何 C / ObjC ABI。
// 于是 ObjC / C / Rust 之类的调用方 **没法** 直接调它。
//
// 以前 iOS 侧靠一层 **Swift 薄壳**（`RoUnityBridgeSwift.swift`）中转，
// 而 **Unity 不保证** 编译 `Assets/Plugins/iOS/` 下的 `.swift` 源文件：
// 薄壳缺席时 `.mm` 照样能编译，但运行时报「原生 Core 不可用」，
// 而且客户 **很难自查**。
//
// 本 target 把同一层中转 **搬进 Swift 包本身**，并用 `@_cdecl` 导出成
// **真正的 C ABI**（`ro_core_*`）。客户只要把 **预编译的 XCFramework**
// 加进 Xcode 工程——Unity 工程里 **一个 `.swift` 都没有**。
//
// ## 它是 **宿主层**，不是 Core
//
// `RoCore` 有零 I/O / 零线程 / 零时钟 / 零分配的机械约束
// （`Tests/RoCoreTests/CorePurityScanTests.swift` 逐符号扫描它的源码）。
// 本 target **必须**持有会话表（要分配、要加锁），所以它 **不能**进 `RoCoreKit`。
//
// ## 纪律（`spec/c-abi.md`）
//
//   * **只用基本类型**（`Int32` / `Int64` / `UInt8` 及其指针）：
//     **绝不** 用 Swift `struct` 跨语言传值——struct 的内存布局不保证与 C 一致。
//   * 错误文本与 plan_id 都写进 **调用方提供的缓冲区**：
//     **绝不** 返回裸指针——那样生命周期说不清。
//   * **绝不 trap**：空指针 / 越界 / 未知句柄都有兜底（返回 `-1` 或 `0`）。
//
// ## 声明真源
//
// `include/ro_core.h` 是本 ABI 的 **唯一声明真源**（逐字节复制到 Unity 工程）。
// 四方对账（Swift 导出 ↔ C 头 ↔ Unity 头 ↔ Unity 转发层）由
// `core/swift/tools/check_c_abi.py` 强制。
// =============================================================================

import Foundation
import RoCoreKit
import RoCoreHost

/// 本壳的常量（内部）。
///
/// > 这些数字 **不是** 经验判断，而是 **ABI 的形状**：
/// > 条数上限来自 `sdk_id ∈ [0,31]` 的位掩码宽度（core-abi.md §2），
/// > 记录宽度来自 core-abi.md §6 规定的 `(action, sdk_id, reason)` 三元组。
private enum RoCoreCLimits {

    /// 每次求值最多产出的动作条数（`sdk_id` 位掩码宽度）。
    static let maxActions = 32

    /// 每条动作在输出缓冲里占 3 个 int（`action` / `sdk_id` / `reason`）。
    static let actionRecordInts = 3

    /// 条目数上限（`sdk_id` 位掩码宽度）。
    static let maxEntries = 32

    /// 每条 entry 在输出缓冲里占 6 个 int。
    static let entryRecordInts = 6

    /// `plan_id` 的原始字节数（16 字节 uuidv5）。
    static let planIdBytes = 16

    /// 掩码只保留低 32 位（core-abi.md §5.5：高位必须为 0）。
    static let maskLow32: UInt64 = 0xFFFF_FFFF
}

/// 一个已解码的计划（会话的内容）。
///
/// **全部字段都是不可变的**（只有 `lastError` 可变）——
/// 因此 `evaluate` 可以 **并发** 读它而无需加锁（见 `spec/c-abi.md` 的线程安全约定）。
private struct RoCoreCSession {

    /// 逻辑计划（entries 顺序 = 拓扑序）。
    let plan: RoPlan

    /// 与 `plan.entries` **同序**的 `adapter_id`（逻辑结构里没有这个字段）。
    let adapterIds: [UInt32]

    /// `plan_id`（16 字节 **原始值**，不是十六进制文本）。
    let planId: [UInt8]

    /// 同意模式（0=att 1=cmp 2=manual）。
    let consentMode: UInt32

    /// init 总预算（毫秒）。
    let initBudgetMs: UInt32

    /// 该会话自己的最近一次失败原因（ASCII）。
    var lastError: String
}

/// 会话表（进程内全局）。
///
/// ## 线程安全
///
/// - 锁（`NSLock`）只在 **短临界区** 内持有：查表 / 插表 / 删表 / 读写错误槽。
/// - `evaluate` **不持锁** 地跑：Core 是纯函数，会话内容不可变 → **可重入**。
///   同一个会话可以被多个线程同时求值；输出缓冲由 **调用方** 保证独占。
private final class RoCoreCSessionStore {

    /// 全局会话表（Swift 的全局 `let` 是 **惰性初始化 + 线程安全** 的）。
    static let shared = RoCoreCSessionStore()

    private let lock = NSLock()
    private var sessions: [Int64: RoCoreCSession] = [:]

    /// 句柄从 **1** 开始递增（`0` 保留给「失败 / 无效」）。
    private var nextHandle: Int64 = 1

    /// **全局错误槽**：没有句柄的错误（建会话失败等）写在这里。
    private var lastError: String = ""

    private init() {}

    // MARK: - 会话

    /// 解码 plan.bin 并建立会话；失败返回 0。
    func create(planBytes: Data) -> Int64 {
        let bytes = [UInt8](planBytes)
        guard bytes.count >= PlanLoader.headerSize else {
            setGlobalError("plan too short: \(bytes.count) < \(PlanLoader.headerSize)")
            return 0
        }

        do {
            let loaded = try PlanLoader.load(data: planBytes)
            lock.lock()
            let handle = nextHandle
            nextHandle += 1
            sessions[handle] = RoCoreCSession(
                plan: loaded.plan,
                adapterIds: loaded.adapterIds,
                planId: loaded.planId,
                consentMode: loaded.plan.consentMode,
                initBudgetMs: loaded.budgets.initMs,
                lastError: "")
            lastError = ""
            lock.unlock()
            return handle
        } catch {
            setGlobalError("plan rejected: \(error)")
            return 0
        }
    }

    /// 销毁会话（幂等；`handle == 0` 直接返回）。
    func destroy(_ handle: Int64) {
        if handle == 0 {
            return
        }
        lock.lock()
        sessions.removeValue(forKey: handle)
        lock.unlock()
    }

    /// 取会话的快照（不可变值）；未知句柄返回 nil。
    func session(_ handle: Int64) -> RoCoreCSession? {
        lock.lock()
        defer { lock.unlock() }
        return sessions[handle]
    }

    // MARK: - 错误槽

    /// 写全局错误槽（没有句柄的错误走这里）。
    func setGlobalError(_ message: String) {
        lock.lock()
        lastError = message
        lock.unlock()
    }

    /// 取全局错误槽。
    func globalError() -> String {
        lock.lock()
        defer { lock.unlock() }
        return lastError
    }

    /// 写某个会话的错误槽；句柄未知时退回全局槽。
    func setError(_ handle: Int64, _ message: String) {
        lock.lock()
        defer { lock.unlock() }
        if handle != 0, var session = sessions[handle] {
            session.lastError = message
            sessions[handle] = session
        } else {
            lastError = message
        }
    }
}

// =============================================================================
// MARK: - C ABI 导出
//
// ⚠️ **符号名一个都不许改**：它们是 ABI，改名 = 断 ABI。
//    `include/ro_core.h` 是声明真源，`tools/check_c_abi.py` 逐个对账。
// =============================================================================

/// 取 C ABI 的版本号（**运行时版本协商**）。
///
/// 管的是 **本文件导出的 C 函数签名**。
///
/// ⚠️ 与 `spec/core-abi.md` 的 `core_abi_version`（= 3）是 **两个版本号**，
/// **各自独立演进**：加一个只读 getter 只升 **本版本**，plan.bin 与冻结向量 **不动**。
///
/// 宿主（Unity 的 `.mm`）在建立会话前会核对它：不一致就 **拒绝建会话**。
@_cdecl("ro_core_abi_version")
public func roCoreAbiVersion() -> Int32 {
    return 5
}

/// 解码 plan.bin 并建立会话。
///
/// - Parameters:
///   - plan: `plan.bin` 的字节（**不要求 NUL 结尾**）；`nil` = 失败。
///   - planLen: `plan` 的字节数；`<= 0` = 失败。
/// - Returns: 会话句柄（**从 1 开始**递增）；`0` = 失败，
///   失败原因写进 **全局错误槽**（用 `ro_core_last_error(0, …)` 读）。
@_cdecl("ro_core_session_create")
public func roCoreSessionCreate(_ plan: UnsafePointer<UInt8>?, _ planLen: Int64) -> Int64 {
    guard let plan = plan else {
        RoCoreCSessionStore.shared.setGlobalError("plan pointer is null")
        return 0
    }
    guard planLen > 0 else {
        RoCoreCSessionStore.shared.setGlobalError("plan length is not positive: \(planLen)")
        return 0
    }
    guard planLen <= Int64(Int.max) else {
        RoCoreCSessionStore.shared.setGlobalError("plan length overflows: \(planLen)")
        return 0
    }
    let data = Data(bytes: plan, count: Int(planLen))
    return RoCoreCSessionStore.shared.create(planBytes: data)
}

/// 销毁会话（幂等；`session == 0` 直接返回）。
@_cdecl("ro_core_session_destroy")
public func roCoreSessionDestroy(_ session: Int64) {
    RoCoreCSessionStore.shared.destroy(session)
}

/// 调用 Core 求值（core-abi.md §3 的 **唯一入口**）。
///
/// - Parameters:
///   - session: 会话句柄；未知句柄 → 返回 `-1`。
///   - event: 事件编号（core-abi.md §4.1）；**不参与判定**，非法值退化为 firstFrame。
///   - nowMs: 当前时刻（毫秒）；**不参与判定**，负数按 0 处理。
///   - consentState: 0=unknown 1=granted 2=denied。
///   - loginState: 0=unknown 1=logged_in 2=logged_out。
///   - executedMask: 已执行过的 sdk_id 位图；**只取低 32 位**（core-abi.md §5.5）。
///   - skippedMask: 已被跳过的 sdk_id 位图；**只取低 32 位**（core-abi.md §5.5）。
///   - triggeredMask: 已到达的 trigger 位图（bit0=consent bit1=firstFrame bit2=idle bit3=manual）。
///   - outActions: 调用方提供的输出缓冲（**每条动作 3 个 int**：
///     `action` / `sdk_id` / `reason`）。
///   - outCapacity: `outActions` 的 **int 个数**（不是字节数）。
/// - Returns: 写入的动作条数；`0` = 无动作；`-1` = 失败（未知句柄 / 非法缓冲）。
@_cdecl("ro_core_session_evaluate")
public func roCoreSessionEvaluate(
    _ session: Int64,
    _ event: Int32,
    _ nowMs: Int64,
    _ consentState: Int32,
    _ loginState: Int32,
    _ executedMask: Int64,
    _ skippedMask: Int64,
    _ triggeredMask: Int32,
    _ outActions: UnsafeMutablePointer<Int32>?,
    _ outCapacity: Int32
) -> Int32 {
    let store = RoCoreCSessionStore.shared
    guard let current = store.session(session) else {
        store.setGlobalError("evaluate: unknown session \(session)")
        return -1
    }
    guard let out = outActions, outCapacity > 0 else {
        store.setError(session, "evaluate: invalid output buffer")
        return -1
    }

    // 掩码只保留低 32 位（core-abi.md §5.5：高位必须为 0）。
    let state = RoState(
        consentState: UInt32(truncatingIfNeeded: consentState),
        loginState: UInt32(truncatingIfNeeded: loginState),
        executedMask: UInt64(bitPattern: executedMask) & RoCoreCLimits.maskLow32,
        skippedMask: UInt64(bitPattern: skippedMask) & RoCoreCLimits.maskLow32,
        triggeredMask: UInt32(truncatingIfNeeded: triggeredMask),
        reserved: 0)

    // 事件只用于诊断，不参与判定（core-abi.md §5.1）。
    // 非法值退化为 firstFrame —— Core 不看它。
    let roEvent = RoEvent(rawValue: UInt32(truncatingIfNeeded: event)) ?? .firstFrame

    var actions: [RoAction] = []
    let ok = RoCore.onEvent(
        plan: current.plan,
        event: roEvent,
        nowMs: UInt64(max(0, nowMs)),
        state: state,
        into: &actions)

    guard ok else {
        // 非法输入 → 空动作集（core-abi.md §3：绝不崩溃）。
        return 0
    }

    let capacityInts = Int(outCapacity)
    let count = min(
        actions.count,
        min(RoCoreCLimits.maxActions, capacityInts / RoCoreCLimits.actionRecordInts))
    guard count > 0 else {
        return 0
    }

    for index in 0..<count {
        out[index * 3 + 0] = Int32(truncatingIfNeeded: actions[index].action)
        out[index * 3 + 1] = Int32(truncatingIfNeeded: actions[index].sdkId)
        out[index * 3 + 2] = Int32(truncatingIfNeeded: actions[index].reason)
    }
    return Int32(count)
}

/// 取条目数；未知句柄 → `-1`。
@_cdecl("ro_core_session_entry_count")
public func roCoreSessionEntryCount(_ session: Int64) -> Int32 {
    guard let current = RoCoreCSessionStore.shared.session(session) else {
        return -1
    }
    return Int32(truncatingIfNeeded: current.plan.entries.count)
}

/// 取条目表（**每条 6 个 int**）。
///
/// - Parameters:
///   - session: 会话句柄；未知句柄 → 返回 `-1`。
///   - outEntries: 调用方提供的输出缓冲，每条 6 个 int：
///     `sdk_id` / `adapter_id` / `trigger` / `requires` / `on_main_thread` / `timeout_ms`
///     （`requires` 的 bit0 = 需要同意，bit1 = 需要登录）。
///   - outCapacity: `outEntries` 的 **int 个数**（不是字节数）。
/// - Returns: 写入的条目条数；`0` = 无条目；`-1` = 失败。
@_cdecl("ro_core_session_entries")
public func roCoreSessionEntries(
    _ session: Int64,
    _ outEntries: UnsafeMutablePointer<Int32>?,
    _ outCapacity: Int32
) -> Int32 {
    guard let current = RoCoreCSessionStore.shared.session(session) else {
        return -1
    }
    guard let out = outEntries, outCapacity > 0 else {
        return -1
    }

    let entries = current.plan.entries
    let capacityInts = Int(outCapacity)
    let count = min(
        entries.count,
        min(RoCoreCLimits.maxEntries, capacityInts / RoCoreCLimits.entryRecordInts))
    guard count > 0 else {
        return 0
    }

    for index in 0..<count {
        let entry = entries[index]
        let adapterId: UInt32 = index < current.adapterIds.count ? current.adapterIds[index] : 0
        out[index * 6 + 0] = Int32(truncatingIfNeeded: entry.sdkId)
        out[index * 6 + 1] = Int32(truncatingIfNeeded: adapterId)
        out[index * 6 + 2] = Int32(truncatingIfNeeded: entry.trigger)
        out[index * 6 + 3] = Int32(truncatingIfNeeded: entry.requiresConsent | (entry.requiresLogin << 1))
        out[index * 6 + 4] = Int32(truncatingIfNeeded: entry.onMainThread)
        out[index * 6 + 5] = Int32(truncatingIfNeeded: entry.timeoutMs)
    }
    return Int32(count)
}

/// 取 `plan_id`（**16 字节原始值**，不是十六进制文本）。
///
/// - Parameters:
///   - session: 会话句柄；未知句柄 → 返回 `-1`。
///   - outBytes: 调用方提供的缓冲（至少 16 字节）。
///   - capacity: `outBytes` 的字节数。
/// - Returns: 写入的字节数（正常是 16）；`-1` = 失败。
@_cdecl("ro_core_session_plan_id")
public func roCoreSessionPlanId(
    _ session: Int64,
    _ outBytes: UnsafeMutablePointer<UInt8>?,
    _ capacity: Int32
) -> Int32 {
    guard let current = RoCoreCSessionStore.shared.session(session) else {
        return -1
    }
    guard let out = outBytes, capacity >= Int32(RoCoreCLimits.planIdBytes) else {
        return -1
    }

    let planId = current.planId
    let count = min(planId.count, RoCoreCLimits.planIdBytes)
    for index in 0..<count {
        out[index] = planId[index]
    }
    return Int32(count)
}

/// 取同意模式：0=att 1=cmp 2=manual。
///
/// 未知句柄 → `2`（manual，**安全默认**）。
@_cdecl("ro_core_session_consent_mode")
public func roCoreSessionConsentMode(_ session: Int64) -> Int32 {
    guard let current = RoCoreCSessionStore.shared.session(session) else {
        return 2
    }
    return Int32(truncatingIfNeeded: current.consentMode)
}

/// 取 init 总预算（毫秒）。
///
/// 未知句柄 → `0`。
@_cdecl("ro_core_session_init_budget_ms")
public func roCoreSessionInitBudgetMs(_ session: Int64) -> Int32 {
    guard let current = RoCoreCSessionStore.shared.session(session) else {
        return 0
    }
    return Int32(truncatingIfNeeded: current.initBudgetMs)
}

/// 取最近一次失败的原因（**ASCII**）。
///
/// - Parameters:
///   - session: `0` → 读 **全局错误槽**（建会话失败等没有句柄的错误写在这里）；
///     非 0 → 读该会话自己的错误槽；未知句柄 → 返回 `-1`。
///   - outBytes: 调用方提供的缓冲；文本以 **NUL 结尾**，
///     超过 `capacity - 1` 字节会被 **截断**。
///   - capacity: `outBytes` 的字节数。
/// - Returns: 写入的文本字节数（**不含** NUL）；`-1` = 失败。
@_cdecl("ro_core_last_error")
public func roCoreLastError(
    _ session: Int64,
    _ outBytes: UnsafeMutablePointer<UInt8>?,
    _ capacity: Int32
) -> Int32 {
    guard let out = outBytes, capacity > 0 else {
        return -1
    }

    let message: String
    if session == 0 {
        message = RoCoreCSessionStore.shared.globalError()
    } else if let current = RoCoreCSessionStore.shared.session(session) {
        message = current.lastError
    } else {
        return -1
    }

    let bytes = Array(message.utf8)
    // 留一个字节给 NUL 终止符。
    let count = min(bytes.count, Int(capacity) - 1)
    for index in 0..<count {
        out[index] = bytes[index]
    }
    out[count] = 0
    return Int32(count)
}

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
///
/// - Note: 值域是 `u32`；**超过 `Int32.max` 的按 `Int32.max` 截断**（不取模）——
///   取模会得到负数，而负数在宿主侧表示「不计时」，那是 **静默的语义反转**。
@_cdecl("ro_core_session_consent_timeout")
public func roCoreSessionConsentTimeout(_ session: Int64) -> Int32 {
    guard let current = RoCoreCSessionStore.shared.session(session) else {
        return 0
    }
    let timeout = current.plan.consentTimeoutMs
    if timeout > UInt32(Int32.max) {
        return Int32.max
    }
    return Int32(timeout)
}

// =============================================================================
// MARK: - 遥测（C ABI 出口）
//
// 这组符号把 **编排事实** 转交给 Swift 侧的 `RoUnityTelemetry` 门面，
// 由后者产出 **规范格式** 的事件（遥测规范 §3 / §4）。
//
// ⚠️ **它不是 Core**：Core 是纯函数调度器，而遥测要分配、要加锁、要发网络请求。
//    它住在 C ABI 里，是因为 **Unity 的 iOS 通路只能走 C ABI** ——
//    `.mm` 是 Objective-C，而 Swift 门面不是 `@objc`（见 `spec/c-abi.md` §10）。
//
// ## 文本的编码
//
// **显式长度**，且 **不要求 NUL 结尾**（与 `plan` 同一口径）：
// 长度 `<= 0` → **不提供**；文本一律 ASCII。
//
// ## 「已转交」的含义
//
// 返回 `1` 只表示 **已把编排事实交给门面** —— **不代表** 事件一定被产出
// （那由遥测子系统判定：没装上、队列满了、事件被丢弃……）。
// 返回 `0` 表示 **根本没转交**（遥测没装上 / 参数非法）。
//
// ## 负值的口径
//
// 与 `include/ro_core.h` 里写的 **完全一致**：
// `sdkId < 0` → **不发事件**（身份字段不能报错值）；
// `budget_exceeded` 的 `sdkId == -1` → 没有关联 SDK；
// `coldStart == -1` → 字段不存在；其它数值参数为负 → 按 `0` 处理。
// =============================================================================

/// 把一段字节读成字符串；长度 `<= 0` → `nil`（**不提供**）。
private func roCoreCText(_ bytes: UnsafePointer<UInt8>?, _ length: Int32) -> String? {
    guard let bytes = bytes, length > 0 else {
        return nil
    }
    let buffer = UnsafeBufferPointer(start: bytes, count: Int(length))
    return String(decoding: buffer, as: UTF8.self)
}

/// 从字节缓冲里读一个 **小端 int32**。
private func roCoreCLittleEndianInt32(_ bytes: UnsafePointer<UInt8>, _ offset: Int) -> Int32 {
    var value: UInt32 = 0
    for index in 0..<4 {
        value |= UInt32(bytes[offset + index]) << UInt32(8 * index)
    }
    return Int32(bitPattern: value)
}

/// 解析 `sdkVersions` 的打包表（编码见 `include/ro_core.h`）。
///
/// **小端**；每条记录 = `int32 sdk_id` + `int32 版本号字节数` + 版本号字节。
/// 尾部不足一条完整记录 → **整条丢弃**（不猜、不越界）。
private func roCoreCSdkVersions(
    _ bytes: UnsafePointer<UInt8>?,
    _ length: Int32
) -> [UInt32: String] {
    guard let bytes = bytes, length >= 8 else {
        return [:]
    }
    let total = Int(length)
    var result: [UInt32: String] = [:]
    var offset = 0
    while offset + 8 <= total {
        let sdkId = roCoreCLittleEndianInt32(bytes, offset)
        let versionLength = roCoreCLittleEndianInt32(bytes, offset + 4)
        offset += 8
        guard versionLength >= 0 else {
            break
        }
        let versionCount = Int(versionLength)
        guard offset + versionCount <= total else {
            break
        }
        if sdkId >= 0 {
            if versionCount > 0 {
                let slice = UnsafeBufferPointer(start: bytes + offset, count: versionCount)
                result[UInt32(sdkId)] = String(decoding: slice, as: UTF8.self)
            } else {
                result[UInt32(sdkId)] = ""
            }
        }
        offset += versionCount
    }
    return result
}

/// 遥测是否已装上。
@_cdecl("ro_core_telemetry_is_installed")
public func roCoreTelemetryIsInstalled() -> Int32 {
    return RoUnityTelemetry.isInstalled ? 1 : 0
}

/// 装上遥测（**宿主显式开启**）。
///
/// 端点 / 平台 / App 版本 **缺一不可**（否则产不出合法的 `ro.session.start`）。
@_cdecl("ro_core_telemetry_install")
public func roCoreTelemetryInstall(
    _ endpoint: UnsafePointer<UInt8>?,
    _ endpointLen: Int32,
    _ platform: UnsafePointer<UInt8>?,
    _ platformLen: Int32,
    _ appVersion: UnsafePointer<UInt8>?,
    _ appVersionLen: Int32,
    _ coldStart: Int32,
    _ deviceClass: UnsafePointer<UInt8>?,
    _ deviceClassLen: Int32,
    _ sdkVersions: UnsafePointer<UInt8>?,
    _ sdkVersionsLen: Int32
) -> Int32 {
    guard let endpointText = roCoreCText(endpoint, endpointLen),
          let platformText = roCoreCText(platform, platformLen),
          let appVersionText = roCoreCText(appVersion, appVersionLen)
    else {
        return 0
    }

    let coldStartValue: Bool? = coldStart < 0 ? nil : (coldStart != 0)
    let installed = RoUnityTelemetry.install(
        endpoint: endpointText,
        platform: platformText,
        appVersion: appVersionText,
        coldStart: coldStartValue,
        deviceClass: roCoreCText(deviceClass, deviceClassLen),
        sdkVersions: roCoreCSdkVersions(sdkVersions, sdkVersionsLen),
        transport: nil)
    return installed ? 1 : 0
}

/// 卸下遥测（**幂等**；没装上就直接返回）。
@_cdecl("ro_core_telemetry_uninstall")
public func roCoreTelemetryUninstall() {
    RoUnityTelemetry.uninstall()
}

/// `ro.session.start`（遥测规范 §3.2.1）。
@_cdecl("ro_core_telemetry_session_start")
public func roCoreTelemetrySessionStart() -> Int32 {
    return RoUnityTelemetry.sessionStart() ? 1 : 0
}

/// `ro.sdk.init.begin`。
@_cdecl("ro_core_telemetry_sdk_init_begin")
public func roCoreTelemetrySdkInitBegin(
    _ sdkId: Int32,
    _ trigger: Int32,
    _ priority: Int32,
    _ requiresConsent: Int32
) -> Int32 {
    guard sdkId >= 0 else {
        return 0
    }
    RoUnityTelemetry.sdkInitBegin(
        sdkId: UInt32(sdkId),
        trigger: UInt32(trigger < 0 ? 0 : trigger),
        priority: UInt32(priority < 0 ? 0 : priority),
        requiresConsent: requiresConsent != 0)
    return 1
}

/// `ro.sdk.init.end`。
@_cdecl("ro_core_telemetry_sdk_init_end")
public func roCoreTelemetrySdkInitEnd(
    _ sdkId: Int32,
    _ durationMs: Int32,
    _ result: UnsafePointer<UInt8>?,
    _ resultLen: Int32,
    _ resultDetail: UnsafePointer<UInt8>?,
    _ resultDetailLen: Int32
) -> Int32 {
    guard sdkId >= 0 else {
        return 0
    }
    RoUnityTelemetry.sdkInitEnd(
        sdkId: UInt32(sdkId),
        durationMs: UInt32(durationMs < 0 ? 0 : durationMs),
        result: roCoreCText(result, resultLen) ?? "",
        resultDetail: roCoreCText(resultDetail, resultDetailLen))
    return 1
}

/// `ro.sdk.init.skipped`。
@_cdecl("ro_core_telemetry_sdk_init_skipped")
public func roCoreTelemetrySdkInitSkipped(
    _ sdkId: Int32,
    _ reason: Int32,
    _ consentState: Int32,
    _ businessState: UnsafePointer<UInt8>?,
    _ businessStateLen: Int32
) -> Int32 {
    guard sdkId >= 0 else {
        return 0
    }
    RoUnityTelemetry.sdkInitSkipped(
        sdkId: UInt32(sdkId),
        reason: UInt32(reason < 0 ? 0 : reason),
        consentState: consentState < 0 ? nil : Int(consentState),
        businessState: roCoreCText(businessState, businessStateLen))
    return 1
}

/// `ro.consent.state`。
@_cdecl("ro_core_telemetry_consent_state")
public func roCoreTelemetryConsentState(
    _ consentState: Int32,
    _ consentSource: Int32,
    _ reason: UnsafePointer<UInt8>?,
    _ reasonLen: Int32,
    _ businessState: UnsafePointer<UInt8>?,
    _ businessStateLen: Int32
) -> Int32 {
    RoUnityTelemetry.consentState(
        state: Int(consentState),
        source: Int(consentSource < 0 ? 0 : consentSource),
        reason: roCoreCText(reason, reasonLen),
        businessState: roCoreCText(businessState, businessStateLen))
    return 1
}

/// `ro.budget.exceeded`。
@_cdecl("ro_core_telemetry_budget_exceeded")
public func roCoreTelemetryBudgetExceeded(
    _ budgetKind: UnsafePointer<UInt8>?,
    _ budgetKindLen: Int32,
    _ actual: Int32,
    _ limit: Int32,
    _ sdkId: Int32
) -> Int32 {
    RoUnityTelemetry.budgetExceeded(
        budgetKind: roCoreCText(budgetKind, budgetKindLen) ?? "",
        actual: UInt32(actual < 0 ? 0 : actual),
        limit: UInt32(limit < 0 ? 0 : limit),
        sdkId: sdkId < 0 ? nil : UInt32(sdkId))
    return 1
}

/// `ro.session.end`（遥测规范 §3.2.2 / §3.2.3）。
@_cdecl("ro_core_telemetry_session_end")
public func roCoreTelemetrySessionEnd(
    _ totalInitMs: Int32,
    _ sdkCount: Int32,
    _ deferredCount: Int32
) -> Int32 {
    return RoUnityTelemetry.sessionEnd(
        totalInitMs: UInt32(totalInitMs < 0 ? 0 : totalInitMs),
        sdkCount: UInt32(sdkCount < 0 ? 0 : sdkCount),
        deferredCount: UInt32(deferredCount < 0 ? 0 : deferredCount)) ? 1 : 0
}

/// 冲一次队列（**不**强制）。
@_cdecl("ro_core_telemetry_flush")
public func roCoreTelemetryFlush() {
    RoUnityTelemetry.flush()
}
