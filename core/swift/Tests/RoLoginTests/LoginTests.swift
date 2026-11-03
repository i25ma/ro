import XCTest
import RoAdapterKit
import RoCoreKit
import RoCoreHost
import RoLogin
import RoTelemetryKit

/// 一个可控的假适配器。
final class LoginFakeAdapter: RoAdapter {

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

/// 可编程的假 token 探针。
final class FakeTokenProbe: TokenPresenceProbe {

    private var present: Bool

    init(present: Bool = false) {
        self.present = present
    }

    func hasSessionToken() -> Bool {
        present
    }

    func set(present: Bool) {
        self.present = present
    }
}

/// 可编程的假登录态提供者。
final class FakeLoginStateProvider: LoginStateProvider {

    var state: UInt32 = RoLoginState.unknown.rawValue

    func currentLoginState() -> UInt32 {
        state
    }
}

/// 一个「能登出、也能登录」的驱动（三种来源形态共用同一套脚本）。
struct LoginDriver {
    let logout: () -> Void
    let login: () -> Void
}

/// 一次登录场景的结果。
struct LoginOutcome {
    let initCountAfterLogout: Int
    let initCountAfterLogin: Int
    let executedMask: UInt64
}

/// **登录态来源抽象**（主计划 T3.9）的测试。
///
/// 验收：
///  - ≥3 种来源形态可注入，且 **注入后调度行为完全一致**；
///  - 登出后 `requires: [login]` 的 SDK **不会被误触发**；
///  - 用户在设置里改选 → **热生效**（无需重启）；
///  - RO **不携带任何用户标识**（API 层面传不进来 + 遥测负载里只有枚举状态）。
final class LoginTests: XCTestCase {

    // MARK: - 辅助

    /// 建一个「要求登录」的编排器（`requires: [login]` + `onConditionTimeout = skip`）。
    private func newLoginOrchestrator(adapter: LoginFakeAdapter, clock: RoClock) -> RoOrchestrator {
        let plan = RoPlan(
            entries: [
                RoSdkEntry(
                    sdkId: 0,
                    trigger: RoTrigger.firstFrame.rawValue,
                    requiresLogin: 1,
                    onConditionTimeout: RoConditionTimeout.skip.rawValue
                ),
            ]
        )
        var factories: [Int: () -> RoAdapter] = [:]
        factories[0] = { adapter }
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
            adapterIds: [0],
            executor: executor,
            budget: budget,
            clock: clock
        )
    }

    /// 跑一遍「登录场景」：**首帧 → 登出 → 登录**。
    ///
    /// - Parameter wire: 客户注入的来源形态（把 `RoLoginSource` 变成可操作的驱动）。
    private func runLoginScenario(_ wire: (RoLoginSource) -> LoginDriver) -> LoginOutcome {
        let adapter = LoginFakeAdapter(sdkId: 0)
        let clock = ManualRoClock()
        let orchestrator = newLoginOrchestrator(adapter: adapter, clock: clock)

        let coordinator = RoLoginCoordinator(downstream: { state in
            orchestrator.onLoginChanged(state: state)
        })
        let driver = wire(coordinator)

        orchestrator.onFirstFrame()
        driver.logout()
        let afterLogout = adapter.initCount
        driver.login()
        return LoginOutcome(
            initCountAfterLogout: afterLogout,
            initCountAfterLogin: adapter.initCount,
            executedMask: orchestrator.snapshot().executedMask
        )
    }

    // MARK: - 来源形态

    /// 三种来源形态（客户回调 / token 存在性 / 宿主轮询）注入后调度行为完全一致。
    func testThreeSourceShapesProduceIdenticalBehaviour() {
        // 形态 1：客户账号系统回调 —— 客户直接把状态推给 RO。
        let callback = runLoginScenario { coordinator in
            let source = CallbackLoginSource(downstream: coordinator)
            return LoginDriver(
                logout: { source.onLoginChanged(state: RoLoginState.loggedOut.rawValue) },
                login: { source.onLoginChanged(state: RoLoginState.loggedIn.rawValue) }
            )
        }
        // 形态 2：token 存在性观察者 —— RO 只问「有/无」。
        let token = runLoginScenario { coordinator in
            let probe = FakeTokenProbe()
            let source = TokenPresenceLoginSource(downstream: coordinator, probe: probe)
            return LoginDriver(
                logout: { probe.set(present: false); source.refresh() },
                login: { probe.set(present: true); source.refresh() }
            )
        }
        // 形态 3：宿主轮询 —— 宿主定期问一次。
        let polled = runLoginScenario { coordinator in
            let provider = FakeLoginStateProvider()
            let source = PolledLoginSource(downstream: coordinator, provider: provider)
            return LoginDriver(
                logout: { provider.state = RoLoginState.loggedOut.rawValue; source.poll() },
                login: { provider.state = RoLoginState.loggedIn.rawValue; source.poll() }
            )
        }

        XCTAssertEqual(callback.initCountAfterLogout, token.initCountAfterLogout, "登出后的初始化次数必须一致")
        XCTAssertEqual(callback.initCountAfterLogout, polled.initCountAfterLogout, "登出后的初始化次数必须一致")
        XCTAssertEqual(callback.initCountAfterLogin, token.initCountAfterLogin, "登录后的初始化次数必须一致")
        XCTAssertEqual(callback.initCountAfterLogin, polled.initCountAfterLogin, "登录后的初始化次数必须一致")
        XCTAssertEqual(callback.executedMask, token.executedMask, "登录后的 executed_mask 必须一致")
        XCTAssertEqual(callback.executedMask, polled.executedMask, "登录后的 executed_mask 必须一致")

        // 三个形态都必须得到「登出不初始化、登录才初始化」这一结果。
        XCTAssertEqual(callback.initCountAfterLogout, 0, "登出后不得初始化")
        XCTAssertEqual(callback.initCountAfterLogin, 1, "登录后应当初始化一次")
    }

    // MARK: - 调度语义

    /// 登出后 `requires:[login]` 的 SDK 不会被误触发（保持 pending）。
    func testLoggedOutSdkIsNotInitialised() {
        let adapter = LoginFakeAdapter(sdkId: 0)
        let clock = ManualRoClock()
        let orchestrator = newLoginOrchestrator(adapter: adapter, clock: clock)

        orchestrator.onFirstFrame()
        XCTAssertEqual(adapter.initCount, 0, "登录态未知时不得初始化")

        orchestrator.onLoginChanged(state: .loggedOut)
        XCTAssertEqual(adapter.initCount, 0, "登出后不得初始化（登出 ≠ 永久拒绝，但此刻也不能初始化）")
        XCTAssertEqual(orchestrator.snapshot().executedMask, 0, "executed_mask 应当还是空的")
    }

    /// 用户在设置里改选登录态 → 热生效（无需重启）。
    func testLoginStateChangeTakesEffectImmediately() {
        let adapter = LoginFakeAdapter(sdkId: 0)
        let clock = ManualRoClock()
        let orchestrator = newLoginOrchestrator(adapter: adapter, clock: clock)

        orchestrator.onFirstFrame()
        orchestrator.onLoginChanged(state: .loggedOut)
        XCTAssertEqual(adapter.initCount, 0, "登出时不得初始化")

        // 同一个编排器实例（**没有重启**）——改选成「已登录」。
        orchestrator.onLoginChanged(state: .loggedIn)
        XCTAssertEqual(adapter.initCount, 1, "改选后应当热生效（立刻初始化）")
        XCTAssertEqual(orchestrator.snapshot().executedMask, 0b1, "executed_mask 应当被更新")
    }

    // MARK: - 归一化

    /// 协调器：只认三值状态，非法值一律按 unknown 处理。
    func testCoordinatorOnlyAcceptsThreeStates() {
        var pushed: [RoLoginState] = []
        let coordinator = RoLoginCoordinator(downstream: { pushed.append($0) })

        coordinator.onLoginChanged(state: 999)
        XCTAssertEqual(coordinator.state, .unknown, "非法值应当按 unknown 处理")
        XCTAssertEqual(pushed, [.unknown], "应当推一次归一化后的状态")

        coordinator.onLoginChanged(state: RoLoginState.loggedIn.rawValue)
        XCTAssertEqual(coordinator.state, .loggedIn, "合法值应当被接受")
        XCTAssertEqual(pushed.count, 2, "应当推第二次")
    }

    // MARK: - 超时

    /// 协调器：等待登录态超时 → 用 logged_out 表达（core-abi §5.3），并上报 login_pending。
    func testLoginTimeoutBecomesLoggedOutAndReportsLoginPending() {
        let clock = ManualRoClock()
        let transport = CallbackTelemetryTransport { _ in true }
        let telemetry = RoTelemetry(
            clock: clock,
            store: InMemoryRoTelemetryStore(),
            transport: transport,
            session: SessionContext(sessionId: "login-session")
        )
        let coordinator = RoLoginCoordinator(
            downstream: { _ in },
            clock: clock,
            conditionTimeoutMs: 100,
            loginGatedSdkIds: [0],
            telemetry: telemetry
        )

        coordinator.onLoginChanged(state: RoLoginState.unknown.rawValue)
        clock.advance(ms: 50)
        coordinator.tick()
        XCTAssertEqual(coordinator.state, .unknown, "还没超时，不该变化")

        clock.advance(ms: 60)
        coordinator.tick()
        XCTAssertEqual(coordinator.state, .loggedOut, "超时后应当用 logged_out 表达")

        telemetry.flush(force: true)
        let skipped = transport.sentBatches
            .flatMap { $0 }
            .filter { $0.record.eventType == RoTelemetryEventType.sdkInitSkipped.rawValue }
        XCTAssertEqual(skipped.count, 1, "应当上报一条 login_pending")
        guard let first = skipped.first else { return }
        let fields = first.record.fields
        // `reason` 必须是 **字符串枚举**（telemetry-spec §3）——服务端把 `reason` 解进
        // `string` 字段，写成数字会让整条事件被拒收。Kotlin 端写的也是名字。
        XCTAssertEqual(
            fields[RoTelemetryField.reason.rawValue],
            .string("login_pending"),
            "reason 应当是字符串枚举 login_pending"
        )
    }

    // MARK: - 隐私

    /// RO 不携带任何用户标识：登录相关遥测负载里只有枚举状态。
    func testLoginTelemetryCarriesOnlyEnumValues() {
        let clock = ManualRoClock()
        let transport = CallbackTelemetryTransport { _ in true }
        let telemetry = RoTelemetry(
            clock: clock,
            store: InMemoryRoTelemetryStore(),
            transport: transport,
            session: SessionContext(sessionId: "login-session-2")
        )
        let coordinator = RoLoginCoordinator(
            downstream: { _ in },
            clock: clock,
            conditionTimeoutMs: 10,
            loginGatedSdkIds: [3],
            telemetry: telemetry
        )
        coordinator.onLoginChanged(state: RoLoginState.unknown.rawValue)
        clock.advance(ms: 20)
        coordinator.tick()
        telemetry.flush(force: true)

        let events = transport.sentBatches
            .flatMap { $0 }
            .filter { $0.record.eventType == RoTelemetryEventType.sdkInitSkipped.rawValue }
        XCTAssertEqual(events.count, 1, "应当只有一条 skipped 事件")
        guard let first = events.first else { return }
        let fields = first.record.fields

        // ① 字段集合必须落在 33 字段闭集里。
        for key in fields.keys {
            XCTAssertNotNil(RoTelemetryField(rawValue: key), "负载里出现了字典之外的字段 '\(key)'")
        }

        // ② 绝不能出现任何用户标识。
        let forbidden = [
            "user_id", "account_id", "device_id", "advertising_id", "idfa", "gaid",
            "oaid", "open_id", "player_id", "email", "token", "uid",
        ]
        for (key, value) in fields {
            let haystack = (key + " " + LoginTests.textOf(value)).lowercased()
            for word in forbidden {
                XCTAssertFalse(haystack.contains(word), "登录遥测里绝不允许出现 '\(word)'：\(haystack)")
            }
        }

        // ③ 负载里只有枚举状态。
        XCTAssertEqual(
            fields[RoTelemetryField.reason.rawValue],
            .string("login_pending"),
            "只应当有枚举状态（reason）"
        )
        XCTAssertEqual(fields[RoTelemetryField.sdkId.rawValue], .uint(3), "sdk_id 是枚举值，不是用户标识")
        XCTAssertEqual(RoReason.loginPending.rawValue, 3, "login_pending 的 reason 码是 3")
    }

    /// 登录态来源的 API **不接受任何字符串参数**（物理上无法传 user id / token）。
    ///
    /// > Swift 没有运行时反射，因此这里 **无法** 像 Kotlin 端那样用反射扫一遍
    /// > 方法签名；能断言的是 **类型层面** 的事实：
    /// > `RoLoginSource.onLoginChanged(state:)` 的入参是 `UInt32`，
    /// > `LoginStateSink` 的入参是 `RoLoginState`（枚举），
    /// > `TokenPresenceProbe` / `LoginStateProvider` **没有任何入参**。
    /// > 因此 **想传 user id / token 也传不进来**。
    func testLoginApiOnlyCarriesEnumState() {
        XCTAssertEqual(RoLoginCoordinator.normalize(999), .unknown, "非法值按 unknown 处理")
        XCTAssertEqual(RoLoginCoordinator.normalize(RoLoginState.loggedIn.rawValue), .loggedIn)
        XCTAssertEqual(RoLoginCoordinator.normalize(RoLoginState.loggedOut.rawValue), .loggedOut)
        XCTAssertEqual(RoLoginCoordinator.normalize(RoLoginState.unknown.rawValue), .unknown)
    }

    // MARK: - 内部

    /// 遥测字段值的文本形态（用于扫描用户标识）。
    private static func textOf(_ value: RoTelemetryValue) -> String {
        switch value {
        case .string(let text): return text
        case .uint(let number): return String(number)
        case .bool(let flag): return flag ? "true" : "false"
        }
    }
}
