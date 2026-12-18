import Foundation
import RoCoreKit

/// **闸门写入面** —— 远程策略应用器只用到这三个写操作。
///
/// 生产实现只有 `SdkDisableRegistry`；抽成协议只为了让单测能注入一个
/// 「可阻塞的假闸门」，确定性地验证 `setKillSwitch` 与状态更新在同一个
/// 临界区内（见 `RemotePolicyApplier.apply(_:)` 的线程安全说明）。
/// 协议是 **internal** 的：不扩大 `RoGovern` 的公开 API。
protocol RemotePolicyGate: AnyObject {
    func enable(_ sdkId: Int)
    func disable(_ sdkId: Int, reason: UInt32)
    func setKillSwitch(_ on: Bool)
}

extension SdkDisableRegistry: RemotePolicyGate {}

/// **策略应用器** —— 把一份策略落到运行期。
///
/// | 字段 | 落地方式 | 生效时机 |
/// |---|---|---|
/// | `enabled = 0` | 写进 `SdkDisableRegistry` | **立即**（≤1 个轮询周期） |
/// | `kill_switch = true` | 写进 `SdkDisableRegistry` | **立即** |
/// | `trigger` / `priority` / `condition_timeout_ms` | 存起来，由宿主用 `RemotePlanOverlay` 装进新计划 | 宿主重装计划时 |
///
/// ## 线程安全
///
/// `lock` 串行化 `apply(_:)` 与状态读取。锁的边界是**设计决定**（与
/// Kotlin 端 `RemotePolicyApplier` 保持同一口径）：
///
/// - `storedPolicy` / `disabledByPolicy` 与闸门落点（`enable` / `disable` /
///   `setKillSwitch`）必须在**同一个临界区**里 —— 否则两个并发 `apply`
///   会交错：出现「状态是新策略、闸门还是旧策略」，或解锁之后才
///   `setKillSwitch` 的窗口（后一份策略已把 `kill_switch` 写成 `false`，
///   前一份策略迟到的 `setKillSwitch(true)` 又把它覆盖回 `true`）；
/// - `onApplied` 在**锁外**调用 —— 它是宿主代码（可能重装计划 / 通知游戏），
///   放锁内会把宿主的耗时变成其他线程读写策略的等待，宿主跨线程等待时
///   还会死锁。代价是：并发 `apply` 时回调的**先后不保证与进入顺序一致**
///   → 宿主应当从 `currentPolicy()` / `overlay(_:)` 读**当前**状态，
///   不要把回调参数当作「最新」默默覆盖本地状态。
///
/// - Parameters:
///   - gate: 禁用登记表（远程策略独占）。
///   - onApplied: 策略生效后的回调（宿主在这里重装计划 / 通知游戏）。
public final class RemotePolicyApplier {

    private let gate: RemotePolicyGate?
    private let onApplied: (RemotePolicy) -> Void

    private let lock = NSLock()
    private var storedPolicy: RemotePolicy?

    /// 本策略禁用了哪些 SDK（用于「策略更新后精确回收」）。
    private var disabledByPolicy: [Int] = []

    public init(
        gate: SdkDisableRegistry? = nil,
        onApplied: @escaping (RemotePolicy) -> Void = { _ in }
    ) {
        self.gate = gate
        self.onApplied = onApplied
    }

    /// 测试注入点：任意 `RemotePolicyGate`（供单测卡住 `setKillSwitch`）。
    init(
        gateSink: RemotePolicyGate?,
        onApplied: @escaping (RemotePolicy) -> Void = { _ in }
    ) {
        self.gate = gateSink
        self.onApplied = onApplied
    }

    /// 应用一份策略。
    public func apply(_ policy: RemotePolicy) {
        lock.lock()
        let previousDisabled = disabledByPolicy
        storedPolicy = policy
        disabledByPolicy.removeAll()

        // ① 精确回收：上一份策略禁用、这一份没禁用的 → 重新启用。
        var nowDisabled: [Int] = []
        for ov in policy.overrides where ov.enabled == false {
            if !nowDisabled.contains(ov.sdkId) {
                nowDisabled.append(ov.sdkId)
            }
        }
        for sdkId in previousDisabled where !nowDisabled.contains(sdkId) {
            gate?.enable(sdkId)
        }

        // ② 落闸。
        for sdkId in nowDisabled {
            gate?.disable(sdkId, reason: RoReason.disabled.rawValue)
        }
        disabledByPolicy.append(contentsOf: nowDisabled)

        // ③ 全局急停：与 ①② 同一临界区（不留 unlock 之后才 setKillSwitch 的窗口）。
        gate?.setKillSwitch(policy.killSwitch)
        lock.unlock()

        onApplied(policy)
    }

    /// 当前生效的策略。
    public func currentPolicy() -> RemotePolicy? {
        lock.lock()
        defer { lock.unlock() }
        return storedPolicy
    }

    /// 当前生效的覆盖表。
    public func currentOverrides() -> [RemoteOverride] {
        currentPolicy()?.overrides ?? []
    }

    /// 用当前覆盖表生成新计划（宿主重装计划时调用）。
    public func overlay(_ plan: RoPlan) -> RoPlan {
        RemotePlanOverlay.apply(plan, overrides: currentOverrides())
    }
}
