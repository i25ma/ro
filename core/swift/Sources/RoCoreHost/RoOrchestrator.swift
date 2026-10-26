import Foundation
import RoAdapter
import RoCore
import RoTelemetry

/// RO 宿主执行层的 **公开 API** —— 游戏（Unity / Cocos 的 iOS 壳层）调用的就是它。
///
/// ## 它负责什么（core-abi.md §5.2）
///
/// | 宿主动作 | 时机 | 本实现的落点 |
/// |---|---|---|
/// | 把 `bit(event)` 置入 `state.triggered_mask` | **调用 Core 之前** | `handle(event:)` 的第一件事 |
/// | 收到 `ACTION_SKIP_SDK` 后置入 `state.skipped_mask` | 收到动作之后 | `handle(event:)` |
/// | 收到 `ACTION_INIT_SDK` 后置入 `state.executed_mask` | 收到动作之后 | `handle(event:)` |
///
/// > **trigger 是闩锁**：一旦到达就永久置位，此后每次事件都重新评估
/// > （core-abi.md §5.0）。「首帧后 + 登录后才初始化」这个主用例就靠它成立。
///
/// ## fail-safe 降级
///
/// 计划加载失败（版本不匹配 / 校验不过 / 文件损坏）→ `plan == nil` →
/// Core 返回 **空动作集** → 游戏走 **「全部手动初始化」** 的老路径。
/// **绝不崩溃，绝不部分加载**（`spec/plan-layout.md` §2.1）。
public final class RoOrchestrator {

    private let lock = NSLock()

    /// 当前计划；`nil` = 降级为「全部手动初始化」。
    private var plan: RoPlan?

    /// 与 `plan.entries` 同序的 `adapter_id`。
    private var adapterIds: [UInt32]

    /// 运行期状态（**宿主持有**，Core 只读）。
    private var state = RoState()

    private let executor: HostExecutor
    private let budget: BudgetExecutor
    private let telemetry: RoTelemetry?
    private let clock: RoClock

    /// 计划加载失败的原因（`nil` = 加载成功）。
    public private(set) var loadError: Error?

    /// 本会话成功初始化的 SDK 数量。
    private var initializedCount: UInt32 = 0

    /// 本会话累计 init 耗时（毫秒）。
    private var totalInitMs: UInt64 = 0

    public init(
        plan: RoPlan?,
        adapterIds: [UInt32] = [],
        executor: HostExecutor,
        budget: BudgetExecutor,
        telemetry: RoTelemetry? = nil,
        clock: RoClock,
        loadError: Error? = nil
    ) {
        self.plan = plan
        self.adapterIds = adapterIds
        self.executor = executor
        self.budget = budget
        self.telemetry = telemetry
        self.clock = clock
        self.loadError = loadError
    }

    // MARK: - 装配（含 fail-safe 降级）

    /// 从 `plan.bin` 装配一个编排器。
    ///
    /// 加载失败 **不会** 抛错：编排器会以 `plan == nil` 建起来，
    /// 游戏侧据此走 **「全部手动初始化」** 的老路径。
    public static func load(
        planURL: URL,
        registry: RoAdapterFactory,
        scheduler: RoScheduler,
        telemetry: RoTelemetry? = nil,
        clock: RoClock,
        healthStore: HealthStateStore? = nil,
        failureThreshold: Int = HealthGuard.defaultFailureThreshold
    ) -> RoOrchestrator {
        let healthGuard = HealthGuard(failureThreshold: failureThreshold, store: healthStore)

        do {
            let loaded = try PlanLoader.load(contentsOf: planURL)
            let budget = BudgetExecutor(budgetMs: loaded.plan.initBudgetMs)
            let executor = HostExecutor(
                registry: registry,
                scheduler: scheduler,
                healthGuard: healthGuard,
                budget: budget,
                telemetry: telemetry,
                clock: clock
            )
            return RoOrchestrator(
                plan: loaded.plan,
                adapterIds: loaded.adapterIds,
                executor: executor,
                budget: budget,
                telemetry: telemetry,
                clock: clock
            )
        } catch {
            // fail-safe 降级：整个 plan 被拒绝 → 全部手动初始化。
            let budget = BudgetExecutor(budgetMs: BudgetExecutor.unlimited)
            let executor = HostExecutor(
                registry: registry,
                scheduler: scheduler,
                healthGuard: healthGuard,
                budget: budget,
                telemetry: telemetry,
                clock: clock
            )
            return RoOrchestrator(
                plan: nil,
                adapterIds: [],
                executor: executor,
                budget: budget,
                telemetry: telemetry,
                clock: clock,
                loadError: error
            )
        }
    }

    /// 从内存里的 `plan.bin` 字节装配（测试与「包内资源」场景）。
    public static func load(
        planData: Data,
        registry: RoAdapterFactory,
        scheduler: RoScheduler,
        telemetry: RoTelemetry? = nil,
        clock: RoClock,
        healthStore: HealthStateStore? = nil,
        failureThreshold: Int = HealthGuard.defaultFailureThreshold
    ) -> RoOrchestrator {
        let healthGuard = HealthGuard(failureThreshold: failureThreshold, store: healthStore)
        do {
            let loaded = try PlanLoader.load(data: planData)
            let budget = BudgetExecutor(budgetMs: loaded.plan.initBudgetMs)
            let executor = HostExecutor(
                registry: registry,
                scheduler: scheduler,
                healthGuard: healthGuard,
                budget: budget,
                telemetry: telemetry,
                clock: clock
            )
            return RoOrchestrator(
                plan: loaded.plan,
                adapterIds: loaded.adapterIds,
                executor: executor,
                budget: budget,
                telemetry: telemetry,
                clock: clock
            )
        } catch {
            let budget = BudgetExecutor(budgetMs: BudgetExecutor.unlimited)
            let executor = HostExecutor(
                registry: registry,
                scheduler: scheduler,
                healthGuard: healthGuard,
                budget: budget,
                telemetry: telemetry,
                clock: clock
            )
            return RoOrchestrator(
                plan: nil,
                adapterIds: [],
                executor: executor,
                budget: budget,
                telemetry: telemetry,
                clock: clock,
                loadError: error
            )
        }
    }

    // MARK: - 公开事件 API

    /// 同意状态变化。
    ///
    /// 宿主的职责：先把新的同意状态 **写进 `state`**，再调 Core
    /// （事件的语义就是「`state.consent_state` 已更新」，core-abi §4.1）。
    ///
    /// ## 门闩回升（core-abi.md §5.2.1 / spec/gate-semantics.md §6）
    ///
    /// 同意状态从「不可初始化」（unknown / denied）迁移到 `granted` 时，
    /// **必须清空整个 `state.skippedMask`**。
    ///
    /// 不清空的后果：`skippedMask` 是幂等的（core-abi.md §5.1 第 b2 步），
    /// 「用户先拒绝 → 后同意」的那个 SDK 在本会话内**永远不会被初始化**——
    /// 「用户在设置里改选后热生效（无需重启）」这条验收标准直接落空。
    ///
    /// 为什么清空**整个**掩码：掩码里只可能有「同意门闩直接跳过」（reason 1/2）
    /// 和「连带跳过」（reason 7）两类位，两者都因同意回升而失效；
    /// `enabled: false` 的 SDK 根本不产生 skip 动作，不会在掩码里留下位。
    /// 详见 core-abi.md §5.2.1。
    ///
    /// `executedMask` **不受影响**——已初始化过的 SDK 仍不会二次初始化。
    public func onConsentChanged(state: RoConsentState) {
        let source = consentSourceName()
        lock.lock()
        let wasBlocked = self.state.consentState != RoConsentState.granted.rawValue
        self.state.consentState = state.rawValue
        if wasBlocked && state == RoConsentState.granted {
            // 门闩回升：清空整个 skipped_mask（core-abi.md §5.2.1）。
            self.state.skippedMask = 0
        }
        lock.unlock()
        telemetry?.emitConsentState(
            state: consentStateName(state),
            source: source,
            reason: nil
        )
        handle(event: .consentChanged)
    }

    /// 登录态变化。
    ///
    /// 宿主的职责：先把新的登录状态 **写进 `state`**，再调 Core。
    public func onLoginChanged(state: RoLoginState) {
        lock.lock()
        self.state.loginState = state.rawValue
        lock.unlock()
        handle(event: .loginChanged)
    }

    /// 首帧渲染完成。
    public func onFirstFrame() {
        handle(event: .firstFrame)
    }

    /// 主机空闲。
    public func onIdle() {
        handle(event: .idle)
    }

    /// 业务手动触发。
    public func onManual() {
        handle(event: .manual)
    }

    /// 注入实验变体提供器（spec §8.2）。
    ///
    /// - 回调 **只读、可选、惰性调用**；
    /// - 未设置或返回 `nil` → **不** 上报 `variant_id`；
    /// - RO **不做分桶**，也 **不缓存** 分桶结果。
    public func setVariantProvider(_ provider: @escaping () -> String?) {
        telemetry?.setVariantProvider(provider)
    }

    /// 当前运行期状态的快照（宿主自己也会持有这份状态）。
    public func snapshot() -> RoState {
        lock.lock()
        defer { lock.unlock() }
        return state
    }

    /// 会话结束：上报 `ro.session.end` 并把 P2 事件冲掉。
    public func endSession() {
        lock.lock()
        let total = totalInitMs
        let count = initializedCount
        let deferred = deferredCountLocked()
        lock.unlock()

        telemetry?.endSession(
            totalInitMs: UInt32(min(total, UInt64(UInt32.max))),
            sdkCount: count,
            deferredCount: deferred,
            partial: false
        )
    }

    // MARK: - 内部

    /// 处理一个事件：置位 trigger → 调 Core → 更新掩码 → 执行动作。
    private func handle(event: RoEvent) {
        lock.lock()
        // ① 宿主职责：把 bit(event) 置入 triggered_mask（**在调用 Core 之前**，core-abi §5.2）。
        state.triggeredMask |= RoCore.triggerBit(event.rawValue)
        let currentState = state
        let currentPlan = plan
        let currentAdapterIds = adapterIds
        lock.unlock()

        // ② 调 Core（纯函数）。Core 不修改 state（struct 值语义）。
        var actions: [RoAction] = []
        let ok = RoCore.onEvent(
            plan: currentPlan,
            event: event,
            nowMs: clock.monotonicMs,
            state: currentState,
            into: &actions
        )
        // 非法输入（无计划 / 计划非法）→ 空动作集，**不崩溃**。
        guard ok, !actions.isEmpty else { return }

        // ③ 收到动作之后：更新掩码（core-abi §5.2）。
        lock.lock()
        for action in actions {
            let bit = UInt64(RoCore.maskBit(action.sdkId))
            if action.isSkip {
                state.skippedMask |= bit
            } else if action.isInit {
                state.executedMask |= bit
            }
        }
        lock.unlock()

        // ④ 执行（在锁外：执行会切线程，不能占着锁）。
        let outcomes = executor.execute(
            actions,
            entries: currentPlan?.entries ?? [],
            adapterIds: currentAdapterIds
        )

        lock.lock()
        for outcome in outcomes {
            if outcome.result == "ok" {
                initializedCount &+= 1
            }
            totalInitMs &+= UInt64(outcome.durationMs)
        }
        lock.unlock()
    }

    /// 仍然处于 pending（既没 init 也没 skip）的 SDK 数量。
    private func deferredCountLocked() -> UInt32 {
        guard let plan = plan else { return 0 }
        var count: UInt32 = 0
        for entry in plan.entries {
            let bit = UInt64(RoCore.maskBit(entry.sdkId))
            if state.executedMask & bit == 0 && state.skippedMask & bit == 0 {
                count &+= 1
            }
        }
        return count
    }

    private func consentStateName(_ state: RoConsentState) -> String {
        switch state {
        case .unknown: return "unknown"
        case .granted: return "granted"
        case .denied: return "denied"
        }
    }

    /// 同意来源（`att` / `cmp` / `manual`），取自计划的 `consent_mode`。
    private func consentSourceName() -> String {
        lock.lock()
        let mode = plan?.consentMode
        lock.unlock()
        switch mode {
        case .some(RoConsentMode.cmp.rawValue): return "cmp"
        case .some(RoConsentMode.manual.rawValue): return "manual"
        default: return "att"
        }
    }
}
