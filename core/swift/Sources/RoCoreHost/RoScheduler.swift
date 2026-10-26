import Dispatch
import Foundation

/// 宿主执行层的 **线程调度** 抽象。
///
/// 为什么要抽象：主线程切换与工作线程调度是 **宿主** 的职责
/// （`spec/adapter-interface.md` §4.1「主线程切换由宿主做」），
/// 而测试需要一个 **不依赖 run loop** 的实现。
public protocol RoScheduler: AnyObject {

    /// 当前是否已经在主线程。
    var isMainThread: Bool { get }

    /// 在主线程执行（**已经**在主线程时就地执行，避免自锁）。
    func runOnMain(_ block: @escaping () -> Void)

    /// 在工作线程执行。
    func runOnWorker(_ block: @escaping () -> Void)
}

/// 基于 GCD 的默认实现。
public final class DispatchRoScheduler: RoScheduler {

    /// 承载非主线程 init 的队列。
    private let workerQueue: DispatchQueue

    public init(workerQueue: DispatchQueue = DispatchQueue(label: "com.ro.core.init", qos: .utility)) {
        self.workerQueue = workerQueue
    }

    public var isMainThread: Bool { Thread.isMainThread }

    public func runOnMain(_ block: @escaping () -> Void) {
        if Thread.isMainThread {
            block()
            return
        }
        DispatchQueue.main.async(execute: block)
    }

    public func runOnWorker(_ block: @escaping () -> Void) {
        workerQueue.async(execute: block)
    }
}

/// 同步执行的实现（测试专用）：两个方法都 **就地** 执行。
public final class ImmediateRoScheduler: RoScheduler {

    /// 记录工作线程上执行过的块（测试断言用）。
    public private(set) var workerCallCount = 0

    /// 记录主线程上执行过的块（测试断言用）。
    public private(set) var mainCallCount = 0

    public init() {}

    public var isMainThread: Bool { true }

    public func runOnMain(_ block: @escaping () -> Void) {
        mainCallCount += 1
        block()
    }

    public func runOnWorker(_ block: @escaping () -> Void) {
        workerCallCount += 1
        block()
    }
}
