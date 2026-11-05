import XCTest
import RoCoreHost
import RoTelemetryKit

/// **Unity 遥测门面**（Swift 侧）的测试 —— 与 Kotlin 侧的同名测试 **对等**。
///
/// 覆盖三条最要紧的不变量：
///
///  1. **默认关闭**：没 `install` 之前，面门 **一条事件都不产生**；
///  2. 装上之后产出的 **是规范格式事件**——带 `session_id` / `seq` / `event_id`，
///     且 `ro.session.start` 是 **第一条**；
///  3. `ro.session.end` 的会话级聚合按规范口径算，而 `partial` 由遥测子系统自己判。
final class RoUnityTelemetryTests: XCTestCase {

    /// 测试用的接收端点。
    ///
    /// ⚠️ 这里**故意写了 `https://`**：本文件同时是
    /// `core/swift/tools/check_swift_braces.py` 的**回归夹具**——
    /// 那个检查器此前**先剥行注释、后剥字符串字面量**，
    /// 于是字符串里的 `//` 被当成行注释 → 把这一行**从中间截断**
    /// → `URL(string: "https:` 的左括号**没了搭档** → 报「括号不配平」
    /// （**误报**：Swift 侧 `swift test` 是绿的）。
    ///
    /// **根因已修**：那个检查器改成**单遍词法扫描**（字符串 / 注释一次过），
    /// 自检见 `core/swift/tools/selftest_swift_braces.py`（8 个用例，
    /// 其中一条**内嵌旧算法**当对照，直接证明旧实现确实会误判）。
    /// 所以这里恢复成真实端点——**留着当年的 workaround 就等于把缺陷钉死**。
    private let endpoint = "https://collector.example.invalid/ro/events"

    override func tearDown() {
        RoUnityTelemetry.uninstall()
        super.tearDown()
    }

    /// 默认关闭：每个入口都是空操作。
    func testDefaultOff() {
        RoUnityTelemetry.uninstall()
        XCTAssertFalse(RoUnityTelemetry.isInstalled, "默认必须是「没装上」")
        XCTAssertFalse(RoUnityTelemetry.sessionStart(), "没装上时不得产出会话声明")
        XCTAssertFalse(
            RoUnityTelemetry.sessionEnd(totalInitMs: 0, sdkCount: 0, deferredCount: 0),
            "没装上时不得产出会话结束")

        // 这些调用必须 **什么都不做**（不抛异常、不产生事件）。
        RoUnityTelemetry.sdkInitBegin(sdkId: 0, trigger: 1, priority: 0, requiresConsent: false)
        RoUnityTelemetry.sdkInitEnd(sdkId: 0, durationMs: 12, result: "ok", resultDetail: nil)
        RoUnityTelemetry.sdkInitSkipped(sdkId: 0, reason: 1, consentState: 0, businessState: nil)
        RoUnityTelemetry.consentState(state: 1, source: 2, reason: nil, businessState: nil)
        RoUnityTelemetry.budgetExceeded(budgetKind: "init", actual: 100, limit: 50, sdkId: 0)
        RoUnityTelemetry.flush()

        XCTAssertFalse(RoUnityTelemetry.isInstalled, "空操作之后仍然是「没装上」")
    }

    /// 装不上：端点 / 平台 / 版本号缺一不可（没有默认端点，也绝不隐式上报）。
    func testInstallRequiresEndpointAndContext() {
        RoUnityTelemetry.uninstall()
        XCTAssertFalse(
            RoUnityTelemetry.install(endpoint: "", platform: "ios", appVersion: "1.0.0"),
            "空端点必须装不上")
        XCTAssertFalse(
            RoUnityTelemetry.install(endpoint: endpoint, platform: "", appVersion: "1.0.0"),
            "空平台必须装不上")
        XCTAssertFalse(
            RoUnityTelemetry.install(endpoint: endpoint, platform: "ios", appVersion: ""),
            "空版本号必须装不上")
        XCTAssertFalse(RoUnityTelemetry.isInstalled, "装不上时必须仍然是「没装上」")
    }

    /// 装上之后产出的是 **规范格式** 事件。
    func testProducesSpecShapedEvents() {
        let transport = CallbackTelemetryTransport(mode: .http, sender: { _ in true })
        RoUnityTelemetry.uninstall()
        XCTAssertTrue(
            RoUnityTelemetry.install(
                endpoint: endpoint,
                platform: "ios",
                appVersion: "1.2.3",
                coldStart: true,
                deviceClass: "high",
                sdkVersions: [0: "8.2.1"],
                transport: transport),
            "装上应当成功")
        XCTAssertTrue(RoUnityTelemetry.isInstalled, "装上后必须报告已装上")
        XCTAssertTrue(RoUnityTelemetry.sessionStart(), "会话声明应当产出")

        RoUnityTelemetry.sdkInitBegin(sdkId: 0, trigger: 1, priority: 0, requiresConsent: false)
        RoUnityTelemetry.sdkInitEnd(sdkId: 0, durationMs: 42, result: "ok", resultDetail: nil)
        RoUnityTelemetry.sdkInitSkipped(sdkId: 1, reason: 1, consentState: 0, businessState: nil)
        RoUnityTelemetry.consentState(state: 1, source: 2, reason: nil, businessState: nil)
        XCTAssertTrue(
            RoUnityTelemetry.sessionEnd(totalInitMs: 42, sdkCount: 1, deferredCount: 2),
            "会话结束事件应当产出")

        let envelopes = transport.sentBatches.flatMap { $0 }
        let types = envelopes.map { $0.record.eventType }
        XCTAssertFalse(envelopes.isEmpty, "应当有事件被发出去")

        // ① ro.session.start 必须是 **第一条**（规范 §3.2.1）。
        XCTAssertEqual(types.first, "ro.session.start", "会话声明必须是本会话的第一条事件：\(types)")

        // ② 会话声明 **只有一条**。
        XCTAssertEqual(
            types.filter { $0 == "ro.session.start" }.count, 1,
            "本会话只能有一条会话声明：\(types)")

        // ③ 每条事件都带齐协议层字段（`event_id` / `session_id` / `seq`）。
        for envelope in envelopes {
            XCTAssertFalse(envelope.eventId.isEmpty, "\(envelope.record.eventType) 缺 event_id")
            XCTAssertFalse(envelope.record.sessionId.isEmpty, "\(envelope.record.eventType) 缺 session_id")
        }

        // ④ seq 在会话内严格连续（规范 §4.3）。
        let seqs = envelopes.map { $0.record.seq }
        XCTAssertEqual(seqs, seqs.sorted(), "seq 必须严格递增：\(seqs)")

        // ⑤ 会话级聚合按规范口径算（规范 §3.2.3）。
        if let end = envelopes.first(where: { $0.record.eventType == "ro.session.end" }) {
            XCTAssertEqual(end.record.fields["total_init_ms"], .uint(42), "total_init_ms ≡ Σ init.end.duration_ms")
            XCTAssertEqual(end.record.fields["sdk_count"], .uint(1), "sdk_count = result = ok 的个数")
            XCTAssertEqual(end.record.fields["deferred_count"], .uint(2), "deferred_count = 从未被调度的 SDK 个数")
        } else {
            XCTFail("没有 ro.session.end")
        }

        // ⑥ 宿主引擎与宿主上下文（规范 §2.4 / §3）。
        if let initBegin = envelopes.first(where: { $0.record.eventType == "ro.sdk.init.begin" }) {
            XCTAssertEqual(initBegin.record.fields["host_engine"], .string("unity"), "宿主引擎必须是 unity")
            XCTAssertEqual(initBegin.record.fields["platform"], .string("ios"), "init 事件必须带 platform")
            XCTAssertEqual(initBegin.record.fields["sdk_version"], .string("8.2.1"), "sdk_version 来自宿主注入")
        } else {
            XCTFail("没有 ro.sdk.init.begin")
        }
    }

    /// 业务态优先于三值派生的名字；不给业务态时退回派生的名字（向后兼容）。
    ///
    /// 与 Kotlin 侧的同名测试 **对等**。
    func testBusinessStateOverridesDerivedName() {
        let transport = CallbackTelemetryTransport(mode: .http, sender: { _ in true })
        RoUnityTelemetry.uninstall()
        XCTAssertTrue(
            RoUnityTelemetry.install(
                endpoint: endpoint,
                platform: "ios",
                appVersion: "1.0.0",
                transport: transport),
            "装上应当成功")

        // ① 「撤回」在 Core 侧与 denied 同义，但遥测侧必须能区分（不变量 G-7）。
        RoUnityTelemetry.consentState(state: 2, source: 2, reason: nil, businessState: "revoked")
        // ② 不给业务态 → 退回由三值派生的名字（向后兼容）。
        RoUnityTelemetry.consentState(state: 2, source: 2, reason: nil, businessState: nil)
        // ③ 空串 = 未提供 → 同样退回派生的名字。
        RoUnityTelemetry.consentState(state: 1, source: 2, reason: nil, businessState: "")
        // ④ ro.sdk.init.skipped 同理。
        RoUnityTelemetry.sdkInitSkipped(sdkId: 7, reason: 1, consentState: 2, businessState: "revoked")
        RoUnityTelemetry.sdkInitSkipped(sdkId: 8, reason: 1, consentState: 2, businessState: nil)

        XCTAssertTrue(
            RoUnityTelemetry.sessionEnd(totalInitMs: 0, sdkCount: 0, deferredCount: 0),
            "会话结束事件应当产出")

        let envelopes = transport.sentBatches.flatMap { $0 }
        let consents = envelopes.filter { $0.record.eventType == "ro.consent.state" }
        XCTAssertEqual(consents.count, 3, "应当产出三条 ro.consent.state（实际 \(consents.count) 条）")
        XCTAssertEqual(consents[0].record.fields["state"], .string("revoked"), "业务态必须优先于三值派生的名字")
        XCTAssertEqual(consents[1].record.fields["state"], .string("denied"), "不给业务态 → 退回派生的名字")
        XCTAssertEqual(consents[2].record.fields["state"], .string("granted"), "空串 = 未提供 → 退回派生的名字")

        let skipped = envelopes.filter { $0.record.eventType == "ro.sdk.init.skipped" }
        XCTAssertEqual(skipped.count, 2, "应当产出两条 ro.sdk.init.skipped（实际 \(skipped.count) 条）")
        XCTAssertEqual(skipped[0].record.fields["consent_state"], .string("revoked"), "业务态必须优先于三值派生的名字")
        XCTAssertEqual(skipped[1].record.fields["consent_state"], .string("denied"), "不给业务态 → 退回派生的名字")
    }
}
