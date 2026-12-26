import QuartzCore
import RoTrigger

/// iOS 的首帧钩子：`CADisplayLink` 的**首次回调**。
///
/// 契约来自 `RoTrigger.FirstFrameHook`（仓里 `FirstFrameTriggerSource.swift` 的注释里
/// 给了同一段胶水示例）：把「下一帧渲染完成」的时刻（纳秒）交给 RO。
///
/// 只触发一次：第一次回调后立刻 `invalidate()`，避免 `CADisplayLink` 的 target 强引用
/// 造成循环引用，也避免重复触发（闩锁本身在 `FirstFrameTriggerSource` 里也有）。
final class DisplayLinkHook: FirstFrameHook {

    private var link: CADisplayLink?
    private var onFrame: ((UInt64) -> Void)?

    func postFirstFrameCallback(_ onFrame: @escaping (UInt64) -> Void) {
        self.onFrame = onFrame
        let link = CADisplayLink(target: self, selector: #selector(handle(_:)))
        link.add(to: .main, forMode: .common)
        self.link = link
    }

    @objc private func handle(_ link: CADisplayLink) {
        link.invalidate()
        self.link = nil
        let nanos = UInt64(link.timestamp * 1_000_000_000)
        TraceLog.record("first_frame_rendered", "nanos=\(nanos)")
        let callback = onFrame
        onFrame = nil
        callback?(nanos)
    }
}
