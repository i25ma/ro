import Foundation

/// 会话上下文（`spec/telemetry-spec.md` §4.4）。
///
/// > **会话上下文的唯一归属**：`session_id` + 全局 `seq` 的生成与持有属于
/// > **Telemetry 子系统**，宿主执行层 **只负责把动作转发过去**。
/// > 宿主不得自行分配 `seq`——否则两处序号空间会冲突。
///
/// - `session_id`：本次会话唯一 ID，**不跨会话复用**（string(36)）；
/// - `seq`：会话内 **全局单调序号**，从 0 递增，**不跳号**（spec §4.2）。
public final class SessionContext {

    /// 本次会话的唯一 ID。
    public let sessionId: String

    /// 下一个待分配的 `seq`。
    private var nextSeq: UInt32 = 0

    private let lock = NSLock()

    /// - Parameter sessionId: 显式指定会话 ID（测试与「跨会话补报」用）。
    ///   缺省时生成一个 UUID（string(36)）。
    public init(sessionId: String = UUID().uuidString) {
        self.sessionId = sessionId
    }

    /// 分配下一个 `seq`（**严格连续，从 0 开始**）。
    public func allocateSeq() -> UInt32 {
        lock.lock()
        defer { lock.unlock() }
        let value = nextSeq
        nextSeq &+= 1
        return value
    }

    /// 已经分配出去的 `seq` 数量（下一个 `seq` 的值）。
    public var allocatedCount: UInt32 {
        lock.lock()
        defer { lock.unlock() }
        return nextSeq
    }
}
