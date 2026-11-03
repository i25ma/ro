import XCTest
import RoTelemetryKit

/// RO 遥测子系统的行为测试（`spec/telemetry-spec.md`）。
final class RoTelemetryTests: XCTestCase {

    // MARK: - 辅助

    /// 一个 **永远发送失败** 的传输层：记录会留在 outbox 里，便于断言。
    private func failingTransport() -> CallbackTelemetryTransport {
        CallbackTelemetryTransport { _ in false }
    }

    /// 一个 **发送成功** 的传输层。
    private func succeedingTransport() -> CallbackTelemetryTransport {
        CallbackTelemetryTransport { _ in true }
    }

    private func makeTelemetry(
        store: RoTelemetryStore = InMemoryRoTelemetryStore(),
        transport: RoTelemetryTransport? = nil,
        session: SessionContext = SessionContext(sessionId: "session-1"),
        budget: Int = RoTelemetry.defaultOutboxByteBudget,
        hostEngine: String? = nil,
        sdkVersions: [UInt32: String] = [:],
        hostSessionContext: RoHostSessionContext? = nil
    ) -> RoTelemetry {
        RoTelemetry(
            clock: ManualRoClock(),
            store: store,
            transport: transport ?? failingTransport(),
            session: session,
            outboxByteBudget: budget,
            hostEngine: hostEngine,
            sdkVersions: sdkVersions,
            hostSessionContext: hostSessionContext
        )
    }

    /// 一个标准的宿主会话上下文（spec §2.4）。
    private func standardSessionContext(
        platform: String = "ios",
        appVersion: String = "1.0.0",
        coldStart: Bool? = true,
        deviceClass: String? = nil
    ) -> RoHostSessionContext {
        RoHostSessionContext(
            platform: platform,
            appVersion: appVersion,
            coldStart: coldStart,
            deviceClass: deviceClass
        )
    }

    // MARK: - 封闭集合

    /// `sdk_version` / `host_engine`：宿主注入才上报；没有值则字段**不存在**（spec §3）。
    func testHostContextIsOnlyReportedWhenInjected() throws {
        let store = InMemoryRoTelemetryStore()
        let telemetry = makeTelemetry(
            store: store,
            hostEngine: "unity",
            sdkVersions: [0: "8.2.1"]
        )

        telemetry.emitSdkInitEnd(sdkId: 0, durationMs: 12, result: "ok", resultDetail: nil)
        telemetry.emitSdkInitEnd(sdkId: 7, durationMs: 12, result: "ok", resultDetail: nil)

        let records = try store.all()
        let withVersion = records.first { $0.fields[RoTelemetryField.sdkVersion.rawValue] != nil }
        XCTAssertNotNil(withVersion, "注入版本表时 sdk_version 必须出现")
        XCTAssertEqual(
            withVersion?.fields[RoTelemetryField.sdkVersion.rawValue],
            .string("8.2.1"),
            "sdk_version 必须是宿主给的版本号"
        )
        XCTAssertEqual(
            withVersion?.fields[RoTelemetryField.hostEngine.rawValue],
            .string("unity"),
            "host_engine 必须是宿主给的引擎"
        )

        // 版本表里没有的 sdk_id → `sdk_version` **不存在**（不是空串）
        let withoutVersion = records.first { $0.fields[RoTelemetryField.sdkVersion.rawValue] == nil }
        XCTAssertNotNil(withoutVersion, "版本表里没有的 sdk_id 不该带 sdk_version")
        XCTAssertNotNil(
            withoutVersion?.fields[RoTelemetryField.hostEngine.rawValue],
            "host_engine 是会话级的：宿主给了就每条 init 事件都带"
        )

        // 宿主完全没注入 → 两个字段都**不存在**
        let bareStore = InMemoryRoTelemetryStore()
        let bare = makeTelemetry(store: bareStore)
        bare.emitSdkInitEnd(sdkId: 0, durationMs: 12, result: "ok", resultDetail: nil)
        let bareRecords = try bareStore.all()
        XCTAssertNil(
            bareRecords[0].fields[RoTelemetryField.hostEngine.rawValue],
            "宿主没注入 → host_engine 不得出现（不是空串）"
        )
        XCTAssertNil(
            bareRecords[0].fields[RoTelemetryField.sdkVersion.rawValue],
            "宿主没注入 → sdk_version 不得出现（不是空串）"
        )
    }

    /// 事件目录是 **封闭的 8 个**（spec §2）。
    func testEventCatalogueHasExactlyEightMembers() {
        XCTAssertEqual(RoTelemetryEventType.allCases.count, 8)
        XCTAssertEqual(
            Set(RoTelemetryEventType.allCases.map { $0.rawValue }),
            [
                "ro.session.start",
                "ro.sdk.init.begin",
                "ro.sdk.init.end",
                "ro.sdk.init.skipped",
                "ro.sdk.circuit.open",
                "ro.consent.state",
                "ro.budget.exceeded",
                "ro.session.end",
            ]
        )
    }

    /// 字段字典是 **封闭的 33 个**（spec §3）。
    func testFieldDictionaryHasExactlyThirtyThreeMembers() {
        XCTAssertEqual(RoTelemetryField.allCases.count, 33)
    }

    /// 任何事件都 **不得** 产出闭集之外的字段。
    func testNoFieldOutsideTheClosedDictionaryReachesAPayload() throws {
        let store = InMemoryRoTelemetryStore()
        let telemetry = makeTelemetry(store: store, hostSessionContext: standardSessionContext(deviceClass: "high"))

        telemetry.emitSessionStart()
        telemetry.emitSdkInitBegin(sdkId: 0, trigger: 1, priority: 10, requiresConsent: true)
        telemetry.emitSdkInitEnd(sdkId: 0, durationMs: 12, result: "ok", resultDetail: nil)
        telemetry.emitSdkInitSkipped(sdkId: 1, reason: 1, consentState: "denied")
        telemetry.emitCircuitOpen(sdkId: 2, consecutiveFailures: 3, faultDomain: "objc", stackDigest: "abc")
        telemetry.emitConsentState(state: "granted", source: "att", reason: nil)
        telemetry.emitBudgetExceeded(budgetKind: "init_total", actual: 400, limit: 350, sdkId: 3)
        telemetry.emitSessionEnd(totalInitMs: 400, sdkCount: 2, deferredCount: 1, partial: false)

        let allowed = Set(RoTelemetryField.allCases.map { $0.rawValue })
        let records = try store.all()
        XCTAssertEqual(records.count, 8, "八种事件各一条")
        for record in records {
            for key in record.fields.keys {
                XCTAssertTrue(allowed.contains(key), "字段 `\(key)` 不在 33 字段闭集里")
            }
        }
    }

    /// 每个事件的 **必填字段** 都必须在 payload 里（spec §2 的「必填字段」列）。
    func testRequiredFieldsAreAlwaysPresent() throws {
        let store = InMemoryRoTelemetryStore()
        let telemetry = makeTelemetry(store: store, hostSessionContext: standardSessionContext())

        telemetry.emitSessionStart()
        telemetry.emitSdkInitBegin(sdkId: 0, trigger: 1, priority: 10, requiresConsent: true)
        telemetry.emitSdkInitEnd(sdkId: 0, durationMs: 12, result: "ok", resultDetail: nil)
        telemetry.emitSdkInitSkipped(sdkId: 1, reason: 1, consentState: nil)
        telemetry.emitCircuitOpen(sdkId: 2, consecutiveFailures: 3, faultDomain: "objc", stackDigest: nil)
        telemetry.emitConsentState(state: "granted", source: "att", reason: nil)
        telemetry.emitBudgetExceeded(budgetKind: "init_total", actual: 400, limit: 350, sdkId: nil)
        telemetry.emitSessionEnd(totalInitMs: 400, sdkCount: 2, deferredCount: 1, partial: false)

        for record in try store.all() {
            guard let type = RoTelemetryEventType(rawValue: record.eventType) else {
                return XCTFail("未知事件类型 \(record.eventType)")
            }
            for field in type.requiredFields {
                XCTAssertNotNil(record.fields[field.rawValue], "\(type.rawValue) 缺少必填字段 \(field.rawValue)")
            }
        }
    }

    // MARK: - seq 连续性

    /// `seq` 在会话内 **严格连续**，从 0 开始，不跳号（spec §4.2）。
    ///
    /// > ⚠️ **必须注入会话上下文**：规范 §3.2.1 规定 `ro.session.start` 是本会话的
    /// > **第一条**事件（`seq` 最小），遥测子系统会在第一条其它事件产生前**自动补发**它。
    /// > 没有会话上下文时它**产不出来**（`platform` / `app_version` 是必填），
    /// > 那就只有 5 条 —— 断言 6 条的前提是「声明存在」。
    func testSeqIsStrictlyConsecutive() throws {
        let store = InMemoryRoTelemetryStore()
        let telemetry = makeTelemetry(
            store: store,
            hostSessionContext: RoHostSessionContext(platform: "ios", appVersion: "1.0.0")
        )

        for index in 0..<5 {
            telemetry.emitSdkInitBegin(sdkId: UInt32(index), trigger: 1, priority: 10, requiresConsent: false)
        }
        // 再显式调一次：**幂等**——本会话只会有一条会话声明（§3.2.1）。
        telemetry.emitSessionStart()

        let records = try store.all()
        XCTAssertEqual(records.count, 6, "5 条 init + 1 条会话声明")
        for (index, record) in records.enumerated() {
            XCTAssertEqual(record.seq, UInt32(index), "seq 必须严格连续")
            XCTAssertEqual(record.sessionId, "session-1")
        }
        // 会话声明必须是**第一条**（seq 最小）。
        XCTAssertEqual(records.first?.eventType, RoTelemetryEventType.sessionStart.rawValue)
    }

    // MARK: - 幂等键

    /// 幂等键是 **确定性** 的：同样的输入永远得到同样的 `event_id`。
    func testEventIdIsDeterministic() {
        let first = RoEventId.make(sessionId: "s", sdkId: 1, eventType: .sdkInitBegin, seq: 7)
        let second = RoEventId.make(sessionId: "s", sdkId: 1, eventType: .sdkInitBegin, seq: 7)
        XCTAssertEqual(first, second)
        XCTAssertNotEqual(
            first,
            RoEventId.make(sessionId: "s", sdkId: 2, eventType: .sdkInitBegin, seq: 7)
        )
        XCTAssertNotEqual(
            first,
            RoEventId.make(sessionId: "s", sdkId: 1, eventType: .sdkInitEnd, seq: 7)
        )
        XCTAssertNotEqual(
            first,
            RoEventId.make(sessionId: "s", sdkId: 1, eventType: .sdkInitBegin, seq: 8)
        )
    }

    /// 同一个 `event_id` 重试 10 次 → outbox 里 **只有一条**（spec §5.1）。
    func testRetryingTheSameEventIdTenTimesKeepsOneRecord() throws {
        let store = InMemoryRoTelemetryStore()
        let record = RoTelemetryRecord(
            eventId: "same-event-id",
            sessionId: "session-1",
            seq: 0,
            eventType: RoTelemetryEventType.sdkInitBegin.rawValue,
            tier: RoTelemetryTier.p1.rawValue,
            fields: [:]
        )
        for _ in 0..<10 {
            try store.append(record)
        }
        let records = try store.all()
        XCTAssertEqual(records.count, 1, "同一个 event_id 只能落一条")
    }

    // MARK: - outbox 补报

    /// 模拟进程被杀后重启：未发事件必须 **补报**，且携带 **原 session_id 与原 seq**，
    /// **不能有 seq 空洞**（spec §6.2）。
    func testOutboxReplayAfterProcessKillHasNoSeqHoles() throws {
        let store = InMemoryRoTelemetryStore()
        let session = SessionContext(sessionId: "session-A")
        let first = makeTelemetry(store: store, transport: failingTransport(), session: session)

        first.emitSdkInitBegin(sdkId: 0, trigger: 1, priority: 10, requiresConsent: false)
        first.emitSdkInitBegin(sdkId: 1, trigger: 1, priority: 20, requiresConsent: false)
        first.emitSdkInitBegin(sdkId: 2, trigger: 1, priority: 30, requiresConsent: false)
        first.flush(force: false)

        // 进程「被杀」：新建一个遥测实例，用同一个 store（新会话）。
        let transport = succeedingTransport()
        let second = makeTelemetry(
            store: store,
            transport: transport,
            session: SessionContext(sessionId: "session-B")
        )
        second.flush(force: true)

        XCTAssertEqual(transport.sentBatches.count, 1)
        let batch = transport.sentBatches[0]
        XCTAssertEqual(batch.count, 3, "三条未发事件都要补报")
        // 携带 **原** session_id 与 **原** seq
        XCTAssertTrue(batch.allSatisfy { $0.record.sessionId == "session-A" })
        XCTAssertEqual(batch.map { $0.record.seq }, [0, 1, 2], "seq 不能有空洞")
        XCTAssertEqual(
            batch.map { $0.record.seq },
            Array(0..<UInt32(batch.count)).map { $0 },
            "补报后 seq 仍然连续"
        )
    }

    /// 落盘 → 发送 → **收到确认才清**（spec §6.2 的顺序）。
    func testRecordsAreClearedOnlyAfterAcknowledgement() throws {
        let store = InMemoryRoTelemetryStore()
        let telemetry = makeTelemetry(store: store, transport: failingTransport())
        telemetry.emitSdkInitBegin(sdkId: 0, trigger: 1, priority: 10, requiresConsent: false)
        telemetry.flush(force: false)
        XCTAssertEqual(try store.all().count, 1, "没收到确认就不能清")

        // 换一个成功的传输层再冲一次。
        let transport = succeedingTransport()
        let second = makeTelemetry(store: store, transport: transport)
        second.flush(force: true)
        XCTAssertEqual(try store.all().count, 0, "收到确认后必须清掉")
    }

    // MARK: - 丢弃策略

    /// 缓冲满时 **先丢 P2、再丢 P1**，**P0 永不丢**（spec §6.4）。
    func testP0IsNeverDroppedWhenTheBufferIsFull() throws {
        let store = InMemoryRoTelemetryStore()
        let telemetry = makeTelemetry(store: store, transport: failingTransport(), budget: 1024)

        // 用 P2 事件把缓冲塞满。
        for _ in 0..<200 {
            telemetry.emitConsentState(state: "granted", source: "att", reason: nil)
        }
        let beforeP0 = try store.all().count

        // 再来一条 P0。
        telemetry.emitCircuitOpen(sdkId: 0, consecutiveFailures: 3, faultDomain: "objc", stackDigest: nil)

        let records = try store.all()
        XCTAssertTrue(
            records.contains { $0.eventType == RoTelemetryEventType.sdkCircuitOpen.rawValue },
            "P0 永远不能被丢"
        )
        XCTAssertGreaterThan(beforeP0, 0)
    }

    /// 缓冲满时 P2 先被丢（被丢的是 **先到的**那些）。
    func testP2IsDroppedBeforeP1() throws {
        let store = InMemoryRoTelemetryStore()
        let telemetry = makeTelemetry(store: store, transport: failingTransport(), budget: 512)

        telemetry.emitSdkInitBegin(sdkId: 0, trigger: 1, priority: 10, requiresConsent: false)
        for _ in 0..<200 {
            telemetry.emitConsentState(state: "granted", source: "att", reason: nil)
        }

        let records = try store.all()
        let hasP1 = records.contains { $0.eventType == RoTelemetryEventType.sdkInitBegin.rawValue }
        let p2Count = records.filter { $0.eventType == RoTelemetryEventType.consentState.rawValue }.count
        XCTAssertTrue(hasP1, "P1 不应比 P2 先被丢")
        XCTAssertLessThan(p2Count, 200, "P2 必须先被丢")
    }

    // MARK: - off 模式

    /// `off` 模式 **零副作用**：不落盘、不发送、不分配 seq（spec §6.3）。
    func testOffModeIsInert() throws {
        let store = InMemoryRoTelemetryStore()
        let transport = OffTelemetryTransport()
        let session = SessionContext(sessionId: "session-off")
        let telemetry = makeTelemetry(store: store, transport: transport, session: session)

        XCTAssertFalse(telemetry.isEnabled)
        telemetry.emitSessionStart()
        telemetry.emitSdkInitBegin(sdkId: 0, trigger: 1, priority: 10, requiresConsent: false)
        telemetry.emitCircuitOpen(sdkId: 0, consecutiveFailures: 3, faultDomain: "objc", stackDigest: nil)
        telemetry.flush(force: true)

        XCTAssertTrue(try store.all().isEmpty, "off 模式不得落盘")
        XCTAssertEqual(session.allocatedCount, 0, "off 模式不得消耗 seq")
    }

    /// `off` 模式 **不影响 SDK 功能**：宿主照常初始化 SDK。
    func testOffModeDoesNotAffectSdkFunctionality() {
        let store = InMemoryRoTelemetryStore()
        let telemetry = makeTelemetry(store: store, transport: OffTelemetryTransport())
        // 遥测被关掉，但事件调用本身 **不得抛错**。
        telemetry.emitSdkInitBegin(sdkId: 0, trigger: 1, priority: 10, requiresConsent: false)
        XCTAssertFalse(telemetry.isEnabled)
    }

    // MARK: - variant_id

    /// provider 返回 **非 nil** → payload 里有 `variant_id`。
    func testVariantIdIsPresentWhenProviderReturnsAValue() throws {
        let store = InMemoryRoTelemetryStore()
        let telemetry = makeTelemetry(store: store)
        telemetry.setVariantProvider { "exp_2026q3_sku_b" }
        telemetry.emitSdkInitBegin(sdkId: 0, trigger: 1, priority: 10, requiresConsent: false)

        let records = try store.all()
        XCTAssertEqual(records.count, 1)
        XCTAssertEqual(records[0].fields[RoTelemetryField.variantId.rawValue], .string("exp_2026q3_sku_b"))
    }

    /// provider 返回 **nil** → `variant_id` **缺席**（不是空串）。
    func testVariantIdIsAbsentWhenProviderReturnsNil() throws {
        let store = InMemoryRoTelemetryStore()
        let telemetry = makeTelemetry(store: store)
        telemetry.setVariantProvider { nil }
        telemetry.emitSdkInitBegin(sdkId: 0, trigger: 1, priority: 10, requiresConsent: false)

        let records = try store.all()
        XCTAssertEqual(records.count, 1)
        XCTAssertNil(records[0].fields[RoTelemetryField.variantId.rawValue], "variant_id 必须缺席")
        XCTAssertFalse(records[0].fields.keys.contains(""), "不得出现空键")
    }

    /// 没有设置 provider → `variant_id` 缺席。
    func testVariantIdIsAbsentWithoutProvider() throws {
        let store = InMemoryRoTelemetryStore()
        let telemetry = makeTelemetry(store: store)
        telemetry.emitSdkInitBegin(sdkId: 0, trigger: 1, priority: 10, requiresConsent: false)
        let records = try store.all()
        XCTAssertNil(records[0].fields[RoTelemetryField.variantId.rawValue])
    }

    /// provider 是 **惰性** 的：每次 emit 都问一次（**不缓存**分桶结果）。
    func testVariantProviderIsLazyAndNotCached() throws {
        let store = InMemoryRoTelemetryStore()
        let telemetry = makeTelemetry(store: store)
        var calls = 0
        telemetry.setVariantProvider {
            calls += 1
            return calls == 1 ? "v1" : "v2"
        }
        telemetry.emitSdkInitBegin(sdkId: 0, trigger: 1, priority: 10, requiresConsent: false)
        telemetry.emitSdkInitBegin(sdkId: 1, trigger: 1, priority: 10, requiresConsent: false)

        let records = try store.all()
        XCTAssertEqual(calls, 2, "每次 emit 都要问一次 provider")
        XCTAssertEqual(records[0].fields[RoTelemetryField.variantId.rawValue], .string("v1"))
        XCTAssertEqual(records[1].fields[RoTelemetryField.variantId.rawValue], .string("v2"))
    }

    /// 只有 4 个事件允许携带 `variant_id`（spec §2 的「可选字段」列）。
    func testOnlyFourEventTypesCarryVariantId() {
        let withVariant = RoTelemetryEventType.allCases.filter { $0.supportsVariantId }
        XCTAssertEqual(withVariant.count, 4)
        XCTAssertEqual(
            Set(withVariant),
            [.sessionStart, .sdkInitBegin, .sdkInitEnd, .sdkInitSkipped]
        )
    }

    // MARK: - 会话上下文（spec §2.4）

    /// `ro.sdk.init.*` 三族事件 **自带** 会话上下文（spec §2.4）。
    ///
    /// 原因：`ro.session.start` 此前是 P2（会话末才发）且**在生产代码里没有调用点**——
    /// 此前这 4 个字段**一条都到不了服务端**。
    ///
    /// > v1.8 起会话声明由遥测子系统 **自动补发**（规范 §3.2.1），
    /// > 所以这里的第一条 init 事件之前会多出一条 `ro.session.start`。
    func testSessionContextRidesOnInitEvents() throws {
        let store = InMemoryRoTelemetryStore()
        let telemetry = makeTelemetry(
            store: store,
            hostSessionContext: standardSessionContext(
                platform: "ios",
                appVersion: "2.3.4",
                coldStart: true,
                deviceClass: "high"
            )
        )

        telemetry.emitSdkInitBegin(sdkId: 0, trigger: 1, priority: 10, requiresConsent: true)
        telemetry.emitSdkInitEnd(sdkId: 0, durationMs: 12, result: "ok", resultDetail: nil)
        telemetry.emitSdkInitSkipped(sdkId: 1, reason: 1, consentState: "denied")

        let records = try store.all()
        // 3 条 init 事件 + 1 条**自动补发**的会话声明（规范 §3.2.1）。
        XCTAssertEqual(records.count, 4)
        for record in records {
            XCTAssertEqual(
                record.fields[RoTelemetryField.platform.rawValue], .string("ios"),
                "\(record.eventType) 必须带 platform"
            )
            XCTAssertEqual(
                record.fields[RoTelemetryField.appVersion.rawValue], .string("2.3.4"),
                "\(record.eventType) 必须带 app_version"
            )
            XCTAssertEqual(
                record.fields[RoTelemetryField.coldStart.rawValue], .bool(true),
                "\(record.eventType) 必须带 cold_start"
            )
            XCTAssertEqual(
                record.fields[RoTelemetryField.deviceClass.rawValue], .string("high"),
                "\(record.eventType) 必须带 device_class"
            )
        }
    }

    /// 宿主**没注入**会话上下文 → 这 4 个字段 **不存在**（不是空串）。
    ///
    /// 而 `ro.session.start` 的 `platform` / `app_version` 是**必填**——
    /// 缺了就**产不出合法事件**，因此 `emitSessionStart()` 直接不产生事件。
    func testSessionContextAbsentWhenHostDidNotInject() throws {
        let store = InMemoryRoTelemetryStore()
        let telemetry = makeTelemetry(store: store)

        telemetry.emitSdkInitEnd(sdkId: 0, durationMs: 12, result: "ok", resultDetail: nil)
        let records = try store.all()
        XCTAssertEqual(records.count, 1)
        XCTAssertNil(records[0].fields[RoTelemetryField.platform.rawValue])
        XCTAssertNil(records[0].fields[RoTelemetryField.appVersion.rawValue])
        XCTAssertNil(records[0].fields[RoTelemetryField.coldStart.rawValue])
        XCTAssertNil(records[0].fields[RoTelemetryField.deviceClass.rawValue])

        telemetry.emitSessionStart()
        XCTAssertEqual(try store.all().count, 1, "缺必填上下文时不得产生 ro.session.start")
    }

    /// 会话上下文 **注入一次、全会话复用** —— 不出现第二个真源。
    func testSessionContextIsInjectedOnceAndReused() throws {
        let store = InMemoryRoTelemetryStore()
        let telemetry = makeTelemetry(store: store, hostSessionContext: standardSessionContext())

        telemetry.emitSessionStart()
        telemetry.emitSdkInitBegin(sdkId: 0, trigger: 1, priority: 10, requiresConsent: true)

        let records = try store.all()
        XCTAssertEqual(records.count, 2)
        XCTAssertEqual(
            records[0].fields[RoTelemetryField.platform.rawValue],
            records[1].fields[RoTelemetryField.platform.rawValue],
            "sessionStart 与 init 事件的 platform 必须是**同一份**"
        )
        XCTAssertEqual(
            records[0].fields[RoTelemetryField.appVersion.rawValue],
            records[1].fields[RoTelemetryField.appVersion.rawValue],
            "sessionStart 与 init 事件的 app_version 必须是**同一份**"
        )
    }

    // MARK: - 分级

    /// 分级映射（spec §6.1）。
    func testTierMapping() {
        XCTAssertEqual(RoTelemetryEventType.sdkCircuitOpen.tier, .p0)
        XCTAssertEqual(RoTelemetryEventType.sdkInitBegin.tier, .p1)
        XCTAssertEqual(RoTelemetryEventType.sdkInitEnd.tier, .p1)
        XCTAssertEqual(RoTelemetryEventType.sdkInitSkipped.tier, .p1)
        // v1.8：会话声明从 P2 升到 P1（服务端按 session_id 归并时取**先到的那份**）。
        XCTAssertEqual(RoTelemetryEventType.sessionStart.tier, .p1)
        XCTAssertEqual(RoTelemetryEventType.sessionEnd.tier, .p2)
        XCTAssertEqual(RoTelemetryEventType.consentState.tier, .p2)
        XCTAssertEqual(RoTelemetryEventType.budgetExceeded.tier, .p2)
    }

    /// P1 攒够 5 条就发（spec §6.1）。
    func testP1FlushesAfterFiveEvents() {
        let transport = succeedingTransport()
        let telemetry = makeTelemetry(transport: transport)
        for index in 0..<4 {
            telemetry.emitSdkInitBegin(sdkId: UInt32(index), trigger: 1, priority: 10, requiresConsent: false)
        }
        XCTAssertTrue(transport.sentBatches.isEmpty, "不足 5 条不发")
        telemetry.emitSdkInitBegin(sdkId: 4, trigger: 1, priority: 10, requiresConsent: false)
        XCTAssertEqual(transport.sentBatches.count, 1, "攒够 5 条必须发")
        XCTAssertEqual(transport.sentBatches[0].count, 5)
    }

    /// P0 **立即** 发（spec §6.1）。
    func testP0IsSentImmediately() {
        let transport = succeedingTransport()
        let telemetry = makeTelemetry(transport: transport)
        telemetry.emitCircuitOpen(sdkId: 0, consecutiveFailures: 3, faultDomain: "objc", stackDigest: nil)
        XCTAssertEqual(transport.sentBatches.count, 1, "P0 必须立即发送")
        XCTAssertEqual(transport.sentBatches[0].count, 1)
    }

    /// P1 批次发出后 **计数器归零**：下一批重新从 0 数
    /// （否则每来一条 P1 就会立刻触发一次 flush，攒批规则形同虚设）。
    func testP1CounterResetsAfterAFlush() {
        let transport = succeedingTransport()
        let telemetry = makeTelemetry(transport: transport)

        for index in 0..<5 {
            telemetry.emitSdkInitBegin(sdkId: UInt32(index), trigger: 1, priority: 10, requiresConsent: false)
        }
        XCTAssertEqual(transport.sentBatches.count, 1, "攒够 5 条必须发一次")
        XCTAssertEqual(transport.sentBatches[0].count, 5)

        // 下一批重新计数：4 条不发。
        for index in 5..<9 {
            telemetry.emitSdkInitBegin(sdkId: UInt32(index), trigger: 1, priority: 10, requiresConsent: false)
        }
        XCTAssertEqual(transport.sentBatches.count, 1, "批次计数必须归零，不能每来一条就发")

        // 第 5 条再发一次。
        telemetry.emitSdkInitBegin(sdkId: 9, trigger: 1, priority: 10, requiresConsent: false)
        XCTAssertEqual(transport.sentBatches.count, 2)
        XCTAssertEqual(transport.sentBatches[1].count, 5)
    }

    // MARK: - 线格式（枚举字段必须是字符串）

    /// `trigger` 必须是 **字符串枚举**，不能是数字。
    ///
    /// 服务端把 `trigger` 解进 `Trigger string`（服务端 Collector 的事件模型），
    /// Go 的 `encoding/json` **不会**把 JSON 数字解进 string 字段——它会报
    /// `cannot unmarshal number into Go struct field ... of type string`，
    /// **整条事件（乃至整批）被拒收**。所以这不是「格式差异」，是「iOS 遥测一条都进不去」。
    func testTriggerIsSentAsAStringEnum() throws {
        let store = InMemoryRoTelemetryStore()
        let telemetry = makeTelemetry(store: store)

        telemetry.emitSdkInitBegin(sdkId: 0, trigger: 1, priority: 10, requiresConsent: true)
        let records = try store.all()
        XCTAssertEqual(records.count, 1)
        XCTAssertEqual(
            records[0].fields[RoTelemetryField.trigger.rawValue],
            .string("first_frame"),
            "trigger 必须是字符串枚举，且连字符风格由规范固定"
        )
        XCTAssertEqual(
            records[0].fields[RoTelemetryField.requiresConsent.rawValue],
            .bool(true),
            "requires_consent 是 bool，不是数字"
        )
    }

    /// `reason` 必须是 **字符串枚举**，不能是数字（理由同上）。
    func testReasonIsSentAsAStringEnum() throws {
        let store = InMemoryRoTelemetryStore()
        let telemetry = makeTelemetry(store: store)

        telemetry.emitSdkInitSkipped(sdkId: 0, reason: 1, consentState: "denied")
        let records = try store.all()
        XCTAssertEqual(records.count, 1)
        XCTAssertEqual(
            records[0].fields[RoTelemetryField.reason.rawValue],
            .string("consent_denied"),
            "reason 必须是字符串枚举（恒等映射 1 ↔ consent_denied）"
        )
    }

    /// 四个 trigger 的名字映射都要对上规范（telemetry-spec §3）。
    func testTriggerNamesMatchTheSpec() {
        XCTAssertEqual(RoTelemetryNames.trigger(0), "consent")
        XCTAssertEqual(RoTelemetryNames.trigger(1), "first_frame")
        XCTAssertEqual(RoTelemetryNames.trigger(2), "idle")
        XCTAssertEqual(RoTelemetryNames.trigger(3), "manual")
        XCTAssertEqual(RoTelemetryNames.trigger(99), "unknown", "未知值不得 trap，也不得省略")
    }

    /// 七个 reason 的名字映射都要对上规范（恒等映射 1..7）。
    func testReasonNamesMatchTheSpec() {
        XCTAssertEqual(RoTelemetryNames.reason(1), "consent_denied")
        XCTAssertEqual(RoTelemetryNames.reason(2), "consent_unknown")
        XCTAssertEqual(RoTelemetryNames.reason(3), "login_pending")
        XCTAssertEqual(RoTelemetryNames.reason(4), "budget")
        XCTAssertEqual(RoTelemetryNames.reason(5), "circuit_open")
        XCTAssertEqual(RoTelemetryNames.reason(6), "disabled")
        XCTAssertEqual(RoTelemetryNames.reason(7), "depend_blocked")
        XCTAssertEqual(RoTelemetryNames.reason(99), "none", "未知值不得 trap，也不得省略")
    }
}
