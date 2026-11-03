import Dispatch
import Foundation
import RoCoreKit

/// **空闲触发源**（`trigger: idle`）。
///
/// ## 硬规则：**不许占用主线程**
///
/// `idle` 的语义是「主线程没活干了」——如果回调本身跑在主线程上，
/// 它就会 **占住** 那个它刚刚判定为空闲的线程，反而拖慢下一帧。
///
/// 因此本类 **一律把派发动作投给工作队列**（`queue`），
/// 调用方（主线程）只付出一次入队的成本。
///
/// ## 闩锁
///
/// 本类 **不闩锁**：每次 `notifyIdle()` 都会派发一次 `IDLE` 事件。
/// 重复派发是安全的（Core 的 trigger 是闩锁条件，见 core-abi.md §5.0）。
public final class IdleTriggerSource: TriggerSource {

    /// 触发器（`idle`）。
    public let trigger: RoTrigger = .idle

    /// 自建工作队列的标签（可辨认，便于诊断与测试断言）。
    public static let defaultQueueLabel = "com.ro.trigger.idle"

    private let sink: TriggerSink

    /// 实际使用的队列（**必须是后台队列**，不得是主线程直执行器）。
    private let queue: DispatchQueue

    private let lock = NSLock()
    private var closed = false

    /// - Parameters:
    ///   - sink: 事件下游。
    ///   - queue: 工作队列；`nil` = 自建一条 **串行** 后台队列
    ///     （对应 Kotlin 端的单线程守护线程池）。
    public init(sink: TriggerSink, queue: DispatchQueue? = nil) {
        self.sink = sink
        if let queue = queue {
            self.queue = queue
        } else {
            self.queue = DispatchQueue(label: IdleTriggerSource.defaultQueueLabel)
        }
    }

    /// 主机空闲 → **投递到工作线程**（绝不占用主线程）。
    public func notifyIdle() {
        lock.lock()
        let isClosed = closed
        lock.unlock()
        guard !isClosed else { return }

        queue.async { [weak self] in
            guard let strongSelf = self else { return }
            strongSelf.sink.onTrigger(.idle)
        }
    }

    /// 关闭自建的工作队列（调用方提供的队列不受影响）。
    ///
    /// > **与 Kotlin 的差异**：Kotlin 可以 `shutdownNow()` 掉线程池，
    /// > 关闭后再 `execute` 会抛 `RejectedExecutionException`；
    /// > GCD 的队列 **没有** 「关闭」这个概念，因此这里退化成
    /// > 「关闭后不再派发」——语义上更安全（不会把异常抛给调用方）。
    public func close() {
        lock.lock()
        closed = true
        lock.unlock()
    }

    public func detach() {
        // 空闲触发源没有「挂载」概念：它随时可以派发。
    }
}
