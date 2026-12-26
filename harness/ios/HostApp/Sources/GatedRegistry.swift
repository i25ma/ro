import Foundation
import RoAdapterKit
import RoGovern

/// 把「禁用闸门」挡在适配器创建这一步。
///
/// ## 为什么需要它（这是一个**已知的接线缺口**）
///
/// `RoOrchestrator` / `HostExecutor` 目前**没有**接收 `SdkDisableGate` 的入口 ——
/// 它们只有「同意门闩」（`spec/gate-semantics.md`），没有「远程禁用 / kill-switch」那一层。
/// 所以 Swift 宿主侧要落 T4.5，只能在 `RoAdapterFactory` 这一步自己挡：
/// 闸门说禁用 → 返回 `nil` → `HostExecutor` 记 `adapter_not_found`，**适配器不会被创建，
/// 也就没有任何初始化**（`HostExecutor.swift` ③ 的分支）。
///
/// 语义与 `SdkDisableRegistry.isDisabled(sdkId:)` 一致：`killSwitch` 打开时全部禁用。
final class GatedAdapterFactory: RoAdapterFactory {

    private let inner: RoAdapterFactory
    private let gate: SdkDisableRegistry

    init(inner: RoAdapterFactory, gate: SdkDisableRegistry) {
        self.inner = inner
        self.gate = gate
    }

    func create(adapterId: Int) -> RoAdapter? {
        guard let adapter = inner.create(adapterId: adapterId) else { return nil }
        if gate.isDisabled(sdkId: adapter.sdkId) {
            TraceLog.record("gate_blocked", "adapter=\(adapterId) sdk=\(adapter.sdkId)")
            return nil
        }
        return adapter
    }

    func create(sdkId: Int, adapterId: Int) -> RoAdapter? {
        if gate.isDisabled(sdkId: sdkId) {
            TraceLog.record("gate_blocked", "sdk=\(sdkId) adapter=\(adapterId)")
            return nil
        }
        return inner.create(sdkId: sdkId, adapterId: adapterId)
    }
}
