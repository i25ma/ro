import Foundation
import RoCoreKit
import RoGoldenSupport
import RoTelemetryKit

/// **崩溃熔断器**（主计划 T4.4）—— 检测 → 上报 → **下次启动禁用该 SDK**。
///
/// ## 状态机（持久化）
///
/// 每个 SDK 独立记账：
///
/// | 字段 | 含义 |
/// |---|---|
/// | `consecutive` | 连续崩溃次数（初始化成功一次即清零） |
/// | `permanent` | 是否 **永久熔断**（连续崩溃达到阈值；只能由客户手动复位） |
/// | `pending_disable` | **下次启动禁用** 的标记（本次崩溃写下，下次启动消费） |
/// | `fault_domain` | 最近一次崩溃的故障域 |
/// | `stack_digest` | 最近一次崩溃的 **堆栈摘要**（**不是原始堆栈**） |
///
/// ```
///  崩溃 #1 ──► pending_disable = true ──┐
///                                      │  下次启动
///                                      ▼
///                              本次启动禁用该 SDK ──► 游戏照常可玩
///                                      │
///  崩溃 #2 ──► consecutive = 2           │（若 SDK 在被禁用期间仍然崩溃，
///                                      │   例如它在静态初始化里就炸）
///  崩溃 #3 ──► consecutive = 3 ──► permanent = true ──► 永久熔断 + 告警
/// ```
///
/// ## 为什么「连续 3 次」和「下次启动禁用」不矛盾
///
/// 「下次启动禁用」拦得住 **正常路径** 的崩溃（不 init 它，它就不会崩）。
/// 但如果 SDK 在 **类静态初始化 / 动态库加载** 阶段就炸——那不是「init 失败」，
/// 而是「进程根本起不来」——此时禁用拦不住，崩溃会继续发生，
/// 连续计数才会涨到 3，触发 **永久熔断 + 告警**。
///
/// ## 真机还需要什么（本仓库给不了）
///
/// 1. **信号处理器**：`SIGSEGV` / `SIGABRT` / `SIGBUS` … 的 handler，
///    取出崩溃栈并写进「上次崩溃」标记文件；
/// 2. **启动前写标记**：在 **任何 SDK init 之前** 写「本次启动标记」，
///    下次启动发现标记还在 → 说明上次是异常终止；
/// 3. 本类的 `recordCrash(_:)` 由宿主在 **捕获到信号** 时调用
///    （native 崩溃时进程要死，**记账必须发生在信号处理器里**）。
///
/// - Parameters:
///   - store: 状态持久化。
///   - telemetry: 遥测客户端（可为空 = 不上报）。
///   - alertSink: 告警出口（可为空 = 不告警）。
///   - permanentThreshold: 连续崩溃多少次后 **永久** 熔断。
public final class CrashCircuitBreaker: SdkDisableGate {

    /// 持久化状态格式版本。
    public static let stateVersion = 1

    /// 连续崩溃多少次后 **永久** 熔断。
    public static let defaultPermanentThreshold = 3

    /// 每个 SDK 的记账。
    private struct SdkState {
        var consecutive: Int = 0
        var permanent: Bool = false
        var pendingDisable: Bool = false
        var faultDomain: String? = nil
        var stackDigest: String? = nil
    }

    private let store: CrashStateStore
    private let telemetry: RoTelemetry?
    private let alertSink: RoAlertSink?
    private let permanentThreshold: Int

    private let lock = NSLock()

    /// 每个 SDK 的记账（保持插入顺序，便于状态文件逐字节稳定）。
    private var states: [Int: SdkState] = [:]
    private var stateOrder: [Int] = []

    /// **本次启动**被禁用的 SDK（`sdk_id` → reason）。
    private var disabledReasons: [Int: UInt32] = [:]
    private var disabledOrder: [Int] = []

    /// 状态是否已从持久化载入。
    private var loaded = false

    public init(
        store: CrashStateStore,
        telemetry: RoTelemetry? = nil,
        alertSink: RoAlertSink? = nil,
        permanentThreshold: Int = CrashCircuitBreaker.defaultPermanentThreshold
    ) {
        self.store = store
        self.telemetry = telemetry
        self.alertSink = alertSink
        self.permanentThreshold = permanentThreshold
    }

    // MARK: - 启动

    /// **启动时调用**：读取上次的状态，把「上次崩溃的 SDK」标记为 **本次启动禁用**。
    ///
    /// - Returns: 本次启动的禁用情况。
    @discardableResult
    public func onLaunch() -> LaunchState {
        load()

        lock.lock()
        for sdkId in stateOrder {
            guard var st = states[sdkId] else { continue }
            if st.pendingDisable {
                // 消费标记：这次启动禁用它，且不再禁用下一次。
                st.pendingDisable = false
                states[sdkId] = st
                setDisabledLocked(sdkId, reason: RoReason.circuitOpen.rawValue)
            }
            if st.permanent {
                setDisabledLocked(sdkId, reason: RoReason.circuitOpen.rawValue)
            }
        }
        persistLocked()
        let state = launchStateLocked()
        lock.unlock()
        return state
    }

    /// 本次启动的禁用情况。
    public func launchState() -> LaunchState {
        lock.lock()
        defer { lock.unlock() }
        return launchStateLocked()
    }

    // MARK: - 崩溃

    /// 记录一次崩溃。
    ///
    /// - Parameter signal: 崩溃信号（宿主注入）。
    /// - Returns: 判定结果。
    @discardableResult
    public func recordCrash(_ signal: CrashSignal) -> CrashVerdict {
        ensureLoaded()

        let sdkId = signal.sdkId

        lock.lock()
        var st: SdkState
        if let existing = states[sdkId] {
            st = existing
        } else {
            st = SdkState()
            stateOrder.append(sdkId)
        }
        st.consecutive += 1
        st.faultDomain = signal.faultDomain
        // ⚠️ 只留摘要：原始堆栈 **绝不落盘、绝不上报**。
        st.stackDigest = RoStackDigest.of(signal.rawStack)
        states[sdkId] = st

        let wasPermanent = st.permanent
        let verdict: CrashVerdict
        if wasPermanent {
            // 已经永久熔断了：只记账，不再重复告警（避免告警风暴）。
            verdict = .recorded(sdkId: sdkId, consecutiveFailures: st.consecutive, permanent: true)
        } else if st.consecutive >= permanentThreshold {
            st.permanent = true
            states[sdkId] = st
            verdict = .permanentlyTripped(sdkId: sdkId, consecutiveFailures: st.consecutive)
        } else {
            // 第一次崩溃：写下「下次启动禁用」。
            st.pendingDisable = true
            states[sdkId] = st
            verdict = .circuitOpened(sdkId: sdkId, consecutiveFailures: st.consecutive)
        }
        let consecutive = st.consecutive
        let faultDomain = signal.faultDomain
        let stackDigest = st.stackDigest
        persistLocked()
        lock.unlock()

        switch verdict {
        case .circuitOpened:
            // 熔断打开 → 上报（P0，遥测规范 §6.1）+ 告警。
            emitCircuitOpen(sdkId: sdkId, consecutive: consecutive, faultDomain: faultDomain, stackDigest: stackDigest)
            alertSink?(
                RoAlert(
                    kind: .crashCircuitOpen,
                    sdkId: sdkId,
                    message: "SDK \(sdkId) 崩溃，熔断打开，下次启动将禁用该 SDK",
                    detail: "consecutive=\(consecutive), fault_domain=\(faultDomain)"
                )
            )
        case .permanentlyTripped:
            emitCircuitOpen(sdkId: sdkId, consecutive: consecutive, faultDomain: faultDomain, stackDigest: stackDigest)
            alertSink?(
                RoAlert(
                    kind: .crashPermanentTrip,
                    sdkId: sdkId,
                    message: "SDK \(sdkId) 连续崩溃 \(consecutive) 次，已永久熔断",
                    detail: "fault_domain=\(faultDomain)"
                )
            )
        case .recorded:
            break
        }
        return verdict
    }

    /// 该 SDK 初始化成功 → 连续失败计数清零。
    ///
    /// 「下次启动禁用」的标记 **也一并清掉**：它既然能正常初始化，就没必要禁用。
    public func onSuccess(_ sdkId: Int) {
        ensureLoaded()

        lock.lock()
        guard var st = states[sdkId] else {
            lock.unlock()
            return
        }
        if st.consecutive == 0 && !st.pendingDisable {
            lock.unlock()
            return
        }
        st.consecutive = 0
        st.pendingDisable = false
        states[sdkId] = st
        persistLocked()
        lock.unlock()
    }

    /// 客户在设置页里手动复位（重新启用该 SDK）。
    ///
    /// **只有这一条路** 能解除永久熔断。
    public func reset(_ sdkId: Int) {
        ensureLoaded()

        lock.lock()
        states.removeValue(forKey: sdkId)
        stateOrder.removeAll { $0 == sdkId }
        disabledReasons.removeValue(forKey: sdkId)
        disabledOrder.removeAll { $0 == sdkId }
        persistLocked()
        lock.unlock()
    }

    // MARK: - 查询

    /// 该 SDK 本次启动是否被禁用（`SdkDisableGate`）。
    public func isDisabled(sdkId: Int) -> Bool {
        lock.lock()
        defer { lock.unlock() }
        return disabledReasons[sdkId] != nil
    }

    /// 该 SDK 的禁用原因（`SdkDisableGate`）。
    public func reasonOf(sdkId: Int) -> UInt32 {
        lock.lock()
        defer { lock.unlock() }
        return disabledReasons[sdkId] ?? RoReason.none.rawValue
    }

    /// 该 SDK 是否已 **永久** 熔断。
    public func isPermanentlyDisabled(sdkId: Int) -> Bool {
        lock.lock()
        defer { lock.unlock() }
        return states[sdkId]?.permanent == true
    }

    /// 该 SDK 的连续崩溃次数。
    public func consecutiveFailures(sdkId: Int) -> Int {
        lock.lock()
        defer { lock.unlock() }
        return states[sdkId]?.consecutive ?? 0
    }

    // MARK: - 内部

    private func setDisabledLocked(_ sdkId: Int, reason: UInt32) {
        if disabledReasons[sdkId] == nil {
            disabledOrder.append(sdkId)
        }
        disabledReasons[sdkId] = reason
    }

    private func launchStateLocked() -> LaunchState {
        var permanent: [Int] = []
        for sdkId in stateOrder {
            if states[sdkId]?.permanent == true {
                permanent.append(sdkId)
            }
        }
        return LaunchState(disabledSdkIds: disabledOrder, permanentlyDisabledSdkIds: permanent)
    }

    /// 把宿主给的 `sdk_id` 折进遥测的 `UInt32` 口径。
    ///
    /// `-1`（未知）→ `RoEventId.noSdkId`——**绝不 trap**。
    private func telemetrySdkId(_ sdkId: Int) -> UInt32 {
        if sdkId < 0 { return RoEventId.noSdkId }
        if sdkId > Int(UInt32.max) { return RoEventId.noSdkId }
        return UInt32(sdkId)
    }

    private func emitCircuitOpen(sdkId: Int, consecutive: Int, faultDomain: String, stackDigest: String?) {
        telemetry?.emitCircuitOpen(
            sdkId: telemetrySdkId(sdkId),
            consecutiveFailures: UInt32(max(0, consecutive)),
            faultDomain: faultDomain,
            stackDigest: stackDigest
        )
    }

    private func ensureLoaded() {
        lock.lock()
        let alreadyLoaded = loaded
        lock.unlock()
        if !alreadyLoaded {
            load()
        }
    }

    private func load() {
        lock.lock()
        loaded = true
        states.removeAll()
        stateOrder.removeAll()
        lock.unlock()

        guard let text = store.read() else { return }
        guard let root = try? RoJSONParser.parse(text) else { return }
        guard case .object(let rootObject) = root else { return }
        guard let version = rootObject["version"]?.intValue else { return }
        // 未知版本 → 当作空状态（**绝不猜测**）。
        guard version == Int64(CrashCircuitBreaker.stateVersion) else { return }
        guard let sdksValue = rootObject["sdks"] else { return }
        guard case .object(let sdks) = sdksValue else { return }

        lock.lock()
        for (key, value) in sdks {
            guard let sdkId = Int(key) else { continue }
            guard case .object(let m) = value else { continue }
            var st = SdkState()
            st.consecutive = Int(m["consecutive"]?.intValue ?? 0)
            st.permanent = m["permanent"]?.boolValue ?? false
            st.pendingDisable = m["pending_disable"]?.boolValue ?? false
            st.faultDomain = m["fault_domain"]?.stringValue
            st.stackDigest = m["stack_digest"]?.stringValue
            states[sdkId] = st
            stateOrder.append(sdkId)
        }
        lock.unlock()
    }

    private func persistLocked() {
        var sdkMembers: [String] = []
        for sdkId in stateOrder {
            guard let st = states[sdkId] else { continue }
            if st.consecutive == 0 && !st.permanent && !st.pendingDisable { continue }
            var members: [String] = []
            members.append("\"consecutive\":\(st.consecutive)")
            members.append("\"permanent\":\(st.permanent)")
            members.append("\"pending_disable\":\(st.pendingDisable)")
            if let faultDomain = st.faultDomain {
                members.append("\"fault_domain\":\"\(RoMiniJsonWriter.escape(faultDomain))\"")
            }
            if let stackDigest = st.stackDigest {
                members.append("\"stack_digest\":\"\(RoMiniJsonWriter.escape(stackDigest))\"")
            }
            sdkMembers.append("\"\(sdkId)\":\(RoMiniJsonWriter.object(members))")
        }
        let root = RoMiniJsonWriter.object([
            "\"version\":\(CrashCircuitBreaker.stateVersion)",
            "\"sdks\":\(RoMiniJsonWriter.object(sdkMembers))",
        ])
        store.write(root)
    }
}

/// **本次启动的禁用情况**。
public struct LaunchState: Sendable, Equatable {

    /// 本次启动被禁用的 SDK。
    public let disabledSdkIds: [Int]

    /// 已永久熔断的 SDK。
    public let permanentlyDisabledSdkIds: [Int]

    public init(disabledSdkIds: [Int], permanentlyDisabledSdkIds: [Int]) {
        self.disabledSdkIds = disabledSdkIds
        self.permanentlyDisabledSdkIds = permanentlyDisabledSdkIds
    }
}

/// **崩溃判定结果**。
public enum CrashVerdict: Sendable, Equatable {

    /// 已记录（尚未熔断，或早已永久熔断）。
    case recorded(sdkId: Int, consecutiveFailures: Int, permanent: Bool)

    /// **熔断打开**：该 SDK 下次启动被禁用。
    case circuitOpened(sdkId: Int, consecutiveFailures: Int)

    /// **永久熔断**：连续崩溃达到阈值，已告警。
    case permanentlyTripped(sdkId: Int, consecutiveFailures: Int)

    /// 崩溃的 SDK。
    public var sdkId: Int {
        switch self {
        case .recorded(let sdkId, _, _): return sdkId
        case .circuitOpened(let sdkId, _): return sdkId
        case .permanentlyTripped(let sdkId, _): return sdkId
        }
    }

    /// 连续崩溃次数。
    public var consecutiveFailures: Int {
        switch self {
        case .recorded(_, let failures, _): return failures
        case .circuitOpened(_, let failures): return failures
        case .permanentlyTripped(_, let failures): return failures
        }
    }

    /// 是否已永久熔断。
    public var permanent: Bool {
        switch self {
        case .recorded(_, _, let permanent): return permanent
        case .circuitOpened(_, _): return false
        case .permanentlyTripped(_, _): return true
        }
    }
}
