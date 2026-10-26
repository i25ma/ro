// =============================================================================
// RO Unity 绑定 —— 空闲检测（纯 C#）
//
// ## 为什么单独一个类
//
// `idle` 这个 trigger 的判定必须能在 **没有 Unity 的机器上** 单测：
// 「多久没动静算空闲」「一个空闲周期只触发一次」是纯逻辑，
// 与 Unity 没有任何关系，因此放在 `RoUnity.Core`（`noEngineReferences: true`）。
//
// ## 线程模型（重要）
//
// - `NotifyActivity()` 由 **Unity 主线程** 调用（主线程才知道玩家有没有操作）；
// - `TryFire()` 由 **后台线程** 调用；
// - 两者之间只通过 `Interlocked` 通信 —— **后台线程绝不碰 UnityEngine**。
// =============================================================================

using System.Threading;

namespace RoUnity.Core
{
    /// <summary>
    /// 空闲观察器：判断「玩家已经多久没操作了」。
    /// </summary>
    public sealed class RoIdleWatcher
    {
        private readonly IRoClock clock;
        private readonly int idleThresholdMs;

        /// <summary>最后一次「有活动」的时刻（单调毫秒）。</summary>
        private long lastActivityMs;

        /// <summary>当前空闲周期是否已经触发过（0/1）。</summary>
        private int fired;

        /// <summary>
        /// 建一个观察器。
        /// </summary>
        /// <param name="clock">单调时钟（必须是线程安全的）。</param>
        /// <param name="idleThresholdMs">空闲阈值（毫秒）。</param>
        public RoIdleWatcher(IRoClock clock, int idleThresholdMs)
        {
            if (clock == null) throw new System.ArgumentNullException("clock");
            if (idleThresholdMs <= 0) throw new System.ArgumentOutOfRangeException("idleThresholdMs");

            this.clock = clock;
            this.idleThresholdMs = idleThresholdMs;
            this.lastActivityMs = clock.MonotonicMs;
            this.fired = 0;
        }

        /// <summary>空闲阈值（毫秒）。</summary>
        public int IdleThresholdMs
        {
            get { return idleThresholdMs; }
        }

        /// <summary>
        /// 报告「玩家有操作」（Unity 主线程调用）。
        /// </summary>
        /// <remarks>
        /// 同时重置「本空闲周期已触发」标记 —— 玩家重新操作之后，
        /// 下一次空闲应当 **再次** 触发 idle（`idle` 是闩锁条件，不是边沿事件）。
        /// </remarks>
        public void NotifyActivity()
        {
            Interlocked.Exchange(ref lastActivityMs, clock.MonotonicMs);
            Interlocked.Exchange(ref fired, 0);
        }

        /// <summary>
        /// 询问「现在是否应当触发 idle」（后台线程调用）。
        /// </summary>
        /// <returns>
        /// 返回 `true` 表示 **恰好在这一次** 应当触发 idle；
        /// 之后对同一个空闲周期再调用一律返回 `false`。
        /// </returns>
        public bool TryFire()
        {
            long now = clock.MonotonicMs;
            long last = Interlocked.Read(ref lastActivityMs);
            if (now - last < idleThresholdMs)
            {
                return false;
            }

            // 只有第一个观察到空闲的人拿到 true（其余并发调用者拿到 false）。
            return Interlocked.CompareExchange(ref fired, 1, 0) == 0;
        }
    }
}
