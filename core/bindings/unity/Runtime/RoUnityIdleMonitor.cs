// =============================================================================
// RO Unity 绑定 —— 空闲监控（后台线程）
//
// ## 线程分工
//
// | 线程 | 做什么 | 碰 Unity API 吗 |
// |---|---|---|
// | **Unity 主线程** | 检测「玩家有没有操作」→ `NotifyActivity()` | ✅（`Input` 只能在主线程读） |
// | **RO 后台线程** | 轮询「够久没操作了吗」→ 触发 idle 事件 | ❌ **绝不** |
//
// ## 为什么 idle 要放后台线程
//
// `trigger: idle` 的 SDK（例如 Firebase Analytics）初始化通常比较慢。
// 放在主线程会直接体现为 **掉帧**；放后台线程则完全不占主线程。
//
// ## 铁律
//
// 后台线程里 **不得** 出现任何 Unity API 调用（`Input` / `Time` / `GameObject` / …），
// 否则真机上会抛「只能在主线程调用」的异常，表现为随机崩溃。
// 这一点由 `tools/check_unity_conformance.py` **静态强制**。
// =============================================================================

using System;
using System.Threading;
using RoUnity.Core;
using RoUnity.Interop;

namespace RoUnity.Runtime
{
    /// <summary>
    /// 空闲监控：主线程喂「有活动」，后台线程判「空闲到了」。
    /// </summary>
    public sealed class RoUnityIdleMonitor : IDisposable
    {
        /// <summary>后台线程的轮询间隔（毫秒）。</summary>
        private const int PollIntervalMs = 250;

        private readonly RoIdleWatcher watcher;
        private readonly Action onIdle;

        /// <summary>后台线程是否应该在跑。</summary>
        private volatile bool running;

        /// <summary>后台线程最近一次异常（由主线程取走并打日志）。</summary>
        private volatile string lastWorkerError;

        private Thread worker;

        /// <summary>
        /// 建一个空闲监控。
        /// </summary>
        /// <param name="clock">单调时钟。</param>
        /// <param name="idleThresholdMs">空闲阈值（毫秒）。</param>
        /// <param name="onIdle">空闲到达时的回调（在后台线程上被调用）。</param>
        public RoUnityIdleMonitor(IRoClock clock, int idleThresholdMs, Action onIdle)
        {
            if (onIdle == null) throw new ArgumentNullException("onIdle");

            watcher = new RoIdleWatcher(clock, idleThresholdMs);
            this.onIdle = onIdle;
        }

        /// <summary>空闲阈值（毫秒）。</summary>
        public int IdleThresholdMs
        {
            get { return watcher.IdleThresholdMs; }
        }

        /// <summary>后台线程最近一次异常（主线程取走；取走后清空）。</summary>
        public string TakeLastWorkerError()
        {
            string error = lastWorkerError;
            lastWorkerError = null;
            return error;
        }

        /// <summary>
        /// 报告「玩家有操作」（**主线程调用**）。
        /// </summary>
        public void NotifyUserActivity()
        {
            watcher.NotifyActivity();
        }

        /// <summary>启动后台线程。</summary>
        public void Start()
        {
            if (running)
            {
                return;
            }

            running = true;
            worker = new Thread(WorkerLoop);
            worker.IsBackground = true;
            worker.Name = "ro-idle";
            worker.Start();
        }

        /// <summary>停止后台线程（幂等）。</summary>
        public void Stop()
        {
            running = false;

            Thread current = worker;
            if (current == null)
            {
                return;
            }

            current.Join(PollIntervalMs * 4);
            worker = null;
        }

        /// <summary>释放资源。</summary>
        public void Dispose()
        {
            Stop();
        }

        /// <summary>
        /// 后台线程的主循环。
        /// </summary>
        /// <remarks>
        /// ⚠️ 本方法 **不得** 调用任何 Unity API——它跑在后台线程上。
        ///    `tools/check_unity_conformance.py` 会静态检查这一点。
        /// </remarks>
        private void WorkerLoop()
        {
            // Android：把本线程挂到 JVM 上，否则后续 JNI 调用会崩。
            RoNativeThread.EnsureAttached();

            try
            {
                while (running)
                {
                    if (watcher.TryFire())
                    {
                        try
                        {
                            onIdle();
                        }
                        catch (Exception ex)
                        {
                            // 不在这里打日志（后台线程不该碰 Unity API）——
                            // 存下来，由主线程在 Update 里取走并打印。
                            lastWorkerError = ex.GetType().Name + ": " + ex.Message;
                        }
                    }

                    Thread.Sleep(PollIntervalMs);
                }
            }
            finally
            {
                RoNativeThread.Detach();
            }
        }
    }
}
