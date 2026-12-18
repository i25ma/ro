import XCTest
import Foundation
import Dispatch
@testable import RoGovern
import RoCoreKit
import RoTelemetryKit

/// **崩溃熔断**（主计划 T4.4）与 **远程降级 / 开关**（主计划 T4.5）的测试。
final class GovernTests: XCTestCase {

    // MARK: - 常量

    private let localPlanId = "0f9a1b2c3d4e5f60718293a4b5c6d7e8"
    private let localStaticHash = "9ab1c2d3e4f5061728394a5b6c7d8e9f00112233445566778899aabbccddeeff"

    // MARK: - 崩溃熔断

    /// native 崩溃：本次进程崩溃 → **下次启动自动禁用该 SDK**，游戏仍可玩。
    func testNativeCrashDisablesTheSdkOnNextLaunch() {
        let store = InMemoryCrashStateStore()

        // ── 启动 1：SDK 0 初始化后崩溃（进程直接死）。
        let launch1 = CrashCircuitBreaker(store: store)
        launch1.onLaunch()
        let verdict = launch1.recordCrash(RoCrashSignals.nativeCrash(sdkId: 0, rawStack: "#00 pc 0000 SIGSEGV"))
        guard case .circuitOpened = verdict else {
            XCTFail("第一次崩溃应当打开熔断，实际：\(verdict)")
            return
        }

        // ── 启动 2：新进程，同一份持久化状态。
        let launch2 = CrashCircuitBreaker(store: store)
        let launchState = launch2.onLaunch()
        XCTAssertTrue(launchState.disabledSdkIds.contains(0), "下次启动必须禁用崩溃的 SDK")
        XCTAssertTrue(launch2.isDisabled(sdkId: 0), "闸门应当拦下 SDK 0")
        XCTAssertEqual(launch2.reasonOf(sdkId: 0), RoReason.circuitOpen.rawValue, "禁用原因应当是 circuit_open")

        // ── 其它 SDK 照常（游戏仍可玩）。
        XCTAssertFalse(launch2.isDisabled(sdkId: 1), "只禁用崩溃的那个 SDK，其它 SDK 照常（游戏仍可玩）")
    }

    /// 连续 3 次崩溃 → **永久** 熔断 + 告警。
    func testThreeConsecutiveCrashesTripTheBreakerPermanently() {
        let store = InMemoryCrashStateStore()
        var alerts: [RoAlert] = []
        let breaker = CrashCircuitBreaker(store: store, alertSink: { alerts.append($0) })
        breaker.onLaunch()

        breaker.recordCrash(RoCrashSignals.nativeCrash(sdkId: 0, rawStack: "stack-1"))
        breaker.recordCrash(RoCrashSignals.nativeCrash(sdkId: 0, rawStack: "stack-2"))
        let third = breaker.recordCrash(RoCrashSignals.nativeCrash(sdkId: 0, rawStack: "stack-3"))

        guard case .permanentlyTripped = third else {
            XCTFail("第 3 次应当永久熔断，实际：\(third)")
            return
        }
        XCTAssertTrue(breaker.isPermanentlyDisabled(sdkId: 0), "应当已永久熔断")
        XCTAssertEqual(breaker.consecutiveFailures(sdkId: 0), 3, "连续失败次数应当是 3")
        XCTAssertTrue(
            alerts.contains { $0.kind == .crashPermanentTrip },
            "永久熔断必须告警，实际告警：\(alerts)"
        )

        // 永久熔断后 **任何一次启动** 都禁用它。
        let nextLaunch = CrashCircuitBreaker(store: store)
        let state = nextLaunch.onLaunch()
        XCTAssertTrue(state.disabledSdkIds.contains(0), "永久熔断的 SDK 每次启动都要禁用")
        XCTAssertTrue(state.permanentlyDisabledSdkIds.contains(0), "应当记为永久禁用")
    }

    /// 初始化成功一次 → 连续失败计数清零。
    func testSuccessResetsTheConsecutiveCounter() {
        let store = InMemoryCrashStateStore()
        let breaker = CrashCircuitBreaker(store: store)
        breaker.onLaunch()

        breaker.recordCrash(RoCrashSignals.nativeCrash(sdkId: 0, rawStack: "stack-1"))
        XCTAssertEqual(breaker.consecutiveFailures(sdkId: 0), 1)

        breaker.onSuccess(0)
        XCTAssertEqual(breaker.consecutiveFailures(sdkId: 0), 0, "初始化成功后计数必须清零")
        XCTAssertFalse(breaker.isPermanentlyDisabled(sdkId: 0))
    }

    /// 手动复位是 **解除永久熔断的唯一通路**。
    func testManualResetClearsThePermanentTrip() {
        let store = InMemoryCrashStateStore()
        let breaker = CrashCircuitBreaker(store: store)
        breaker.onLaunch()
        breaker.recordCrash(RoCrashSignals.nativeCrash(sdkId: 0, rawStack: "s1"))
        breaker.recordCrash(RoCrashSignals.nativeCrash(sdkId: 0, rawStack: "s2"))
        breaker.recordCrash(RoCrashSignals.nativeCrash(sdkId: 0, rawStack: "s3"))
        XCTAssertTrue(breaker.isPermanentlyDisabled(sdkId: 0))

        breaker.reset(0)
        XCTAssertFalse(breaker.isPermanentlyDisabled(sdkId: 0), "手动复位必须解除永久熔断")
        XCTAssertEqual(breaker.consecutiveFailures(sdkId: 0), 0)

        let nextLaunch = CrashCircuitBreaker(store: store)
        let state = nextLaunch.onLaunch()
        XCTAssertFalse(state.disabledSdkIds.contains(0), "复位后不再禁用")
    }

    /// 崩溃上报 `ro.sdk.circuit.open`（consecutive_failures / fault_domain / stack_digest）。
    func testCrashEmitsCircuitOpenTelemetry() {
        let clock = ManualRoClock()
        let transport = CallbackTelemetryTransport { _ in true }
        let telemetry = RoTelemetry(
            clock: clock,
            store: InMemoryRoTelemetryStore(),
            transport: transport,
            session: SessionContext(sessionId: "crash-session")
        )
        let breaker = CrashCircuitBreaker(store: InMemoryCrashStateStore(), telemetry: telemetry)
        breaker.onLaunch()
        breaker.recordCrash(RoCrashSignals.nativeCrash(sdkId: 2, rawStack: "stack"))
        telemetry.flush(force: true)

        let events = transport.sentBatches
            .flatMap { $0 }
            .filter { $0.record.eventType == RoTelemetryEventType.sdkCircuitOpen.rawValue }
        XCTAssertEqual(events.count, 1, "应当上报一条 ro.sdk.circuit.open")
        guard let first = events.first else { return }
        let fields = first.record.fields

        XCTAssertEqual(fields[RoTelemetryField.consecutiveFailures.rawValue], .uint(1), "consecutive_failures 应当是 1")
        XCTAssertEqual(fields[RoTelemetryField.faultDomain.rawValue], .string(RoFaultDomain.native), "fault_domain 应当是 native")
        XCTAssertNotNil(fields[RoTelemetryField.stackDigest.rawValue], "stack_digest 应当存在")
        XCTAssertEqual(fields[RoTelemetryField.sdkId.rawValue], .uint(2), "sdk_id 应当正确")
    }

    /// `stack_digest` **只上报摘要**：原始堆栈绝不出现在事件里，也绝不落盘。
    func testStackDigestNeverLeaksTheRawStack() {
        let clock = ManualRoClock()
        let transport = CallbackTelemetryTransport { _ in true }
        let telemetry = RoTelemetry(
            clock: clock,
            store: InMemoryRoTelemetryStore(),
            transport: transport,
            session: SessionContext(sessionId: "crash-session-2")
        )
        let store = InMemoryCrashStateStore()
        let breaker = CrashCircuitBreaker(store: store, telemetry: telemetry)
        breaker.onLaunch()

        let rawStack = "#00 pc 0000 libnative.so (crash+32) SIGSEGV code=1 addr=0"
        breaker.recordCrash(RoCrashSignals.nativeCrash(sdkId: 2, rawStack: rawStack))
        telemetry.flush(force: true)

        let events = transport.sentBatches
            .flatMap { $0 }
            .filter { $0.record.eventType == RoTelemetryEventType.sdkCircuitOpen.rawValue }
        XCTAssertEqual(events.count, 1)
        guard let first = events.first else { return }
        let fields = first.record.fields

        // 事件里绝不能出现原始堆栈。
        for (key, value) in fields {
            let text = key + " " + GovernTests.textOf(value)
            XCTAssertFalse(text.contains("SIGSEGV"), "事件里绝不能出现原始堆栈")
            XCTAssertFalse(text.contains("libnative"), "事件里绝不能出现原始堆栈")
        }
        guard let digestValue = fields[RoTelemetryField.stackDigest.rawValue] else {
            XCTFail("stack_digest 应当存在")
            return
        }
        guard case .string(let digest) = digestValue else {
            XCTFail("stack_digest 应当是字符串")
            return
        }
        XCTAssertNotEqual(digest, rawStack, "stack_digest 必须是摘要而不是原文")
        XCTAssertEqual(digest.count, RoStackDigest.maxLength, "摘要应当是 64 位十六进制")

        // 落盘状态里也不能有原始堆栈。
        guard let persisted = store.read() else {
            XCTFail("状态应当落盘")
            return
        }
        XCTAssertFalse(persisted.contains("SIGSEGV"), "落盘状态里不能有原始堆栈")
        XCTAssertFalse(persisted.contains("libnative"), "落盘状态里不能有原始堆栈")
    }

    /// java 故障域也走同一套熔断状态机（与 HealthGuard 互补）。
    func testJavaFaultDomainUsesTheSameStateMachine() {
        let breaker = CrashCircuitBreaker(store: InMemoryCrashStateStore())
        breaker.onLaunch()
        let verdict = breaker.recordCrash(RoCrashSignals.javaException(sdkId: 1, rawStack: "java.lang.IllegalStateException"))
        guard case .circuitOpened = verdict else {
            XCTFail("java 故障域同样打开熔断")
            return
        }
        XCTAssertEqual(breaker.consecutiveFailures(sdkId: 1), 1, "java 故障域也要记账")
    }

    /// objc 故障域同样可用（iOS 侧最常见的可捕获异常）。
    func testObjcFaultDomainIsAvailable() {
        let breaker = CrashCircuitBreaker(store: InMemoryCrashStateStore())
        breaker.onLaunch()
        let verdict = breaker.recordCrash(RoCrashSignals.objcException(sdkId: 1, rawStack: "NSInvalidArgumentException"))
        guard case .circuitOpened = verdict else {
            XCTFail("objc 故障域同样打开熔断")
            return
        }
        XCTAssertEqual(breaker.consecutiveFailures(sdkId: 1), 1)
    }

    // MARK: - 远程策略：轮询间隔

    /// 轮询间隔默认 60s，且 **上限就是 60s**（≤60s 生效）。
    func testPollIntervalIsClampedToSixtySeconds() {
        let client = makeClient(intervalMs: RemotePolicyClient.defaultIntervalMs)
        XCTAssertEqual(client.pollIntervalMs, 60_000, "默认间隔应当是 60s")
        XCTAssertEqual(RemotePolicyClient.maxIntervalMs, 60_000, "上限应当是 60s")

        let tooLong = makeClient(intervalMs: 600_000)
        XCTAssertEqual(tooLong.pollIntervalMs, 60_000, "超过 60s 的间隔必须被夹到 60s")

        let tooShort = makeClient(intervalMs: 10)
        XCTAssertEqual(tooShort.pollIntervalMs, 1_000, "过短的间隔必须被夹到下限")
    }

    // MARK: - 远程策略：应用

    /// 合法的动态覆盖被接受、应用并缓存。
    func testValidPolicyIsAppliedAndCached() {
        let cache = InMemoryRemotePolicyCache()
        let gate = SdkDisableRegistry()
        let applier = RemotePolicyApplier(gate: gate)
        let policyText = RemotePolicyCodec.encode(
            RemotePolicy(
                planId: localPlanId,
                staticHash: localStaticHash,
                overrides: [RemoteOverride(sdkId: 1, enabled: false)]
            )
        )
        let client = RemotePolicyClient(
            fetcher: { policyText },
            cache: cache,
            applier: applier,
            localPlanId: localPlanId,
            localStaticHash: localStaticHash,
            intervalMs: 60_000
        )

        let outcome = client.pollOnce()
        guard case .applied = outcome else {
            XCTFail("应当被接受，实际：\(outcome)")
            return
        }
        XCTAssertNotNil(cache.read(), "通过校验的策略应当被缓存")
        XCTAssertTrue(gate.isDisabled(sdkId: 1), "enabled = 0 的 SDK 应当被禁用")
        XCTAssertEqual(gate.reasonOf(sdkId: 1), RoReason.disabled.rawValue, "禁用原因应当是 disabled")
    }

    /// 离线 → 回退到 **本地缓存策略**。
    func testOfflineFallsBackToTheCachedPolicy() {
        let cache = InMemoryRemotePolicyCache()
        let gate = SdkDisableRegistry()
        let applier = RemotePolicyApplier(gate: gate)
        let policyText = RemotePolicyCodec.encode(
            RemotePolicy(
                planId: localPlanId,
                staticHash: localStaticHash,
                overrides: [RemoteOverride(sdkId: 1, enabled: false)]
            )
        )
        cache.write(policyText)

        var offline = true
        let client = RemotePolicyClient(
            fetcher: {
                if offline { return nil }
                return policyText
            },
            cache: cache,
            applier: applier,
            localPlanId: localPlanId,
            localStaticHash: localStaticHash
        )

        let outcome = client.pollOnce()
        guard case .fallback = outcome else {
            XCTFail("离线应当回退到缓存策略，实际：\(outcome)")
            return
        }
        XCTAssertTrue(gate.isDisabled(sdkId: 1), "缓存策略应当仍然生效")

        offline = false
        let online = client.pollOnce()
        guard case .applied = online else {
            XCTFail("恢复在线后应当应用策略，实际：\(online)")
            return
        }
    }

    /// 试图修改静态段 → **整份拒绝 + 告警**，缓存策略保留。
    func testStaticSectionTamperingIsRejectedWholesale() {
        let cache = InMemoryRemotePolicyCache()
        let gate = SdkDisableRegistry()
        let applier = RemotePolicyApplier(gate: gate)
        var alerts: [RoAlert] = []

        // 先放一份合法缓存策略（SDK 1 被禁用）。
        let goodPolicy = RemotePolicy(
            planId: localPlanId,
            staticHash: localStaticHash,
            overrides: [RemoteOverride(sdkId: 1, enabled: false)]
        )
        let goodText = RemotePolicyCodec.encode(goodPolicy)
        cache.write(goodText)
        applier.apply(goodPolicy)

        // 恶意策略：试图改静态段（requires_mask）。
        let badText = "{\"protocol_version\":1,\"plan_id\":\"\(localPlanId)\","
            + "\"static_hash\":\"\(localStaticHash)\","
            + "\"overrides\":[{\"sdk_id\":1,\"requires_mask\":3}]}"

        let client = RemotePolicyClient(
            fetcher: { badText },
            cache: cache,
            applier: applier,
            localPlanId: localPlanId,
            localStaticHash: localStaticHash,
            alertSink: { alerts.append($0) }
        )

        let outcome = client.pollOnce()
        guard case .rejected = outcome else {
            XCTFail("改静态段的策略必须被拒绝，实际：\(outcome)")
            return
        }
        XCTAssertTrue(
            alerts.contains { $0.kind == .remotePolicyRejected },
            "被拒绝必须告警，实际告警：\(alerts)"
        )
        XCTAssertEqual(cache.read(), goodText, "被拒绝的策略不许覆盖缓存")
        XCTAssertTrue(gate.isDisabled(sdkId: 1), "上一份合法策略必须继续生效")
    }

    /// `plan_id` / `static_hash` 与本地计划不一致 → 整份拒绝。
    func testPolicyForAnotherPlanIsRejected() {
        let gate = SdkDisableRegistry()
        let client = RemotePolicyClient(
            fetcher: {
                RemotePolicyCodec.encode(
                    RemotePolicy(planId: "other-plan", staticHash: self.localStaticHash, overrides: [])
                )
            },
            cache: InMemoryRemotePolicyCache(),
            applier: RemotePolicyApplier(gate: gate),
            localPlanId: localPlanId,
            localStaticHash: localStaticHash
        )
        let outcome = client.pollOnce()
        guard case .rejected = outcome else {
            XCTFail("不属于本地计划的策略必须被拒绝")
            return
        }
    }

    /// `static_hash` 不一致 → 整份拒绝。
    func testPolicyWithMismatchedStaticHashIsRejected() {
        let client = RemotePolicyClient(
            fetcher: {
                RemotePolicyCodec.encode(
                    RemotePolicy(planId: self.localPlanId, staticHash: "deadbeef", overrides: [])
                )
            },
            cache: InMemoryRemotePolicyCache(),
            applier: RemotePolicyApplier(gate: SdkDisableRegistry()),
            localPlanId: localPlanId,
            localStaticHash: localStaticHash
        )
        let outcome = client.pollOnce()
        guard case .rejected = outcome else {
            XCTFail("静态段不一致的策略必须被拒绝")
            return
        }
    }

    /// 远程 kill-switch 生效 → 全部 SDK 都不初始化。
    func testKillSwitchDisablesEverySdk() {
        let gate = SdkDisableRegistry()
        let applier = RemotePolicyApplier(gate: gate)
        let client = RemotePolicyClient(
            fetcher: {
                RemotePolicyCodec.encode(
                    RemotePolicy(
                        planId: self.localPlanId,
                        staticHash: self.localStaticHash,
                        overrides: [],
                        killSwitch: true
                    )
                )
            },
            cache: InMemoryRemotePolicyCache(),
            applier: applier,
            localPlanId: localPlanId,
            localStaticHash: localStaticHash
        )
        client.pollOnce()
        XCTAssertTrue(gate.killSwitch, "全局急停应当打开")
        XCTAssertTrue(gate.isDisabled(sdkId: 0), "急停时任何 SDK 都不该初始化")
        XCTAssertEqual(gate.reasonOf(sdkId: 0), RoReason.disabled.rawValue, "禁用原因应当是 disabled")
    }

    /// 策略更新后 **精确回收** 上一份策略禁用的 SDK。
    func testPolicyUpdateReclaimsThePreviouslyDisabledSdk() {
        let gate = SdkDisableRegistry()
        let applier = RemotePolicyApplier(gate: gate)
        applier.apply(
            RemotePolicy(
                planId: localPlanId,
                staticHash: localStaticHash,
                overrides: [RemoteOverride(sdkId: 1, enabled: false)]
            )
        )
        XCTAssertTrue(gate.isDisabled(sdkId: 1))

        applier.apply(
            RemotePolicy(
                planId: localPlanId,
                staticHash: localStaticHash,
                overrides: []
            )
        )
        XCTAssertFalse(gate.isDisabled(sdkId: 1), "新策略不再禁用它 → 必须重新启用")
    }

    // MARK: - 远程策略：并发

    /// `setKillSwitch` 必须与状态更新在**同一个临界区**：第一份策略「卡在急停」期间，
    /// 第二份 `apply` 不得完成（否则先到的状态会被迟到的急停覆盖）。
    func testApplyKeepsTheKillSwitchInsideTheCriticalSection() {
        let gate = BlockingKillSwitchGate()
        let applier = RemotePolicyApplier(gateSink: gate)
        let first = RemotePolicy(
            planId: localPlanId,
            staticHash: localStaticHash,
            overrides: [RemoteOverride(sdkId: 1, enabled: false)],
            killSwitch: true
        )
        let second = RemotePolicy(
            planId: localPlanId,
            staticHash: localStaticHash,
            overrides: [RemoteOverride(sdkId: 2, enabled: false)],
            killSwitch: false
        )

        let firstGroup = DispatchGroup()
        firstGroup.enter()
        DispatchQueue.global().async {
            applier.apply(first)
            firstGroup.leave()
        }
        XCTAssertEqual(
            gate.killSwitchEntered.wait(timeout: .now() + 2), .success,
            "第一份策略应当走到 setKillSwitch"
        )

        let secondGroup = DispatchGroup()
        secondGroup.enter()
        DispatchQueue.global().async {
            applier.apply(second)
            secondGroup.leave()
        }

        // 修复前：第一份在 unlock 之后才 setKillSwitch（未持锁）→ 第二份能立刻完成；
        // 修复后：第一份仍持有 applier 锁 → 第二份必须等它放行。
        let secondFinishedEarly = secondGroup.wait(timeout: .now() + 0.3) == .success
        gate.releaseKillSwitch.signal()
        let firstExited = firstGroup.wait(timeout: .now() + 2) == .success
        let secondExited = secondGroup.wait(timeout: .now() + 2) == .success

        if secondFinishedEarly {
            XCTFail("并发 apply 必须串行：setKillSwitch 在临界区内，第二份策略不得在第一份结束前完成")
            return
        }
        XCTAssertTrue(firstExited, "第一份策略应当完成")
        XCTAssertTrue(secondExited, "第二份策略应当完成")

        // 第二份最后拿到锁 → 最终状态必须是第二份（kill_switch = false），不能残留第一份的急停。
        XCTAssertFalse(gate.killSwitch, "最终策略 kill_switch=false 必须落闸（不许残留上一份的 kill_switch）")
        XCTAssertEqual(applier.currentPolicy(), second, "当前策略必须是第二份")
        XCTAssertFalse(gate.isDisabled(1), "第一份禁用的 SDK 必须被精确回收")
        XCTAssertTrue(gate.isDisabled(2), "第二份禁用的 SDK 必须落闸")
    }

    /// `onApplied` 必须在**锁外**：回调阻塞期间，其他线程仍能读 `currentPolicy()`。
    func testOnAppliedRunsOutsideTheLock() {
        let gate = SdkDisableRegistry()
        let callbackEntered = DispatchSemaphore(value: 0)
        let releaseCallback = DispatchSemaphore(value: 0)
        let applier = RemotePolicyApplier(gate: gate, onApplied: { _ in
            callbackEntered.signal()
            _ = releaseCallback.wait(timeout: .now() + 5)
        })
        let policy = RemotePolicy(
            planId: localPlanId,
            staticHash: localStaticHash,
            overrides: [RemoteOverride(sdkId: 1, enabled: false)]
        )

        let applyDone = DispatchSemaphore(value: 0)
        DispatchQueue.global().async {
            applier.apply(policy)
            applyDone.signal()
        }
        XCTAssertEqual(
            callbackEntered.wait(timeout: .now() + 2), .success,
            "onApplied 应当被调用"
        )

        // 回调还阻塞着：如果 onApplied 持锁调用，下面的读策略线程会被卡住。
        let observed = LockedBox<RemotePolicy?>(nil)
        let readDone = DispatchSemaphore(value: 0)
        DispatchQueue.global().async {
            observed.set(applier.currentPolicy())
            readDone.signal()
        }
        let readBeforeRelease = readDone.wait(timeout: .now() + 2)
        releaseCallback.signal()
        XCTAssertEqual(
            readBeforeRelease, .success,
            "onApplied 回调阻塞期间 currentPolicy() 必须仍可读（回调必须在锁外）"
        )
        XCTAssertEqual(applyDone.wait(timeout: .now() + 2), .success, "apply 应当完成")
        if readBeforeRelease == .success {
            XCTAssertEqual(observed.value, policy, "读到的应当是刚应用的那份策略")
        }
    }

    /// 并发 `apply` 与读策略：不得抛错、不得读到半更新对象，收尾后闸门与最终策略逐项一致。
    func testConcurrentApplyAndReadsKeepGateConsistent() {
        let gate = SdkDisableRegistry(sdkIds: [0, 1, 2, 3])
        let applier = RemotePolicyApplier(gate: gate)
        let plan = RoPlan(
            entries: [
                RoSdkEntry(sdkId: 0, priority: 10, trigger: RoTrigger.firstFrame.rawValue),
                RoSdkEntry(sdkId: 1, priority: 20, trigger: RoTrigger.idle.rawValue),
            ]
        )
        let policyA = RemotePolicy(
            planId: localPlanId,
            staticHash: localStaticHash,
            overrides: [RemoteOverride(sdkId: 1, priority: 11, enabled: false)],
            killSwitch: false
        )
        let policyB = RemotePolicy(
            planId: localPlanId,
            staticHash: localStaticHash,
            overrides: [
                RemoteOverride(sdkId: 2, priority: 22, enabled: false),
                RemoteOverride(sdkId: 3, priority: 33),
            ],
            killSwitch: true
        )

        let errors = LockedBox<[String]>([])
        let group = DispatchGroup()
        let start = DispatchSemaphore(value: 0)

        for writerId in 0..<2 {
            DispatchQueue.global().async(group: group) {
                start.wait()
                for index in 0..<600 {
                    applier.apply((index + writerId) % 2 == 0 ? policyA : policyB)
                }
            }
        }
        for _ in 0..<2 {
            DispatchQueue.global().async(group: group) {
                start.wait()
                for _ in 0..<600 {
                    if let policy = applier.currentPolicy(), policy != policyA && policy != policyB {
                        errors.update { $0.append("读策略读到半更新对象：\(policy)") }
                    }
                    let overrides = applier.currentOverrides()
                    if overrides != policyA.overrides && overrides != policyB.overrides {
                        errors.update { $0.append("覆盖表快照必须是某一整份策略：\(overrides)") }
                    }
                    _ = applier.overlay(plan)
                }
            }
        }

        for _ in 0..<4 {
            start.signal()
        }
        XCTAssertEqual(group.wait(timeout: .now() + 20), .success, "并发 apply / 读线程必须在 20s 内结束")
        XCTAssertEqual(errors.value, [], "并发访问策略应用器不得抛错或读到半更新对象，实际：\(errors.value)")

        // 收敛到最后一份确定性策略：闸门必须与最终策略逐项一致（不许有陈旧禁用残留）。
        let finalPolicy = RemotePolicy(
            planId: localPlanId,
            staticHash: localStaticHash,
            overrides: [RemoteOverride(sdkId: 1, enabled: false)],
            killSwitch: false
        )
        applier.apply(finalPolicy)
        XCTAssertEqual(gate.disabledSdkIds(), [1], "闸门只应保留最终策略禁用的 SDK")
        XCTAssertFalse(gate.killSwitch, "最终策略 kill_switch=false 必须落闸")
        XCTAssertEqual(applier.currentPolicy(), finalPolicy, "当前策略必须是最后应用的那一份")
        XCTAssertEqual(applier.currentOverrides(), finalPolicy.overrides, "当前覆盖表必须是最后一份")
    }

    /// 动态覆盖能改 trigger / priority（只改动态段）。
    func testDynamicOverrideChangesTriggerAndPriority() {
        let plan = RoPlan(
            entries: [
                RoSdkEntry(sdkId: 0, priority: 10, trigger: RoTrigger.firstFrame.rawValue),
            ]
        )
        let overlaid = RemotePlanOverlay.apply(
            plan,
            overrides: [RemoteOverride(sdkId: 0, trigger: RoTrigger.idle.rawValue, priority: 99)]
        )
        XCTAssertEqual(overlaid.entries[0].trigger, RoTrigger.idle.rawValue, "trigger 覆盖应当生效")
        XCTAssertEqual(overlaid.entries[0].priority, 99, "priority 覆盖应当生效")
        // 原计划不受影响（**不改入参**）。
        XCTAssertEqual(plan.entries[0].trigger, RoTrigger.firstFrame.rawValue, "原计划不许被改")
        XCTAssertEqual(plan.entries[0].priority, 10, "原计划不许被改")
    }

    // MARK: - 远程策略：线格式

    /// 覆盖表的 **键白名单**：出现静态段字段 → 整份拒绝。
    func testCodecRejectsUnknownKeys() {
        let text = "{\"protocol_version\":1,\"plan_id\":\"p\",\"static_hash\":\"h\","
            + "\"overrides\":[{\"sdk_id\":1,\"enabled\":0}],\"extra\":1}"
        guard case .rejected = RemotePolicyCodec.parse(text) else {
            XCTFail("出现未知顶层键必须整份拒绝")
            return
        }
    }

    /// `sdk_id` 越界 → 整份拒绝。
    func testCodecRejectsOutOfRangeSdkId() {
        let text = "{\"protocol_version\":1,\"plan_id\":\"p\",\"static_hash\":\"h\","
            + "\"overrides\":[{\"sdk_id\":99}]}"
        guard case .rejected = RemotePolicyCodec.parse(text) else {
            XCTFail("sdk_id 越界必须整份拒绝")
            return
        }
    }

    /// 协议版本不对 → 整份拒绝。
    func testCodecRejectsWrongProtocolVersion() {
        let text = "{\"protocol_version\":2,\"plan_id\":\"p\",\"static_hash\":\"h\"}"
        guard case .rejected = RemotePolicyCodec.parse(text) else {
            XCTFail("协议版本不对必须整份拒绝")
            return
        }
    }

    /// 编码 → 解析 **往返一致**。
    func testCodecRoundTrip() {
        let policy = RemotePolicy(
            planId: localPlanId,
            staticHash: localStaticHash,
            overrides: [
                RemoteOverride(
                    sdkId: 3,
                    trigger: RoTrigger.idle.rawValue,
                    priority: 50,
                    enabled: false,
                    conditionTimeoutMs: 1500
                ),
            ],
            killSwitch: true
        )
        let text = RemotePolicyCodec.encode(policy)
        guard case .ok(let parsed) = RemotePolicyCodec.parse(text) else {
            XCTFail("自己编码的策略必须能解析回来：\(text)")
            return
        }
        XCTAssertEqual(parsed.planId, policy.planId)
        XCTAssertEqual(parsed.staticHash, policy.staticHash)
        XCTAssertTrue(parsed.killSwitch)
        XCTAssertEqual(parsed.overrides.count, 1)
        XCTAssertEqual(parsed.overrides[0].sdkId, 3)
        XCTAssertEqual(parsed.overrides[0].trigger, RoTrigger.idle.rawValue)
        XCTAssertEqual(parsed.overrides[0].priority, 50)
        XCTAssertEqual(parsed.overrides[0].enabled, false)
        XCTAssertEqual(parsed.overrides[0].conditionTimeoutMs, 1500)
    }

    // MARK: - 内部

    /// 建一个只关心轮询间隔的客户端。
    private func makeClient(intervalMs: UInt64) -> RemotePolicyClient {
        RemotePolicyClient(
            fetcher: { nil },
            cache: InMemoryRemotePolicyCache(),
            applier: RemotePolicyApplier(gate: SdkDisableRegistry()),
            localPlanId: localPlanId,
            localStaticHash: localStaticHash,
            intervalMs: intervalMs
        )
    }

    /// 遥测字段值的文本形态。
    private static func textOf(_ value: RoTelemetryValue) -> String {
        switch value {
        case .string(let text): return text
        case .uint(let number): return String(number)
        case .bool(let flag): return flag ? "true" : "false"
        }
    }
}

/// 可阻塞第一次 `setKillSwitch` 的假闸门（确定性复现「急停在锁外」窗口）。
private final class BlockingKillSwitchGate: RemotePolicyGate {

    private let lock = NSLock()
    private var storedKillSwitch = false
    private var disabled: Set<Int> = []
    private var blockedOnce = false

    /// 第一次 `setKillSwitch` 进入时通知测试。
    let killSwitchEntered = DispatchSemaphore(value: 0)

    /// 测试放行第一次 `setKillSwitch`。
    let releaseKillSwitch = DispatchSemaphore(value: 0)

    func enable(_ sdkId: Int) {
        lock.lock()
        disabled.remove(sdkId)
        lock.unlock()
    }

    func disable(_ sdkId: Int, reason: UInt32) {
        lock.lock()
        disabled.insert(sdkId)
        lock.unlock()
    }

    func setKillSwitch(_ on: Bool) {
        lock.lock()
        let shouldBlock = !blockedOnce
        blockedOnce = true
        lock.unlock()
        if shouldBlock {
            killSwitchEntered.signal()
            _ = releaseKillSwitch.wait(timeout: .now() + 5)
        }
        lock.lock()
        storedKillSwitch = on
        lock.unlock()
    }

    func isDisabled(_ sdkId: Int) -> Bool {
        lock.lock()
        defer { lock.unlock() }
        return storedKillSwitch || disabled.contains(sdkId)
    }

    var killSwitch: Bool {
        lock.lock()
        defer { lock.unlock() }
        return storedKillSwitch
    }
}

/// 线程安全的盒子（并发用例跨线程传结果 / 收集错误用）。
private final class LockedBox<T> {

    private let lock = NSLock()
    private var stored: T

    init(_ initial: T) {
        stored = initial
    }

    func set(_ value: T) {
        lock.lock()
        stored = value
        lock.unlock()
    }

    func update(_ body: (inout T) -> Void) {
        lock.lock()
        body(&stored)
        lock.unlock()
    }

    var value: T {
        lock.lock()
        defer { lock.unlock() }
        return stored
    }
}
