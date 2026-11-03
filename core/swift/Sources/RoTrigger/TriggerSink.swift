import RoCoreKit
import RoCoreHost

/// **触发事件的下游**（由编排器或测试替身实现）。
///
/// 默认实现把「同意 / 登录态变化」当作一次普通事件派发；
/// `OrchestratorTriggerSink` 会把它们转成编排器的专用入口。
public protocol TriggerSink: AnyObject {

    /// 派发一个 Core 事件（`RoEvent.*`）。
    func onTrigger(_ event: RoEvent)

    /// 同意状态变化。
    ///
    /// 宿主必须 **同时** 更新 `state.consent_state` 并派发 `CONSENT_CHANGED`
    /// （core-abi.md §5.2）。
    func onConsentChanged(_ consentState: RoConsentState)

    /// 登录态变化。
    ///
    /// 宿主必须 **同时** 更新 `state.login_state` 并派发 `LOGIN_CHANGED`。
    func onLoginChanged(_ loginState: RoLoginState)
}

public extension TriggerSink {

    /// 同意状态变化 → 当作一次普通事件派发。
    func onConsentChanged(_ consentState: RoConsentState) {
        onTrigger(.consentChanged)
    }

    /// 登录态变化 → 当作一次普通事件派发。
    func onLoginChanged(_ loginState: RoLoginState) {
        onTrigger(.loginChanged)
    }
}

/// **编排器适配器** —— 把 `TriggerSink` 的通用事件转成编排器的专用入口。
///
/// 这样触发源包 **不认识** 编排器的具体方法名，编排器也 **不认识** 触发源，
/// 两边只通过事件号耦合。
///
/// - Parameter orchestrator: 宿主编排器。
public final class OrchestratorTriggerSink: TriggerSink {

    private let orchestrator: RoOrchestrator

    /// 最近一次已知的同意状态（供 `onTrigger` 派发 `CONSENT_CHANGED` 时使用）。
    public private(set) var consentState: RoConsentState = .unknown

    /// 最近一次已知的登录态（供 `onTrigger` 派发 `LOGIN_CHANGED` 时使用）。
    public private(set) var loginState: RoLoginState = .unknown

    public init(orchestrator: RoOrchestrator) {
        self.orchestrator = orchestrator
    }

    public func onTrigger(_ event: RoEvent) {
        switch event {
        case .firstFrame:
            orchestrator.onFirstFrame()
        case .idle:
            orchestrator.onIdle()
        case .manual:
            orchestrator.onManual()
        case .consentChanged:
            orchestrator.onConsentChanged(state: consentState)
        case .loginChanged:
            orchestrator.onLoginChanged(state: loginState)
        }
        // > **与 Kotlin 的差异**：Kotlin 的 `when` 有一条 `else -> Unit`
        // > （忽略未知事件）；Swift 的 `RoEvent` 是 **封闭枚举**，
        // > 「未知事件」在类型层面就 **表达不出来** —— 因此不需要 `else`。
    }

    public func onConsentChanged(_ consentState: RoConsentState) {
        self.consentState = consentState
        orchestrator.onConsentChanged(state: consentState)
    }

    public func onLoginChanged(_ loginState: RoLoginState) {
        self.loginState = loginState
        orchestrator.onLoginChanged(state: loginState)
    }
}
