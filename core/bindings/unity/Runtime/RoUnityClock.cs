// =============================================================================
// RO Unity 绑定 —— 单调时钟
//
// Core **不读时钟**（`core-abi.md` §1「零时钟」），`now_ms` 由调用方传入。
// 这里用 `Stopwatch` 而不是 `Time.realtimeSinceStartup`：
//   * `Stopwatch` 是纯 BCL，**任何线程都能读**（空闲线程要用）；
//   * `Time.*` 是 Unity API，只能在主线程用。
// =============================================================================

using System.Diagnostics;
using RoUnity.Core;

namespace RoUnity.Runtime
{
    /// <summary>
    /// 基于 <see cref="Stopwatch"/> 的单调时钟（毫秒）。
    /// </summary>
    /// <remarks>
    /// `Stopwatch` 是单调递增的，且 **线程安全**——空闲后台线程与主线程可以共用同一个实例。
    /// </remarks>
    public sealed class RoUnityClock : IRoClock
    {
        private readonly Stopwatch stopwatch = Stopwatch.StartNew();

        /// <inheritdoc />
        public long MonotonicMs
        {
            get { return stopwatch.ElapsedMilliseconds; }
        }
    }
}
