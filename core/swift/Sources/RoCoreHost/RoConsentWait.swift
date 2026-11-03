import Foundation

/// 「等待同意表态」的计时器（`spec/gate-semantics.md` §5.5）。
///
/// ## 它做什么
///
/// 宿主在 `consent.timeoutMs` 内**没有收到任何表态** → 判定一次「超时」。
///
/// ## 它明确**不**做什么（这三条是本类的全部要点）
///
/// 1. **不改 Core 的同意值** —— 超时后 `state.consent_state` 仍是 `unknown(0)`
///    （不变量 G-4：超时 → Core 收到 `unknown(0)`，产出 reason = `2`）。
/// 2. **不碰 `skippedMask`** —— 掩码归 Core（core-abi.md §5.1 第 b2 步），
///    宿主替它写就会破坏「跳过是幂等的」这条语义。
/// 3. **不触发重新评估** —— 超时前后的 Core 判定输入**完全一样**
///    （触发器到没到 + 同意值是多少），所以超时**不可能**改变任何 SDK 的动作。
///
/// → 超时的**唯一**可观测后果是一条 `ro.consent.state` 事件：
/// `state=unknown` / `source=<att|cmp|manual>` / `reason=consent_unknown`。
///
/// ## 为什么需要它
///
/// 没有它，「弹窗一直没回来」与「用户还没表态」在遥测里**长得一模一样**
/// —— 两者都没有 `ro.consent.state`。事后无法区分
/// 「合规地等到了拒绝」与「弹窗根本没出现 / 回调丢了」。
///
/// ## 状态机
///
/// ```
///   IDLE ──begin(now)──▶ WAITING ──settle()（收到表态）──▶ DONE
///                          │
///                          └──poll(now) 判定超时 ──▶ DONE
/// ```
///
/// `DONE` 是**终态**：本次会话里不会再等第二次。
///
/// > Kotlin 端（`com.ro.core.host.RoConsentWait`）**逐条对应**。
public final class RoConsentWait {

    /// 等待上限（毫秒）；`0` = **不计时**
    /// （与 `conditionTimeoutMs` 的约定一致：0 = 不等待）。
    public let timeoutMs: Int

    private let lock = NSLock()

    /// 等待起点（单调毫秒）；`-1` = 当前不在等待。
    private var waitingSinceMs: Int64 = -1

    /// 本次会话的等待是否已经结束（收到表态 **或** 已超时）。
    private var done = false

    public init(timeoutMs: Int) {
        self.timeoutMs = timeoutMs
    }

    /// 当前是否正在等待。
    public var isWaiting: Bool {
        lock.lock()
        defer { lock.unlock() }
        return waitingSinceMs >= 0
    }

    /// 开始等待。
    ///
    /// **幂等**：已经在等就**不重置起点** ——
    /// 重复调用不能把超时无限往后推（「一直报 unknown」会让超时永远不到，
    /// 与 `RoLoginCoordinator` 的同一条教训一致）。
    public func begin(nowMs: Int64) {
        lock.lock()
        defer { lock.unlock() }
        guard timeoutMs > 0, !done, waitingSinceMs < 0 else { return }
        waitingSinceMs = nowMs
    }

    /// 收到表态 → 等待结束。
    ///
    /// 之后**不会**再开始等待：同意已经有答案了，再等一次没有意义。
    public func settle() {
        lock.lock()
        defer { lock.unlock() }
        done = true
        waitingSinceMs = -1
    }

    /// 检查是否已超时。
    ///
    /// - Returns: **恰好在首次**判定为超时时返回 `true`（之后永远返回 `false`）。
    @discardableResult
    public func poll(nowMs: Int64) -> Bool {
        lock.lock()
        defer { lock.unlock() }
        guard timeoutMs > 0, !done, waitingSinceMs >= 0 else { return false }
        let since = waitingSinceMs
        // 单调钟不该回退；真回退了也不能判成超时（否则一次时钟异常就报一次「超时」）。
        guard nowMs >= since, nowMs - since >= Int64(timeoutMs) else { return false }
        done = true
        waitingSinceMs = -1
        return true
    }
}
