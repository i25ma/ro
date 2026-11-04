import XCTest
import RoAdapterKit
import RoCoreKit
import RoCoreHost
import RoTelemetryKit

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

/// 一个**实现了同意钩子**的假适配器（撤回时要被通知停用 · `spec/gate-semantics.md` §5.4）。
///
/// 为什么单独一个类：`FakeAdapter` 只实现 `RoAdapter`（init），
/// 而 G-8 要验的是**撤回后宿主会调 `onConsentDenied()`** → 必须实现 `RoConsentHook`。
final class ConsentHookAdapter: RoAdapter, RoConsentHook {

    let sdkId: Int
    let requiresMainThread: Bool = false

    /// 被初始化的次数。
    private(set) var initCount = 0
    /// 收到 `onConsentGranted()` 的次数。
    private(set) var grantedCount = 0
    /// 收到 `onConsentDenied()` 的次数（撤回 / 拒绝各算一次）。
    private(set) var deniedCount = 0

    init(sdkId: Int) {
        self.sdkId = sdkId
    }

    func initialize(timeoutMs: Int) throws {
        initCount += 1
    }

    func onConsentGranted() {
        grantedCount += 1
    }

    func onConsentDenied() {
        deniedCount += 1
    }
}

/// 一个**记录所有发送内容**的传输层（测试用）。
final class RecordingTelemetryTransport: RoTelemetryTransport {

    let mode: RoTelemetryMode = .http

    /// 发出去的事件（按发送顺序）。
    private(set) var sent: [RoTelemetryEnvelope] = []

    func send(_ batch: [RoTelemetryEnvelope], completion: @escaping (Bool) -> Void) {
        sent.append(contentsOf: batch)
        completion(true)
    }

    /// 按事件类型过滤。
    func sent(ofType eventType: String) -> [RoTelemetryEnvelope] {
        sent.filter { $0.record.eventType == eventType }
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

    // MARK: - 宿主否决初始化（core-abi §5.2.2）

    /// 宿主**否决**了一次初始化（适配器**根本没被调用**）→
    /// 那一位必须**从 `executedMask` 撤回**、改记 `skippedMask`。
    ///
    /// ## 为什么
    ///
    /// `skippedMask` 不只是报表 —— 它是 Core 的**调度输入**（core-abi §5.1 第 d 步：
    /// 被依赖方被跳过 → 依赖方连带跳过）。
    /// 留着 `executedMask` 里的那一位 → Core 会把「被依赖方已就绪」当成事实 →
    /// **依赖方照常初始化**，而被依赖方其实压根没起来。
    /// 冻结向量 `v035_budget_exhausted_by_host` 写的就是另一条：
    /// 宿主标记 skipped → 依赖方被 `depend_blocked(7)` 连带跳过。
    ///
    /// Kotlin / TypeScript 两端有**同名同场景**的用例，三端必须一致。
    func testHostVetoMovesBitFromExecutedMaskToSkippedMask() {
        // 计划：sdk 0（firstFrame）→ sdk 1（idle，依赖 sdk 0）
        // 事件：先 firstFrame，后 idle
        let plan = RoPlan(entries: [
            RoSdkEntry(sdkId: 0, trigger: RoTrigger.firstFrame.rawValue),
            RoSdkEntry(sdkId: 1, trigger: RoTrigger.idle.rawValue, depsMask: 1),
        ])
        // 只有 sdk 1 有适配器 —— sdk 0 的适配器没注册 → 宿主否决（适配器根本没被调用）
        let (orchestrator, adapters) = makeOrchestrator(
            plan: plan,
            adapters: [FakeAdapter(sdkId: 1)],
            adapterIds: [0, 1]
        )

        orchestrator.onFirstFrame()
        XCTAssertEqual(
            orchestrator.snapshot().executedMask,
            0,
            "适配器根本没被调用 → executedMask 不得留位（否则依赖方会被误判成「已就绪」）"
        )
        XCTAssertEqual(orchestrator.snapshot().skippedMask, 0b01, "宿主否决 → 改记 skippedMask")

        orchestrator.onIdle()
        XCTAssertEqual(adapters[0].initCount, 0, "被依赖方压根没起来 → 依赖方不得被拉起来")
        XCTAssertEqual(orchestrator.snapshot().executedMask, 0, "依赖方也不得进 executedMask")
        XCTAssertEqual(orchestrator.snapshot().skippedMask, 0b11, "两个 SDK 都记 skipped")
    }

    /// 预算是**宿主**在动手之前就否决掉的典型情形 → 同样改记 `skippedMask`。
    func testBudgetExhaustionMovesBitFromExecutedMaskToSkippedMask() {
        let clock = ManualRoClock()
        let budget = BudgetExecutor(budgetMs: 10)
        budget.consume(10) // 预算用光
        let (registry, adapters) = makeRegistry([FakeAdapter(sdkId: 0)])
        let executor = HostExecutor(
            registry: registry,
            scheduler: ImmediateRoScheduler(),
            healthGuard: HealthGuard(),
            budget: budget,
            clock: clock
        )
        let plan = RoPlan(entries: [
            RoSdkEntry(sdkId: 0, trigger: RoTrigger.firstFrame.rawValue),
        ])
        let orchestrator = RoOrchestrator(
            plan: plan,
            adapterIds: [0],
            executor: executor,
            budget: budget,
            clock: clock
        )

        orchestrator.onFirstFrame()
        XCTAssertEqual(adapters[0].initCount, 0, "预算耗尽 → 适配器不得被调用")
        XCTAssertEqual(
            orchestrator.snapshot().executedMask,
            0,
            "预算耗尽 → 不得留在 executedMask（那一位的语义是「已执行过」）"
        )
        XCTAssertEqual(orchestrator.snapshot().skippedMask, 0b01, "预算耗尽 → 改记 skippedMask")
    }

    /// §5.2.2 的另一半：判据是「适配器**有没有被调用**」，不是「成功没有」。
    /// 调用过了（哪怕炸了）→ 保持 `executedMask` → 同意回升清空 `skippedMask` 后也不会再初始化一次。
    func testAdapterInvokedButFailedKeepsTheExecutedBit() {
        let plan = RoPlan(entries: [
            RoSdkEntry(sdkId: 0, trigger: RoTrigger.firstFrame.rawValue),
        ])
        let boom = FakeAdapter(sdkId: 0)
        boom.thrownError = NSError(domain: "ro.test", code: 1)
        let (orchestrator, adapters) = makeOrchestrator(plan: plan, adapters: [boom])

        orchestrator.onFirstFrame()
        XCTAssertEqual(adapters[0].initCount, 1, "适配器确实被调用过")
        XCTAssertEqual(orchestrator.snapshot().executedMask, 0b1, "调用过了 → 保持 executedMask")
        XCTAssertEqual(orchestrator.snapshot().skippedMask, 0, "不记 skipped")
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

    // MARK: - 撤回同意（spec/gate-semantics.md §5.4 · 不变量 G-7 / G-8）

    /// 撤回同意 → 遥测 `state` 记 `revoked`（G-7）+ **已初始化**的 SDK 收到
    /// `onConsentDenied()`（G-8）。
    ///
    /// ## 为什么时序是「先同意 → 首帧 → 再撤回」
    /// --------------------------------------
    /// Core 的判定顺序是 **同意检查 → 触发器检查**（core-abi §5.1 的 c 步
    /// 「合规优先，不再检查 trigger」）→ 所以**任何**需要同意的 SDK，
    /// 在**第一次事件**就会被跳过。于是：
    ///   · 若先首帧再撤回 → sdk1 在首帧时就被跳过（reason=consent_unknown），
    ///     而 `skippedMask` 是**幂等**的 → 撤回后再评估**不产生第二条** skip 事件
    ///     → 「consent_state=revoked」永远验不到；
    ///   · 若一开始就撤回 → sdk1 在撤回那次事件里被跳过 → reason=consent_denied ✓
    ///     但 sdk0 就还没初始化过 → G-8 验不到。
    /// → 唯一能同时验到 G-7 与 G-8 的时序是：
    ///   ① 先同意（两个 SDK 都还 pending）→ ② 首帧（sdk0 初始化，sdk1 仍 pending）
    ///   → ③ 撤回（sdk0 收到停用通知；sdk1 此刻才第一次被评估 → skip + revoked）。
    func testRevokedConsentIsReportedAndStopsInitializedSdks() {
        let inited = ConsentHookAdapter(sdkId: 0)
        let gated = ConsentHookAdapter(sdkId: 1)
        var factories: [Int: () -> RoAdapter] = [:]
        factories[0] = { inited }
        factories[1] = { gated }
        let registry = RoAdapterRegistry(factories: factories)

        let clock = ManualRoClock()
        let transport = RecordingTelemetryTransport()
        let telemetry = RoTelemetry(
            clock: clock,
            store: InMemoryRoTelemetryStore(),
            transport: transport,
            session: SessionContext(sessionId: "session-revoke")
        )
        let budget = BudgetExecutor(budgetMs: 350)
        let executor = HostExecutor(
            registry: registry,
            scheduler: ImmediateRoScheduler(),
            healthGuard: HealthGuard(),
            budget: budget,
            telemetry: telemetry,
            clock: clock
        )
        let plan = RoPlan(entries: [
            RoSdkEntry(sdkId: 0, trigger: RoTrigger.firstFrame.rawValue),
            RoSdkEntry(sdkId: 1, trigger: RoTrigger.manual.rawValue, requiresConsent: 1),
        ])
        let orchestrator = RoOrchestrator(
            plan: plan,
            adapterIds: [0, 1],
            executor: executor,
            budget: budget,
            telemetry: telemetry,
            clock: clock
        )

        // 1. 先同意 → 两个 SDK 都还 pending（触发器都还没到）。
        orchestrator.onConsentChanged(state: .granted)
        XCTAssertEqual(inited.initCount, 0, "触发器没到时不得初始化")
        XCTAssertEqual(gated.initCount, 0, "触发器没到时不得初始化")

        // 2. 首帧 → sdk0 初始化；sdk1 的触发器（manual）还没到，仍然 pending。
        orchestrator.onFirstFrame()
        XCTAssertEqual(inited.initCount, 1, "sdk0 首帧必须初始化")
        XCTAssertEqual(gated.initCount, 0, "sdk1 还没到触发器，不得初始化")

        // 3. 撤回同意。
        orchestrator.onConsentRevoked()

        // G-8：已初始化的 SDK 必须收到停用通知；没初始化的**不该**收到。
        XCTAssertEqual(inited.deniedCount, 1, "撤回后已初始化的 SDK 必须收到 onConsentDenied()")
        XCTAssertEqual(gated.deniedCount, 0, "没初始化的 SDK 不该收到停用通知")

        // 撤回**不是**门闩回升：executedMask 必须保留。
        XCTAssertEqual(orchestrator.snapshot().executedMask, 0b1, "撤回后 executedMask 必须保留")

        // G-7：遥测的 state 必须记 revoked（**不是** denied —— Core 侧同义，遥测侧不同义）。
        telemetry.flush(force: true)
        let consentEvents = transport.sent(ofType: "ro.consent.state")
        XCTAssertFalse(consentEvents.isEmpty, "撤回必须上报 ro.consent.state")
        XCTAssertEqual(
            consentEvents.last?.record.fields[RoTelemetryField.state.rawValue],
            .string("revoked"),
            "state 必须记 revoked"
        )

        // G-7 的可观测行为：被门闩跳过的 SDK，consent_state 字段必须带 revoked。
        //
        // ⚠️ **不要在这里按具体 sdk_id 过滤**（Kotlin 端那条断言被边界断言 ②-B
        //    抓住过：它把「按具体 sdk_id 分支」判成硬编码排期决策，而它扫
        //    `core/` **全树**、**含测试**）→ 改成断言「整个流程只产生 **一条** skip 事件」：
        //    既躲开了那条误伤，又**更强**（多一条就红）。
        let skipped = transport.sent(ofType: "ro.sdk.init.skipped")
        XCTAssertEqual(skipped.count, 1, "整个流程只应有一条 skip 事件（被门闩跳过的那个 SDK）")
        XCTAssertEqual(
            skipped.last?.record.fields[RoTelemetryField.consentState.rawValue],
            .string("revoked"),
            "skip 事件的 consent_state 必须是 revoked"
        )
    }

    // MARK: - 同意等待超时（spec/gate-semantics.md §5.5）

    /// 同意等待超时 → 报**一条** `ro.consent.state`
    /// （`state=unknown` / `source=att` / `reason=consent_unknown`）。
    ///
    /// ## 这条事件为什么重要
    ///
    /// 没有它，「弹窗一直没回来」与「用户还没表态」在遥测里**长得一模一样** ——
    /// 两者都没有 `ro.consent.state`。事后无法区分「合规地等到了拒绝」
    /// 与「弹窗根本没出现 / 回调丢了」。
    ///
    /// ## 超时**不改**任何行为
    ///
    /// 超时前后 Core 的判定输入完全一样（触发器到没到 + 同意值）→
    /// 超时**不可能**改变任何 SDK 的动作（G-4：Core 收到的仍是 `unknown(0)`）。
    func testConsentTimeoutIsReportedWithoutChangingCoreState() {
        let adapter = FakeAdapter(sdkId: 0)
        var factories: [Int: () -> RoAdapter] = [:]
        factories[0] = { adapter }
        let registry = RoAdapterRegistry(factories: factories)

        let clock = ManualRoClock()
        let transport = RecordingTelemetryTransport()
        let telemetry = RoTelemetry(
            clock: clock,
            store: InMemoryRoTelemetryStore(),
            transport: transport,
            session: SessionContext(sessionId: "session-timeout")
        )
        let budget = BudgetExecutor(budgetMs: 350)
        let executor = HostExecutor(
            registry: registry,
            scheduler: ImmediateRoScheduler(),
            healthGuard: HealthGuard(),
            budget: budget,
            telemetry: telemetry,
            clock: clock
        )
        let plan = RoPlan(
            entries: [RoSdkEntry(sdkId: 0, trigger: RoTrigger.consent.rawValue, requiresConsent: 1)],
            entryCount: 1,
            consentTimeoutMs: 800
        )
        let orchestrator = RoOrchestrator(
            plan: plan,
            adapterIds: [0],
            executor: executor,
            budget: budget,
            telemetry: telemetry,
            clock: clock
        )

        // 1. 第一次派发 → 开始等待同意。
        orchestrator.onFirstFrame()
        XCTAssertEqual(adapter.initCount, 0, "没同意时不得初始化")
        telemetry.flush(force: true)
        XCTAssertEqual(
            transport.sent(ofType: "ro.consent.state").count,
            0,
            "还没到超时，不该有同意状态事件"
        )

        // 2. 差 1 毫秒 → 还没超时。
        clock.advance(ms: 799)
        orchestrator.tick()
        telemetry.flush(force: true)
        XCTAssertEqual(
            transport.sent(ofType: "ro.consent.state").count,
            0,
            "未到上限时不得报超时"
        )

        // 3. 再过 1 毫秒 → 超时 → 报一条。
        clock.advance(ms: 1)
        orchestrator.tick()
        telemetry.flush(force: true)
        let consentEvents = transport.sent(ofType: "ro.consent.state")
        XCTAssertEqual(consentEvents.count, 1, "超时必须上报且只上报一条 ro.consent.state")
        XCTAssertEqual(
            consentEvents.last?.record.fields[RoTelemetryField.state.rawValue],
            .string("unknown"),
            "state 必须记 unknown"
        )
        XCTAssertEqual(
            consentEvents.last?.record.fields[RoTelemetryField.source.rawValue],
            .string("att"),
            "source 必须记实际等待的来源"
        )
        XCTAssertEqual(
            consentEvents.last?.record.fields[RoTelemetryField.reason.rawValue],
            .string("consent_unknown"),
            "reason 必须记 consent_unknown（超时在遥测里就是 unknown）"
        )

        // 4. 超时**不改** Core 的同意值（G-4），也**不重复**上报。
        XCTAssertEqual(
            orchestrator.snapshot().consentState,
            RoConsentState.unknown.rawValue,
            "超时后 Core 收到的仍必须是 unknown(0)"
        )
        clock.advance(ms: 5_000)
        orchestrator.tick()
        telemetry.flush(force: true)
        XCTAssertEqual(
            transport.sent(ofType: "ro.consent.state").count,
            1,
            "超时只能发生一次"
        )
    }

    /// 同意在超时前到达 → **不**报超时（等待结束）。
    func testConsentAnsweredBeforeTimeoutReportsNoTimeout() {
        let adapter = FakeAdapter(sdkId: 0)
        var factories: [Int: () -> RoAdapter] = [:]
        factories[0] = { adapter }
        let registry = RoAdapterRegistry(factories: factories)

        let clock = ManualRoClock()
        let transport = RecordingTelemetryTransport()
        let telemetry = RoTelemetry(
            clock: clock,
            store: InMemoryRoTelemetryStore(),
            transport: transport,
            session: SessionContext(sessionId: "session-timeout-2")
        )
        let budget = BudgetExecutor(budgetMs: 350)
        let executor = HostExecutor(
            registry: registry,
            scheduler: ImmediateRoScheduler(),
            healthGuard: HealthGuard(),
            budget: budget,
            telemetry: telemetry,
            clock: clock
        )
        let plan = RoPlan(
            entries: [RoSdkEntry(sdkId: 0, trigger: RoTrigger.consent.rawValue, requiresConsent: 1)],
            entryCount: 1,
            consentTimeoutMs: 800
        )
        let orchestrator = RoOrchestrator(
            plan: plan,
            adapterIds: [0],
            executor: executor,
            budget: budget,
            telemetry: telemetry,
            clock: clock
        )

        orchestrator.onFirstFrame()      // 开始等待
        clock.advance(ms: 100)
        orchestrator.onConsentChanged(state: .granted)   // 有答案了 → 等待结束

        clock.advance(ms: 5_000)
        orchestrator.tick()
        telemetry.flush(force: true)
        let consentEvents = transport.sent(ofType: "ro.consent.state")
        XCTAssertEqual(consentEvents.count, 1, "只有「同意」这一条状态事件，不该有超时事件")
        XCTAssertEqual(
            consentEvents.last?.record.fields[RoTelemetryField.state.rawValue],
            .string("granted"),
            "state 必须是 granted"
        )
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
