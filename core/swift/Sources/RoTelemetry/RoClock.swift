import Dispatch
import Foundation

/// RO 的 **双时钟**（`spec/telemetry-spec.md` §4.1）。
///
/// > **双时钟的唯一归属**：时钟基准属于 **Telemetry 子系统**，
/// > 宿主执行层 **不得** 再实现一套时钟——两处实现必然漂移（spec §4.1）。
///
/// - `monotonicMs`：进程启动后的单调毫秒 —— **会话内排序**用；
/// - `wallMs`：UTC wall clock 毫秒 —— **跨会话 / 跨设备**关联用。
///
/// 两个时钟都 **必须** 上报：只报一个的实现不合规（spec §4.1）。
public protocol RoClock: AnyObject {
    /// 进程启动后的单调毫秒。
    var monotonicMs: UInt64 { get }
    /// UTC wall clock 毫秒。
    var wallMs: UInt64 { get }
}

/// 真实时钟：单调时钟来自 `DispatchTime`（不受用户改系统时间影响），
/// wall clock 来自 `Date`。
public final class SystemRoClock: RoClock {

    /// 进程启动瞬间的单调时钟基准（`t_mono` 从这里开始算）。
    private let processStartUptimeMs: UInt64

    /// 当前单调时钟（毫秒）。
    ///
    /// ⚠️ **不要用 `DispatchTime.uptimeMilliseconds`** —— 那是 **Darwin 专有**的便捷属性，
    /// 在 Linux / Windows 的 swift-corelibs-libdispatch 上**不存在**
    /// （`value of type 'DispatchTime' has no member 'uptimeMilliseconds'` → 编译直接失败）。
    /// `uptimeNanoseconds / 1_000_000` 在**所有平台**都可用，且与 `uptimeMilliseconds`
    /// **完全等价**（同样是整数除法截断）。
    private static func uptimeMs() -> UInt64 {
        DispatchTime.now().uptimeNanoseconds / 1_000_000
    }

    public init() {
        processStartUptimeMs = SystemRoClock.uptimeMs()
    }

    public var monotonicMs: UInt64 {
        let now = SystemRoClock.uptimeMs()
        return now >= processStartUptimeMs ? now - processStartUptimeMs : 0
    }

    public var wallMs: UInt64 {
        let seconds = Date().timeIntervalSince1970
        if seconds <= 0 { return 0 }
        return UInt64(seconds * 1000.0)
    }
}

/// 手动时钟（测试专用）：时间只在显式调用 `advance` 时前进。
public final class ManualRoClock: RoClock {

    public private(set) var monotonicMs: UInt64
    public private(set) var wallMs: UInt64

    public init(monotonicMs: UInt64 = 0, wallMs: UInt64 = 0) {
        self.monotonicMs = monotonicMs
        self.wallMs = wallMs
    }

    /// 推进两个时钟。
    public func advance(ms: UInt64) {
        monotonicMs &+= ms
        wallMs &+= ms
    }

    /// 直接设置单调时钟。
    public func setMonotonic(_ value: UInt64) {
        monotonicMs = value
    }

    /// 直接设置 wall clock。
    public func setWall(_ value: UInt64) {
        wallMs = value
    }
}
