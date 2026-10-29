package com.ro.test

import com.ro.core.RoLoginState
import com.ro.core.RoPlan
import com.ro.core.RoReason
import com.ro.core.RoSdkEntry
import com.ro.core.RoTrigger
import com.ro.core.host.BudgetExecutor
import com.ro.core.host.HostExecutor
import com.ro.core.host.RoOrchestrator
import com.ro.core.login.CallbackLoginSource
import com.ro.core.login.LoginStateProvider
import com.ro.core.login.LoginStateSink
import com.ro.core.login.PolledLoginSource
import com.ro.core.login.RoLoginCoordinator
import com.ro.core.login.RoLoginSource
import com.ro.core.login.TokenPresenceLoginSource
import com.ro.core.login.TokenPresenceProbe
import com.ro.core.telemetry.SessionContext
import com.ro.core.telemetry.TelemetryClient
import com.ro.core.telemetry.TelemetryPayload
import com.ro.testkit.Check
import com.ro.testkit.TestRegistry

/**
 * **登录态来源抽象**（主计划 T3.9）的测试。
 *
 * 验收：
 *  - ≥3 种来源形态可注入，且 **注入后调度行为完全一致**；
 *  - 登出后 `requires: [login]` 的 SDK **不会被误触发**；
 *  - 用户在设置里改选 → **热生效**（无需重启）；
 *  - RO **不携带任何用户标识**（API 层面传不进来 + 遥测负载里只有枚举状态）。
 */
fun loginSuite(r: TestRegistry) {

    r.suite("LoginSources") {

        test("三种来源形态（客户回调 / token 存在性 / 宿主轮询）注入后调度行为完全一致") {
            // 形态 1：客户账号系统回调 —— 客户直接把状态推给 RO。
            val callback = runLoginScenario { coordinator ->
                val source = CallbackLoginSource(coordinator)
                LoginDriver(
                    logoutAction = { source.onLoginChanged(RoLoginState.LOGGED_OUT) },
                    loginAction = { source.onLoginChanged(RoLoginState.LOGGED_IN) },
                )
            }
            // 形态 2：token 存在性观察者 —— RO 只问「有/无」。
            val token = runLoginScenario { coordinator ->
                val probe = FakeTokenProbe()
                val source = TokenPresenceLoginSource(coordinator, probe)
                LoginDriver(
                    logoutAction = { probe.set(false); source.refresh() },
                    loginAction = { probe.set(true); source.refresh() },
                )
            }
            // 形态 3：宿主轮询 —— 宿主定期问一次。
            val polled = runLoginScenario { coordinator ->
                val provider = FakeLoginStateProvider()
                val source = PolledLoginSource(coordinator, provider)
                LoginDriver(
                    logoutAction = { provider.state = RoLoginState.LOGGED_OUT; source.poll() },
                    loginAction = { provider.state = RoLoginState.LOGGED_IN; source.poll() },
                )
            }

            Check.assertEquals(callback.initCountAfterLogout, token.initCountAfterLogout, "登出后的初始化次数必须一致")
            Check.assertEquals(callback.initCountAfterLogout, polled.initCountAfterLogout, "登出后的初始化次数必须一致")
            Check.assertEquals(callback.initCountAfterLogin, token.initCountAfterLogin, "登录后的初始化次数必须一致")
            Check.assertEquals(callback.initCountAfterLogin, polled.initCountAfterLogin, "登录后的初始化次数必须一致")
            Check.assertEquals(callback.executedMask, token.executedMask, "登录后的 executed_mask 必须一致")
            Check.assertEquals(callback.executedMask, polled.executedMask, "登录后的 executed_mask 必须一致")

            // 三个形态都必须得到「登出不初始化、登录才初始化」这一结果。
            Check.assertEquals(0, callback.initCountAfterLogout, "登出后不得初始化")
            Check.assertEquals(1, callback.initCountAfterLogin, "登录后应当初始化一次")
        }

        test("登出后 requires:[login] 的 SDK 不会被误触发（保持 pending）") {
            val adapter = FakeAdapter(sdkId = 0)
            val clock = FakeClock()
            val orchestrator = newLoginOrchestrator(adapter, clock)

            orchestrator.onFirstFrame()
            Check.assertEquals(0, adapter.initCount, "登录态未知时不得初始化")

            orchestrator.onLoginChanged(RoLoginState.LOGGED_OUT)
            Check.assertEquals(0, adapter.initCount, "登出后不得初始化（登出 ≠ 永久拒绝，但此刻也不能初始化）")
            Check.assertEquals(0L, orchestrator.currentState().executedMask, "executed_mask 应当还是空的")
        }

        test("用户在设置里改选登录态 → 热生效（无需重启）") {
            val adapter = FakeAdapter(sdkId = 0)
            val clock = FakeClock()
            val orchestrator = newLoginOrchestrator(adapter, clock)

            orchestrator.onFirstFrame()
            orchestrator.onLoginChanged(RoLoginState.LOGGED_OUT)
            Check.assertEquals(0, adapter.initCount, "登出时不得初始化")

            // 同一个编排器实例（**没有重启**）——改选成「已登录」。
            orchestrator.onLoginChanged(RoLoginState.LOGGED_IN)
            Check.assertEquals(1, adapter.initCount, "改选后应当热生效（立刻初始化）")
            Check.assertEquals(0b1L, orchestrator.currentState().executedMask, "executed_mask 应当被更新")
        }

        test("协调器：只认三值状态，非法值一律按 unknown 处理") {
            val pushed = ArrayList<Int>()
            val coordinator = RoLoginCoordinator(downstream = LoginStateSink { pushed.add(it) })
            coordinator.onLoginChanged(999)
            Check.assertEquals(RoLoginState.UNKNOWN, coordinator.state, "非法值应当按 unknown 处理")
            Check.assertEquals(listOf(RoLoginState.UNKNOWN), pushed, "应当推一次归一化后的状态")

            coordinator.onLoginChanged(RoLoginState.LOGGED_IN)
            Check.assertEquals(RoLoginState.LOGGED_IN, coordinator.state, "合法值应当被接受")
            Check.assertEquals(2, pushed.size, "应当推第二次")
        }

        test("协调器：等待登录态超时 → 用 logged_out 表达（core-abi §5.3），并上报 login_pending") {
            val clock = FakeClock()
            val transport = RecordingTransport()
            val telemetry = TelemetryClient(session = SessionContext("login-session", clock), transport = transport)
            val coordinator = RoLoginCoordinator(
                downstream = LoginStateSink { },
                clock = clock,
                conditionTimeoutMs = 100,
                loginGatedSdkIds = intArrayOf(0),
                telemetry = telemetry,
            )

            coordinator.onLoginChanged(RoLoginState.UNKNOWN)
            clock.advance(50)
            coordinator.tick()
            Check.assertEquals(RoLoginState.UNKNOWN, coordinator.state, "还没超时，不该变化")

            clock.advance(60)
            coordinator.tick()
            Check.assertEquals(RoLoginState.LOGGED_OUT, coordinator.state, "超时后应当用 logged_out 表达")

            telemetry.flush(force = true)
            val skipped = transport.sent.filter { it.type.eventType == "ro.sdk.init.skipped" }
            Check.assertEquals(1, skipped.size, "应当上报一条 login_pending")
            Check.assertEquals("login_pending", skipped[0].payload.reason, "reason 应当是 login_pending")
        }

        test("RO 不携带任何用户标识：登录相关遥测负载里只有枚举状态") {
            val clock = FakeClock()
            val transport = RecordingTransport()
            val telemetry = TelemetryClient(session = SessionContext("login-session-2", clock), transport = transport)
            val coordinator = RoLoginCoordinator(
                downstream = LoginStateSink { },
                clock = clock,
                conditionTimeoutMs = 10,
                loginGatedSdkIds = intArrayOf(3),
                telemetry = telemetry,
            )
            coordinator.onLoginChanged(RoLoginState.UNKNOWN)
            clock.advance(20)
            coordinator.tick()
            telemetry.flush(force = true)

            val event = transport.sent.single { it.type.eventType == "ro.sdk.init.skipped" }
            // 只看 **负载**（信封里的 event_type / event_id / severity 不是负载字段）。
            val payloadJson = TelemetryPayload.toJson(event.payload)

            // ① 字段集合必须落在 33 字段闭集里。
            val keys = Regex("\"([a-z_]+)\":").findAll(payloadJson).map { it.groupValues[1] }.toSet()
            for (key in keys) {
                Check.assertTrue(
                    TelemetryPayload.FIELD_NAMES.contains(key),
                    "负载里出现了字典之外的字段 '$key'",
                )
            }

            // ② 绝不能出现任何用户标识。
            val forbidden = listOf(
                "user_id", "account_id", "device_id", "advertising_id", "idfa", "gaid",
                "oaid", "open_id", "player_id", "email", "token", "uid",
            )
            val lower = payloadJson.lowercase()
            for (word in forbidden) {
                Check.assertFalse(lower.contains(word), "登录遥测里绝不允许出现 '$word'：$payloadJson")
            }

            // ③ 负载里只有枚举状态。
            Check.assertEquals("login_pending", event.payload.reason, "只应当有枚举状态（reason）")
            Check.assertEquals(3, event.payload.sdkId, "sdk_id 是枚举值，不是用户标识")
            Check.assertEquals(RoReason.LOGIN_PENDING, 3, "login_pending 的 reason 码是 3")
        }

        test("登录态来源的 API 不接受任何字符串参数（物理上无法传 user id / token）") {
            val types = listOf(
                RoLoginSource::class.java,
                RoLoginCoordinator::class.java,
                CallbackLoginSource::class.java,
                TokenPresenceLoginSource::class.java,
                PolledLoginSource::class.java,
                TokenPresenceProbe::class.java,
                LoginStateProvider::class.java,
                LoginStateSink::class.java,
            )
            val forbidden = listOf(String::class.java, CharSequence::class.java, Any::class.java)
            for (type in types) {
                val methods = type.declaredMethods.toList() + type.declaredConstructors.toList()
                for (member in methods) {
                    // 跳过**合成成员**：覆盖率 agent（JaCoCo）会给每个类注入
                    // `$jacocoInit(String)` 这样的合成方法 —— 它**不是我们的 API**，
                    // 不能算进「登录态来源不许收字符串参数」这条约束里。
                    if (member.isSynthetic) continue
                    val parameterTypes = if (member is java.lang.reflect.Method) {
                        member.parameterTypes.toList()
                    } else {
                        member.parameterTypes.toList()
                    }
                    for (type0 in parameterTypes) {
                        Check.assertFalse(
                            forbidden.contains(type0),
                            "${type.simpleName} 的 ${member.name} 不该接受 ${type0.simpleName} 参数",
                        )
                    }
                }
            }
        }
    }
}

// ---------------------------------------------------------------------- 辅助

/** 可编程的假 token 探针。 */
private class FakeTokenProbe(private var present: Boolean = false) : TokenPresenceProbe {
    override fun hasSessionToken(): Boolean = present

    fun set(present: Boolean) {
        this.present = present
    }
}

/** 可编程的假登录态提供者。 */
private class FakeLoginStateProvider : LoginStateProvider {
    var state: Int = RoLoginState.UNKNOWN

    override fun currentLoginState(): Int = state
}

/** 一个「能登出、也能登录」的驱动（三种来源形态共用同一套脚本）。 */
private class LoginDriver(
    private val logoutAction: () -> Unit,
    private val loginAction: () -> Unit,
) {
    fun logout() = logoutAction()
    fun login() = loginAction()
}

/** 一次登录场景的结果。 */
private class LoginOutcome(
    val initCountAfterLogout: Int,
    val initCountAfterLogin: Int,
    val executedMask: Long,
)

/**
 * 跑一遍「登录场景」：**首帧 → 登出 → 登录**。
 *
 * @param wire 客户注入的来源形态（把 `RoLoginSource` 变成可操作的驱动）。
 */
private fun runLoginScenario(wire: (RoLoginSource) -> LoginDriver): LoginOutcome {
    val adapter = FakeAdapter(sdkId = 0)
    val clock = FakeClock()
    val orchestrator = newLoginOrchestrator(adapter, clock)

    val coordinator = RoLoginCoordinator(downstream = LoginStateSink { orchestrator.onLoginChanged(it) })
    val driver = wire(coordinator)

    orchestrator.onFirstFrame()
    driver.logout()
    val afterLogout = adapter.initCount
    driver.login()
    return LoginOutcome(afterLogout, adapter.initCount, orchestrator.currentState().executedMask)
}

/** 建一个「要求登录」的编排器（`requires: [login]` + `onConditionTimeout = skip`）。 */
private fun newLoginOrchestrator(adapter: FakeAdapter, clock: FakeClock): RoOrchestrator {
    val plan = RoPlan(
        entries = arrayOf(
            RoSdkEntry(
                sdkId = 0,
                trigger = RoTrigger.FIRST_FRAME,
                requiresLogin = 1,
                onConditionTimeout = com.ro.core.RoConditionTimeout.SKIP,
            ),
        ),
    )
    return RoOrchestrator(
        plan = plan,
        adapterIds = intArrayOf(0),
        executor = HostExecutor(
            adapterFactory = FakeFactory(mapOf(0 to adapter)),
            budget = BudgetExecutor(350),
            clock = clock,
        ),
        clock = clock,
    )
}
