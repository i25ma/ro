import RoCoreKit

/// **手动触发源**（`trigger: manual`）。
///
/// 业务在合适的时机（关卡加载完 / 弹窗关闭后 / 玩家点击了「开始」）调 `fire()`。
///
/// ## 幂等
///
/// 本类 **不闩锁**：每次 `fire()` 都会派发一次 `MANUAL` 事件。
/// 重复派发是安全的——Core 的 trigger 是 **闩锁条件**（core-abi.md §5.0），
/// 且 `executed_mask` 保证「同一会话内同一 SDK 至多初始化一次」。
public final class ManualTriggerSource: TriggerSource {

    /// 触发器（`manual`）。
    public let trigger: RoTrigger = .manual

    private let sink: TriggerSink

    public init(sink: TriggerSink) {
        self.sink = sink
    }

    /// 业务手动触发。
    public func fire() {
        sink.onTrigger(.manual)
    }

    public func detach() {
        // 手动触发源没有需要释放的资源。
    }
}
