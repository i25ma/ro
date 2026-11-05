// =============================================================================
// RO Unity 绑定 —— 「等待同意表态」的计时器（`spec/gate-semantics.md` §5.5）
//
// ## 它做什么
// ------------
// 宿主在 `consent.timeoutMs` 内 **没有收到任何表态** → 判定一次「超时」。
//
// ## 它明确 **不** 做什么（这三条是本类的全部要点）
// ------------------------------------------------------
// 1. **不改 Core 的同意值** —— 超时后 `state.consent_state` 仍是 `unknown(0)`
//    （不变量 G-4：超时 → Core 收到 `unknown(0)`，产出 reason = `2`）。
// 2. **不碰 `skipped_mask`** —— 掩码归 Core（core-abi.md §5.1 第 b2 步），
//    宿主替它写就会破坏「跳过是幂等的」这条语义。
// 3. **不触发重新评估** —— 超时前后的 Core 判定输入 **完全一样**
//    （触发器到没到 + 同意值是多少），所以超时 **不可能** 改变任何 SDK 的动作。
//
// → 超时的 **唯一** 可观测后果是一条 `ro.consent.state` 事件：
//   `state=unknown` / `source=<att|cmp|manual>` / `reason=consent_unknown`。
//
// ## 状态机
// --------
// ```
//   IDLE ──begin(now)──▶ WAITING ──settle()（收到表态）──▶ DONE
//                          │
//                          └──poll(now) 判定超时 ──▶ DONE
// ```
//
// `DONE` 是 **终态**：本次会话里不会再等第二次。
//
// ## 与两端的对等物
// ----------------
// Kotlin：`core/kotlin/src/main/kotlin/com/ro/core/host/RoConsentWait.kt`
// Swift ：`core/swift/Sources/RoCoreHost/RoConsentWait.swift`
// 三者的 **状态机与边界** 逐条一致。
// =============================================================================

namespace RoUnity.Core
{
    /// <summary>
    /// 「等待同意表态」的计时器（`spec/gate-semantics.md` §5.5）。
    /// </summary>
    /// <remarks>
    /// ⚠️ **线程安全**：宿主可能在工作线程上调用 <c>Begin</c>，
    /// 而同意回调在主线程 → 全部状态都走同一把锁。
    /// </remarks>
    public sealed class RoConsentWait
    {
        /// <summary>等待上限（毫秒）；<c>0</c> = **不计时**。</summary>
        private readonly int timeoutMs;

        /// <summary>等待起点（单调毫秒）；<c>-1</c> = 当前不在等待。</summary>
        private long waitingSinceMs = -1L;

        /// <summary>本次会话的等待是否已经结束（收到表态 **或** 已超时）。</summary>
        private bool done;

        /// <summary>串行化用的锁。</summary>
        private readonly object gate = new object();

        /// <summary>
        /// 建一个计时器。
        /// </summary>
        /// <param name="timeoutMs">
        /// 等待上限（毫秒）；<c>0</c> = **不计时**
        /// （与 <c>conditionTimeoutMs</c> 的约定一致：0 = 不等待）。
        /// </param>
        public RoConsentWait(int timeoutMs)
        {
            this.timeoutMs = timeoutMs;
        }

        /// <summary>等待上限（毫秒）；<c>0</c> = **不计时**。</summary>
        public int TimeoutMs
        {
            get { return timeoutMs; }
        }

        /// <summary>当前是否正在等待。</summary>
        public bool IsWaiting
        {
            get { lock (gate) { return waitingSinceMs >= 0L; } }
        }

        /// <summary>
        /// 开始等待。
        /// </summary>
        /// <remarks>
        /// **幂等**：已经在等就 **不重置起点** ——
        /// 重复调用不能把超时无限往后推（「一直报 unknown」会让超时永远不到，
        /// 与 `RoLoginCoordinator` 的同一条教训一致）。
        /// </remarks>
        /// <param name="nowMs">当前单调时刻（毫秒）。</param>
        public void Begin(long nowMs)
        {
            lock (gate)
            {
                if (timeoutMs <= 0)
                {
                    return;
                }

                if (done || waitingSinceMs >= 0L)
                {
                    return;
                }

                waitingSinceMs = nowMs;
            }
        }

        /// <summary>
        /// 收到表态 → 等待结束。
        /// </summary>
        /// <remarks>
        /// 之后 **不会** 再开始等待：同意已经有答案了，再等一次没有意义。
        /// </remarks>
        public void Settle()
        {
            lock (gate)
            {
                done = true;
                waitingSinceMs = -1L;
            }
        }

        /// <summary>
        /// 检查是否已超时。
        /// </summary>
        /// <param name="nowMs">当前单调时刻（毫秒）。</param>
        /// <returns>**恰好在首次** 判定为超时时返回 <c>true</c>（之后永远返回 <c>false</c>）。</returns>
        public bool Poll(long nowMs)
        {
            lock (gate)
            {
                if (timeoutMs <= 0 || done)
                {
                    return false;
                }

                long since = waitingSinceMs;
                if (since < 0L)
                {
                    return false;
                }

                // 单调钟不该回退；真回退了也不能判成超时（否则一次时钟异常就报一次「超时」）。
                if (nowMs < since)
                {
                    return false;
                }

                if (nowMs - since < timeoutMs)
                {
                    return false;
                }

                done = true;
                waitingSinceMs = -1L;
                return true;
            }
        }
    }
}
