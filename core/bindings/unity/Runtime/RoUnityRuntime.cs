// =============================================================================
// RO Unity 绑定 —— 运行时宿主（`MonoBehaviour`）
//
// ## 它做什么
//
// 1. 装配编排器（`RoOrchestrator`）；
// 2. 读 `plan.bin` 并装进编排器；
// 3. 每帧 **排空主线程任务队列**（后台线程投递过来的 SDK init 在这里执行）；
// 4. 检测玩家活动 → 喂给空闲监控；
// 5. 首帧渲染完成 → 触发 `firstFrame`；
// 6. 后台线程检测到空闲 → 触发 `idle`。
//
// ## 客户怎么用
//
// ```csharp
// 启动前注册适配器（此时还没有任何 Unity 对象，可以放在静态初始化里）：
// RoUnityRuntime.RegisterAdapter(new MyAppsFlyerAdapter());
//
// 拿到同意结果 / 登录状态后：
// RoUnityRuntime.Instance.Orchestrator.OnConsentChanged(RoAbi.ConsentStateGranted);
// RoUnityRuntime.Instance.Orchestrator.OnLoginChanged(RoAbi.LoginStateLoggedIn);
// ```
//
// ⚠️ **删掉原来手写的 SDK init 调用**——留着就等于绕过了门闩
//    （`docs/onboarding/quickstart-5min.md` §6）。
// =============================================================================

using System;
using System.Collections;
using System.Collections.Generic;
using RoUnity.Core;
using RoUnity.Interop;
using UnityEngine;

namespace RoUnity.Runtime
{
    /// <summary>
    /// RO 的 Unity 运行时宿主。
    /// </summary>
    [DisallowMultipleComponent]
    public sealed class RoUnityRuntime : MonoBehaviour
    {
        /// <summary>默认空闲阈值（毫秒）—— 30 秒没操作算空闲。</summary>
        public const int DefaultIdleThresholdMs = 30000;

        /// <summary>全局唯一实例。</summary>
        private static RoUnityRuntime instance;

        /// <summary>启动前静态注册的适配器（等 <c>Awake</c> 时并入注册表）。</summary>
        private static readonly List<IRoAdapter> pendingAdapters = new List<IRoAdapter>();

        private RoUnityDispatcher dispatcher;
        private RoUnityAdapterRegistry registry;
        private RoUnityClock clock;
        private RoUnityIdleMonitor idleMonitor;
        private RoOrchestrator orchestrator;

        /// <summary>全局唯一实例（未创建时为 <c>null</c>）。</summary>
        public static RoUnityRuntime Instance
        {
            get { return instance; }
        }

        /// <summary>编排器（未装配完成时为 <c>null</c>）。</summary>
        public RoOrchestrator Orchestrator
        {
            get { return orchestrator; }
        }

        /// <summary>适配器注册表（客户注册适配器用）。</summary>
        public RoUnityAdapterRegistry Registry
        {
            get { return registry; }
        }

        /// <summary>
        /// 编排元数据出口（可为空 = 不上报）。
        /// </summary>
        /// <remarks>
        /// 必须在 <see cref="CreateIfNeeded"/> 之前设置——装配之后设置不会补发历史事件。
        /// </remarks>
        public static IRoTelemetrySink TelemetrySink { get; set; }

        /// <summary>编排器就绪时触发（参数是编排器）。</summary>
        public static event Action<RoOrchestrator> OrchestratorReady;

        /// <summary>
        /// 静态注册一个适配器（可以在任何时候调用，包括 <c>Awake</c> 之前）。
        /// </summary>
        public static void RegisterAdapter(IRoAdapter adapter)
        {
            if (adapter == null)
            {
                return;
            }

            if (instance != null && instance.registry != null)
            {
                instance.registry.Register(adapter);
                return;
            }

            pendingAdapters.Add(adapter);
        }

        /// <summary>
        /// 创建运行时宿主（由 <see cref="RoUnityBootstrap"/> 调用）。
        /// </summary>
        internal static void CreateIfNeeded()
        {
            if (instance != null)
            {
                return;
            }

            GameObject host = new GameObject("[RO]");
            host.hideFlags = HideFlags.DontSaveInEditor | HideFlags.DontSaveInBuild | HideFlags.HideInHierarchy;
            DontDestroyOnLoad(host);
            instance = host.AddComponent<RoUnityRuntime>();
        }

        /// <summary>
        /// 重置静态状态（「禁用域重载」进入播放模式时必须做，否则会残留上一次的实例）。
        /// </summary>
        internal static void ResetStatics()
        {
            instance = null;
            pendingAdapters.Clear();
            TelemetrySink = null;
            OrchestratorReady = null;
        }

        private void Awake()
        {
            dispatcher = new RoUnityDispatcher();
            dispatcher.CaptureMainThread();

            registry = new RoUnityAdapterRegistry();
            for (int i = 0; i < pendingAdapters.Count; i++)
            {
                registry.Register(pendingAdapters[i]);
            }

            clock = new RoUnityClock();
        }

        private IEnumerator Start()
        {
            orchestrator = new RoOrchestrator(
                RoNativeBridgeFactory.Create(),
                registry,
                dispatcher,
                clock,
                new RoUnityLogger(),
                TelemetrySink,
                RoNativeBridgeFactory.CreateTelemetry());

            // 空闲监控：**后台线程**判定，不占主线程。
            idleMonitor = new RoUnityIdleMonitor(clock, DefaultIdleThresholdMs, orchestrator.OnIdle);
            idleMonitor.Start();

            // 读 plan.bin（Android 上必须异步，见 RoUnityPlanLocator 的说明）。
            yield return RoUnityPlanLocator.Load(HandlePlanLoaded, HandlePlanFailed);

            StartCoroutine(FireFirstFrame());

            Action<RoOrchestrator> ready = OrchestratorReady;
            if (ready != null)
            {
                ready(orchestrator);
            }
        }

        private void Update()
        {
            // ① 排空主线程队列（后台线程投递过来的 SDK init 在这里执行）。
            dispatcher.Drain();

            // ② 检测玩家活动 → 喂给空闲监控。
            DetectUserActivity();

            // ③ 取走后台线程的异常并打印（后台线程不碰 Unity API）。
            if (idleMonitor != null)
            {
                string workerError = idleMonitor.TakeLastWorkerError();
                if (!string.IsNullOrEmpty(workerError))
                {
                    Debug.LogError("[RO] 空闲线程异常: " + workerError);
                }
            }
        }

        private void OnDestroy()
        {
            if (idleMonitor != null)
            {
                idleMonitor.Dispose();
                idleMonitor = null;
            }

            if (orchestrator != null)
            {
                orchestrator.Dispose();
                orchestrator = null;
            }

            if (instance == this)
            {
                instance = null;
            }
        }

        /// <summary>
        /// 报告「玩家有操作」（客户可显式调用，尤其是纯 Input System 工程）。
        /// </summary>
        public void NotifyUserActivity()
        {
            if (idleMonitor != null)
            {
                idleMonitor.NotifyUserActivity();
            }
        }

        // ------------------------------------------------------------------ 遥测

        /// <summary>
        /// 开启遥测（**宿主显式开启**；遥测 **默认关闭**）。
        /// </summary>
        /// <param name="options">
        /// 遥测配置：接收端点（**必填**）、平台、App 版本号、可选的冷启动 / 机型 / SDK 版本表。
        /// </param>
        /// <returns>是否真的开启了。</returns>
        /// <remarks>
        /// <para>
        /// **不调用本方法 = 没有任何遥测**：编排照常跑，只是不产生任何事件。
        /// 本包 **没有** 默认端点，也 **绝不** 隐式上报。
        /// </para>
        /// <para>
        /// 规范格式的事件（<c>session_id</c> / <c>seq</c> / 双时钟 / <c>event_id</c> /
        /// <c>spec_version</c>）由 **原生侧** 的遥测子系统产出——
        /// C# 侧只把编排事实转发过去（见 <see cref="IRoTelemetryForwarder"/>）。
        /// </para>
        /// <example>
        /// <code>
        /// RoUnityRuntime.Instance.EnableTelemetry(new RoTelemetryOptions
        /// {
        ///     Endpoint = "https://collector.example.com/v1/ro/events",
        ///     Platform = "android",
        ///     AppVersion = Application.version,
        ///     ColdStart = true,
        /// });
        /// </code>
        /// </example>
        /// </remarks>
        public bool EnableTelemetry(RoTelemetryOptions options)
        {
            if (orchestrator == null)
            {
                Debug.LogWarning("[RO] 编排器尚未创建，无法开启遥测");
                return false;
            }

            return orchestrator.EnableTelemetry(options);
        }

        /// <summary>
        /// 结束遥测会话（发 <c>ro.session.end</c>；遥测规范 §3.2.2）。
        /// </summary>
        /// <returns>是否真的产出了会话结束事件。</returns>
        /// <remarks>
        /// 宿主在 **应用退出 / 场景切换** 时调用一次即可。
        /// 不调用也不会让游戏出问题——只是会话级汇总（<c>total_init_ms</c> / <c>sdk_count</c>）
        /// 这一次会话就没有数据。
        /// </remarks>
        public bool EndTelemetrySession()
        {
            if (orchestrator == null)
            {
                return false;
            }

            return orchestrator.EndTelemetrySession();
        }

        /// <summary>
        /// 冲一次遥测队列（P1 的「攒够 5 条 **或** 10 秒」规则里的 **10 秒** 那一条）。
        /// </summary>
        /// <remarks>
        /// 「攒够 5 条」由每次事件之后的自动检查覆盖；
        /// 「10 秒」需要宿主 **周期** 调本方法（例如每帧、或每 5 秒一次）。
        /// 不调用 **不会** 丢事件——它们只是留在队列里，等下一次事件或会话结束才发出去。
        /// </remarks>
        public void FlushTelemetry()
        {
            if (orchestrator == null)
            {
                return;
            }

            orchestrator.FlushTelemetry();
        }

        /// <summary>读到了 `plan.bin`：装进编排器。</summary>
        private void HandlePlanLoaded(byte[] planBytes)
        {
            if (orchestrator == null)
            {
                Debug.LogError("[RO] 编排器尚未创建，忽略 plan");
                return;
            }

            orchestrator.Install(planBytes);
        }

        /// <summary>没读到 `plan.bin`：降级为「全部手动初始化」。</summary>
        private void HandlePlanFailed(string reason)
        {
            Debug.LogWarning("[RO] " + reason + "；已降级为「全部手动初始化」");
        }

        /// <summary>
        /// 首帧渲染完成 → 触发 `firstFrame`。
        /// </summary>
        /// <remarks>
        /// `WaitForEndOfFrame` 在 **所有相机渲染完之后** 才触发，这才是真正的
        /// 「首帧渲染完成」。⚠️ 但它在 **batchmode 下不会触发**——
        /// 所以 batchmode 退化为「第二帧的 Update」（CI 里必须能跑）。
        /// </remarks>
        private IEnumerator FireFirstFrame()
        {
            if (Application.isBatchMode)
            {
                yield return null;
            }
            else
            {
                yield return new WaitForEndOfFrame();
            }

            if (orchestrator != null)
            {
                orchestrator.OnFirstFrame();
            }
        }

        /// <summary>
        /// 检测玩家活动。
        /// </summary>
        /// <remarks>
        /// ⚠️ 纯 Input System 工程里 `UnityEngine.Input` 会抛异常
        /// （「You are trying to read Input using the UnityEngine.Input class」）。
        /// 这里 `try/catch` 掉，客户可显式调用 <see cref="NotifyUserActivity"/>。
        /// </remarks>
        private void DetectUserActivity()
        {
            bool active = false;
            try
            {
                active = Input.anyKeyDown || Input.touchCount > 0;
            }
            catch (Exception)
            {
                active = false;
            }

            if (active && idleMonitor != null)
            {
                idleMonitor.NotifyUserActivity();
            }
        }
    }
}
