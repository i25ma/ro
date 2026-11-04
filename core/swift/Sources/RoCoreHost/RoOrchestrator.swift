import Foundation
import RoAdapterKit
import RoCoreKit
import RoTelemetryKit

/// RO 宿主执行层的 **公开 API** —— 游戏（Unity / Cocos 的 iOS 壳层）调用的就是它。
///
/// ## 它负责什么（core-abi.md §5.2）
///
/// | 宿主动作 | 时机 | 本实现的落点 |
/// |---|---|---|
/// | 把 `bit(event)` 置入 `state.triggered_mask` | **调用 Core 之前** | `handle(event:)` 的第一件事 |
/// | 收到 `ACTION_SKIP_SDK` 后置入 `state.skipped_mask` | 收到动作之后 | `handle(event:)` |
/// | 收到 `ACTION_INIT_SDK` 后置入 `state.executed_mask` | 收到动作之后 | `handle(event:)` |
/// | 宿主**否决**了 `ACTION_INIT_SDK`（适配器**根本没被调用**）→ 把那一位**从 `executed_mask` 撤回**、改记 `state.skipped_mask` | 执行之后 | `handle(event:)` 的第 ⑤ 步（**§5.2.2**） |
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

    /// 宿主级同意**业务态**（`RoHostConsentState`）——Core 侧测不出「撤回」，
    /// 那是宿主的账（`spec/gate-semantics.md` §7）。
    ///
    /// 它决定两件事：遥测 `state` 字段报什么、skip 事件的 `consent_state` 报什么。
    private var consentBusiness: RoHostConsentState = .unknown

    /// 「等待同意表态」的计时器（`spec/gate-semantics.md` §5.5）。
    ///
    /// 超时上限来自计划的 `consent.timeoutMs`；`0` = **不计时**。
    private let consentWait: RoConsentWait

    /// 计划里是否存在**启用的**、声明了 `requires: [consent]` 的 SDK。
    ///
    /// 没有它就**不值得等**：没有 SDK 需要同意 → 同意来不来都无所谓 → 不计时。
    /// `enabled = false` 的 SDK 根本不进编排（core-abi.md §5.1 的 a 步），同样不值得等。
    private let hasConsentGatedSdk: Bool

    private let executor: HostExecutor
    private let budget: BudgetExecutor
    private let telemetry: RoTelemetry?
    private let clock: RoClock

    /// 计划加载失败的原因（`nil` = 加载成功）。
    public private(set) var loadError: Error?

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
        self.consentWait = RoConsentWait(timeoutMs: Int(plan?.consentTimeoutMs ?? 0))
        self.hasConsentGatedSdk = plan?.entries.contains { $0.requiresConsent != 0 && $0.isEnabled } ?? false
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
    /// 为什么清空**整个**掩码：掩码里可能有「同意门闩直接跳过」（reason 1/2）、
    /// 「连带跳过」（reason 7）与「宿主否决」（§5.2.2：预算耗尽 / 熔断打开 /
    /// 适配器未注册）几类位。前两类因同意回升而失效；第三类多半**不变**
    /// （预算与熔断状态不会因为用户改了同意而恢复），但清掉它也**无害**——
    /// 宿主会**再否决一次**，结果与原来一样；
    /// `enabled: false` 的 SDK 根本不产生 skip 动作，不会在掩码里留下位。
    /// 详见 core-abi.md §5.2.1。
    ///
    /// `executedMask` **不受影响**——已初始化过的 SDK 仍不会二次初始化。
    public func onConsentChanged(state: RoConsentState) {
        let source = consentSourceName()
        lock.lock()
        let wasBlocked = self.state.consentState != RoConsentState.granted.rawValue
        self.state.consentState = state.rawValue
        consentBusiness = RoHostConsentState.fromCoreValue(state.rawValue)
        // 同意已经有答案 → 等待结束（§5.5）：此后不再计时，也不会再报「超时」。
        // ⚠️ 报 `unknown` **不算**答案 —— 那正是「还在等」的意思。
        if consentBusiness != .unknown {
            consentWait.settle()
        }
        if wasBlocked && state == RoConsentState.granted {
            // 门闩回升：清空整个 skipped_mask（core-abi.md §5.2.1）。
            self.state.skippedMask = 0
        }
        lock.unlock()
        telemetry?.emitConsentState(
            state: consentBusiness.telemetryName,
            source: source,
            reason: nil
        )
        handle(event: .consentChanged)
    }

    /// **用户撤回同意**（`spec/gate-semantics.md` §2.1 的 revoked · §5.4 · 不变量 G-7 / G-8）。
    ///
    /// ## 它与「拒绝」差在哪
    /// ---------------------
    /// | | 拒绝（denied） | **撤回（revoked）** |
    /// |---|---|---|
    /// | Core 输入 | `denied(2)` | `denied(2)`（**同义**，§2.3） |
    /// | Core 动作 | skip，reason 1 | skip，reason 1（**一样**） |
    /// | 遥测 `state` | `denied` | **`revoked`**（G-7） |
    /// | 已初始化的 SDK | 没什么可停的（本来就没初始化） | **要停**（G-8：收到 `onConsentDenied()`） |
    /// | 门闩回升 | 有（之后同意 → 清 `skippedMask`） | **没有**（撤回不是同意） |
    ///
    /// ## 动作顺序（为什么是这个顺序）
    /// --------------------------------
    /// 1. 先把业务态记成 `revoked`、Core 值置 `denied(2)`；
    /// 2. 再上报遥测 `ro.consent.state`（`state=revoked`）；
    /// 3. 再**停用已初始化的 SDK**（G-8）；
    /// 4. 最后才派发 `consentChanged` → Core 重新评估 → 未初始化的 SDK 被 skip，
    ///    这些 skip 事件的 `consent_state` 字段带 **`revoked`**。
    ///
    /// 顺序反了会怎样：先派发再记业务态 → skip 事件会带成 `denied`（G-7 的后半段落空），
    /// 而且「已初始化」这件事还没发生 → G-8 的通知也发不出去。
    public func onConsentRevoked() {
        let source = consentSourceName()
        lock.lock()
        consentBusiness = .revoked
        state.consentState = RoHostConsentState.revoked.coreValue
        lock.unlock()
        // 撤回也是答案 → 等待结束（§5.5）。
        consentWait.settle()
        telemetry?.emitConsentState(
            state: RoHostConsentState.revoked.telemetryName,
            source: source,
            reason: nil
        )
        // G-8：撤回 → **停用已初始化的 SDK**（适配器只做转发，见 §5.4 第 3 条）。
        executor.notifyConsentDenied()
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

    /// **推进同意等待计时**（`spec/gate-semantics.md` §5.5）。
    ///
    /// ## 为什么需要宿主来调
    ///
    /// Core 不读时钟（core-abi.md §1），而「宿主从什么时候开始等同意」只有宿主知道
    /// → 超时只能由宿主发现。
    ///
    /// **不调用也能工作**：每次派发事件（首帧 / 空闲 / 手动 / 同意变化）都会顺带检查一次。
    /// 但宿主若在等待期间**不再派发任何事件**，就永远发现不了超时 →
    /// 想及时上报，就得定期调它（与 `RoLoginCoordinator.tick()` 同一个道理）。
    public func tick() {
        consentWaitTick()
    }

    /// 当前运行期状态的快照（宿主自己也会持有这份状态）。
    public func snapshot() -> RoState {
        lock.lock()
        defer { lock.unlock() }
        return state
    }

    // MARK: - 会话生命周期

    /// **会话开始** —— 宿主门面的会话生命周期入口（遥测规范 §3.2.1）。
    ///
    /// 宿主在**注入会话上下文之后**调用一次即可。
    ///
    /// **不调用也可以**：遥测子系统会在「本会话第一条其它事件产生前」**自动补发**
    /// `ro.session.start`（规范 §3.2.1）—— 两条路径**只会产生一条**。
    /// 显式调用的价值是：宿主能**当场知道会话声明有没有产出成功**
    /// （没注入会话上下文时它产不出来 —— `platform` / `app_version` 是必填），
    /// 于是「宿主漏配了会话上下文」这件事**当场暴露**，而不是等到服务端说数据不对。
    ///
    /// - Returns: 是否真的产出了 `ro.session.start`。
    @discardableResult
    public func beginSession() -> Bool {
        telemetry?.emitSessionStart() ?? false
    }

    /// **会话结束** —— 宿主门面的会话生命周期入口（遥测规范 §3.2.2）。
    ///
    /// **顺序不能反**（由遥测子系统内部保证，见 `RoTelemetry.endSession`）：
    /// ① 先把本次会话的其它事件发出去（`flush(force: true)`）；
    /// ② 再判 `partial` —— 「有事件未能补报」这个结论**只有在试发之后**才知道；
    /// ③ 最后发 `ro.session.end`；
    /// ④ 再把它送出去。
    ///
    /// > `partial` **由遥测子系统自己判**（`isSessionDataIncomplete()`）——
    /// > 宿主**不得**自己传：它判不出来（顺序 ② 在试发之后）。
    ///
    /// - Returns: 是否真的产出了 `ro.session.end`。
    @discardableResult
    public func endSession() -> Bool {
        guard let telemetry = telemetry else { return false }
        return telemetry.endSession(
            totalInitMs: UInt32(min(executor.totalInitMs, UInt64(UInt32.max))),
            sdkCount: executor.succeededInitCount,
            deferredCount: pendingSdkCount()
        )
    }

    // MARK: - 内部

    /// 同意等待的计时推进（`spec/gate-semantics.md` §5.5）。
    ///
    /// - **什么时候开始等**：第一次派发事件时，且计划里真的有**启用的**
    ///   `requires: [consent]` 的 SDK，且同意态仍是 `unknown`。
    ///   同意早就有了答案 → 没有「等」这回事 → 不计时、不报超时。
    /// - **超时了怎么办**：上报**一条** `ro.consent.state`
    ///   （`state=unknown` / `source=<att|cmp|manual>` / `reason=consent_unknown`）。
    ///   **不改** Core 的同意值、**不碰** `skippedMask`、**不**重新派发 ——
    ///   超时前后的 Core 判定输入完全一样（理由见 `RoConsentWait`）。
    private func consentWaitTick() {
        guard consentWait.timeoutMs > 0 else { return }
        guard currentConsentBusinessName() == RoHostConsentState.unknown.telemetryName else { return }
        let now = monotonicNowMs()
        if !consentWait.isWaiting {
            guard hasConsentGatedSdk else { return }
            consentWait.begin(nowMs: now)
            return
        }
        if consentWait.poll(nowMs: now) {
            telemetry?.emitConsentState(
                state: RoHostConsentState.unknown.telemetryName,
                source: consentSourceName(),
                reason: "consent_unknown"
            )
        }
    }

    /// 单调时钟（毫秒），带溢出保护。
    private func monotonicNowMs() -> Int64 {
        let raw = clock.monotonicMs
        return raw <= UInt64(Int64.max) ? Int64(raw) : Int64.max
    }

    /// 处理一个事件：置位 trigger → 调 Core → 更新掩码 → 执行动作。
    private func handle(event: RoEvent) {
        // 同意等待的计时（§5.5）：每次派发都顺带检查一次超时。
        consentWaitTick()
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
        //
        // > init 的**记账**（`total_init_ms` / `sdk_count`）在 `HostExecutor` 里，
        // > 与上报出去的 `duration_ms` **同一个数** —— 宿主不另算一份
        // > （两个真源迟早漂移，见遥测规范 §3.2.3）。
        //
        // > `consentState` 传的是**宿主级业务态**（`granted` / `denied` / `revoked` /
        // > `unknown`）—— Core 的三值测不出「撤回」，而 skip 事件必须报得出
        // > （`spec/gate-semantics.md` §4 的表：revoked → `consent_state=revoked`）。
        let outcomes = executor.execute(
            actions,
            entries: currentPlan?.entries ?? [],
            adapterIds: currentAdapterIds,
            consentState: currentConsentBusinessName()
        )

        // ⑤ 宿主否决了这次初始化（适配器**根本没被调用**）→ 把那一位
        //    **从 `executed_mask` 撤回**，改记 `skipped_mask`（core-abi §5.2.2）。
        //
        // > 为什么必须**撤回**：`executed_mask` 的语义是「已执行过」（幂等去重）。
        // > 留着它 → Core 第 d 步把「被依赖方已就绪」当成事实 → **依赖方照常初始化**，
        // > 而被依赖方其实压根没起来（冻结向量 `v035_budget_exhausted_by_host`
        // > 写的就是另一条：宿主标记 skipped → 依赖方被 `depend_blocked(7)` 连带跳过）。
        //
        // > **撤回之后不会被再初始化一次**：这一位落进 `skipped_mask`，
        // > 而 Core 第 b2 步对 `skipped_mask` 同样幂等。
        //
        // ⚠️ 只处理 **init** 动作：Core 产出的 skip 动作本来就没进过 `executed_mask`。
        let vetoed = Set(outcomes.filter { !$0.adapterInvoked }.map { $0.sdkId })
        if !vetoed.isEmpty {
            lock.lock()
            for action in actions where action.isInit && vetoed.contains(action.sdkId) {
                let bit = UInt64(RoCore.maskBit(action.sdkId))
                state.executedMask &= ~bit
                state.skippedMask |= bit
            }
            lock.unlock()
        }
    }

    /// 本次会话结束时**从未被调度**的 enabled SDK 数量（规范 §3.2.3 的 `deferred_count`）。
    ///
    /// **被跳过的不算**：跳过是**已决策**（同意被拒 / 连带 / 熔断），
    /// 有 `ro.sdk.init.skipped` 事件可查；
    /// `deferred` 说的是「**本会话没轮到**」—— 这才是客户想知道「还有多少没跑起来」的答案。
    ///
    /// `enabled = false` 的 SDK **不算**：它压根没进编排。
    private func pendingSdkCount() -> UInt32 {
        lock.lock()
        defer { lock.unlock() }
        guard let plan = plan else { return 0 }
        var count: UInt32 = 0
        for entry in plan.entries {
            guard entry.isEnabled else { continue }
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

    /// 宿主级同意**业务态**的**当前值**（读锁保护）。
    ///
    /// ⚠️ 为什么单独取快照：skip 事件要在**锁外**上报（上报会走传输层），
    ///    而业务态会被 `onConsentChanged` / `onConsentRevoked` 改。
    private func currentConsentBusinessName() -> String {
        lock.lock()
        defer { lock.unlock() }
        return consentBusiness.telemetryName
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
