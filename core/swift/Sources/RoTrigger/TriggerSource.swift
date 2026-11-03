import Dispatch
import RoCoreKit

/// **触发源**（主计划 T1.7）—— 把平台的「时机信号」翻译成 Core 事件。
///
/// ## 为什么要抽象一层
///
/// Core 只认 **4 个 trigger**（`consent` / `firstFrame` / `idle` / `manual`，
/// 见 `spec/core-abi.md` §4.1），但 **平台侧的信号千差万别**：
///
/// | Core trigger | 平台实现 | 难点 |
/// |---|---|---|
/// | `firstFrame` | iOS `CADisplayLink` / Android `Choreographer` | 必须 **渲染完成之后** 才能触发；只能触发 **一次** |
/// | `idle` | 主线程空闲回调 | **不许占用主线程** |
/// | `consent` | iOS ATT / Android CMP | 还要处理「门闩回升」（见 `gate-semantics.md` §6） |
/// | `manual` | 业务代码 | 无 |
///
/// 本包把这四件事 **各自收进一个小类**，并把「平台 API」挡在接口后面，
/// 因此本模块 **不需要 Xcode 就能编译与单测**。
///
/// ## 与 Core 的关系
///
/// 触发源 **不碰调度算法**：它只负责「把事件交给编排器」，
/// 由编排器负责把 `bit(event)` 置入 `state.triggered_mask`（core-abi.md §5.2）。
public protocol TriggerSource: AnyObject {

    /// 该触发源对应的 Core trigger 值（`RoTrigger.*`）。
    var trigger: RoTrigger { get }

    /// 摘掉下游（停止派发）。
    ///
    /// `firstFrame` 的闩锁 **不可撤销**（首帧只发生一次）；
    /// 其它触发源摘掉后不再派发。
    func detach()
}

/// **触发源门面** —— 一次装配四个来源（主计划 T1.7 的宿主入口）。
///
/// 典型用法：
///
/// ```swift
/// let triggers = RoTriggers(OrchestratorTriggerSink(orchestrator: orchestrator))
/// triggers.attachFirstFrameHook(displayLinkHook)   // 首帧渲染完成
/// triggers.onConsentChanged(.granted)              // ATT / CMP 回调
/// triggers.onIdle()                                // 主机空闲
/// triggers.onManual()                              // 业务手动触发
/// ```
///
/// - Parameters:
///   - sink: 事件下游。
///   - idleQueue: 空闲触发源的工作队列；`nil` = 自建一条 **串行** 后台队列。
public final class RoTriggers {

    /// 手动触发源。
    public let manual: ManualTriggerSource

    /// 空闲触发源（**在工作线程派发**）。
    public let idle: IdleTriggerSource

    /// 同意触发源。
    public let consent: ConsentTriggerSource

    /// 首帧触发源（**闩锁一次**）。
    public let firstFrame: FirstFrameTriggerSource

    public init(sink: TriggerSink, idleQueue: DispatchQueue? = nil) {
        self.manual = ManualTriggerSource(sink: sink)
        self.idle = IdleTriggerSource(sink: sink, queue: idleQueue)
        self.consent = ConsentTriggerSource(sink: sink)
        self.firstFrame = FirstFrameTriggerSource(sink: sink)
    }

    /// 业务手动触发。
    public func onManual() {
        manual.fire()
    }

    /// 主机空闲（**内部转投工作线程**）。
    public func onIdle() {
        idle.notifyIdle()
    }

    /// 同意状态变化。
    public func onConsentChanged(_ consentState: RoConsentState) {
        consent.onConsentChanged(consentState)
    }

    /// 首帧渲染完成（帧时间戳单位：纳秒）。
    public func onFirstFrameRendered(_ frameTimeNanos: UInt64) {
        firstFrame.onFrameRendered(frameTimeNanos)
    }

    /// 挂上平台的首帧钩子。
    public func attachFirstFrameHook(_ hook: FirstFrameHook) {
        firstFrame.attachHook(hook)
    }

    /// 释放资源（停止空闲派发）。
    public func close() {
        idle.close()
        firstFrame.detach()
    }
}
