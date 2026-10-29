import XCTest
import RoAdapter
import RoCore
import RoCoreHost
import RoTelemetry

/// 一个可控的假适配器（conformance 的 C3/C7 也用类似手法）。
final class FakeAdapter: RoAdapter {

    let sdkId: Int
    let requiresMainThread: Bool

    /// 被调用的次数。
    var initCount = 0
    /// 抛出的错误。
    var thrownError: Error?
    /// 模拟耗时（毫秒）。
    var delayMs: Int = 0
    /// 收到的超时预算。
    var lastTimeoutMs: Int = 0

    init(sdkId: Int, requiresMainThread: Bool = false) {
        self.sdkId = sdkId
        self.requiresMainThread = requiresMainThread
    }

    func initialize(timeoutMs: Int) throws {
        initCount += 1
        lastTimeoutMs = timeoutMs
        if delayMs > 0 {
            Thread.sleep(forTimeInterval: Double(delayMs) / 1000.0)
        }
        if let error = thrownError {
            throw error
        }
    }
}

/// 宿主执行层（编排器 + 执行器）的测试。
final class OrchestratorTests: XCTestCase {

    private func makeRegistry(_ adapters: [FakeAdapter]) -> (RoAdapterRegistry, [FakeAdapter]) {
        var factories: [Int: () -> RoAdapter] = [:]
        for adapter in adapters {
            factories[adapter.sdkId] = { adapter }
        }
        return (RoAdapterRegistry(factories: factories), adapters)
    }

    private func makeOrchestrator(
        plan: RoPlan?,
        adapters: [FakeAdapter],
        adapterIds: [UInt32]? = nil,
        budgetMs: UInt32 = BudgetExecutor.unlimited,
        telemetry: RoTelemetry? = nil
    ) -> (RoOrchestrator, [FakeAdapter]) {
        let (registry, list) = makeRegistry(adapters)
        let budget = BudgetExecutor(budgetMs: budgetMs)
        let executor = HostExecutor(
            registry: registry,
            scheduler: ImmediateRoScheduler(),
            healthGuard: HealthGuard(),
            budget: budget,
            telemetry: telemetry,
            clock: ManualRoClock()
        )
        // ⚠️ `adapterIds` 是「计划里的 sdk_id → 适配器编号」的映射。
        // **不传**就等于「这份计划里没有任何 SDK 能初始化」→ 宿主会把它们全部
        // 标成 `adapter_not_found` 跳过 → 一个都初始化不了。
        // 所以默认 **按适配器列表推导**（与 Kotlin 侧每处都写 `intArrayOf(0)` 同义）。
        let resolvedAdapterIds = adapterIds ?? adapters.map { UInt32($0.sdkId) }
        let orchestrator = RoOrchestrator(
            plan: plan,
            adapterIds: resolvedAdapterIds,
            executor: executor,
            budget: budget,
            telemetry: telemetry,
            clock: ManualRoClock()
        )
        return (orchestrator, list)
    }

    // MARK: - trigger 闩锁

    /// trigger 是 **闩锁**：首帧之后，即使再来 idle 事件，已经初始化过的 SDK 也不会重来。
    func testTriggerLatchIsPersistedByTheHost() {
        let plan = RoPlan(entries: [RoSdkEntry(sdkId: 0, trigger: RoTrigger.firstFrame.rawValue)])
        let (orchestrator, adapters) = makeOrchestrator(plan: plan, adapters: [FakeAdapter(sdkId: 0)])

        orchestrator.onFirstFrame()
        XCTAssertEqual(adapters[0].initCount, 1)

        orchestrator.onIdle()
        XCTAssertEqual(adapters[0].initCount, 1, "已经初始化过就不该再来一次")

        orchestrator.onManual()
        XCTAssertEqual(adapters[0].initCount, 1)
    }

    /// 首帧 **之前** 不初始化；首帧之后才初始化。
    func testNothingHappensBeforeTheFirstFrame() {
        let plan = RoPlan(entries: [RoSdkEntry(sdkId: 0, trigger: RoTrigger.firstFrame.rawValue)])
        let (orchestrator, adapters) = makeOrchestrator(plan: plan, adapters: [FakeAdapter(sdkId: 0)])

        orchestrator.onManual()
        XCTAssertEqual(adapters[0].initCount, 0, "trigger 未到不得初始化")

        orchestrator.onFirstFrame()
        XCTAssertEqual(adapters[0].initCount, 1)
    }

    // MARK: - 掩码维护（core-abi §5.2）

    func testExecutedMaskIsMaintainedByTheHost() {
        let plan = RoPlan(entries: [RoSdkEntry(sdkId: 0, trigger: RoTrigger.firstFrame.rawValue)])
        let (orchestrator, _) = makeOrchestrator(plan: plan, adapters: [FakeAdapter(sdkId: 0)])

        orchestrator.onFirstFrame()
        XCTAssertEqual(orchestrator.snapshot().executedMask, 0b1)
    }

    func testSkippedMaskIsMaintainedByTheHost() {
        let plan = RoPlan(entries: [
            RoSdkEntry(sdkId: 0, trigger: RoTrigger.consent.rawValue, requiresConsent: 1),
        ])
        let (orchestrator, adapters) = makeOrchestrator(plan: plan, adapters: [FakeAdapter(sdkId: 0)])

        orchestrator.onConsentChanged(state: .denied)
        XCTAssertEqual(orchestrator.snapshot().skippedMask, 0b1)
        XCTAssertEqual(adapters[0].initCount, 0, "被跳过的 SDK 不得初始化")
    }

    // MARK: - 门闩回升（core-abi §5.2.1）

    /// 先拒绝 → 后同意：`skippedMask` 必须清空，SDK 重新初始化（热生效）。
    ///
    /// 不清空的话，「用户在设置里改选后**热生效（无需重启）**」这条验收标准
    /// 在 iOS 上就是落空的——`skippedMask` 是幂等的，没清空就永远不会再初始化。
    /// 详见 core-abi.md §5.2.1。
    func testGateRecoveryClearsSkippedMaskWhenConsentIsGrantedLater() {
        let plan = RoPlan(entries: [
            RoSdkEntry(sdkId: 0, trigger: RoTrigger.consent.rawValue, requiresConsent: 1),
        ])
        let (orchestrator, adapters) = makeOrchestrator(plan: plan, adapters: [FakeAdapter(sdkId: 0)])

        // 1. 先拒绝 → 跳过
        orchestrator.onConsentChanged(state: .denied)
        XCTAssertEqual(adapters[0].initCount, 0, "同意被拒时不得初始化")
        XCTAssertEqual(orchestrator.snapshot().skippedMask, 0b1, "skippedMask 应当被更新")

        // 2. 再同意 → 门闩回升：skippedMask 清空，该 SDK 重新初始化
        orchestrator.onConsentChanged(state: .granted)
        XCTAssertEqual(orchestrator.snapshot().skippedMask, 0, "同意后 skippedMask 必须被清空")
        XCTAssertEqual(adapters[0].initCount, 1, "同意后必须重新初始化（热生效）")
        XCTAssertEqual(orchestrator.snapshot().executedMask, 0b1, "executedMask 应当被更新")

        // 3. 幂等：再次同意不得重复初始化
        orchestrator.onConsentChanged(state: .granted)
        XCTAssertEqual(adapters[0].initCount, 1, "同一个 SDK 不应被重复初始化")
    }

    /// 门闩回升**不得**动 `executedMask`——已初始化过的 SDK 仍然不会二次初始化。
    func testGateRecoveryDoesNotClearTheExecutedMask() {
        let plan = RoPlan(entries: [
            RoSdkEntry(sdkId: 0, trigger: RoTrigger.consent.rawValue, requiresConsent: 1),
        ])
        let (orchestrator, adapters) = makeOrchestrator(plan: plan, adapters: [FakeAdapter(sdkId: 0)])

        orchestrator.onConsentChanged(state: .granted)
        XCTAssertEqual(adapters[0].initCount, 1)

        // 同意状态被撤回再恢复：skippedMask 会清空，但 executedMask 必须保留。
        orchestrator.onConsentChanged(state: .denied)
        orchestrator.onConsentChanged(state: .granted)
        XCTAssertEqual(orchestrator.snapshot().executedMask, 0b1, "executedMask 不得被门闩回升清空")
        XCTAssertEqual(adapters[0].initCount, 1, "已初始化过的 SDK 不得被二次初始化")
    }

    // MARK: - 幂等

    func testRepeatedEventsDoNotInitialiseTwice() {
        let plan = RoPlan(entries: [RoSdkEntry(sdkId: 0, trigger: RoTrigger.firstFrame.rawValue)])
        let (orchestrator, adapters) = makeOrchestrator(plan: plan, adapters: [FakeAdapter(sdkId: 0)])

        for _ in 0..<5 {
            orchestrator.onFirstFrame()
        }
        XCTAssertEqual(adapters[0].initCount, 1)
    }

    // MARK: - 顺序依赖（同一趟里满足）

    func testDependencyIsSatisfiedWithinTheSameEvent() {
        let plan = RoPlan(entries: [
            RoSdkEntry(sdkId: 0, trigger: RoTrigger.firstFrame.rawValue),
            RoSdkEntry(sdkId: 1, trigger: RoTrigger.firstFrame.rawValue, depsMask: 0b1),
        ])
        let (orchestrator, adapters) = makeOrchestrator(
            plan: plan,
            adapters: [FakeAdapter(sdkId: 0), FakeAdapter(sdkId: 1)],
            adapterIds: [0, 1]
        )

        orchestrator.onFirstFrame()
        XCTAssertEqual(adapters[0].initCount, 1)
        XCTAssertEqual(adapters[1].initCount, 1, "同一趟里被依赖方 init 即视为满足")
    }

    // MARK: - fail-safe 降级

    /// 计划加载失败 → 降级为「全部手动初始化」：**不崩溃、不部分加载**。
    func testCorruptPlanDegradesToManualInitialisation() {
        let registry = RoAdapterRegistry(factories: [:])
        let orchestrator = RoOrchestrator.load(
            planData: Data([0x00, 0x01, 0x02]),   // 完全不是 plan.bin
            registry: registry,
            scheduler: ImmediateRoScheduler(),
            clock: ManualRoClock()
        )
        XCTAssertNotNil(orchestrator.loadError, "加载失败必须记录原因")
        // 事件照常来，但不能崩溃，也不能初始化任何东西。
        orchestrator.onFirstFrame()
        orchestrator.onConsentChanged(state: .granted)
        XCTAssertEqual(orchestrator.snapshot().executedMask, 0)
        XCTAssertEqual(orchestrator.snapshot().skippedMask, 0)
    }

    /// 没有计划（plan == nil）时，Core 返回空动作集，宿主不产出任何动作。
    func testNilPlanProducesNoActions() {
        let (orchestrator, adapters) = makeOrchestrator(plan: nil, adapters: [FakeAdapter(sdkId: 0)])
        orchestrator.onFirstFrame()
        XCTAssertEqual(adapters[0].initCount, 0)
    }

    // MARK: - 变体注入

    /// `setVariantProvider` 只是 **转发** 给遥测（RO 不做分桶）。
    func testVariantProviderIsForwardedToTelemetry() {
        let store = InMemoryRoTelemetryStore()
        let telemetry = RoTelemetry(
            clock: ManualRoClock(),
            store: store,
            transport: CallbackTelemetryTransport { _ in false }
        )
        let plan = RoPlan(entries: [RoSdkEntry(sdkId: 0, trigger: RoTrigger.firstFrame.rawValue)])
        let (orchestrator, _) = makeOrchestrator(
            plan: plan,
            adapters: [FakeAdapter(sdkId: 0)],
            telemetry: telemetry
        )

        orchestrator.setVariantProvider { "exp_2026q3_sku_b" }
        orchestrator.onFirstFrame()

        let records = (try? store.all()) ?? []
        let begin = records.first { $0.eventType == RoTelemetryEventType.sdkInitBegin.rawValue }
        XCTAssertNotNil(begin)
        XCTAssertEqual(
            begin?.fields[RoTelemetryField.variantId.rawValue],
            .string("exp_2026q3_sku_b")
        )
    }
}
