import XCTest
import RoAdapterKit
import RoCoreKit
import RoCoreHost
import RoTelemetryKit

/// 宿主执行层的测试：异常隔离、超时、预算、熔断。
final class HostExecutorTests: XCTestCase {

    private func makeExecutor(
        adapters: [FakeAdapter],
        budgetMs: UInt32 = BudgetExecutor.unlimited,
        failureThreshold: Int = 3,
        telemetry: RoTelemetry? = nil,
        scheduler: RoScheduler = ImmediateRoScheduler(),
        healthGuard: HealthGuard? = nil
    ) -> (HostExecutor, BudgetExecutor, HealthGuard) {
        var factories: [Int: () -> RoAdapter] = [:]
        for adapter in adapters {
            factories[adapter.sdkId] = { adapter }
        }
        let registry = RoAdapterRegistry(factories: factories)
        let budget = BudgetExecutor(budgetMs: budgetMs)
        let guard_ = healthGuard ?? HealthGuard(failureThreshold: failureThreshold)
        let executor = HostExecutor(
            registry: registry,
            scheduler: scheduler,
            healthGuard: guard_,
            budget: budget,
            telemetry: telemetry,
            clock: ManualRoClock()
        )
        return (executor, budget, guard_)
    }

    private func initAction(_ sdkId: UInt32) -> RoAction {
        RoAction(action: RoActionType.initSdk.rawValue, sdkId: sdkId, reason: RoReason.triggerFirstFrame.rawValue)
    }

    private func skipAction(_ sdkId: UInt32, reason: UInt32) -> RoAction {
        RoAction(action: RoActionType.skipSdk.rawValue, sdkId: sdkId, reason: reason)
    }

    // MARK: - 正常路径

    func testSuccessfulInitIsReported() {
        let adapter = FakeAdapter(sdkId: 0)
        let (executor, _, _) = makeExecutor(adapters: [adapter])
        let entry = RoSdkEntry(sdkId: 0, trigger: RoTrigger.firstFrame.rawValue, timeoutMs: 500)

        let outcomes = executor.execute([initAction(0)], entries: [entry], adapterIds: [0])
        XCTAssertEqual(outcomes.count, 1)
        XCTAssertEqual(outcomes[0].result, "ok")
        XCTAssertEqual(adapter.initCount, 1)
        XCTAssertEqual(adapter.lastTimeoutMs, 500, "超时预算必须传给适配器")
    }

    func testSkipActionIsNotExecuted() {
        let adapter = FakeAdapter(sdkId: 0)
        let (executor, _, _) = makeExecutor(adapters: [adapter])
        let entry = RoSdkEntry(sdkId: 0)

        let outcomes = executor.execute([skipAction(0, reason: RoReason.consentDenied.rawValue)], entries: [entry], adapterIds: [0])
        XCTAssertEqual(adapter.initCount, 0, "skip 不得调用适配器")
        XCTAssertEqual(outcomes.first?.result, "skipped")
    }

    // MARK: - 异常隔离

    /// 一个 SDK 抛异常 **不能** 把游戏带崩（spec §4.1）。
    func testAdapterExceptionIsIsolated() {
        let adapter = FakeAdapter(sdkId: 0)
        adapter.thrownError = RoAdapterError("boom")
        let (executor, _, guard_) = makeExecutor(adapters: [adapter])
        let entry = RoSdkEntry(sdkId: 0, trigger: RoTrigger.firstFrame.rawValue)

        let outcomes = executor.execute([initAction(0)], entries: [entry], adapterIds: [0])
        XCTAssertEqual(outcomes.first?.result, "exception")
        XCTAssertEqual(outcomes.first?.detail, "boom")
        XCTAssertEqual(guard_.consecutiveFailures(sdkId: 0), 1)
    }

    /// 找不到适配器 → 上报 `adapter_not_found`，**不崩溃**（spec §7）。
    ///
    /// ⚠️ **这个分支也要记一次连续失败**（2026-11-04 合同裁决）：
    /// 「触发这个分支的，**不管什么端**都要记」→ Swift / Kotlin 两端同口径。
    /// 此前 Kotlin 端**不记** → 两端的连续失败计数与**熔断时机**分叉：
    /// 同一个「漏注册」的包，Android 永远不熔断，iOS 记满 3 次就熔断。
    /// 这一条**两端都要有断言** —— 少了任何一端的断言，
    /// 那一端把 `recordFailure` / `onFailure` 删掉都不会红（分叉会静默回来）。
    func testMissingAdapterDoesNotCrash() {
        let (executor, _, guard_) = makeExecutor(adapters: [])
        let entry = RoSdkEntry(sdkId: 0, trigger: RoTrigger.firstFrame.rawValue)

        let outcomes = executor.execute([initAction(0)], entries: [entry], adapterIds: [7])
        XCTAssertEqual(outcomes.first?.result, "exception")
        XCTAssertEqual(outcomes.first?.detail, "adapter_not_found")
        XCTAssertEqual(guard_.consecutiveFailures(sdkId: 0), 1, "adapter_not_found 必须记一次连续失败")
    }

    // MARK: - 超时

    /// 单次 init 超时 → 上报 timeout，**不拖垮整个流程**。
    func testInitTimeoutIsReported() {
        let adapter = FakeAdapter(sdkId: 0)
        adapter.delayMs = 400
        let (executor, _, _) = makeExecutor(
            adapters: [adapter],
            scheduler: DispatchRoScheduler()
        )
        let entry = RoSdkEntry(sdkId: 0, trigger: RoTrigger.firstFrame.rawValue, timeoutMs: 50)

        let outcomes = executor.execute([initAction(0)], entries: [entry], adapterIds: [0])
        XCTAssertEqual(outcomes.first?.result, "timeout")
    }

    // MARK: - 预算

    /// 预算耗尽 → 不再初始化（reason = budget）。
    func testBudgetExhaustionStopsInitialisation() {
        let adapter = FakeAdapter(sdkId: 0)
        let (executor, budget, _) = makeExecutor(adapters: [adapter], budgetMs: 10)
        let entry = RoSdkEntry(sdkId: 0, trigger: RoTrigger.firstFrame.rawValue)

        budget.consume(50)
        XCTAssertTrue(budget.isExhausted())

        let outcomes = executor.execute([initAction(0)], entries: [entry], adapterIds: [0])
        XCTAssertEqual(outcomes.first?.result, "budget")
        XCTAssertEqual(adapter.initCount, 0)
    }

    /// 预算没配置（0）= **不限预算**，不是「一毫秒都不许花」。
    func testZeroBudgetMeansUnlimited() {
        let budget = BudgetExecutor(budgetMs: 0)
        XCTAssertFalse(budget.hasBudget)
        XCTAssertFalse(budget.isExhausted())
        budget.consume(1_000_000)
        XCTAssertFalse(budget.isExhausted())
    }

    // MARK: - 熔断

    /// 连续失败达到阈值 → 熔断打开 → 之后不再初始化（reason = circuit_open）。
    func testCircuitOpensAfterRepeatedFailures() {
        let adapter = FakeAdapter(sdkId: 0)
        adapter.thrownError = RoAdapterError("boom")
        let (executor, _, guard_) = makeExecutor(adapters: [adapter], failureThreshold: 2)
        let entry = RoSdkEntry(sdkId: 0, trigger: RoTrigger.firstFrame.rawValue)

        executor.execute([initAction(0)], entries: [entry], adapterIds: [0])
        XCTAssertFalse(guard_.isCircuitOpen(sdkId: 0))

        executor.execute([initAction(0)], entries: [entry], adapterIds: [0])
        XCTAssertTrue(guard_.isCircuitOpen(sdkId: 0), "连续失败达到阈值必须熔断")

        let outcomes = executor.execute([initAction(0)], entries: [entry], adapterIds: [0])
        XCTAssertEqual(outcomes.first?.result, "circuit_open")
        XCTAssertEqual(adapter.initCount, 2, "熔断后不得再调用适配器")
    }

    /// 成功一次 → 失败计数清零。
    func testSuccessResetsFailureCount() {
        let adapter = FakeAdapter(sdkId: 0)
        let (executor, _, guard_) = makeExecutor(adapters: [adapter], failureThreshold: 3)
        let entry = RoSdkEntry(sdkId: 0, trigger: RoTrigger.firstFrame.rawValue)

        adapter.thrownError = RoAdapterError("boom")
        executor.execute([initAction(0)], entries: [entry], adapterIds: [0])
        XCTAssertEqual(guard_.consecutiveFailures(sdkId: 0), 1)

        adapter.thrownError = nil
        executor.execute([initAction(0)], entries: [entry], adapterIds: [0])
        XCTAssertEqual(guard_.consecutiveFailures(sdkId: 0), 0)
    }

    // MARK: - 线程

    /// 适配器声明 `requiresMainThread` → 宿主必须切主线程（spec §4.1）。
    func testMainThreadRequirementIsHonoured() {
        let adapter = FakeAdapter(sdkId: 0, requiresMainThread: true)
        let scheduler = ImmediateRoScheduler()
        let (executor, _, _) = makeExecutor(adapters: [adapter], scheduler: scheduler)
        let entry = RoSdkEntry(sdkId: 0, trigger: RoTrigger.firstFrame.rawValue, onMainThread: 1)

        executor.execute([initAction(0)], entries: [entry], adapterIds: [0])
        XCTAssertEqual(scheduler.mainCallCount, 1, "必须走主线程")
        XCTAssertEqual(scheduler.workerCallCount, 0)
    }

    /// 不要求主线程 → 走工作线程。
    func testWorkerThreadIsUsedByDefault() {
        let adapter = FakeAdapter(sdkId: 0, requiresMainThread: false)
        let scheduler = ImmediateRoScheduler()
        let (executor, _, _) = makeExecutor(adapters: [adapter], scheduler: scheduler)
        let entry = RoSdkEntry(sdkId: 0, trigger: RoTrigger.firstFrame.rawValue)

        executor.execute([initAction(0)], entries: [entry], adapterIds: [0])
        XCTAssertEqual(scheduler.workerCallCount, 1)
        XCTAssertEqual(scheduler.mainCallCount, 0)
    }

    // MARK: - 遥测

    /// init 的 begin / end 事件必须成对上报。
    func testInitEmitsBeginAndEndTelemetry() throws {
        let store = InMemoryRoTelemetryStore()
        let telemetry = RoTelemetry(
            clock: ManualRoClock(),
            store: store,
            transport: CallbackTelemetryTransport { _ in false }
        )
        let adapter = FakeAdapter(sdkId: 0)
        let (executor, _, _) = makeExecutor(adapters: [adapter], telemetry: telemetry)
        let entry = RoSdkEntry(sdkId: 0, priority: 42, trigger: RoTrigger.firstFrame.rawValue)

        executor.execute([initAction(0)], entries: [entry], adapterIds: [0])

        let records = try store.all()
        let types = records.map { $0.eventType }
        XCTAssertTrue(types.contains(RoTelemetryEventType.sdkInitBegin.rawValue))
        XCTAssertTrue(types.contains(RoTelemetryEventType.sdkInitEnd.rawValue))
        let begin = records.first { $0.eventType == RoTelemetryEventType.sdkInitBegin.rawValue }
        XCTAssertEqual(begin?.fields[RoTelemetryField.priority.rawValue], .uint(42))
    }
}
