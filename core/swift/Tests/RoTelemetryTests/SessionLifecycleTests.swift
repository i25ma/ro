import XCTest
import RoAdapterKit
import RoCoreKit
import RoCoreHost
import RoTelemetryKit

/// **会话生命周期**的测试（遥测规范 §3.2）。
///
/// 覆盖三条不变量：
///  1. `ro.session.start` 是**本会话的第一条事件**（§3.2.1）；
///  2. `ro.session.end` 的四个聚合字段按**规范口径**算（§3.2.3）；
///  3. `partial` 由**端上**判，且只在**试发之后**才判得出来（§3.2.2）。
///
/// > 与 Kotlin 端的 `SessionLifecycleTest.kt` **一一对等**（六个用例同序）。
/// > 两端的判据必须一致 —— 否则同一个会话在 Android 与 iOS 上算出来的数不一样。
final class SessionLifecycleTests: XCTestCase {

    // MARK: - 辅助

    /// 一个 **可切换成败** 的传输层：记录发出去的事件（失败的那些也记录）。
    private final class RecordingTransport: RoTelemetryTransport {

        let mode: RoTelemetryMode = .http

        /// 发出去的事件（按发送顺序；失败的批次也会被记下来）。
        private(set) var sent: [RoTelemetryEnvelope] = []

        /// 当前是否发送成功。
        var succeed: Bool

        init(succeed: Bool = true) {
            self.succeed = succeed
        }

        func send(_ batch: [RoTelemetryEnvelope], completion: @escaping (Bool) -> Void) {
            sent.append(contentsOf: batch)
            completion(succeed)
        }

        /// 发出去的事件类型（按顺序）。
        var sentTypes: [String] {
            sent.map { $0.record.eventType }
        }
    }

    /// 一个可控的假适配器：可推进时钟（模拟耗时）、可抛异常。
    private final class FakeAdapter: RoAdapter {

        let sdkId: Int
        let requiresMainThread: Bool = false

        /// 推进时钟用的时钟（与遥测、执行器 **同一个实例**）。
        private let clock: ManualRoClock
        /// 初始化时推进的毫秒数（模拟耗时）。
        private let advanceMs: UInt64
        /// 初始化时抛出的错误。
        private let thrownError: Error?

        init(sdkId: Int, clock: ManualRoClock, advanceMs: UInt64 = 0, thrownError: Error? = nil) {
            self.sdkId = sdkId
            self.clock = clock
            self.advanceMs = advanceMs
            self.thrownError = thrownError
        }

        func initialize(timeoutMs: Int) throws {
            if advanceMs > 0 {
                clock.advance(ms: advanceMs)
            }
            if let thrownError = thrownError {
                throw thrownError
            }
        }
    }

    /// 一个标准的宿主会话上下文（规范 §2.4）。
    private func standardContext() -> RoHostSessionContext {
        RoHostSessionContext(platform: "ios", appVersion: "1.0.0", coldStart: true, deviceClass: nil)
    }

    /// 建一个遥测实例（内存 outbox + 可控传输层）。
    private func makeTelemetry(
        transport: RecordingTransport,
        clock: ManualRoClock,
        sessionId: String,
        hostSessionContext: RoHostSessionContext? = nil
    ) -> RoTelemetry {
        RoTelemetry(
            clock: clock,
            store: InMemoryRoTelemetryStore(),
            transport: transport,
            session: SessionContext(sessionId: sessionId),
            hostSessionContext: hostSessionContext
        )
    }

    /// 建一个宿主门面（编排器 + 执行器）。
    ///
    /// > `adapterIds` 与 `plan.entries` **同序**（`plan.bin` 里 `adapter_id` 是逐条 entry 存的）。
    private func makeOrchestrator(
        plan: RoPlan,
        adapterIds: [UInt32],
        adapters: [FakeAdapter],
        clock: ManualRoClock,
        telemetry: RoTelemetry
    ) -> RoOrchestrator {
        var factories: [Int: () -> RoAdapter] = [:]
        for adapter in adapters {
            factories[adapter.sdkId] = { adapter }
        }
        let registry = RoAdapterRegistry(factories: factories)
        let budget = BudgetExecutor(budgetMs: 350)
        let executor = HostExecutor(
            registry: registry,
            scheduler: ImmediateRoScheduler(),
            healthGuard: HealthGuard(),
            budget: budget,
            telemetry: telemetry,
            clock: clock
        )
        return RoOrchestrator(
            plan: plan,
            adapterIds: adapterIds,
            executor: executor,
            budget: budget,
            telemetry: telemetry,
            clock: clock
        )
    }

    /// 取一条事件里的整数字段。
    private func uintField(_ envelope: RoTelemetryEnvelope, _ field: RoTelemetryField) -> UInt64? {
        guard let value = envelope.record.fields[field.rawValue] else { return nil }
        if case .uint(let number) = value { return number }
        return nil
    }

    /// 取一条事件里的布尔字段。
    private func boolField(_ envelope: RoTelemetryEnvelope, _ field: RoTelemetryField) -> Bool? {
        guard let value = envelope.record.fields[field.rawValue] else { return nil }
        if case .bool(let flag) = value { return flag }
        return nil
    }

    /// 单个 SDK 的计划（首帧触发）。
    private func singleSdkPlan() -> RoPlan {
        RoPlan(entries: [RoSdkEntry(sdkId: 0, trigger: RoTrigger.firstFrame.rawValue)])
    }

    // MARK: - §3.2.1 会话声明

    /// 会话声明必须是本会话的第一条事件：宿主没调 `beginSession` 也自动补发。
    func testSessionDeclarationIsTheFirstEventEvenWithoutBeginSession() {
        let clock = ManualRoClock()
        let transport = RecordingTransport()
        let telemetry = makeTelemetry(
            transport: transport,
            clock: clock,
            sessionId: "sess-a",
            hostSessionContext: standardContext()
        )
        let orchestrator = makeOrchestrator(
            plan: singleSdkPlan(),
            adapterIds: [0],
            adapters: [FakeAdapter(sdkId: 0, clock: clock)],
            clock: clock,
            telemetry: telemetry
        )

        // 宿主**没有**调用 beginSession
        orchestrator.onFirstFrame()
        telemetry.flush(force: true)

        let types = transport.sentTypes
        XCTAssertEqual(
            types.first ?? "",
            "ro.session.start",
            "会话声明必须是第一条事件，实际第一条是 \(types.first ?? "<无>")（全部：\(types)）"
        )
        XCTAssertEqual(
            types.filter { $0 == "ro.session.start" }.count,
            1,
            "本会话只能有一条会话声明（全部：\(types)）"
        )
    }

    /// 显式调 `beginSession` 不会产生第二条会话声明。
    func testExplicitBeginSessionDoesNotProduceASecondDeclaration() {
        let clock = ManualRoClock()
        let transport = RecordingTransport()
        let telemetry = makeTelemetry(
            transport: transport,
            clock: clock,
            sessionId: "sess-b",
            hostSessionContext: standardContext()
        )
        let orchestrator = makeOrchestrator(
            plan: singleSdkPlan(),
            adapterIds: [0],
            adapters: [FakeAdapter(sdkId: 0, clock: clock)],
            clock: clock,
            telemetry: telemetry
        )

        XCTAssertTrue(orchestrator.beginSession(), "显式 beginSession 必须产出会话声明")
        XCTAssertFalse(orchestrator.beginSession(), "第二次 beginSession 不得再产出一条")
        orchestrator.onFirstFrame()
        telemetry.flush(force: true)

        let types = transport.sentTypes
        XCTAssertEqual(
            types.filter { $0 == "ro.session.start" }.count,
            1,
            "显式 + 自动两条路径合起来也只能有一条会话声明（全部：\(types)）"
        )
        XCTAssertEqual(
            types.first ?? "",
            "ro.session.start",
            "会话声明必须仍然是第一条（全部：\(types)）"
        )
    }

    /// 宿主没注入会话上下文 → 会话声明产不出来，但 init 事件照发
    /// （服务端按 §2.4.3 用 init 副本兜底）。
    func testNoSessionContextProducesNoDeclarationButStillReportsInit() {
        let clock = ManualRoClock()
        let transport = RecordingTransport()
        let telemetry = makeTelemetry(
            transport: transport,
            clock: clock,
            sessionId: "sess-c"
            // **没有** hostSessionContext
        )
        let orchestrator = makeOrchestrator(
            plan: singleSdkPlan(),
            adapterIds: [0],
            adapters: [FakeAdapter(sdkId: 0, clock: clock)],
            clock: clock,
            telemetry: telemetry
        )

        XCTAssertFalse(orchestrator.beginSession(), "没有会话上下文时不得产出会话声明")
        orchestrator.onFirstFrame()
        telemetry.flush(force: true)

        let types = transport.sentTypes
        XCTAssertEqual(
            types.filter { $0 == "ro.session.start" }.count,
            0,
            "没有会话上下文时不得凭空造出会话声明（全部：\(types)）"
        )
        XCTAssertTrue(
            types.contains("ro.sdk.init.end"),
            "init 事件照发（init 事件上的会话上下文字段是可选的）"
        )
    }

    // MARK: - §3.2.3 四个聚合字段

    /// `total_init_ms` ≡ Σ `duration_ms`；`sdk_count` 只数成功的；
    /// `deferred_count` **不含**被跳过的。
    func testSessionEndAggregateFieldsFollowTheSpec() {
        let clock = ManualRoClock()
        let transport = RecordingTransport()
        let telemetry = makeTelemetry(
            transport: transport,
            clock: clock,
            sessionId: "sess-d",
            hostSessionContext: standardContext()
        )
        // sdk 0：成功，耗时 7ms；sdk 1：抛异常，耗时 5ms
        let okAdapter = FakeAdapter(sdkId: 0, clock: clock, advanceMs: 7)
        let boomAdapter = FakeAdapter(sdkId: 1, clock: clock, advanceMs: 5, thrownError: RoAdapterError("boom"))
        let orchestrator = makeOrchestrator(
            plan: RoPlan(entries: [
                RoSdkEntry(sdkId: 0, trigger: RoTrigger.firstFrame.rawValue),
                RoSdkEntry(sdkId: 1, trigger: RoTrigger.firstFrame.rawValue),
                // sdk 2：trigger = manual → 本会话从不触发 → deferred
                RoSdkEntry(sdkId: 2, trigger: RoTrigger.manual.rawValue),
                // sdk 3：同意被拒 → skipped（**不算** deferred）
                RoSdkEntry(sdkId: 3, trigger: RoTrigger.consent.rawValue, requiresConsent: 1),
            ]),
            adapterIds: [0, 1, 2, 3],
            adapters: [okAdapter, boomAdapter],
            clock: clock,
            telemetry: telemetry
        )

        orchestrator.onConsentChanged(state: .denied)   // sdk 3 → skipped
        orchestrator.onFirstFrame()                      // sdk 0 成功 / sdk 1 异常
        XCTAssertTrue(orchestrator.endSession(), "endSession 必须产出会话结束事件")

        guard let sessionEnd = transport.sent.last(where: { $0.record.eventType == "ro.session.end" }) else {
            return XCTFail("必须上报一条 ro.session.end（全部：\(transport.sentTypes)）")
        }

        // 口径 1：total_init_ms ≡ Σ 同会话全部 ro.sdk.init.end.duration_ms
        let sumDurations = transport.sent
            .filter { $0.record.eventType == "ro.sdk.init.end" }
            .reduce(UInt64(0)) { acc, envelope in acc + (uintField(envelope, .durationMs) ?? 0) }
        guard let totalInitMs = uintField(sessionEnd, .totalInitMs) else {
            return XCTFail("ro.session.end 缺少 total_init_ms")
        }
        XCTAssertEqual(
            totalInitMs,
            sumDurations,
            "total_init_ms 必须等于全部 init.end 的 duration_ms 之和"
        )
        XCTAssertEqual(totalInitMs, 12, "7ms（成功）+ 5ms（异常）= 12ms")

        // 口径 2：sdk_count 只数成功的
        guard let sdkCount = uintField(sessionEnd, .sdkCount) else {
            return XCTFail("ro.session.end 缺少 sdk_count")
        }
        XCTAssertEqual(sdkCount, 1, "只有成功的那个 SDK 计入 sdk_count")

        // 口径 3：deferred_count = 从未被调度的 enabled SDK 数；**被跳过的不算**
        guard let deferredCount = uintField(sessionEnd, .deferredCount) else {
            return XCTFail("ro.session.end 缺少 deferred_count")
        }
        XCTAssertEqual(deferredCount, 1, "只有 sdk 2（manual，从不触发）算 deferred")

        // 口径 4：发送成功 → partial = false
        XCTAssertFalse(
            boolField(sessionEnd, .partial) ?? true,
            "一切正常时 partial 必须是 false（缺字段也算不通过）"
        )
    }

    /// `partial`：事件发不出去 → `partial = true`（端上能判的那种不完整）。
    func testPartialIsTrueWhenEventsCannotBeSent() {
        let clock = ManualRoClock()
        let transport = RecordingTransport(succeed: false)
        let telemetry = makeTelemetry(
            transport: transport,
            clock: clock,
            sessionId: "sess-e",
            hostSessionContext: standardContext()
        )
        let orchestrator = makeOrchestrator(
            plan: singleSdkPlan(),
            adapterIds: [0],
            adapters: [FakeAdapter(sdkId: 0, clock: clock)],
            clock: clock,
            telemetry: telemetry
        )

        orchestrator.onFirstFrame()
        // 传输层失败 → 事件没能发出去 → 本会话数据不完整
        orchestrator.endSession()

        // 事件没发出去，所以把传输层修好再冲一次，把会话结束事件取出来断言
        transport.succeed = true
        telemetry.flush(force: true)

        guard let sessionEnd = transport.sent.last(where: { $0.record.eventType == "ro.session.end" }) else {
            return XCTFail("必须能取到会话结束事件（全部：\(transport.sentTypes)）")
        }
        XCTAssertTrue(
            boolField(sessionEnd, .partial) ?? false,
            "事件没能发出时 partial 必须是 true（缺字段也算不通过）"
        )
    }

    /// 会话结束事件的顺序：先结清其余事件 → 再判 partial → 最后发会话结束。
    func testSessionEndIsTheLastEvent() {
        let clock = ManualRoClock()
        let transport = RecordingTransport()
        let telemetry = makeTelemetry(
            transport: transport,
            clock: clock,
            sessionId: "sess-f",
            hostSessionContext: standardContext()
        )
        let orchestrator = makeOrchestrator(
            plan: singleSdkPlan(),
            adapterIds: [0],
            adapters: [FakeAdapter(sdkId: 0, clock: clock)],
            clock: clock,
            telemetry: telemetry
        )

        orchestrator.onFirstFrame()
        orchestrator.endSession()

        let types = transport.sentTypes
        guard let initEndAt = types.firstIndex(of: "ro.sdk.init.end") else {
            return XCTFail("必须先发出 init.end（全部：\(types)）")
        }
        guard let sessionEndAt = types.firstIndex(of: "ro.session.end") else {
            return XCTFail("必须发出 session.end（全部：\(types)）")
        }
        XCTAssertTrue(
            sessionEndAt > initEndAt,
            "会话结束事件必须排在 init 事件**之后**（全部：\(types)）"
        )
        XCTAssertEqual(
            types.first ?? "",
            "ro.session.start",
            "会话声明仍然必须是第一条（全部：\(types)）"
        )
    }
}
