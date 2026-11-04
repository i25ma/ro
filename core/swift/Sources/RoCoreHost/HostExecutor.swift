import Dispatch
import Foundation
import RoAdapterKit
import RoCoreKit
import RoTelemetryKit

/// 宿主执行层：把 Core 的动作 **真正执行掉**（`spec/adapter-interface.md` §4）。
///
/// ## 宿主必须保证的三件事（spec §4.1）
///
/// | 事项 | 本实现的落点 |
/// |---|---|
/// | **异常必须被捕获** | `executeInit` 全程 `try/catch`，一个 SDK 崩了不会带崩游戏 |
/// | **必须设置超时并可中断** | `DispatchSemaphore.wait(timeout:)` |
/// | **主线程切换由宿主做** | `RoScheduler.runOnMain` / `runOnWorker` |
///
/// > **关于「可中断」**：Swift 无法安全地强杀一段正在跑的第三方代码，
/// > 因此超时只表示 **RO 不再等它**——适配器的工作仍可能在后台跑完。
/// > 这与 Kotlin 端（无法安全 interrupt 阻塞调用）是同一口径。
///
/// > **熔断与预算属于宿主**（core-abi.md §5.4）：Core 永远不产出
/// > `circuit_open(5)` / `budget(4)`，它们由这里产出。
public final class HostExecutor {

    /// 没有配置单次超时、且没有预算时的兜底超时（毫秒）。
    public static let defaultTimeoutMs: UInt32 = 30_000

    /// 一次 init 的结果。
    public struct Outcome: Equatable {
        /// 目标 SDK。
        public let sdkId: UInt32
        /// 结果：`ok` / `timeout` / `exception` / `adapter_not_found` /
        /// `circuit_open` / `budget`。
        public let result: String
        /// 实测耗时（毫秒）。
        public let durationMs: UInt32
        /// 补充说明（进遥测的 `result_detail`）。
        public let detail: String?
        /// 适配器的 `initialize` **有没有被真的调用**。
        ///
        /// 宿主回写位图的**唯一判据**（`core-abi.md` §5.2.2）：
        /// - `false`（宿主在动手之前就否决了：熔断 / 预算 / 适配器未注册 / 计划里没这条）
        ///   → 这一位要**从 `executed_mask` 撤回**并改记 `skipped_mask`；
        /// - `true`（调用过了，哪怕超时或抛异常）
        ///   → 保持 `executed_mask`（初始化机会已经用掉，不许再试第二次）。
        ///
        /// 三端必须**逐条对齐**（Kotlin `HostExecutor.InitOutcome.adapterInvoked` /
        /// TS `RoOrchestrator.executeInit` 的返回值）。
        public let adapterInvoked: Bool

        public init(
            sdkId: UInt32,
            result: String,
            durationMs: UInt32 = 0,
            detail: String? = nil,
            adapterInvoked: Bool
        ) {
            self.sdkId = sdkId
            self.result = result
            self.durationMs = durationMs
            self.detail = detail
            self.adapterInvoked = adapterInvoked
        }
    }

    private let registry: RoAdapterFactory
    private let scheduler: RoScheduler
    private let healthGuard: HealthGuard
    private let budget: BudgetExecutor
    private let telemetry: RoTelemetry?
    private let clock: RoClock

    /// 记账用的锁（`execute` 可能从不同线程进来）。
    private let counterLock = NSLock()

    /// **已成功初始化**的适配器实例（`sdk_id` → 实例）。
    ///
    /// 存在的唯一理由：**撤回同意**时要通知它们停用
    /// （`spec/gate-semantics.md` §5.4 · 不变量 G-8）。
    /// 注册表的 `create()` **每次都返回新实例** → 不留住就找不到「那一个」。
    private var initializedAdapters: [UInt32: RoAdapter] = [:]

    /// 访问 `initializedAdapters` 的锁（通知可能来自任意线程：
    /// 游戏在主线程回调同意变化，而 init 在工作线程上跑）。
    private let adaptersLock = NSLock()

    /// 累计 init 耗时（毫秒）。
    private var totalInitMsValue: UInt64 = 0

    /// 成功初始化的 SDK 数量。
    private var succeededInitCountValue: UInt32 = 0

    /// 本次会话累计初始化耗时（毫秒）—— 遥测规范 §3.2.3 的 `total_init_ms`。
    ///
    /// **口径**：≡ Σ 同会话全部 `ro.sdk.init.end.duration_ms`（**含**失败与超时）。
    /// 所以它**必须**与上报出去的 `duration_ms` 用**同一个数** ——
    /// 这里是唯一的记账点，**不在别处重算**（否则就出现了两个真源，迟早漂移）。
    public var totalInitMs: UInt64 {
        counterLock.lock()
        defer { counterLock.unlock() }
        return totalInitMsValue
    }

    /// 本次会话**成功**初始化的 SDK 数量 —— 遥测规范 §3.2.3 的 `sdk_count`。
    ///
    /// **口径**：`ro.sdk.init.end` 且 `result = ok` 的 SDK 个数。
    public var succeededInitCount: UInt32 {
        counterLock.lock()
        defer { counterLock.unlock() }
        return succeededInitCountValue
    }

    public init(
        registry: RoAdapterFactory,
        scheduler: RoScheduler,
        healthGuard: HealthGuard,
        budget: BudgetExecutor,
        telemetry: RoTelemetry? = nil,
        clock: RoClock
    ) {
        self.registry = registry
        self.scheduler = scheduler
        self.healthGuard = healthGuard
        self.budget = budget
        self.telemetry = telemetry
        self.clock = clock
    }

    /// 执行一批动作。
    ///
    /// - Parameters:
    ///   - actions: Core 产出的动作序列（顺序 = entries 顺序）。
    ///   - entries: 计划里的条目（用来查 timeout / priority / trigger）。
    ///   - adapterIds: 与 `entries` **同序** 的 `adapter_id`。
    ///   - consentState: 宿主级同意**业务态**（`granted` / `denied` / `revoked` / `unknown`），
    ///     进 `ro.sdk.init.skipped` 的 `consent_state` 字段。
    ///     Core 的三值测不出「撤回」，所以这里传的是**业务态字符串**。
    /// - Returns: 每个动作的执行结果。
    @discardableResult
    public func execute(
        _ actions: [RoAction],
        entries: [RoSdkEntry],
        adapterIds: [UInt32] = [],
        consentState: String? = nil
    ) -> [Outcome] {
        var outcomes: [Outcome] = []
        outcomes.reserveCapacity(actions.count)

        for action in actions {
            if action.isSkip {
                // ACTION_SKIP_SDK → 不调用适配器，只上报 ro.sdk.init.skipped(reason)。
                telemetry?.emitSdkInitSkipped(
                    sdkId: action.sdkId,
                    reason: action.reason,
                    consentState: consentState
                )
                outcomes.append(Outcome(sdkId: action.sdkId, result: "skipped", adapterInvoked: false))
                continue
            }
            guard action.isInit else {
                // ACTION_NONE / ACTION_REPORT：Core 不产出（core-abi §5.4），宿主也不执行。
                continue
            }

            // entries 与 adapterIds **同序**（plan.bin 里 adapter_id 是逐条 entry 存的），
            // 所以用下标对齐，而不是再按 sdk_id 搜一遍。
            let index = entries.firstIndex(where: { $0.sdkId == action.sdkId })

            guard let index = index, index < entries.count else {
                telemetry?.emitSdkInitEnd(
                    sdkId: action.sdkId,
                    durationMs: 0,
                    result: "exception",
                    resultDetail: "entry_not_found"
                )
                outcomes.append(
                    Outcome(
                        sdkId: action.sdkId,
                        result: "exception",
                        detail: "entry_not_found",
                        adapterInvoked: false
                    )
                )
                continue
            }

            let entry = entries[index]
            let adapterId: UInt32? = index < adapterIds.count ? adapterIds[index] : nil

            outcomes.append(executeInit(action: action, entry: entry, adapterId: adapterId))
        }

        return outcomes
    }

    // MARK: - 单个 init

    private func executeInit(action: RoAction, entry: RoSdkEntry, adapterId: UInt32?) -> Outcome {
        let sdkId = action.sdkId

        // ① 熔断打开 → 该 SDK 本会话不再初始化（reason = circuit_open）。
        if healthGuard.isCircuitOpen(sdkId: sdkId) {
            telemetry?.emitSdkInitSkipped(
                sdkId: sdkId,
                reason: RoReason.circuitOpen.rawValue,
                consentState: nil
            )
            return Outcome(sdkId: sdkId, result: "circuit_open", adapterInvoked: false)
        }

        // ② 预算耗尽 → 不再初始化（reason = budget）。
        if budget.isExhausted() {
            telemetry?.emitSdkInitSkipped(
                sdkId: sdkId,
                reason: RoReason.budget.rawValue,
                consentState: nil
            )
            telemetry?.emitBudgetExceeded(
                budgetKind: "init_total",
                actual: UInt32(min(budget.consumedMs, UInt64(UInt32.max))),
                limit: budget.limitMs,
                sdkId: sdkId
            )
            return Outcome(sdkId: sdkId, result: "budget", adapterInvoked: false)
        }

        // ③ 找不到适配器 → 上报 exception + adapter_not_found，**不崩溃**
        //    （spec §7）。
        guard let adapterId = adapterId,
              let adapter = registry.create(sdkId: Int(sdkId), adapterId: Int(adapterId)) else {
            telemetry?.emitSdkInitEnd(
                sdkId: sdkId,
                durationMs: 0,
                result: "exception",
                resultDetail: "adapter_not_found"
            )
            // 记账点 **必须** 与上面那次上报 **同分支、同一个耗时**（0ms / 未成功）。
            recordInitResult(elapsedMs: 0, succeeded: false)
            // ⚠️ 本分支也会把熔断打开（§3.17 裁决：没注册适配器也是「这个 SDK 一直起不来」
            //    → 一样记连续失败）→ 同样要在**打开的那一刻**上报 `ro.sdk.circuit.open`。
            onInitFailure(sdkId: sdkId)
            return Outcome(
                sdkId: sdkId,
                result: "exception",
                detail: "adapter_not_found",
                adapterInvoked: false
            )
        }

        // ④ 真正调用适配器。
        let timeoutMs = effectiveTimeout(entry: entry)
        telemetry?.emitSdkInitBegin(
            sdkId: sdkId,
            trigger: entry.trigger,
            priority: entry.priority,
            requiresConsent: entry.requiresConsent != 0
        )

        let startedAt = clock.monotonicMs
        let box = ErrorBox()
        let semaphore = DispatchSemaphore(value: 0)

        let work = {
            do {
                try adapter.initialize(timeoutMs: Int(timeoutMs))
            } catch {
                box.set(error)
            }
            semaphore.signal()
        }

        if adapter.requiresMainThread {
            scheduler.runOnMain(work)
        } else {
            scheduler.runOnWorker(work)
        }

        let waited = semaphore.wait(timeout: .now() + .milliseconds(Int(timeoutMs)))
        let elapsed = elapsedMs(since: startedAt)

        // 无论成败都累加 init 预算（spec §4）。
        budget.consume(UInt64(elapsed))

        if waited == .timedOut {
            telemetry?.emitSdkInitEnd(
                sdkId: sdkId,
                durationMs: UInt32(elapsed),
                result: "timeout",
                resultDetail: nil
            )
            // 记账点 **必须** 与上面那次上报 **同分支、同一个耗时**（超时也算占用冷启动时间）。
            recordInitResult(elapsedMs: elapsed, succeeded: false)
            onInitFailure(sdkId: sdkId)
            return Outcome(sdkId: sdkId, result: "timeout", durationMs: UInt32(elapsed), adapterInvoked: true)
        }

        if let error = box.error {
            let detail = describe(error)
            telemetry?.emitSdkInitEnd(
                sdkId: sdkId,
                durationMs: UInt32(elapsed),
                result: "exception",
                resultDetail: detail
            )
            // 记账点 **必须** 与上面那次上报 **同分支、同一个耗时**。
            recordInitResult(elapsedMs: elapsed, succeeded: false)
            onInitFailure(sdkId: sdkId)
            return Outcome(
                sdkId: sdkId,
                result: "exception",
                durationMs: UInt32(elapsed),
                detail: detail,
                adapterInvoked: true
            )
        }

        healthGuard.recordSuccess(sdkId: sdkId)
        telemetry?.emitSdkInitEnd(
            sdkId: sdkId,
            durationMs: UInt32(elapsed),
            result: "ok",
            resultDetail: nil
        )
        // 记账点 **必须** 与上面那次上报 **同分支、同一个耗时**（只有成功才计入 sdk_count）。
        recordInitResult(elapsedMs: elapsed, succeeded: true)
        // 留住这个适配器实例：**撤回同意时**要通知它停用
        // （`spec/gate-semantics.md` §5.4 · 不变量 G-8）。
        // 注册表每次 `create` 都会给新实例 → 不留住就再也找不到「那一个」了。
        adaptersLock.lock()
        initializedAdapters[sdkId] = adapter
        adaptersLock.unlock()
        return Outcome(sdkId: sdkId, result: "ok", durationMs: UInt32(elapsed), adapterInvoked: true)
    }

    /// 记一次初始化失败，并在**熔断打开的那一刻**上报 `ro.sdk.circuit.open`。
    ///
    /// ⚠️ **上报点是「熔断打开」，不是「失败」** ——
    ///    `spec/core-abi.md` §5.6：「熔断打开时上报 `ro.sdk.circuit.open`
    ///    （P0，立即发送，必填 `sdk_id` / `consecutive_failures` / `fault_domain`）」。
    ///    这条义务**没有限定失败来源** → 适配器抛异常 / init 超时 / 适配器没注册，
    ///    **三条路径任何一条**打开熔断都要报。
    ///    （此前 Swift 端**三条都不报** → iOS 端在熔断打开时**一条遥测都没有**。）
    ///
    /// ⚠️ **为什么 `fault_domain` 这里恒为 `objc`** ——
    ///    遥测规范 §3 的闭集是 `java` / `objc` / `native`：
    ///    `native` 归**崩溃熔断器**（进程直接死那条路），
    ///    `java` / `objc` 才是**可捕获异常**（进程存活）这条路的取值 ——
    ///    而本端是 iOS → `objc`。
    ///
    /// ⚠️ **只有「这一次刚好打开」才报**（`HealthGuard.recordFailure` 的返回值）——
    ///    熔断打开后该 SDK 不再被初始化 → 不会重复报；
    ///    客户手动 `reset()` 之后重新计数、再打开 → 那是**另一次**熔断事件，再报一次。
    private func onInitFailure(sdkId: UInt32) {
        guard healthGuard.recordFailure(sdkId: sdkId) else { return }
        telemetry?.emitCircuitOpen(
            sdkId: sdkId,
            consecutiveFailures: UInt32(healthGuard.consecutiveFailures(sdkId: sdkId)),
            faultDomain: RoTelemetryFaultDomain.objc,
            stackDigest: nil
        )
    }

    /// 撤回同意：通知**已初始化**的适配器停用。
    ///
    /// `spec/gate-semantics.md` §5.4 第 2 步 · 不变量 **G-8**：
    /// 「撤回之后，已初始化的 SDK 收到 `onConsentDenied()`」。
    ///
    /// ## 契约（`RoConsentHook`，**可选扩展**）
    /// -----------------------------------------
    ///   · 适配器**只做转发**，不自行判断同意状态（红线：不能出现第二个门闩）；
    ///   · 没实现该钩子 → **no-op**，仍然合规（很多 SDK 根本没有停用 API）。
    ///
    /// ⚠️ Swift **没有异常**：钩子是非抛出的，所以这里不需要 try/catch
    ///    （Kotlin 端那边要兜 `Throwable` —— 同一件事，两端各自的语言底线）。
    ///
    /// - Returns: 实际收到通知的适配器个数。
    @discardableResult
    public func notifyConsentDenied() -> Int {
        adaptersLock.lock()
        let adapters = Array(initializedAdapters.values)
        adaptersLock.unlock()

        var notified = 0
        for case let adapter as RoConsentHook in adapters {
            adapter.onConsentDenied()
            notified += 1
        }
        return notified
    }

    /// 记一次 init 结果（遥测规范 §3.2.3 的 `total_init_ms` / `sdk_count`）。
    ///
    /// ⚠️ **必须在与 `telemetry?.emitSdkInitEnd(...)` 同一个位置调用**，
    /// 且**用同一个 `elapsedMs`** —— 会话级汇总必须能与逐条 `duration_ms` 对账。
    private func recordInitResult(elapsedMs: UInt64, succeeded: Bool) {
        counterLock.lock()
        totalInitMsValue &+= elapsedMs
        if succeeded { succeededInitCountValue &+= 1 }
        counterLock.unlock()
    }

    /// 单次超时 = min(entry 的超时, 剩余预算)。
    private func effectiveTimeout(entry: RoSdkEntry) -> UInt32 {
        let entryTimeout = entry.timeoutMs > 0 ? entry.timeoutMs : HostExecutor.defaultTimeoutMs
        let remaining = budget.remainingMs
        if remaining == UInt64.max { return entryTimeout }
        let remainingMs = UInt32(min(remaining, UInt64(UInt32.max)))
        return min(entryTimeout, remainingMs)
    }

    private func elapsedMs(since start: UInt64) -> UInt64 {
        let now = clock.monotonicMs
        return now >= start ? now - start : 0
    }

    /// 异常的简短说明（截断到 128 字符——`result_detail` 是 string(128)）。
    private func describe(_ error: Error) -> String {
        let text: String
        if let adapterError = error as? RoAdapterError {
            text = adapterError.message
        } else {
            text = String(describing: error)
        }
        if text.count <= 128 { return text }
        return String(text.prefix(128))
    }

    /// 线程安全的错误容器（适配器在工作线程上跑）。
    private final class ErrorBox {
        private let lock = NSLock()
        private var stored: Error?

        func set(_ error: Error) {
            lock.lock()
            stored = error
            lock.unlock()
        }

        var error: Error? {
            lock.lock()
            defer { lock.unlock() }
            return stored
        }
    }
}
