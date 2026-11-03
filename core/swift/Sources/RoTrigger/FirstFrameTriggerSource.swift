import Foundation
import RoCoreKit

/// **首帧钩子**（平台侧实现）。
///
/// 平台的「首帧」信号长这样：
///
/// | 平台 | 原生 API | 回调参数 |
/// |---|---|---|
/// | iOS | `CADisplayLink` 的首次回调 | `timestamp`（秒） |
/// | Android | `Choreographer.getInstance().postFrameCallback { ... }` | `frameTimeNanos` |
///
/// ## 为什么是接口
///
/// 本模块 **不依赖 Xcode / Android SDK**（同 `ro/adapters/adapter-api` 的
/// `RoContext.appContext: Any?` 手法），因此：
///
/// - **本模块** 只声明 `FirstFrameHook` 契约；
/// - **宿主工程**（iOS / Android 模块）写 3 行胶水把它接上。
///
/// 胶水示例（写在客户的 iOS 模块里，不在本仓）：
///
/// ```swift
/// final class DisplayLinkHook: FirstFrameHook {
///     func postFirstFrameCallback(_ onFrame: @escaping (UInt64) -> Void) {
///         let link = CADisplayLink(target: self, selector: #selector(onFrame(_:)))
///         link.add(to: .main, forMode: .common)
///     }
///
///     @objc private func onFrame(_ link: CADisplayLink) {
///         link.invalidate()
///         onFrame(UInt64(link.timestamp * 1_000_000_000)))
///     }
/// }
/// ```
public protocol FirstFrameHook: AnyObject {

    /// 注册「下一帧渲染完成」的回调。
    ///
    /// - Parameter onFrame: 帧时间戳（**纳秒**，平台原样传入）。
    func postFirstFrameCallback(_ onFrame: @escaping (UInt64) -> Void)
}

/// **帧回调的最小抽象**（可选）。
///
/// 与 `FirstFrameHook` 的区别：本接口 **直接就是** 「一帧回调」的形状，
/// 宿主可以用一行胶水实现它（见 `FirstFrameHook` 的示例）。
///
/// 存在的意义：让「首帧」这件事在 **没有平台 SDK** 的环境下
/// 也能被写出来、被单测覆盖。
///
/// > **命名说明**：Kotlin 端叫 `ChoreographerLike`（Android `Choreographer` 的形状）。
/// > 这里 **刻意保留同名**，好让两端逐类型比对（`tools/check_platform_parity.py`）；
/// > iOS 侧由宿主用 `CADisplayLink` 实现同一个协议——**协议形状保持一致**。
public protocol ChoreographerLike: AnyObject {

    /// 注册一帧回调（参数 = 帧时间戳，纳秒）。
    func postFrameCallback(_ callback: @escaping (UInt64) -> Void)
}

/// `ChoreographerLike` → `FirstFrameHook` 的适配器。
public final class ChoreographerFirstFrameHook: FirstFrameHook {

    private let choreographer: ChoreographerLike

    public init(choreographer: ChoreographerLike) {
        self.choreographer = choreographer
    }

    public func postFirstFrameCallback(_ onFrame: @escaping (UInt64) -> Void) {
        choreographer.postFrameCallback(onFrame)
    }
}

/// **首帧触发源**（`trigger: firstFrame`）。
///
/// ## 两条硬规则
///
/// 1. **只在首帧渲染完成之后触发** —— 触发信号来自平台的帧回调，
///    也就是说：**回调被调用 = 那一帧已经渲染完成**。
///    在回调之前，本类 **一次都不会派发**。
/// 2. **只触发一次（闩锁）** —— 首帧一辈子只有一次；
///    之后的帧回调全部忽略。
///
/// ## 帧时间戳
///
/// `onFrameRendered(_:)` 会把该帧的时间戳 **原样记住**（`firstFrameTimeNanos`），
/// 供宿主做归因（这一帧到底花了多久）。RO **不会**用它做任何调度判定——
/// Core 不读时钟（core-abi.md §1）。
public final class FirstFrameTriggerSource: TriggerSource {

    /// 触发器（`firstFrame`）。
    public let trigger: RoTrigger = .firstFrame

    private let sink: TriggerSink

    private let lock = NSLock()
    private var latched = false
    private var storedFrameTimeNanos: UInt64 = 0

    public init(sink: TriggerSink) {
        self.sink = sink
    }

    /// 首帧时间戳（纳秒）；尚未触发时为 0。
    public var firstFrameTimeNanos: UInt64 {
        lock.lock()
        defer { lock.unlock() }
        return storedFrameTimeNanos
    }

    /// 是否已经闩锁（= 是否已经触发过）。
    public var isLatched: Bool {
        lock.lock()
        defer { lock.unlock() }
        return latched
    }

    /// 平台帧回调：**该帧渲染完成**。
    ///
    /// 只有第一次调用会被接受；之后的帧回调一律忽略。
    public func onFrameRendered(_ frameTimeNanos: UInt64) {
        lock.lock()
        if latched {
            lock.unlock()
            return
        }
        // 闩锁：只有第一帧能通过。
        latched = true
        storedFrameTimeNanos = frameTimeNanos
        lock.unlock()

        // 派发发生在「渲染完成」之后，绝不早于帧回调。
        sink.onTrigger(.firstFrame)
    }

    /// 挂上平台钩子：钩子回调的第一帧会自动触发本触发源。
    public func attachHook(_ hook: FirstFrameHook) {
        hook.postFirstFrameCallback { [weak self] nanos in
            self?.onFrameRendered(nanos)
        }
    }

    public func detach() {
        // 首帧闩锁 **不可撤销**：首帧只发生一次，撤销它没有意义。
    }
}
