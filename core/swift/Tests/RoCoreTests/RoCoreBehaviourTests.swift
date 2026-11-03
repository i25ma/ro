import XCTest
import RoCoreKit

/// RO Core 的 **行为** 测试（core-abi.md §5.1 的每一条分支）。
///
/// 这些用例是 Swift 端与 Kotlin 端 **行为一致** 的主要证据；
/// 逐条对应关系见 `PARITY.md`。
final class RoCoreBehaviourTests: XCTestCase {

    // MARK: - 辅助

    private func entry(
        _ sdkId: UInt32,
        trigger: UInt32 = RoTrigger.firstFrame.rawValue,
        priority: UInt32 = 100,
        requiresConsent: UInt32 = 0,
        requiresLogin: UInt32 = 0,
        onConditionTimeout: UInt32 = RoConditionTimeout.skip.rawValue,
        depsMask: UInt32 = 0,
        enabled: UInt32 = 1
    ) -> RoSdkEntry {
        RoSdkEntry(
            sdkId: sdkId,
            priority: priority,
            trigger: trigger,
            requiresConsent: requiresConsent,
            requiresLogin: requiresLogin,
            onMainThread: 0,
            timeoutMs: 200,
            conditionTimeoutMs: 0,
            onConditionTimeout: onConditionTimeout,
            depsMask: depsMask,
            enabled: enabled
        )
    }

    @discardableResult
    private func run(
        _ plan: RoPlan?,
        state: RoState,
        event: RoEvent = .firstFrame,
        nowMs: UInt64 = 0
    ) -> [RoAction] {
        var actions: [RoAction] = []
        let ok = RoCore.onEvent(plan: plan, event: event, nowMs: nowMs, state: state, into: &actions)
        XCTAssertTrue(ok, "合法输入应当返回 true")
        return actions
    }

    private func triples(_ actions: [RoAction]) -> [(UInt32, UInt32, UInt32)] {
        actions.map { ($0.action, $0.sdkId, $0.reason) }
    }

    /// 断言「动作三元组序列」相等。
    ///
    /// ⚠️ **为什么不能直接用 `XCTAssertEqual`**：Swift 的 **元组不满足 `Equatable`**
    /// （SE-0283 的元组一致性至今没有落地，Swift 5 与 Swift 6 语言模式都一样），
    /// 而 `XCTAssertEqual` 要求 `T: Equatable` —— 所以 `[(UInt32, UInt32, UInt32)]`
    /// 这种数组在编译期就报 `cannot conform to 'Equatable'`。
    /// 这里改为 **逐元素比较**，失败时把 **期望** 与 **实际** 都打出来，
    /// 并指出 **第几条** 不一致。
    private func assertTriples(
        _ actual: [(UInt32, UInt32, UInt32)],
        _ expected: [(UInt32, UInt32, UInt32)],
        _ message: String = "",
        file: StaticString = #filePath,
        line: UInt = #line
    ) {
        if actual.count != expected.count {
            XCTFail(
                "动作条数不一致：期望 \(expected.count) 条，实际 \(actual.count) 条。"
                    + "期望 \(expected)，实际 \(actual)。\(message)",
                file: file,
                line: line
            )
            return
        }
        for (index, pair) in actual.enumerated() {
            let want = expected[index]
            if pair.0 != want.0 || pair.1 != want.1 || pair.2 != want.2 {
                XCTFail(
                    "第 \(index) 条动作不一致：期望 (\(want.0), \(want.1), \(want.2))，"
                        + "实际 (\(pair.0), \(pair.1), \(pair.2))。\(message)",
                    file: file,
                    line: line
                )
            }
        }
    }

    // MARK: - 同意门闩

    func testConsentGrantedProducesInit() {
        let plan = RoPlan(entries: [entry(0, trigger: RoTrigger.consent.rawValue, requiresConsent: 1)])
        let state = RoState(consentState: RoConsentState.granted.rawValue, triggeredMask: 0b0001)
        assertTriples(triples(run(plan, state: state)), [(1, 0, 8)])
    }

    func testConsentDeniedProducesSkipWithReasonOne() {
        let plan = RoPlan(entries: [entry(0, trigger: RoTrigger.consent.rawValue, requiresConsent: 1)])
        let state = RoState(consentState: RoConsentState.denied.rawValue, triggeredMask: 0b0001)
        assertTriples(triples(run(plan, state: state)), [(2, 0, 1)])
    }

    func testConsentUnknownProducesSkipWithReasonTwo() {
        let plan = RoPlan(entries: [entry(0, trigger: RoTrigger.consent.rawValue, requiresConsent: 1)])
        let state = RoState(consentState: RoConsentState.unknown.rawValue, triggeredMask: 0b0001)
        assertTriples(triples(run(plan, state: state)), [(2, 0, 2)])
    }

    /// 同意门闩 **先于** trigger 检查：trigger 没到也照样 skip（合规优先）。
    func testConsentFailureSkipsBeforeTriggerCheck() {
        let plan = RoPlan(entries: [entry(0, trigger: RoTrigger.consent.rawValue, requiresConsent: 1)])
        let state = RoState(consentState: RoConsentState.denied.rawValue, triggeredMask: 0)
        assertTriples(triples(run(plan, state: state)), [(2, 0, 1)])
    }

    // MARK: - 登录条件

    func testLoginPendingProducesNoAction() {
        let plan = RoPlan(entries: [entry(1, requiresLogin: 1)])
        let state = RoState(loginState: RoLoginState.unknown.rawValue, triggeredMask: 0b0010)
        XCTAssertTrue(run(plan, state: state).isEmpty)
    }

    func testLoginGrantedProducesInit() {
        let plan = RoPlan(entries: [entry(1, requiresLogin: 1)])
        let state = RoState(loginState: RoLoginState.loggedIn.rawValue, triggeredMask: 0b0010)
        assertTriples(triples(run(plan, state: state)), [(1, 1, 9)])
    }

    /// 登出 **不等于** 永久拒绝：保持 pending，**不产出 skip**。
    func testLogoutStaysPendingAndDoesNotSkip() {
        let plan = RoPlan(entries: [entry(1, requiresLogin: 1)])
        let state = RoState(loginState: RoLoginState.loggedOut.rawValue, triggeredMask: 0b0010)
        XCTAssertTrue(run(plan, state: state).isEmpty, "登出必须保持 pending，不能产出 skip")
    }

    /// 登出 + `init_anyway` → 直接 init，**跳过 trigger 检查**。
    func testLogoutWithInitAnywayInitialisesAndSkipsTriggerCheck() {
        let plan = RoPlan(entries: [entry(1, requiresLogin: 1, onConditionTimeout: RoConditionTimeout.initAnyway.rawValue)])
        // triggeredMask = 0：trigger 从未到达，但 init_anyway 允许直接初始化。
        let state = RoState(loginState: RoLoginState.loggedOut.rawValue, triggeredMask: 0)
        assertTriples(triples(run(plan, state: state)), [(1, 1, 9)])
    }

    /// 登出 + `skip` → 仍然 pending。
    func testLogoutWithSkipStaysPending() {
        let plan = RoPlan(entries: [entry(1, requiresLogin: 1, onConditionTimeout: RoConditionTimeout.skip.rawValue)])
        let state = RoState(loginState: RoLoginState.loggedOut.rawValue, triggeredMask: 0b0010)
        XCTAssertTrue(run(plan, state: state).isEmpty)
    }

    // MARK: - 顺序依赖

    /// 同一趟里被依赖方 init 即视为满足，依赖方紧随其后 init。
    func testDependencySatisfiedWithinTheSamePass() {
        let plan = RoPlan(entries: [
            entry(0, trigger: RoTrigger.consent.rawValue, requiresConsent: 1),
            entry(1, depsMask: 0b1),
        ])
        let state = RoState(consentState: RoConsentState.granted.rawValue, triggeredMask: 0b0011)
        assertTriples(triples(run(plan, state: state)), [(1, 0, 8), (1, 1, 9)])
    }

    /// 依赖方还没执行 → 保持 pending（**不产出任何动作**）。
    func testDependencyPendingProducesNoAction() {
        let plan = RoPlan(entries: [
            entry(0, trigger: RoTrigger.consent.rawValue, requiresConsent: 1),
            entry(1, depsMask: 0b1),
        ])
        // 同意未授予 → sdk0 被 skip；sdk1 依赖它 → 连带 skip(reason=7)
        let denied = RoState(consentState: RoConsentState.denied.rawValue, triggeredMask: 0b0011)
        assertTriples(triples(run(plan, state: denied)), [(2, 0, 1), (2, 1, 7)])

        // 同意未授予但 sdk0 还没被评估（trigger 未到）→ 依赖方 **等**，不跳过
        let waiting = RoState(consentState: RoConsentState.granted.rawValue, triggeredMask: 0b0010)
        XCTAssertTrue(run(plan, state: waiting).isEmpty)
    }

    /// 跳过传染：被依赖方被跳过 → 依赖方 `depend_blocked(7)`。
    func testSkipCascadeProducesDependBlocked() {
        let plan = RoPlan(entries: [
            entry(0, trigger: RoTrigger.consent.rawValue, requiresConsent: 1),
            entry(1, depsMask: 0b1),
            entry(2, depsMask: 0b10),
        ])
        let state = RoState(consentState: RoConsentState.denied.rawValue, triggeredMask: 0b0011)
        assertTriples(triples(run(plan, state: state)), [(2, 0, 1), (2, 1, 7), (2, 2, 7)])
    }

    /// 跨事件的跳过传染：被依赖方在上一次事件里被跳过。
    func testSkipCascadeAcrossEventsUsesSkippedMask() {
        let plan = RoPlan(entries: [
            entry(0, trigger: RoTrigger.consent.rawValue, requiresConsent: 1),
            entry(1, depsMask: 0b1),
        ])
        // sdk0 在之前的事件里已被跳过 → sdk1 连带跳过
        let state = RoState(
            consentState: RoConsentState.denied.rawValue,
            skippedMask: 0b1,
            triggeredMask: 0b0011
        )
        assertTriples(triples(run(plan, state: state)), [(2, 1, 7)])
    }

    // MARK: - 禁用

    /// 被禁用 → **不产出任何动作**（连 skip 都没有）。
    func testDisabledSdkProducesNothingAtAll() {
        let plan = RoPlan(entries: [entry(0, enabled: 0)])
        let state = RoState(triggeredMask: 0b1111)
        XCTAssertTrue(run(plan, state: state).isEmpty)
    }

    /// 被依赖方被禁用 → 依赖方 **保持 pending**，不是跳过。
    ///
    /// > ⚠️ **冻结向量 v019 的文案与 expect 自相矛盾**：
    /// > 它的 `description` 与用例名都写着「the dependent is skipped with depend_blocked」，
    /// > 但它 **冻结的 `expect` 是 `[]`**（空动作集）。
    /// >
    /// > **以 `expect` 为准**（它才是行为契约，也是参考实现
    /// > `tools/gen_core_vectors.py` 的输出）：禁用 **不置 `local_skip`**，
    /// > 所以依赖方既没等到被依赖方执行、也没等到被依赖方被跳过 → **等**。
    /// >
    /// > ⚠️ 谁要是照着 **文案** 去「修正」行为，就会与冻结向量对不上。
    func testDisabledDependencyLeavesDependentPending() {
        let plan = RoPlan(entries: [
            entry(0, enabled: 0),
            entry(1, depsMask: 0b1),
        ])
        let state = RoState(triggeredMask: 0b0010)
        // 与 v021_disabled_dependency 的冻结 expect（[]）一致。
        XCTAssertTrue(run(plan, state: state).isEmpty)
    }

    // MARK: - trigger 闩锁

    /// trigger 是 **闩锁**：到达后永久成立，之后每个事件都重新评估。
    func testTriggerLatchIsPersistent() {
        let plan = RoPlan(entries: [entry(0)])
        XCTAssertTrue(run(plan, state: RoState(triggeredMask: 0)).isEmpty, "首帧前必须 pending")
        assertTriples(
            triples(run(plan, state: RoState(triggeredMask: 0b0010))),
            [(1, 0, 9)],
            "首帧后必须 init"
        )
        XCTAssertTrue(
            run(plan, state: RoState(executedMask: 0b1, triggeredMask: 0b0010)).isEmpty,
            "已经执行过就不再产出"
        )
    }

    /// 四个 trigger 各自命中时的 reason 是 8/9/10/11。
    func testTriggerReasonMatrix() {
        let cases: [(UInt32, UInt32, UInt32)] = [
            (RoTrigger.consent.rawValue, 8, 0b0001),
            (RoTrigger.firstFrame.rawValue, 9, 0b0010),
            (RoTrigger.idle.rawValue, 10, 0b0100),
            (RoTrigger.manual.rawValue, 11, 0b1000),
        ]
        for (trigger, reason, mask) in cases {
            let plan = RoPlan(entries: [entry(0, trigger: trigger)])
            let state = RoState(triggeredMask: mask)
            assertTriples(triples(run(plan, state: state)), [(1, 0, reason)])
        }
    }

    // MARK: - 幂等

    func testIdempotenceOnExecutedAndSkipped() {
        let plan = RoPlan(entries: [entry(0)])
        XCTAssertTrue(run(plan, state: RoState(executedMask: 0b1, triggeredMask: 0b0010)).isEmpty)
        XCTAssertTrue(run(plan, state: RoState(skippedMask: 0b1, triggeredMask: 0b0010)).isEmpty)
        XCTAssertTrue(
            run(plan, state: RoState(executedMask: 0b1, skippedMask: 0b1, triggeredMask: 0b0010)).isEmpty
        )
        assertTriples(triples(run(plan, state: RoState(triggeredMask: 0b0010))), [(1, 0, 9)])
    }

    // MARK: - 非法输入

    func testNilPlanReturnsFalseWithNoActions() {
        var actions: [RoAction] = [RoAction(action: 1, sdkId: 9, reason: 9)]
        let ok = RoCore.onEvent(plan: nil, event: .firstFrame, nowMs: 0, state: RoState(), into: &actions)
        XCTAssertFalse(ok)
        XCTAssertTrue(actions.isEmpty, "非法输入必须产出空动作集")
    }

    func testEntryCountAbove32IsRejectedWholesale() {
        let plan = RoPlan(entries: [entry(0)], entryCount: 99)
        var actions: [RoAction] = []
        let ok = RoCore.onEvent(plan: plan, event: .firstFrame, nowMs: 0, state: RoState(triggeredMask: 0b1111), into: &actions)
        XCTAssertFalse(ok)
        XCTAssertTrue(actions.isEmpty, "非法计划必须整体拒绝，绝不部分加载")
    }

    func testMoreThan32EntriesIsRejectedWholesale() {
        let entries = (0..<33).map { entry(UInt32($0)) }
        let plan = RoPlan(entries: entries, entryCount: 33)
        var actions: [RoAction] = []
        let ok = RoCore.onEvent(plan: plan, event: .firstFrame, nowMs: 0, state: RoState(triggeredMask: 0b1111), into: &actions)
        XCTAssertFalse(ok)
        XCTAssertTrue(actions.isEmpty)
    }

    func testEmptyPlanProducesNoActionButIsLegal() {
        let plan = RoPlan(entries: [])
        var actions: [RoAction] = []
        let ok = RoCore.onEvent(plan: plan, event: .firstFrame, nowMs: 0, state: RoState(triggeredMask: 0b1111), into: &actions)
        XCTAssertTrue(ok)
        XCTAssertTrue(actions.isEmpty)
    }

    // MARK: - 输出顺序

    /// 输出顺序严格等于 entries 数组顺序，**不按 priority 重排**。
    func testOutputOrderFollowsEntriesOrderNotPriority() {
        let plan = RoPlan(entries: [
            entry(2, priority: 5),
            entry(0, priority: 10),
            entry(1, priority: 30),
        ])
        let state = RoState(triggeredMask: 0b0010)
        assertTriples(triples(run(plan, state: state)), [(1, 2, 9), (1, 0, 9), (1, 1, 9)])
    }

    // MARK: - 不变量

    /// Core **永远** 不产出 reason 3/4/5，也不产出 action 3（core-abi §5.4）。
    func testCoreNeverProducesHostSideReasonsOrReportAction() {
        var plans: [RoPlan] = []
        for consent in UInt32(0)...2 {
            for login in UInt32(0)...2 {
                for trigger in UInt32(0)...3 {
                    for timeout in UInt32(0)...1 {
                        plans.append(RoPlan(entries: [
                            entry(0, trigger: trigger, requiresConsent: 1, requiresLogin: 1, onConditionTimeout: timeout),
                            entry(1, trigger: trigger, depsMask: 0b1),
                            entry(2, trigger: trigger, enabled: 0),
                        ]))
                    }
                }
            }
        }

        for plan in plans {
            for triggerMask in UInt32(0)...15 {
                for executed in UInt32(0)...3 {
                    let state = RoState(
                        consentState: 1,
                        loginState: 1,
                        executedMask: UInt64(executed),
                        skippedMask: 0,
                        triggeredMask: triggerMask
                    )
                    for action in run(plan, state: state) {
                        XCTAssertNotEqual(action.action, RoActionType.report.rawValue, "Core 不得产出 ACTION_REPORT")
                        XCTAssertNotEqual(action.reason, RoReason.loginPending.rawValue, "Core 不得产出 login_pending")
                        XCTAssertNotEqual(action.reason, RoReason.budget.rawValue, "Core 不得产出 budget")
                        XCTAssertNotEqual(action.reason, RoReason.circuitOpen.rawValue, "Core 不得产出 circuit_open")
                        XCTAssertTrue(action.action == RoActionType.initSdk.rawValue || action.action == RoActionType.skipSdk.rawValue)
                    }
                }
            }
        }
    }

    /// Core **不修改** 入参 state（Swift 值语义天然保证）。
    func testCoreDoesNotMutateState() {
        let state = RoState(consentState: RoConsentState.denied.rawValue, triggeredMask: 0b0011)
        let before = state
        _ = run(RoPlan(entries: [entry(0, requiresConsent: 1)]), state: state)
        XCTAssertEqual(state, before)
    }

    /// `event` **不参与判定**（core-abi §5.1）：同一份 plan/state 在任何事件下输出相同。
    func testOutputIsIndependentOfEvent() {
        let plan = RoPlan(entries: [
            entry(0, trigger: RoTrigger.consent.rawValue, requiresConsent: 1),
            entry(1, requiresLogin: 1),
        ])
        let state = RoState(consentState: RoConsentState.granted.rawValue, loginState: RoLoginState.loggedIn.rawValue, triggeredMask: 0b0011)
        let events: [RoEvent] = [.consentChanged, .firstFrame, .idle, .manual, .loginChanged]
        let reference = triples(run(plan, state: state, event: events[0]))
        for event in events.dropFirst() {
            assertTriples(triples(run(plan, state: state, event: event)), reference)
        }
    }

    /// 掩码的高位必须被忽略（core-abi §5.5）。
    func testHighMaskBitsAreIgnored() {
        let plan = RoPlan(entries: [entry(0)])
        // executedMask 的第 40 位是 1，但 sdk_id 0 并没有被执行过。
        let state = RoState(executedMask: 1 << 40, triggeredMask: 0b0010)
        assertTriples(triples(run(plan, state: state)), [(1, 0, 9)])
    }

    /// sdk_id 越界 **不 trap**（Core 绝不崩溃）。
    func testOutOfRangeSdkIdDoesNotTrap() {
        let plan = RoPlan(entries: [entry(32)], entryCount: 1)
        let state = RoState(triggeredMask: 0b0010)
        let actions = run(plan, state: state)
        assertTriples(triples(actions), [(1, 32, 9)], "越界 sdk_id 没有掩码位，按未执行处理")
    }

    /// 越界 trigger **不 trap**，且永远判为「trigger 未到达」。
    func testOutOfRangeTriggerDoesNotTrap() {
        let plan = RoPlan(entries: [entry(0, trigger: 99)], entryCount: 1)
        let state = RoState(triggeredMask: UInt32.max)
        XCTAssertTrue(run(plan, state: state).isEmpty)
    }
}
