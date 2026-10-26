// =============================================================================
// RO Unity 绑定 —— 主线程调度器
//
// ## 为什么不能直接用 `UnityEngine.Object` 的主线程 API
//
// Unity 的绝大多数 API **只能在主线程调用**，从工作线程调用会抛
// `UnityException: get_isPlaying can only be called from the main thread`
// 之类的异常——在真机上表现为随机崩溃，且极难复现。
//
// ## 做法
//
// 投递侧（任意线程）：只做一次 `ConcurrentQueue.Enqueue` —— **不碰任何 Unity API**；
// 消费侧（主线程）：每帧在 `Update` 里把队列排空。
//
// 这样后台线程 **永远不会** 直接调用 Unity API，
// 而主线程也不会被后台线程阻塞。
//
// `adapter-interface.md` §4.1：主线程切换 **由宿主做**，适配器只声明需求。
// =============================================================================

using System;
using System.Collections.Concurrent;
using System.Threading;
using RoUnity.Core;
using UnityEngine;

namespace RoUnity.Runtime
{
    /// <summary>
    /// 把任务从任意线程投递到 Unity 主线程执行。
    /// </summary>
    public sealed class RoUnityDispatcher : IRoMainThreadDispatcher
    {
        /// <summary>单帧最多排空多少个任务（防止一次排空把帧拖死）。</summary>
        private const int MaxDrainPerFrame = 64;

        private readonly ConcurrentQueue<Action> queue = new ConcurrentQueue<Action>();

        /// <summary>Unity 主线程的托管线程 id（0 = 还没记录）。</summary>
        private int mainThreadId;

        /// <summary>
        /// 记录主线程 id。**必须在主线程调用**（通常在 `Awake` 里）。
        /// </summary>
        public void CaptureMainThread()
        {
            mainThreadId = Thread.CurrentThread.ManagedThreadId;
        }

        /// <inheritdoc />
        public bool IsMainThread
        {
            get { return Thread.CurrentThread.ManagedThreadId == mainThreadId; }
        }

        /// <inheritdoc />
        public void Post(Action action)
        {
            if (action == null)
            {
                return;
            }

            // 只入队——**不调用任何 Unity API**（本方法可能在工作线程被调用）。
            queue.Enqueue(action);
        }

        /// <summary>
        /// 排空队列（**只应在主线程调用**，由 `Update` 驱动）。
        /// </summary>
        /// <remarks>
        /// 每个任务都单独 `try/catch`：一个 SDK 初始化抛异常，
        /// **不能**带崩这一帧（`adapter-interface.md` §4.1）。
        /// </remarks>
        public void Drain()
        {
            int drained = 0;
            Action action;
            while (drained < MaxDrainPerFrame && queue.TryDequeue(out action))
            {
                drained++;
                try
                {
                    action();
                }
                catch (Exception ex)
                {
                    Debug.LogError("[RO] 主线程任务抛异常（已隔离）: " + ex.GetType().Name + ": " + ex.Message);
                }
            }
        }

        /// <summary>队列里还剩多少个任务（诊断用）。</summary>
        public int PendingCount
        {
            get { return queue.Count; }
        }
    }
}
