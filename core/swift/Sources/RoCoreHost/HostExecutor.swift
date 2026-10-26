import Dispatch
import Foundation
import RoAdapter
import RoCore
import RoTelemetry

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

        public init(sdkId: UInt32, result: String, durationMs: UInt32 = 0, detail: String? = nil) {
            self.sdkId = sdkId
            self.result = result
            self.durationMs = durationMs
            self.detail = detail
        }
    }

    private let registry: RoAdapterFactory
    private let scheduler: RoScheduler
    private let healthGuard: HealthGuard
    private let budget: BudgetExecutor
    private let telemetry: RoTelemetry?
    private let clock: RoClock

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
    /// - Returns: 每个动作的执行结果。
    @discardableResult
    public func execute(
        _ actions: [RoAction],
        entries: [RoSdkEntry],
        adapterIds: [UInt32] = []
    ) -> [Outcome] {
        var outcomes: [Outcome] = []
        outcomes.reserveCapacity(actions.count)

        for action in actions {
            if action.isSkip {
                // ACTION_SKIP_SDK → 不调用适配器，只上报 ro.sdk.init.skipped(reason)。
                telemetry?.emitSdkInitSkipped(
                    sdkId: action.sdkId,
                    reason: action.reason,
                    consentState: nil
                )
                outcomes.append(Outcome(sdkId: action.sdkId, result: "skipped"))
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
                outcomes.append(Outcome(sdkId: action.sdkId, result: "exception", detail: "entry_not_found"))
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
            return Outcome(sdkId: sdkId, result: "circuit_open")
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
            return Outcome(sdkId: sdkId, result: "budget")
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
            healthGuard.recordFailure(sdkId: sdkId)
            return Outcome(sdkId: sdkId, result: "exception", detail: "adapter_not_found")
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
            healthGuard.recordFailure(sdkId: sdkId)
            telemetry?.emitSdkInitEnd(
                sdkId: sdkId,
                durationMs: UInt32(elapsed),
                result: "timeout",
                resultDetail: nil
            )
            return Outcome(sdkId: sdkId, result: "timeout", durationMs: UInt32(elapsed))
        }

        if let error = box.error {
            healthGuard.recordFailure(sdkId: sdkId)
            let detail = describe(error)
            telemetry?.emitSdkInitEnd(
                sdkId: sdkId,
                durationMs: UInt32(elapsed),
                result: "exception",
                resultDetail: detail
            )
            return Outcome(sdkId: sdkId, result: "exception", durationMs: UInt32(elapsed), detail: detail)
        }

        healthGuard.recordSuccess(sdkId: sdkId)
        telemetry?.emitSdkInitEnd(
            sdkId: sdkId,
            durationMs: UInt32(elapsed),
            result: "ok",
            resultDetail: nil
        )
        return Outcome(sdkId: sdkId, result: "ok", durationMs: UInt32(elapsed))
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
