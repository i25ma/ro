import Foundation
import RoCoreKit

/// **策略应用器** —— 把一份策略落到运行期。
///
/// | 字段 | 落地方式 | 生效时机 |
/// |---|---|---|
/// | `enabled = 0` | 写进 `SdkDisableRegistry` | **立即**（≤1 个轮询周期） |
/// | `kill_switch = true` | 写进 `SdkDisableRegistry` | **立即** |
/// | `trigger` / `priority` / `condition_timeout_ms` | 存起来，由宿主用 `RemotePlanOverlay` 装进新计划 | 宿主重装计划时 |
///
/// - Parameters:
///   - gate: 禁用登记表（远程策略独占）。
///   - onApplied: 策略生效后的回调（宿主在这里重装计划 / 通知游戏）。
public final class RemotePolicyApplier {

    private let gate: SdkDisableRegistry?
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
        lock.unlock()

        // ③ 全局急停。
        gate?.setKillSwitch(policy.killSwitch)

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
