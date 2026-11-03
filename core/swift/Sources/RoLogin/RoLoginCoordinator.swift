import Foundation
import RoCoreKit
import RoTelemetryKit

/// **登录态协调器**（RO 侧中枢）—— 实现 `RoLoginSource`，即「来源方推给它的入口」。
///
/// ## 它做三件事
///
/// 1. **归一化**：来源方给的状态只有三个是合法的，其余一律按 `unknown` 处理；
/// 2. **转发**：把归一化后的状态推给下游（编排器）；
/// 3. **计时**：等待登录态超时 → 用 `logged_out` 表达（core-abi.md §5.3）。
///
/// ## 条件超时的语义（core-abi.md §5.3）
///
/// > 宿主在调用前判断是否已超时，并用 **修改后的 `state`** 表达——
/// > 唯一的超时信号是 **`login_state = logged_out(2)`**。
///
/// 超时之后：
///
/// - `on_condition_timeout = skip`（**schema 默认**）→ 该 SDK **保持 pending**
///   （登出 ≠ 永久拒绝，用户稍后登录仍会初始化）；
/// - `on_condition_timeout = init_anyway` → 该 SDK **直接初始化**（跳过 trigger 检查）。
///
/// ## ⚠️ v1 的已知简化（core-abi.md §5.3 末段）
///
/// 宿主 **无法区分**「用户登出」与「等待超时」——两者都是 `logged_out`。
/// 这与 `init_anyway` 的语义一致（「即使登录永远不发生也初始化」），因此可以接受；
/// 将来若要区分，必须给 `RoState` 加字段并升 `core_abi_version`。
///
/// - Parameters:
///   - downstream: 下游（一般是编排器；用闭包注入，**不需要改编排器**）。
///   - clock: 双时钟；条件超时计时 **必须** 提供。
///   - conditionTimeoutMs: 等待登录态的超时（毫秒）；`0` = 不等待（不计时）。
///   - loginGatedSdkIds: 声明了 `requires: [login]` 的 SDK（超时上报用）。
///   - telemetry: 遥测客户端（可为空 = 不上报）。
public final class RoLoginCoordinator: RoLoginSource {

    private let downstream: LoginStateSink
    private let clock: RoClock?
    private let conditionTimeoutMs: Int
    private let loginGatedSdkIds: [UInt32]
    private let telemetry: RoTelemetry?

    private let lock = NSLock()
    private var storedState: RoLoginState = .unknown

    /// 「开始等待登录态」的时刻（单调毫秒）；`-1` = 当前不在等待。
    private var waitingSinceMs: Int64 = -1

    public init(
        downstream: @escaping LoginStateSink,
        clock: RoClock? = nil,
        conditionTimeoutMs: Int = 0,
        loginGatedSdkIds: [UInt32] = [],
        telemetry: RoTelemetry? = nil
    ) {
        self.downstream = downstream
        self.clock = clock
        self.conditionTimeoutMs = conditionTimeoutMs
        self.loginGatedSdkIds = loginGatedSdkIds
        self.telemetry = telemetry
    }

    /// 当前登录态（**只有三值**，不含任何用户标识）。
    ///
    /// 宿主持有（core-abi.md §5.0 的 `state.login_state` 由宿主维护）。
    public var state: RoLoginState {
        lock.lock()
        defer { lock.unlock() }
        return storedState
    }

    /// 当前是否仍在等待登录态。
    public var isWaiting: Bool {
        state == .unknown
    }

    /// 登录态变化（来源方 push）。
    ///
    /// - Parameter state: 原始状态；非法值按 `unknown` 处理。
    public func onLoginChanged(state: UInt32) {
        let normalized = RoLoginCoordinator.normalize(state)

        lock.lock()
        storedState = normalized
        if normalized == .unknown {
            // 还在等：开始（或继续）计时。
            // ⚠️ 重复上报 **不能** 重置计时，否则「一直报 unknown」会让超时永远不到。
            if waitingSinceMs < 0 {
                waitingSinceMs = nowMs()
            }
        } else {
            waitingSinceMs = -1
        }
        lock.unlock()

        downstream(normalized)
        checkTimeout()
    }

    /// 宿主定时调用：检查「等待登录态」是否已超时。
    ///
    /// 没有它，等待超时就永远不会被发现（Core 不读时钟，见 core-abi.md §1）。
    public func tick() {
        checkTimeout()
    }

    /// 归一化：只认三个合法值，其余 → `unknown`。
    public static func normalize(_ state: UInt32) -> RoLoginState {
        switch RoLoginState(rawValue: state) {
        case .some(let value):
            return value
        case .none:
            return .unknown
        }
    }

    // MARK: - 内部

    private func checkTimeout() {
        guard conditionTimeoutMs > 0 else { return }
        guard state == .unknown else { return }

        lock.lock()
        let since = waitingSinceMs
        if since < 0 {
            // 第一次检查：从现在开始计时。
            waitingSinceMs = nowMs()
            lock.unlock()
            return
        }
        lock.unlock()

        let elapsed = nowMs() >= since ? nowMs() - since : 0
        guard elapsed >= Int64(conditionTimeoutMs) else { return }

        lock.lock()
        // 双重检查：状态可能已经被别的线程改掉了。
        guard storedState == .unknown else {
            lock.unlock()
            return
        }
        // 超时 → 宿主用 logged_out 表达「等不到了」（core-abi.md §5.3）。
        storedState = .loggedOut
        waitingSinceMs = -1
        lock.unlock()

        downstream(.loggedOut)
        reportLoginPending()
    }

    /// 上报「等登录等不到」。
    ///
    /// `login_pending(3)` 是 **宿主产出** 的 reason（core-abi.md §5.4），
    /// 因此这条事件由宿主发，Core 不发。
    ///
    /// 负载里 **只有枚举值**（`reason = login_pending`），
    /// **没有 user id / token / 邮箱**——RO 不持有用户标识。
    private func reportLoginPending() {
        guard let telemetry = telemetry else { return }
        for sdkId in loginGatedSdkIds {
            telemetry.emitSdkInitSkipped(
                sdkId: sdkId,
                reason: RoReason.loginPending.rawValue,
                consentState: nil
            )
        }
    }

    private func nowMs() -> Int64 {
        guard let clock = clock else { return 0 }
        let raw = clock.monotonicMs
        return raw <= UInt64(Int64.max) ? Int64(raw) : Int64.max
    }
}
