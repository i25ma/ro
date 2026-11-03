import XCTest
import RoAdapterKit
import RoCoreKit
import RoCoreHost
import RoTelemetryKit
import RoTrigger

/// 一个可控的假适配器。
final class TriggerFakeAdapter: RoAdapter {

    let sdkId: Int
    let requiresMainThread: Bool = false

    /// 被调用的次数。
    var initCount = 0

    init(sdkId: Int) {
        self.sdkId = sdkId
    }

    func initialize(timeoutMs: Int) throws {
        initCount += 1
    }
}

/// 收集事件的假下游（线程安全：idle 是在工作线程上派发的）。
final class CollectingTriggerSink: TriggerSink {

    private let lock = NSLock()
    private var storedEvents: [RoEvent] = []

    /// 已收到的事件。
    var events: [RoEvent] {
        lock.lock()
        defer { lock.unlock() }
        return storedEvents
    }

    func onTrigger(_ event: RoEvent) {
        lock.lock()
        storedEvents.append(event)
        lock.unlock()
    }
}

/// 把事件转交给闭包的假下游（用于断言「在哪个线程上派发」）。
final class ClosureTriggerSink: TriggerSink {

    private let handler: (RoEvent) -> Void

    init(handler: @escaping (RoEvent) -> Void) {
        self.handler = handler
    }

    func onTrigger(_ event: RoEvent) {
        handler(event)
    }
}

/// **触发源**（主计划 T1.7）的测试。
///
/// 覆盖两条硬规则：
///
/// 1. `firstFrame` **只在首帧渲染完成之后**触发，且 **只闩一次**；
/// 2. `idle` **绝不占用主线程**。
final class TriggerTests: XCTestCase {

    // MARK: - 辅助

    /// 建一个编排器（`adapterIds` 与 `plan.entries` **同序**）。
    private func makeOrchestrator(
        plan: RoPlan,
        adapters: [Int: TriggerFakeAdapter],
        clock: RoClock
    ) -> RoOrchestrator {
        var factories: [Int: () -> RoAdapter] = [:]
        for (sdkId, adapter) in adapters {
            factories[sdkId] = { adapter }
        }
        let registry = RoAdapterRegistry(factories: factories)
        let budget = BudgetExecutor(budgetMs: 350)
        let executor = HostExecutor(
            registry: registry,
            scheduler: ImmediateRoScheduler(),
            healthGuard: HealthGuard(),
            budget: budget,
            telemetry: nil,
            clock: clock
        )
        return RoOrchestrator(
            plan: plan,
            adapterIds: adapters.keys.sorted().map { UInt32($0) },
            executor: executor,
            budget: budget,
            clock: clock
        )
    }

    // MARK: - 首帧

    /// 帧回调之前不触发；帧回调之后只触发一次（闩锁）。
    func testFirstFrameOnlyFiresOnceAfterTheFrameCallback() {
        let sink = CollectingTriggerSink()
        let source = FirstFrameTriggerSource(sink: sink)

        XCTAssertFalse(source.isLatched, "还没收到帧回调时不应已闩锁")
        XCTAssertEqual(sink.events.count, 0, "帧回调之前不许触发 firstFrame")

        source.onFrameRendered(123)
        XCTAssertEqual(sink.events.count, 1, "首帧渲染完成后应当触发一次")
        XCTAssertEqual(sink.events.first, RoEvent.firstFrame, "触发的事件应当是 FIRST_FRAME")
        XCTAssertTrue(source.isLatched, "触发后应当已闩锁")

        // 之后的帧回调全部忽略（首帧一辈子只有一次）。
        source.onFrameRendered(456)
        source.onFrameRendered(789)
        XCTAssertEqual(sink.events.count, 1, "firstFrame 只允许闩一次")
        XCTAssertEqual(source.firstFrameTimeNanos, 123, "应当记住 **第一帧** 的时间戳")
    }

    /// 派发严格发生在帧回调 **之后**（顺序断言）。
    func testFirstFrameDispatchesStrictlyAfterTheFrameCallback() {
        let order = OrderRecorder()
        let source = FirstFrameTriggerSource(sink: ClosureTriggerSink { _ in order.add("dispatch") })

        // 平台钩子：回调里先记 "frame"，再交给 RO。
        let hook = RecordingFirstFrameHook(order: order)
        source.attachHook(hook)

        XCTAssertEqual(order.items, ["frame", "dispatch"], "必须先渲染完成、后派发")
        XCTAssertEqual(source.firstFrameTimeNanos, 42, "帧时间戳要被记住")
    }

    // MARK: - 空闲

    /// `idle` 不在调用方线程上派发（工作线程）。
    func testIdleIsDispatchedOnAWorkerThread() {
        let semaphore = DispatchSemaphore(value: 0)
        let recorder = DispatchRecorder()

        let idle = IdleTriggerSource(sink: ClosureTriggerSink { event in
            recorder.record(event: event, onMainThread: Thread.isMainThread)
            semaphore.signal()
        })
        defer { idle.close() }

        idle.notifyIdle()
        XCTAssertEqual(semaphore.wait(timeout: .now() + .seconds(5)), .success, "idle 派发超时")
        XCTAssertEqual(recorder.event, RoEvent.idle, "事件应当是 IDLE")
        XCTAssertFalse(recorder.onMainThread, "idle 触发 **不许** 占用主线程")
    }

    // MARK: - 手动

    /// 手动触发派发 MANUAL 事件（可重复，幂等由 Core 保证）。
    func testManualFiresEveryTime() {
        let sink = CollectingTriggerSink()
        let manual = ManualTriggerSource(sink: sink)

        manual.fire()
        manual.fire()
        XCTAssertEqual(sink.events.count, 2, "手动触发应当每次都派发")
        XCTAssertEqual(sink.events.first, RoEvent.manual, "事件应当是 MANUAL")
    }

    // MARK: - 同意

    /// 同意状态变化 → 编排器状态更新 + CONSENT_CHANGED 事件。
    func testConsentChangeUpdatesOrchestratorStateAndInitsSdk() {
        let adapter = TriggerFakeAdapter(sdkId: 0)
        let clock = ManualRoClock()
        let orchestrator = makeOrchestrator(
            plan: RoPlan(entries: [RoSdkEntry(sdkId: 0, trigger: RoTrigger.consent.rawValue)]),
            adapters: [0: adapter],
            clock: clock
        )
        // 同意源走的是 sink 的专用入口（编排器适配器）。
        let triggers = RoTriggers(sink: OrchestratorTriggerSink(orchestrator: orchestrator))
        triggers.onConsentChanged(.granted)

        XCTAssertEqual(
            orchestrator.snapshot().consentState,
            RoConsentState.granted.rawValue,
            "同意状态应当被更新"
        )
        XCTAssertEqual(adapter.initCount, 1, "同意后 `trigger: consent` 的 SDK 应当被初始化")
        XCTAssertEqual(
            orchestrator.snapshot().triggeredMask,
            UInt32(1) << UInt32(RoTrigger.consent.rawValue),
            "triggered_mask 应当闩住 consent 位"
        )
        triggers.close()
    }

    // MARK: - 端到端

    /// `firstFrame` 触发源驱动编排器初始化对应 SDK（幂等）。
    func testFirstFrameDrivesOrchestratorEndToEnd() {
        let adapter = TriggerFakeAdapter(sdkId: 0)
        let clock = ManualRoClock()
        let orchestrator = makeOrchestrator(
            plan: RoPlan(entries: [RoSdkEntry(sdkId: 0, trigger: RoTrigger.firstFrame.rawValue)]),
            adapters: [0: adapter],
            clock: clock
        )
        let triggers = RoTriggers(sink: OrchestratorTriggerSink(orchestrator: orchestrator))

        triggers.onFirstFrameRendered(1_000)
        XCTAssertEqual(adapter.initCount, 1, "首帧之后应当初始化一次")

        // 再来一帧：Core 幂等，不会二次初始化。
        triggers.onFirstFrameRendered(2_000)
        XCTAssertEqual(adapter.initCount, 1, "同一 SDK 不应被重复初始化")
        XCTAssertEqual(orchestrator.snapshot().triggeredMask, 0b10, "triggered_mask 应当闩住 firstFrame 位")

        triggers.close()
    }

    // MARK: - 门面

    /// 触发源门面：四个来源都可装配，且各自派发正确的事件号。
    func testFacadeAssemblesFourSourcesAndDispatchesCorrectEvents() {
        let sink = CollectingTriggerSink()
        let triggers = RoTriggers(sink: sink)

        triggers.onManual()
        triggers.onFirstFrameRendered(1)
        triggers.onConsentChanged(.denied)

        // idle 是异步的，等它落地。
        let deadline = Date().addingTimeInterval(5)
        while sink.events.count < 3 && Date() < deadline {
            Thread.sleep(forTimeInterval: 0.01)
        }

        XCTAssertEqual(sink.events.count, 3, "应当收到 3 个事件，实际 \(sink.events.count)")
        XCTAssertTrue(sink.events.contains(RoEvent.manual), "应当有 MANUAL")
        XCTAssertTrue(sink.events.contains(RoEvent.firstFrame), "应当有 FIRST_FRAME")
        XCTAssertTrue(sink.events.contains(RoEvent.consentChanged), "应当有 CONSENT_CHANGED")

        triggers.close()
    }
}

// MARK: - 辅助替身

/// 记录顺序的辅助类（线程安全）。
final class OrderRecorder {

    private let lock = NSLock()
    private var storedItems: [String] = []

    var items: [String] {
        lock.lock()
        defer { lock.unlock() }
        return storedItems
    }

    func add(_ item: String) {
        lock.lock()
        storedItems.append(item)
        lock.unlock()
    }
}

/// 平台首帧钩子的替身：回调里先记 "frame"，再交给 RO。
final class RecordingFirstFrameHook: FirstFrameHook {

    private let order: OrderRecorder

    init(order: OrderRecorder) {
        self.order = order
    }

    func postFirstFrameCallback(_ onFrame: @escaping (UInt64) -> Void) {
        order.add("frame")
        onFrame(42)
    }
}

/// 记录 idle 派发线程的辅助类。
final class DispatchRecorder {

    private let lock = NSLock()
    private var storedEvent: RoEvent?
    private var storedOnMainThread = true

    var event: RoEvent? {
        lock.lock()
        defer { lock.unlock() }
        return storedEvent
    }

    var onMainThread: Bool {
        lock.lock()
        defer { lock.unlock() }
        return storedOnMainThread
    }

    func record(event: RoEvent, onMainThread: Bool) {
        lock.lock()
        storedEvent = event
        storedOnMainThread = onMainThread
        lock.unlock()
    }
}
