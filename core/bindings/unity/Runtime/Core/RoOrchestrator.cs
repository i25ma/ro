// =============================================================================
// RO Unity 绑定 —— 宿主执行层（`core-abi.md` §5.2 的「宿主必须做的事」）
//
// ## 职责边界（不可越界）
//
// | 谁做 | 做什么 |
// |---|---|
// | **RO Core**（native） | 决定「这个 SDK 现在该不该初始化」——门闩、依赖、trigger |
// | **本类（C# 宿主）** | 执行动作：置 trigger 位、维护掩码、切线程、超时、异常隔离、预算 |
// | **适配器** | 只做「怎么初始化这个 SDK」 |
//
// ## 本类实现的 **五条** 宿主义务（`core-abi.md` §5.2 / §5.2.1）
//
// 1. 把 `bit(event)` 置入 `triggered_mask` —— **调用 Core 之前**；
// 2. 收到 `ACTION_SKIP_SDK` 后，把 `bit(sdk_id)` 置入 `skipped_mask`；
// 3. 收到 `ACTION_INIT_SDK` 后，把 `bit(sdk_id)` 置入 `executed_mask`；
// 4. 同意状态迁移到 `granted` 时，**清空整个 `skipped_mask`**，然后重新评估；
// 5. 异常必须被捕获——一个 SDK 崩了不能带崩游戏（`adapter-interface.md` §4.1）。
//
// ## 纯 C#
//
// 本类 **不引用 `UnityEngine`**，因此可以被 `dotnet` / `mono` 直接单测
// （`Tests/Standalone/README.md`）。所有平台相关的部分都走接口注入。
// =============================================================================

using System;
using System.Threading;

namespace RoUnity.Core
{
    /// <summary>
    /// RO 的 Unity 宿主门面 —— 游戏唯一需要交互的类。
    /// </summary>
    public sealed class RoOrchestrator
    {
        /// <summary>
        /// 条目自带的超时为 0（「不限制」）时使用的兜底超时（毫秒）。
        /// </summary>
        public const int DefaultInitTimeoutMs = 5000;

        private readonly IRoCoreBridge bridge;
        private readonly IRoAdapterFactory adapterFactory;
        private readonly IRoMainThreadDispatcher dispatcher;
        private readonly IRoClock clock;
        private readonly IRoLogger logger;
        private readonly IRoTelemetrySink telemetry;

        private readonly object gate = new object();

        /// <summary>Core 的动作输出缓冲（每条动作 3 个 int）。</summary>
        private readonly int[] actionBuffer = new int[RoAbi.MaxEntries * 3];

        /// <summary>计划条目的输出缓冲（每条 6 个 int）。</summary>
        private readonly int[] entryBuffer = new int[RoAbi.MaxEntries * RoAbi.EntryRecordInts];

        /// <summary>已装配的条目表（按 `sdk_id` 索引）。</summary>
        private readonly RoPlanEntry[] entries = new RoPlanEntry[RoAbi.MaxEntries];

        private RoState state;
        private long session;
        private bool degraded;
        private int entryCount;
        private int spentInitMs;
        private int totalBudgetMs;

        /// <summary>最近一次事件（只用于传给 Core 做诊断；Core 的判定不看它）。</summary>
        private int lastEventId = RoAbi.EventFirstFrame;

        /// <summary>
        /// 建一个编排器。
        /// </summary>
        /// <param name="bridge">通往 native Core 的通道。</param>
        /// <param name="adapterFactory">适配器工厂（零反射）。</param>
        /// <param name="dispatcher">主线程调度器。</param>
        /// <param name="clock">单调时钟。</param>
        /// <param name="logger">日志出口（可为空）。</param>
        /// <param name="telemetry">编排元数据出口（可为空 = 不上报）。</param>
        public RoOrchestrator(
            IRoCoreBridge bridge,
            IRoAdapterFactory adapterFactory,
            IRoMainThreadDispatcher dispatcher,
            IRoClock clock,
            IRoLogger logger,
            IRoTelemetrySink telemetry)
        {
            if (bridge == null) throw new ArgumentNullException("bridge");
            if (adapterFactory == null) throw new ArgumentNullException("adapterFactory");
            if (dispatcher == null) throw new ArgumentNullException("dispatcher");
            if (clock == null) throw new ArgumentNullException("clock");

            this.bridge = bridge;
            this.adapterFactory = adapterFactory;
            this.dispatcher = dispatcher;
            this.clock = clock;
            this.logger = logger;
            this.telemetry = telemetry;

            this.state = RoState.CreateInitial();
        }

        /// <summary>
        /// 「请求用户同意」的钩子（iOS ATT / Android CMP）。
        /// </summary>
        /// <remarks>
        /// 平台侧拿到结果后回调 <see cref="OnConsentChanged"/>。
        /// 未设置时 <see cref="RequestConsent"/> 什么都不做（不崩溃）。
        /// </remarks>
        public Action ConsentRequester { get; set; }

        /// <summary>是否已降级为「全部手动初始化」（`plan.bin` 被拒绝时为 `true`）。</summary>
        public bool IsDegraded
        {
            get { lock (gate) { return degraded; } }
        }

        /// <summary>当前状态快照（只读）。</summary>
        public RoState Snapshot()
        {
            lock (gate)
            {
                return state;
            }
        }

        /// <summary>`plan_id`（空串 = 未加载 / 已降级）。</summary>
        public string PlanId
        {
            get
            {
                lock (gate)
                {
                    if (degraded || session == 0)
                    {
                        return string.Empty;
                    }

                    return bridge.GetPlanId(session) ?? string.Empty;
                }
            }
        }

        /// <summary>同意模式（0=att 1=cmp 2=manual）。</summary>
        public int ConsentMode
        {
            get
            {
                lock (gate)
                {
                    if (degraded || session == 0)
                    {
                        return RoAbi.ConsentModeManual;
                    }

                    return bridge.GetConsentMode(session);
                }
            }
        }

        // ------------------------------------------------------------------ 装配

        /// <summary>
        /// 装配一份计划（读 `plan.bin` → 建立会话 → 取条目表）。
        /// </summary>
        /// <param name="planBytes">`plan.bin` 的完整字节。</param>
        /// <returns>
        /// 装配成功返回 `true`；失败返回 `false` 且 **已降级**为「全部手动初始化」
        /// （fail-safe，**绝不崩溃、绝不部分加载**，`plan-layout.md` §2.1）。
        /// </returns>
        public bool Install(byte[] planBytes)
        {
            bool ok = false;

            lock (gate)
            {
                if (degraded || session != 0)
                {
                    ok = !degraded;
                }
                else if (planBytes == null || planBytes.Length == 0)
                {
                    degraded = true;
                    LogWarn("plan 为空，已降级为「全部手动初始化」");
                    ok = false;
                }
                else
                {
                    // 快速失败 + 诊断（native 侧才是权威校验，见 RoPlanHeader 的说明）。
                    string headerError;
                    RoPlanHeader header;
                    if (!RoPlanHeader.TryParse(planBytes, out header, out headerError))
                    {
                        degraded = true;
                        LogError("plan 头校验失败，已降级为「全部手动初始化」: " + headerError);
                        ok = false;
                    }
                    else
                    {
                        string error;
                        long newSession;
                        if (!bridge.TryCreateSession(planBytes, out newSession, out error))
                        {
                            degraded = true;
                            LogError("plan 被拒绝，已降级为「全部手动初始化」: " + (error ?? "未知原因"));
                            ok = false;
                        }
                        else
                        {
                            session = newSession;
                            totalBudgetMs = bridge.GetInitBudgetMs(session);
                            LoadEntries();
                            LogInfo("RO 已装配: plan_id=" + header.PlanId + " entries=" + entryCount);
                            ok = true;
                        }
                    }
                }
            }

            if (ok)
            {
                // 计划是 **异步** 读到的（Android 的 StreamingAssets 必须走 UnityWebRequest），
                // 因此首帧 / 同意 / 登录都可能 **早于** 装配完成。
                // trigger 是 **闩锁**（`core-abi.md` §5.0）：到了就是到了，
                // 所以那些事件早已被记进 `triggered_mask`——现在补一次求值即可。
                Evaluate();
            }

            return ok;
        }

        /// <summary>读取条目表（失败不致命——只是拿不到主线程 / 超时信息）。</summary>
        private void LoadEntries()
        {
            entryCount = 0;
            int count = bridge.GetEntryCount(session);
            if (count <= 0 || count > RoAbi.MaxEntries)
            {
                LogWarn("条目数非法: " + count);
                return;
            }

            int read = bridge.GetEntries(session, entryBuffer);
            if (read != count)
            {
                LogWarn("条目读取数量不符: 期望 " + count + "，实际 " + read);
                entryCount = 0;
                return;
            }

            for (int i = 0; i < count; i++)
            {
                int baseIndex = i * RoAbi.EntryRecordInts;
                RoPlanEntry entry = new RoPlanEntry(
                    entryBuffer[baseIndex + 0],
                    entryBuffer[baseIndex + 1],
                    entryBuffer[baseIndex + 2],
                    entryBuffer[baseIndex + 3],
                    entryBuffer[baseIndex + 4],
                    entryBuffer[baseIndex + 5]);
                entries[i] = entry;
            }

            entryCount = count;
        }

        /// <summary>按 `sdk_id` 找条目；找不到返回一个「什么都不要求」的兜底条目。</summary>
        private RoPlanEntry FindEntry(int sdkId)
        {
            for (int i = 0; i < entryCount; i++)
            {
                if (entries[i].SdkId == sdkId)
                {
                    return entries[i];
                }
            }

            return new RoPlanEntry(sdkId, 0, RoAbi.TriggerFirstFrame, 0, 0, 0);
        }

        // ------------------------------------------------------------------ 触发源

        /// <summary>首帧渲染完成（Unity 侧由每帧回调驱动）。</summary>
        public void OnFirstFrame()
        {
            Dispatch(RoAbi.EventFirstFrame);
        }

        /// <summary>主机空闲（Unity 侧由后台线程驱动，**不碰主线程**）。</summary>
        public void OnIdle()
        {
            Dispatch(RoAbi.EventIdle);
        }

        /// <summary>业务手动触发。</summary>
        public void OnManual()
        {
            Dispatch(RoAbi.EventManual);
        }

        /// <summary>
        /// 登录态变化（`state.login_state` 已更新）。
        /// </summary>
        /// <param name="loginState">0=unknown 1=logged_in 2=logged_out。</param>
        public void OnLoginChanged(int loginState)
        {
            lock (gate)
            {
                if (loginState < 0 || loginState >= RoAbi.LoginStateCount)
                {
                    LogWarn("非法登录状态: " + loginState);
                    return;
                }

                state.LoginState = loginState;
            }

            Dispatch(RoAbi.EventLoginChanged);
        }

        /// <summary>
        /// 同意状态变化（`state.consent_state` 已更新）。
        /// </summary>
        /// <param name="consentState">0=unknown 1=granted 2=denied。</param>
        /// <remarks>
        /// **门闩回升**（`core-abi.md` §5.2.1）：从「不可初始化」迁移到 `granted` 时，
        /// **清空整个 `skipped_mask`**，否则「先拒绝 → 后同意」的 SDK 在本会话内
        /// 永远不会被初始化（与「设置里改选热生效」冲突）。
        /// </remarks>
        public void OnConsentChanged(int consentState)
        {
            int consentMode;
            lock (gate)
            {
                if (consentState < 0 || consentState >= RoAbi.ConsentStateCount)
                {
                    LogWarn("非法同意状态: " + consentState);
                    return;
                }

                bool wasBlocked = state.ConsentState != RoAbi.ConsentStateGranted;
                state.ConsentState = consentState;
                if (wasBlocked && consentState == RoAbi.ConsentStateGranted)
                {
                    state.ClearSkippedMask();
                }

                consentMode = (degraded || session == 0) ? RoAbi.ConsentModeManual : bridge.GetConsentMode(session);
            }

            if (telemetry != null)
            {
                telemetry.OnConsentState(consentState, consentMode);
            }

            Dispatch(RoAbi.EventConsentChanged);
        }

        /// <summary>请求用户同意（转发给平台侧钩子；未设置时什么都不做）。</summary>
        public void RequestConsent()
        {
            Action requester = ConsentRequester;
            if (requester == null)
            {
                return;
            }

            try
            {
                requester();
            }
            catch (Exception ex)
            {
                LogError("请求同意失败: " + ex.GetType().Name + ": " + ex.Message);
            }
        }

        // ------------------------------------------------------------------ 内部

        /// <summary>
        /// 处理一个事件：置 trigger 位 → 调 Core → 更新掩码 → 执行动作。
        /// </summary>
        private void Dispatch(int eventId)
        {
            if (!RoAbi.IsValidEvent(eventId))
            {
                LogWarn("非法事件: " + eventId);
                return;
            }

            lock (gate)
            {
                lastEventId = eventId;

                // ① 宿主职责：把 bit(event) 置入 triggered_mask（**调用 Core 之前**）。
                //
                //    ⚠️ **即使计划还没装配也要置位**：`plan.bin` 是异步读取的，
                //    首帧 / 同意 / 登录都可能早于装配完成。
                //    trigger 是 **闩锁**（`core-abi.md` §5.0）——「到了就是到了」，
                //    否则「首帧 + 登录后才 init」这类组合会永远等不到。
                state.LatchTrigger(eventId);
            }

            Evaluate();
        }

        /// <summary>
        /// 求值并执行动作（**不**置 trigger 位）。
        /// </summary>
        /// <remarks>
        /// 单独拆出来是因为：计划装配完成的时刻，需要在 **不** 伪造 trigger 的前提下
        /// 补一次求值（见 <see cref="Install"/>）。
        /// </remarks>
        private void Evaluate()
        {
            lock (gate)
            {
                if (degraded || session == 0)
                {
                    // fail-safe 降级：全部手动初始化（`plan-layout.md` §2.1 规则 3）。
                    return;
                }

                int count = bridge.Evaluate(
                    session,
                    lastEventId,
                    clock.MonotonicMs,
                    state.ConsentState,
                    state.LoginState,
                    state.ExecutedMask,
                    state.SkippedMask,
                    state.TriggeredMask,
                    actionBuffer);

                if (count < 0)
                {
                    return;
                }

                for (int i = 0; i < count; i++)
                {
                    int action = actionBuffer[i * 3 + 0];
                    int sdkId = actionBuffer[i * 3 + 1];
                    int reason = actionBuffer[i * 3 + 2];

                    if (action == RoAbi.ActionInitSdk)
                    {
                        // ② 收到 init 动作后立刻置位 executed_mask：
                        //    即使 init 被推迟到主线程，「同一会话至多初始化一次」依然成立。
                        state.MarkExecuted(sdkId);
                        ExecuteInit(FindEntry(sdkId));
                    }
                    else if (action == RoAbi.ActionSkipSdk)
                    {
                        state.MarkSkipped(sdkId);
                        if (telemetry != null)
                        {
                            telemetry.OnSdkInitSkipped(sdkId, reason, state.ConsentState);
                        }
                    }

                    // Core 只产出 init / skip 两种动作（`core-abi.md` §5.4）。
                }
            }
        }

        /// <summary>执行一次 init：切线程 → 超时 → 异常隔离。</summary>
        private void ExecuteInit(RoPlanEntry entry)
        {
            IRoAdapter adapter = adapterFactory.Create(entry.SdkId, entry.AdapterId);
            if (adapter == null)
            {
                if (telemetry != null)
                {
                    telemetry.OnSdkInitEnd(entry.SdkId, 0, "exception", "adapter_not_found");
                }

                LogWarn("找不到适配器: sdk_id=" + entry.SdkId + " adapter_id=" + entry.AdapterId);
                return;
            }

            if (telemetry != null)
            {
                telemetry.OnSdkInitBegin(entry.SdkId, entry.Trigger, entry.RequiresConsent);
            }

            if (entry.IsMainThread || adapter.RequiresMainThread)
            {
                StartMainThreadInit(adapter, entry);
            }
            else
            {
                StartWorkerInit(adapter, entry);
            }
        }

        /// <summary>
        /// 主线程 init：**不阻塞 Unity 主线程**。
        /// </summary>
        /// <remarks>
        /// 做法与 Kotlin 宿主一致（`HostExecutor.runInit`）：工作线程投递到主线程，
        /// 然后 **等待** 完成事件，超时则记一次 timeout。
        /// 主线程只执行适配器本身，不会被 Join 卡住。
        /// </remarks>
        private void StartMainThreadInit(IRoAdapter adapter, RoPlanEntry entry)
        {
            int budget = EffectiveTimeoutMs(entry.TimeoutMs);
            long startedAt = clock.MonotonicMs;

            using (ManualResetEvent done = new ManualResetEvent(false))
            {
                Exception failure = null;
                dispatcher.Post(delegate
                {
                    try
                    {
                        adapter.Init(budget);
                    }
                    catch (Exception ex)
                    {
                        failure = ex;
                    }
                    finally
                    {
                        try
                        {
                            done.Set();
                        }
                        catch (ObjectDisposedException)
                        {
                            // 超时后宿主已释放事件——这里必须吞掉，否则会带崩游戏。
                        }
                    }
                });

                bool finished = done.WaitOne(budget);
                long elapsed = clock.MonotonicMs - startedAt;

                if (!finished)
                {
                    if (telemetry != null)
                    {
                        telemetry.OnSdkInitEnd(entry.SdkId, (int)elapsed, "timeout", null);
                    }

                    LogWarn("init 超时: sdk_id=" + entry.SdkId + " budget=" + budget + "ms");
                    return;
                }

                ReportInitResult(entry, elapsed, failure);
            }
        }

        /// <summary>
        /// 工作线程 init：独立线程 + 超时等待。
        /// </summary>
        /// <remarks>
        /// ⚠️ .NET **无法安全地强杀**一个托管线程，因此超时只做 **记账**：
        /// 线程会继续跑完（它是守护线程，不阻塞进程退出）。
        /// 真正的「可中断」要由适配器自己保证（与 Kotlin 侧的限制同源）。
        /// </remarks>
        private void StartWorkerInit(IRoAdapter adapter, RoPlanEntry entry)
        {
            int budget = EffectiveTimeoutMs(entry.TimeoutMs);
            long startedAt = clock.MonotonicMs;
            Exception failure = null;

            Thread thread = new Thread(delegate
            {
                try
                {
                    adapter.Init(budget);
                }
                catch (Exception ex)
                {
                    failure = ex;
                }
            });

            thread.IsBackground = true;
            thread.Name = "ro-init-" + entry.SdkId;
            thread.Start();

            bool finished = thread.Join(budget);
            long elapsed = clock.MonotonicMs - startedAt;

            if (!finished)
            {
                if (telemetry != null)
                {
                    telemetry.OnSdkInitEnd(entry.SdkId, (int)elapsed, "timeout", null);
                }

                LogWarn("init 超时: sdk_id=" + entry.SdkId + " budget=" + budget + "ms");
                return;
            }

            ReportInitResult(entry, elapsed, failure);
        }

        /// <summary>上报一次 init 的结果（成功 / 异常）。</summary>
        private void ReportInitResult(RoPlanEntry entry, long elapsedMs, Exception failure)
        {
            if (failure != null)
            {
                if (telemetry != null)
                {
                    telemetry.OnSdkInitEnd(entry.SdkId, (int)elapsedMs, "exception", failure.GetType().Name);
                }

                LogError("init 抛异常（已隔离，游戏不受影响）: sdk_id=" + entry.SdkId
                    + " " + failure.GetType().Name + ": " + failure.Message);
                return;
            }

            lock (gate)
            {
                spentInitMs += (int)elapsedMs;
            }

            if (telemetry != null)
            {
                telemetry.OnSdkInitEnd(entry.SdkId, (int)elapsedMs, "ok", null);
            }
        }

        /// <summary>
        /// 本次 init 可用的超时预算：<c>min(条目自带超时, 剩余会话预算)</c>。
        /// </summary>
        /// <remarks>
        /// 预算语义与 Kotlin 侧 `BudgetExecutor.effectiveTimeoutMs` 一致
        /// ——单个 SDK 不能吃掉整个 init 预算（`core-abi.md` §5.4：预算判定在宿主）。
        /// </remarks>
        private int EffectiveTimeoutMs(int entryTimeoutMs)
        {
            int remaining = totalBudgetMs - spentInitMs;
            if (totalBudgetMs <= 0)
            {
                // 预算不限（0 = unlimited，与 Kotlin 的 `BudgetExecutor.UNLIMITED` 一致）。
                return entryTimeoutMs > 0 ? entryTimeoutMs : DefaultInitTimeoutMs;
            }

            if (remaining <= 0)
            {
                return 1;
            }

            if (entryTimeoutMs <= 0)
            {
                return remaining;
            }

            return entryTimeoutMs < remaining ? entryTimeoutMs : remaining;
        }

        /// <summary>是否还有剩余 init 预算。</summary>
        public bool IsBudgetExhausted
        {
            get
            {
                lock (gate)
                {
                    return totalBudgetMs > 0 && (totalBudgetMs - spentInitMs) <= 0;
                }
            }
        }

        /// <summary>已经消耗的 init 预算（毫秒）。</summary>
        public int SpentInitMs
        {
            get
            {
                lock (gate)
                {
                    return spentInitMs;
                }
            }
        }

        /// <summary>释放会话（应用退出时调用；不调用也不影响正确性）。</summary>
        public void Dispose()
        {
            lock (gate)
            {
                if (session != 0)
                {
                    bridge.DestroySession(session);
                    session = 0;
                }
            }
        }

        private void LogInfo(string message)
        {
            if (logger != null)
            {
                logger.Info(message);
            }
        }

        private void LogWarn(string message)
        {
            if (logger != null)
            {
                logger.Warn(message);
            }
        }

        private void LogError(string message)
        {
            if (logger != null)
            {
                logger.Error(message);
            }
        }
    }
}
