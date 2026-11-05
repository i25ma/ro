import Foundation
import RoTelemetryKit

/// **Unity 宿主侧的遥测门面**（主计划 T1.5 · 欠账②）—— **Swift 侧**。
///
/// ## 它与 Kotlin 侧的同名门面 **一一对应**
///
/// Kotlin：`core/kotlin/src/main/kotlin/com/ro/core/host/RoUnityTelemetry.kt`
/// Swift：`core/swift/Sources/RoCoreHost/RoUnityTelemetry.swift`
///
/// 两边的 **方法名与参数逐个对应**——Unity 的原生桥（JNI / ObjC 通道）
/// 只按这一套词汇转发，**任何一边改名都必须同时改另一边**
/// （由 `core/bindings/unity/tools/check_unity_telemetry.py` 机械对账）。
///
/// ## 它解决什么
///
/// Unity 的编排跑在 **C#** 里，而 C# 侧 **拼不出规范格式事件**——
/// `session_id` / `seq` / `t_mono` / `t_wall` / `event_id` / `event_type`
/// 这六个字段的 **唯一归属** 在遥测子系统（遥测规范 §4.1 / §4.4）。
///
/// 因此本门面 **只** 接收「编排事实」，**规范格式事件由 [RoTelemetry] 产出**。
///
/// > **为什么不在 C# 侧重写一份**：两套实现必然漂移（主计划 T1.5 明确否决）。
/// > **为什么不给 `IRoTelemetrySink` 加方法**：破坏性变更，且签名里仍然没有那些字段。
///
/// ## `businessState`：业务态与三值的分工
///
/// Core 侧的同意状态 **只有三值**（unknown / granted / denied），
/// 「撤回」（`revoked`）在 Core 侧 **与 denied 同义**（`spec/gate-semantics.md` §2.3）。
/// 但 **遥测侧必须区分**（`ro.consent.state` 的 `state` 值域含 `revoked`，不变量 G-7）。
/// 于是本门面给 `consentState` / `sdkInitSkipped` 开了第 4 个参数
/// `businessState`：宿主把它**已知**的业务态交上来；不给（nil / 空串）时
/// **完全退回**到由三值派生的名字——即与本门面加这个槽之前 **行为一致**。
///
/// 这与 Kotlin 侧门面的同名参数 **逐条同构**。
///
/// ## 默认关闭（遥测规范 §6.3）
///
/// **没调 [install] 之前，本门面完全惰性**：不分配序号、不落盘、不发送、不起线程、不抛异常。
///
/// ## 与 Kotlin 侧的两处 **有意** 差异
///
/// 1. **不落盘**：本门面用 [InMemoryRoTelemetryStore]（Kotlin 侧是 `outbox = null`）——
///    同样拿不到宿主应用的沙盒目录，而 ObjC 通道也不该传文件系统路径。
/// 2. **枚举转字符串在本地做**：Swift 的 `emitConsentState` / `emitSdkInitSkipped`
///    收的是 **字符串**，Kotlin 侧收的是 **数值**——本门面把数值映射成字符串，
///    映射表与 Kotlin 的 `TelemetryNames` **逐条一致**。
public enum RoUnityTelemetry {

    /// 宿主引擎（遥测规范 §3 的 `host_engine`）——Unity 绑定固定是 `unity`。
    public static let hostEngine = "unity"

    /// init 总预算的 `budget_kind`（遥测规范 §3 的 `budget_kind`）。
    public static let budgetKindInit = "init"

    /// 串行化用的锁。
    ///
    /// > Unity 的 init 可能在 **工作线程** 上跑，而同意 / 登录回调在 **主线程**。
    /// > 串行化不只是为了线程安全：[RoTelemetry] 的 `seq` 分配 **不是** 原子的，
    /// > 并发发事件会打乱 `seq`（规范 §4.3 要求会话内 `seq` 严格连续不跳号）。
    private static let lock = NSLock()

    /// 已装好的遥测客户端；`nil` = **未开启**（默认）。
    private static var client: RoTelemetry?

    // MARK: - 开关

    /// 装上遥测（**宿主显式开启**）。
    ///
    /// - Parameters:
    ///   - endpoint: 接收端点（**必须由宿主给出**——没有默认端点，也没有隐式上报）。
    ///   - platform: 平台：`android` / `ios` / `web` / `pc`（遥测规范 §3 的枚举）。
    ///   - appVersion: App 版本号（`ro.session.start` 的必填字段）。
    ///   - coldStart: 本次会话是否冷启动；`nil` = 字段 **不存在**。
    ///   - deviceClass: 设备档位分档；`nil` = 字段 **不存在**。
    ///   - sdkVersions: `sdk_id → 版本号` 对照；查不到 → `sdk_version` **不存在**。
    ///   - transport: 传输层；`nil` = 用默认的 `URLSession` 批量传输。
    /// - Returns: 是否装上成功（端点为空 / 会话上下文不合法时返回 `false`）。
    @discardableResult
    public static func install(
        endpoint: String,
        platform: String,
        appVersion: String,
        coldStart: Bool? = nil,
        deviceClass: String? = nil,
        sdkVersions: [UInt32: String] = [:],
        transport: RoTelemetryTransport? = nil
    ) -> Bool {
        guard !endpoint.isEmpty,
              !platform.isEmpty,
              !appVersion.isEmpty,
              let url = URL(string: endpoint)
        else {
            return false
        }

        let created = RoTelemetry(
            clock: SystemRoClock(),
            // Unity 侧 **不落盘**（见文件头说明）。
            store: InMemoryRoTelemetryStore(),
            transport: transport ?? URLSessionTelemetryTransport(endpoint: url),
            // 宿主引擎：Unity 绑定固定是 `unity`（遥测规范 §3）。
            hostEngine: hostEngine,
            sdkVersions: sdkVersions,
            // 会话上下文：**宿主注入一次，全会话复用**（规范 §2.4.2）。
            hostSessionContext: RoHostSessionContext(
                platform: platform,
                appVersion: appVersion,
                coldStart: coldStart,
                deviceClass: deviceClass
            )
        )

        lock.lock()
        client = created
        lock.unlock()
        return true
    }

    /// 卸下遥测（幂等；会话结束 / 宿主退出时调用）。
    public static func uninstall() {
        lock.lock()
        client = nil
        lock.unlock()
    }

    /// 是否已装上（宿主据此判断「遥测是否真的开着」）。
    public static var isInstalled: Bool {
        lock.lock()
        defer { lock.unlock() }
        return client != nil
    }

    // MARK: - 事件

    /// `ro.session.start`（遥测规范 §3.2.1）。
    ///
    /// - Returns: 是否真的产出了会话声明。
    @discardableResult
    public static func sessionStart() -> Bool {
        return withClient { $0.emitSessionStart() } ?? false
    }

    /// `ro.sdk.init.begin`。
    public static func sdkInitBegin(
        sdkId: UInt32,
        trigger: UInt32,
        priority: UInt32,
        requiresConsent: Bool
    ) {
        withClient {
            $0.emitSdkInitBegin(
                sdkId: sdkId,
                trigger: trigger,
                priority: priority,
                requiresConsent: requiresConsent
            )
        }
    }

    /// `ro.sdk.init.end`。
    public static func sdkInitEnd(
        sdkId: UInt32,
        durationMs: UInt32,
        result: String,
        resultDetail: String?
    ) {
        withClient {
            $0.emitSdkInitEnd(
                sdkId: sdkId,
                durationMs: durationMs,
                result: result,
                resultDetail: resultDetail
            )
        }
    }

    /// `ro.sdk.init.skipped`。
    ///
    /// - Parameters:
    ///   - consentState: Core 侧的同意状态（**只有三值**：unknown / granted / denied）。
    ///   - businessState: 宿主级同意**业务态**（`granted` / `denied` / `revoked` / `unknown`）；
    ///     给它时**优先于** `consentState` 派生的名字 —— Core 侧的三值**测不出**「撤回」
    ///     （`spec/gate-semantics.md` §2.3：撤回与拒绝同义），那是宿主的账；
    ///     但遥测侧**必须区分**（不变量 G-7）。
    ///     空串 = 未提供 → 退回由 `consentState` 派生的名字（**向后兼容**）。
    public static func sdkInitSkipped(
        sdkId: UInt32,
        reason: UInt32,
        consentState: Int?,
        businessState: String?
    ) {
        // 空串 = 未提供 → 视作 nil（与 Java 桥同口径；行为与本门面改动前完全一致）。
        let business = businessState.flatMap { $0.isEmpty ? nil : $0 }
        withClient {
            $0.emitSdkInitSkipped(
                sdkId: sdkId,
                reason: reason,
                consentState: business ?? consentState.map { consentStateName(Int($0)) }
            )
        }
    }

    /// `ro.consent.state`。
    ///
    /// - Parameters:
    ///   - state: Core 侧的同意状态（**只有三值**：unknown / granted / denied）。
    ///   - businessState: 宿主级同意**业务态**（`granted` / `denied` / `revoked` / `unknown`）；
    ///     给它时**优先于** `state` 派生的名字 —— 「拒绝」与「撤回」在 Core 侧同义，
    ///     但在遥测里**必须区分**（不变量 G-7）。
    ///     空串 = 未提供 → 退回由 `state` 派生的名字（**向后兼容**）。
    public static func consentState(
        state: Int,
        source: Int,
        reason: String?,
        businessState: String?
    ) {
        // 空串 = 未提供 → 视作 nil（与 Java 桥同口径；行为与本门面改动前完全一致）。
        let business = businessState.flatMap { $0.isEmpty ? nil : $0 }
        withClient {
            $0.emitConsentState(
                state: business ?? consentStateName(state),
                source: consentSourceName(source),
                reason: reason
            )
        }
    }

    /// `ro.budget.exceeded`。
    public static func budgetExceeded(
        budgetKind: String,
        actual: UInt32,
        limit: UInt32,
        sdkId: UInt32?
    ) {
        withClient {
            $0.emitBudgetExceeded(
                budgetKind: budgetKind,
                actual: actual,
                limit: limit,
                sdkId: sdkId
            )
        }
    }

    /// `ro.session.end`（遥测规范 §3.2.2 / §3.2.3）。
    ///
    /// ⚠️ `partial` **不由调用方传**：它只能在「试发之后」才判得出来，
    /// 因此由 [RoTelemetry] 自己判（规范 §3.2.2 的顺序 ②）——
    /// 这也是 Kotlin 侧门面的同一口径。
    ///
    /// - Returns: 是否真的产出了会话结束事件。
    @discardableResult
    public static func sessionEnd(
        totalInitMs: UInt32,
        sdkCount: UInt32,
        deferredCount: UInt32
    ) -> Bool {
        return withClient {
            $0.endSession(
                totalInitMs: totalInitMs,
                sdkCount: sdkCount,
                deferredCount: deferredCount
            )
        } ?? false
    }

    /// 冲一次队列（**不**强制）。
    ///
    /// P1 的「攒够 5 条」规则因此在 **每条事件之后** 都会被检查一次；
    /// 「10 秒」规则需要宿主 **周期** 调用本方法（与原生宿主的 `tick()` 同义）。
    public static func flush() {
        withClient { $0.flush(force: false) }
    }

    // MARK: - 内部

    /// 在锁内执行一段遥测调用。
    ///
    /// **没装上时什么都不做**（默认关闭 → 零副作用）。
    private static func withClient<T>(_ body: (RoTelemetry) -> T) -> T? {
        lock.lock()
        defer { lock.unlock() }
        guard let alive = client else { return nil }
        return body(alive)
    }

    /// 同意状态数值 → 字符串（与 Kotlin 的 `TelemetryNames.consentState` **逐条一致**）。
    static func consentStateName(_ state: Int) -> String {
        switch state {
        case 1: return "granted"
        case 2: return "denied"
        default: return "unknown"
        }
    }

    /// 同意来源数值 → 字符串（与 Kotlin 的 `TelemetryNames.consentSource` **逐条一致**）。
    static func consentSourceName(_ mode: Int) -> String {
        switch mode {
        case 0: return "att"
        case 1: return "cmp"
        default: return "manual"
        }
    }
}
