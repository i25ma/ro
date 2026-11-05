package com.ro.core.host

import com.ro.core.telemetry.HostSessionContext
import com.ro.core.telemetry.HttpTelemetryTransport
import com.ro.core.telemetry.SessionContext
import com.ro.core.telemetry.SystemRoClock
import com.ro.core.telemetry.TelemetryClient
import com.ro.core.telemetry.TelemetryTransport

/**
 * **Unity 宿主侧的遥测门面**（主计划 T1.5 · 欠账②）。
 *
 * ## 它解决什么
 *
 * Unity 的编排跑在 **C#** 里，而 C# 侧 **拼不出规范格式事件**——
 * `session_id` / `seq` / `t_mono` / `t_wall` / `event_id` / `event_type`
 * 这六个字段的**唯一归属**在遥测子系统（遥测规范 §4.1 / §4.4）。
 * 于是 Unity 此前在 8 个封闭事件上 **一个出口都没有**。
 *
 * ## 修法：**走原生桥**（主计划 T1.5 明确推荐的方案）
 *
 * C# 侧只把 **编排事实**（"某个 SDK 开始初始化了"）交给本门面；
 * **规范格式事件由本门面用现成的 [TelemetryClient] 产出**——
 * `session_id` / `seq` / 双时钟 / `event_id` / `spec_version` 全部由遥测子系统负责。
 *
 * > **为什么不在 C# 侧重写一份**：两套实现必然漂移，而「逐事件携带者」这种合同
 * > 一旦漂移 **没人会发现**（主计划 T1.5 明确否决这条）。
 * >
 * > **为什么不给 `IRoTelemetrySink` 加方法**：那是破坏性变更，
 * > 且签名里仍然没有那些字段（同样被主计划否决）。
 *
 * ## 与 Swift 侧的对等物
 *
 * Swift 侧的同名门面在 `core/swift/Sources/RoCoreHost/RoUnityTelemetry.swift`
 * （`RoCoreHost` ↔ Kotlin 的 `com.ro.core.host`，是既有的对等关系）。
 * 两边的 **方法名与参数一一对应**——Unity 的原生桥（JNI / ObjC 通道）
 * 只按这套词汇转发，**任何一边改名都必须同时改另一边**
 * （由 `core/bindings/unity/tools/check_unity_telemetry.py` 机械对账）。
 *
 * ## `businessState`：业务态与三值的分工
 *
 * Core 侧的同意状态 **只有三值**（unknown / granted / denied），
 * 「撤回」（`revoked`）在 Core 侧 **与 denied 同义**（`spec/gate-semantics.md` §2.3）。
 * 但 **遥测侧必须区分**（`ro.consent.state` 的 `state` 值域含 `revoked`，不变量 G-7）。
 * 于是本门面给 `consentState` / `sdkInitSkipped` 开了第 4 个参数
 * [businessState]：宿主把它**已知**的业务态交上来；不给（null / 空串）时
 * **完全退回**到由三值派生的名字——即与本门面加这个槽之前 **行为一致**。
 *
 * ## 默认关闭（遥测规范 §6.3）
 *
 * **没调 [install] 之前，本门面完全惰性**：
 * 不分配序号、不落盘、不发送、不起线程、不抛异常。
 * 宿主必须 **显式** 调 [install]（给出端点与会话上下文）才会有任何事件产生。
 *
 * ## 线程安全
 *
 * Unity 的 init 可能在 **工作线程** 上跑，而同意 / 登录回调在 **主线程**。
 * 本门面的所有方法都用 **同一把锁** 串行化——
 * 这不只是为了线程安全：[TelemetryClient] 的 `seq` 分配器 **不是** 原子的，
 * 并发发事件会打乱 `seq`（规范 §4.3 要求会话内 `seq` 严格连续不跳号）。
 *
 * ## 不落盘（与 Android / iOS 原生宿主的差异）
 *
 * 本门面 **不落盘**（`outbox = null`）：它拿不到宿主应用的目录，
 * 而 JNI 通道也不该传文件系统路径。
 * 代价是：**进程被系统杀死时，队列里未发的事件会丢**——
 * 这会被 [sessionEnd] 的 `partial` 字段如实标出来（端上可判的两种不完整之一）。
 */
object RoUnityTelemetry {

    /** 宿主引擎（遥测规范 §3 的 `host_engine`）——Unity 绑定固定是 `unity`。 */
    const val HOST_ENGINE: String = "unity"

    /** init 总预算的 `budget_kind`（遥测规范 §3 的 `budget_kind`）。 */
    const val BUDGET_KIND_INIT: String = "init"

    /** 串行化用的锁（见「线程安全」）。 */
    private val lock = Any()

    /** 已装好的遥测客户端；`null` = **未开启**（默认）。 */
    @Volatile
    private var client: TelemetryClient? = null

    /**
     * 装上遥测（**宿主显式开启**）。
     *
     * @param endpoint 接收端点（**必须由宿主给出**——没有默认端点，也没有隐式上报）。
     * @param platform 平台：`android` / `ios` / `web` / `pc`（遥测规范 §3 的枚举）。
     * @param appVersion App 版本号（遥测规范 §3 的 `app_version`，`ro.session.start` 的必填字段）。
     * @param coldStart 本次会话是否冷启动；`null` = 宿主没提供 → 该字段 **不存在**。
     * @param deviceClass 设备档位分档；`null` = 宿主没提供 → 该字段 **不存在**。
     * @param sdkVersions `sdk_id → 版本号` 对照；查不到 → `sdk_version` **不存在**。
     * @param transport 传输层；`null` = 用默认的 HTTP 批量传输。
     * @return 是否装上成功（端点为空 / 会话上下文不合法时返回 `false`）。
     */
    fun install(
        endpoint: String,
        platform: String,
        appVersion: String,
        coldStart: Boolean? = null,
        deviceClass: String? = null,
        sdkVersions: Map<Int, String> = emptyMap(),
        transport: TelemetryTransport? = null,
    ): Boolean {
        if (endpoint.isBlank()) return false
        if (platform.isBlank() || appVersion.isBlank()) return false

        val created = TelemetryClient(
            // 会话 ID 与 `seq` 的唯一归属：遥测子系统（规范 §4.4）。
            session = SessionContext(SessionContext.newSessionId(), SystemRoClock()),
            transport = transport ?: HttpTelemetryTransport(endpoint),
            // Unity 侧 **不落盘**（见文件头说明）。
            outbox = null,
            // 宿主引擎：Unity 绑定固定是 `unity`（遥测规范 §3）。
            hostEngine = HOST_ENGINE,
            sdkVersions = sdkVersions,
            // 会话上下文：**宿主注入一次，全会话复用**（规范 §2.4.2）。
            hostSessionContext = HostSessionContext(
                platform = platform,
                appVersion = appVersion,
                coldStart = coldStart,
                deviceClass = deviceClass,
            ),
        )

        synchronized(lock) {
            client = created
        }
        return true
    }

    /** 卸下遥测（幂等；会话结束 / 宿主退出时调用）。 */
    fun uninstall() {
        synchronized(lock) {
            client = null
        }
    }

    /** 是否已装上（宿主据此判断「遥测是否真的开着」）。 */
    fun isInstalled(): Boolean = client != null

    /**
     * `ro.session.start`（遥测规范 §3.2.1）。
     *
     * @return 是否真的产出了会话声明。
     */
    fun sessionStart(): Boolean = withClient { it.sessionStart() != null } ?: false

    /** `ro.sdk.init.begin`。 */
    fun sdkInitBegin(sdkId: Int, trigger: Int, priority: Int, requiresConsent: Boolean) {
        withClient {
            it.sdkInitBegin(
                sdkId = sdkId,
                trigger = trigger,
                priority = priority,
                requiresConsent = requiresConsent,
            )
        }
    }

    /** `ro.sdk.init.end`。 */
    fun sdkInitEnd(sdkId: Int, durationMs: Int, result: String, resultDetail: String? = null) {
        withClient {
            it.sdkInitEnd(
                sdkId = sdkId,
                durationMs = durationMs,
                result = result,
                resultDetail = resultDetail,
            )
        }
    }

    /**
     * `ro.sdk.init.skipped`。
     *
     * @param businessState 宿主级同意**业务态**（`granted` / `denied` / `revoked` / `unknown`）。
     *   给它时**优先于** [consentState] 派生的名字 —— Core 侧的三值**测不出**「撤回」
     *   （`spec/gate-semantics.md` §2.3：撤回与拒绝同义），那是宿主的账；
     *   但遥测侧**必须区分**（不变量 G-7）。
     *   空串 = 未提供 → 退回由 [consentState] 派生的名字（**向后兼容**）。
     */
    fun sdkInitSkipped(
        sdkId: Int,
        reason: Int,
        consentState: Int? = null,
        businessState: String? = null,
    ) {
        withClient {
            it.sdkInitSkipped(
                sdkId = sdkId,
                reason = reason,
                consentState = consentState,
                // 空串 = 未提供 → 传 null（与 Java 桥同口径；行为与本门面改动前完全一致）。
                businessState = businessState?.takeIf { name -> name.isNotEmpty() },
            )
        }
    }

    /**
     * `ro.consent.state`。
     *
     * @param businessState 宿主级同意**业务态**（`granted` / `denied` / `revoked` / `unknown`）。
     *   给它时**优先于** [state] 派生的名字 —— 「拒绝」与「撤回」在 Core 侧同义，
     *   但在遥测里**必须区分**（不变量 G-7）。
     *   空串 = 未提供 → 退回由 [state] 派生的名字（**向后兼容**）。
     */
    fun consentState(
        state: Int,
        source: Int,
        reason: String? = null,
        businessState: String? = null,
    ) {
        withClient {
            it.consentState(
                state = state,
                source = source,
                reason = reason,
                // 空串 = 未提供 → 传 null（与 Java 桥同口径；行为与本门面改动前完全一致）。
                businessState = businessState?.takeIf { name -> name.isNotEmpty() },
            )
        }
    }

    /** `ro.budget.exceeded`。 */
    fun budgetExceeded(budgetKind: String, actual: Int, limit: Int, sdkId: Int? = null) {
        withClient {
            it.budgetExceeded(
                budgetKind = budgetKind,
                actual = actual,
                limit = limit,
                sdkId = sdkId,
            )
        }
    }

    /**
     * `ro.session.end`（遥测规范 §3.2.2 / §3.2.3）。
     *
     * **顺序不能反**（与 Kotlin 宿主门面的 `endSession()` 完全一致）：
     * ① 先结清其余事件（会话末 flush，P2 一起发）；
     * ② 此刻才能判断「有事件未能补报」（`partial`）；
     * ③ 再发会话结束事件；
     * ④ 把它送出去。
     *
     * @param totalInitMs ≡ Σ 同会话全部 `ro.sdk.init.end.duration_ms`（**含**失败与超时）。
     * @param sdkCount `ro.sdk.init.end` 且 `result = ok` 的 SDK 个数。
     * @param deferredCount **从未被调度**的 enabled SDK 个数（**被跳过的不算**）。
     * @return 是否真的产出了会话结束事件。
     */
    fun sessionEnd(totalInitMs: Int, sdkCount: Int, deferredCount: Int): Boolean =
        withClient {
            // ① 先结清其余事件
            it.flush(force = true)
            // ② 试发之后才判得出「有事件未能补报」
            val partial = it.isSessionDataIncomplete()
            // ③ 再发会话结束事件
            val event = it.sessionEnd(
                totalInitMs = totalInitMs,
                sdkCount = sdkCount,
                deferredCount = deferredCount,
                partial = partial,
            ) ?: return@withClient false
            // ④ 把它送出去
            it.flush(force = true)
            true
        } ?: false

    /**
     * 冲一次队列（**不**强制）。
     *
     * P1 的「攒够 5 条」规则因此在 **每条事件之后** 都会被检查一次；
     * 「10 秒」规则需要宿主 **周期** 调用本方法（与原生宿主的 `tick()` 同义）。
     */
    fun flush() {
        withClient { it.flush(force = false) }
    }

    // ------------------------------------------------------------------ 内部

    /**
     * 在锁内执行一段遥测调用。
     *
     * **没装上时什么都不做**（默认关闭 → 零副作用）。
     */
    private inline fun <T> withClient(body: (TelemetryClient) -> T): T? {
        // 没装上 → 什么都不做（默认关闭 → 零副作用）。
        if (client == null) return null
        synchronized(lock) {
            // 装上与卸下之间可能发生了变化——以锁内的最新值为准。
            val alive = client ?: return null
            return body(alive)
        }
    }
}
