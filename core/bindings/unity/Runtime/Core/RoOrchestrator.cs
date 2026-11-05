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
using System.Collections.Generic;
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

        /// <summary>
        /// 报给遥测的 <c>priority</c>（遥测规范 §3）——Unity 侧 **拿不到真实值**。
        /// </summary>
        /// <remarks>
        /// <c>priority</c> 来自 plan.bin 的 **动态段**（可热更旋钮），
        /// 而 Unity 的 C# 宿主层 **只读静态段的 6 个 int**（见 <c>RoAbi.EntryRecordInts</c>），
        /// 因此拿不到每个 entry 的优先级。
        ///
        /// 而 `priority` 是 `ro.sdk.init.begin` 的 **必填字段** —— 缺了整条事件会被服务端拒收，
        /// 所以这里报 **0**（合法取值：0–999，语义是「仅用于解释排序」）。
        /// </remarks>
        public const int UnknownPriority = 0;

        private readonly IRoCoreBridge bridge;
        private readonly IRoAdapterFactory adapterFactory;
        private readonly IRoMainThreadDispatcher dispatcher;
        private readonly IRoClock clock;
        private readonly IRoLogger logger;
        private readonly IRoTelemetrySink telemetry;
        private readonly IRoTelemetryForwarder telemetryForwarder;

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

        /// <summary>
        /// 宿主级同意 **业务态**（<see cref="RoHostConsentState"/>）——Core 侧测不出「撤回」，
        /// 那是宿主的账（`spec/gate-semantics.md` §7）。
        /// </summary>
        /// <remarks>
        /// 它决定两件事：遥测 <c>state</c> 字段报什么、skip 事件的 <c>consent_state</c> 报什么。
        /// </remarks>
        private RoHostConsentState consentBusiness = RoHostConsentState.Unknown;

        /// <summary>
        /// 「等待同意表态」的计时器（`spec/gate-semantics.md` §5.5）。
        /// </summary>
        /// <remarks>
        /// 超时上限来自计划的 <c>consent.timeoutMs</c>；<c>0</c> = **不计时**。
        /// <para>
        /// ⚠️ **C# 侧拿不到 plan，只能从原生桥取** → 所以它 **不能** 在构造时建
        /// （那时还没有会话）→ <see cref="Install"/> 成功后才建（见
        /// <see cref="EnsureConsentWait"/>）。
        /// </para>
        /// </remarks>
        private RoConsentWait consentWait;

        /// <summary>
        /// **已成功初始化**的适配器实例（<c>sdk_id</c> → 实例）。
        /// </summary>
        /// <remarks>
        /// 存在的唯一理由：**撤回同意** 时要通知它们停用
        /// （`spec/gate-semantics.md` §5.4 · 不变量 G-8）。
        /// 工厂的 <c>Create</c> **每次都返回新实例** → 不留住就找不到「那一个」。
        /// <para>
        /// ⚠️ 用 <see cref="gate"/> 保护：通知可能来自任意线程
        /// （游戏在主线程回调同意变化，而 init 在工作线程上跑）。
        /// </para>
        /// </remarks>
        private readonly Dictionary<int, IRoAdapter> initializedAdapters = new Dictionary<int, IRoAdapter>();

        /// <summary>
        /// 本会话全部 init 的 **累计耗时**（遥测规范 §3.2.3 的 `total_init_ms`）。
        /// </summary>
        /// <remarks>
        /// ⚠️ **与 <see cref="spentInitMs"/> 是两回事**：
        /// <c>spentInitMs</c> 是 **预算** 口径（只记成功的），而
        /// <c>total_init_ms</c> ≡ **Σ 全部** `ro.sdk.init.end.duration_ms`
        /// （**含**失败与超时，遥测规范 §3.2.3）。
        /// Kotlin 侧同样是两个计数器（`BudgetExecutor.spentMs` / `HostExecutor.totalInitMs`）。
        /// </remarks>
        private int totalInitMs;

        /// <summary>本会话 **成功**（<c>result = ok</c>）的 SDK 个数（`sdk_count`）。</summary>
        private int succeededInitCount;

        /// <summary>预算是否已经报过超限（本会话只报一次）。</summary>
        private bool budgetReported;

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
        /// <param name="telemetryForwarder">
        /// 遥测 **转发** 出口（可为空 = 不上报）。
        /// 它把编排事实交给原生侧的遥测子系统 —— **规范格式事件在原生侧产出**。
        /// </param>
        public RoOrchestrator(
            IRoCoreBridge bridge,
            IRoAdapterFactory adapterFactory,
            IRoMainThreadDispatcher dispatcher,
            IRoClock clock,
            IRoLogger logger,
            IRoTelemetrySink telemetry,
            IRoTelemetryForwarder telemetryForwarder = null)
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
            this.telemetryForwarder = telemetryForwarder;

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

        /// <summary>
        /// 同意等待超时（毫秒）；<c>0</c> = **不计时**。
        /// </summary>
        /// <remarks>
        /// 供宿主实现「同意等待计时器」用（<c>gate-semantics.md</c> §5.5）：
        /// C# 侧的 plan 数据 **全部来自原生桥**（它不自己解析 <c>plan.bin</c>），
        /// 所以「同意还没到，等到什么时候为止」这个上限 **只能**从原生侧取。
        /// <para>
        /// 降级（<c>degraded</c>）或没有会话时返回 <c>0</c> ——
        /// 降级路径是「全部手动初始化」，此时 **没有等待可超时**。
        /// </para>
        /// </remarks>
        public int ConsentTimeoutMs
        {
            get
            {
                lock (gate)
                {
                    if (degraded || session == 0)
                    {
                        return 0;
                    }

                    return bridge.GetConsentTimeoutMs(session);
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
                // 同意等待的计时器：只有装配成功（会话建立）后才拿得到 `consent.timeoutMs`
                // （C# 侧不解析 plan.bin，那个上限只能从原生桥取）。
                EnsureConsentWait();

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
        /// **推进同意等待计时**（`spec/gate-semantics.md` §5.5）。
        /// </summary>
        /// <remarks>
        /// ## 为什么需要宿主来调
        /// --------------------
        /// Core 不读时钟（core-abi.md §1），而「宿主从什么时候开始等同意」只有宿主知道
        /// → 超时只能由宿主发现。
        /// <para>
        /// **不调用也能工作**：每次派发事件（首帧 / 空闲 / 手动 / 同意变化）都会顺带检查一次。
        /// 但宿主若在等待期间 **不再派发任何事件**，就永远发现不了超时 →
        /// 想及时上报，就得定期调它（与 Kotlin / Swift 的 <c>tick()</c> 同一个道理）。
        /// </para>
        /// </remarks>
        public void Tick()
        {
            ConsentWaitTick();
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
        /// <para>
        /// ⚠️ 这个入口 **表达不了 revoked**：Core 的三值里 denied(2) 与 revoked 同义，
        /// 而遥测必须区分 → 撤回走 <see cref="OnConsentRevoked"/>。
        /// </para>
        /// </remarks>
        public void OnConsentChanged(int consentState)
        {
            int consentMode;
            RoHostConsentState business;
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

                business = RoHostConsentStates.FromCoreValue(consentState);
                consentBusiness = business;

                // 同意已经有答案 → 等待结束（§5.5）：此后不再计时，也不会再报「超时」。
                // ⚠️ 报 `unknown` **不算**答案 —— 那正是「还在等」的意思。
                if (business != RoHostConsentState.Unknown)
                {
                    SettleConsentWait();
                }

                consentMode = (degraded || session == 0) ? RoAbi.ConsentModeManual : bridge.GetConsentMode(session);
            }

            if (telemetry != null)
            {
                telemetry.OnConsentState(consentState, consentMode);
            }

            if (telemetryForwarder != null)
            {
                telemetryForwarder.ConsentState(
                    consentState,
                    consentMode,
                    null,
                    RoHostConsentStates.TelemetryName(business));
            }

            NotifyConsentHook(business);

            Dispatch(RoAbi.EventConsentChanged);
        }

        /// <summary>
        /// **用户撤回同意**（`spec/gate-semantics.md` §2.1 的 revoked · §5.4 · 不变量 G-7 / G-8）。
        /// </summary>
        /// <remarks>
        /// ## 它与「拒绝」差在哪
        /// ---------------------
        /// | | 拒绝（denied） | **撤回（revoked）** |
        /// |---|---|---|
        /// | Core 输入 | `denied(2)` | `denied(2)`（**同义**，§2.3） |
        /// | Core 动作 | skip，reason 1 | skip，reason 1（**一样**） |
        /// | 遥测 `state` | `denied` | **`revoked`**（G-7） |
        /// | 已初始化的 SDK | 没什么可停的（本来就没初始化） | **要停**（G-8：收到 `OnConsentDenied()`） |
        /// | 门闩回升 | 有（之后同意 → 清 `skipped_mask`） | **没有**（撤回不是同意） |
        ///
        /// ## 动作顺序（为什么是这个顺序）
        /// --------------------------------
        /// 1. 先把业务态记成 `revoked`、Core 值置 `denied(2)`；
        /// 2. 再上报遥测 `ro.consent.state`（`state=revoked`）；
        /// 3. 再 **停用已初始化的 SDK**（G-8）；
        /// 4. 最后才派发 `CONSENT_CHANGED` → Core 重新评估 → 未初始化的 SDK 被 skip，
        ///    这些 skip 事件的 `consent_state` 字段带 **`revoked`**。
        ///
        /// 顺序反了会怎样：先派发再记业务态 → skip 事件会带成 `denied`（G-7 的后半段落空），
        /// 而且「已初始化」这件事还没发生 → G-8 的通知也发不出去。
        /// </remarks>
        public void OnConsentRevoked()
        {
            int consentMode;
            lock (gate)
            {
                consentBusiness = RoHostConsentState.Revoked;
                state.ConsentState = RoHostConsentStates.CoreValue(RoHostConsentState.Revoked);

                // 撤回也是答案 → 等待结束（§5.5）。
                SettleConsentWait();

                consentMode = (degraded || session == 0) ? RoAbi.ConsentModeManual : bridge.GetConsentMode(session);
            }

            if (telemetry != null)
            {
                // 宿主出口只收 Core 三值 → 撤回在那一层与 denied 同义（Core 侧无法区分）。
                telemetry.OnConsentState(state.ConsentState, consentMode);
            }

            if (telemetryForwarder != null)
            {
                telemetryForwarder.ConsentState(
                    RoHostConsentStates.CoreValue(RoHostConsentState.Revoked),
                    consentMode,
                    null,
                    RoHostConsentStates.TelemetryName(RoHostConsentState.Revoked));
            }

            // G-8：撤回 → **停用已初始化的 SDK**（适配器只做转发，见 §5.4 第 3 条）。
            NotifyConsentHook(RoHostConsentState.Revoked);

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
        /// 通知适配器同意状态变了（**只转发，不判断**；§5.4 第 3 条）。
        /// </summary>
        /// <remarks>
        /// ## 为什么要留住适配器实例
        /// --------------------------
        /// 工厂的 <c>Create(sdkId, adapterId)</c> **每次都返回新实例** →
        /// 不留住「初始化时那个」，撤回时就 **找不到该通知谁**。
        /// 所以这里留一份 **成功初始化** 的实例表（失败的 / 没初始化的不在表里 ——
        /// 「已初始化」是 §5.4 的原话）。
        /// <para>
        /// ⚠️ **适配器抛异常不许把游戏带崩** —— 与 init 路径同一条底线。
        /// </para>
        /// </remarks>
        /// <param name="business">当前的宿主级业务态。</param>
        /// <returns>实际收到通知的适配器个数。</returns>
        private int NotifyConsentHook(RoHostConsentState business)
        {
            List<IRoAdapter> adapters;
            lock (gate)
            {
                adapters = new List<IRoAdapter>(initializedAdapters.Values);
            }

            int notified = 0;
            for (int i = 0; i < adapters.Count; i++)
            {
                IRoConsentHook hook = adapters[i] as IRoConsentHook;
                if (hook == null)
                {
                    // 没实现同意钩子 = no-op，仍然合规（§5.4 第 4 条）。
                    continue;
                }

                try
                {
                    if (business == RoHostConsentState.Granted)
                    {
                        hook.OnConsentGranted();
                    }
                    else
                    {
                        hook.OnConsentDenied();
                    }

                    notified++;
                }
                catch (Exception ex)
                {
                    // 适配器自己炸了也不许影响宿主（与 init 路径同一条底线）。
                    LogWarn("同意钩子抛异常（已隔离）: " + ex.GetType().Name + ": " + ex.Message);
                }
            }

            return notified;
        }

        /// <summary>
        /// 确保同意等待计时器存在（**装配成功后**才有意义）。
        /// </summary>
        /// <remarks>
        /// ⚠️ **C# 侧拿不到 plan**（plan 数据全部来自原生桥）→
        /// 所以 <c>consent.timeoutMs</c> 只能在 <see cref="Install"/> 成功、
        /// 会话建立之后才取得到 → 计时器 **不能** 在构造时建。
        /// <para>
        /// 「同意先到、plan 后到」的竞态：<c>OnConsentChanged</c> 可能先于
        /// <see cref="Install"/> 被调用 → 那时 <see cref="SettleConsentWait"/> 找不到计时器
        /// → 什么也不做；之后 <see cref="Install"/> 建好计时器时，
        /// 业务态 **已经不是 unknown** → 计时器建出来就应当直接处于「已结束」态，
        /// 否则会白等一次再报一次假的「超时」。
        /// </para>
        /// </remarks>
        private void EnsureConsentWait()
        {
            lock (gate)
            {
                if (consentWait != null)
                {
                    return;
                }

                int timeoutMs = (degraded || session == 0) ? 0 : bridge.GetConsentTimeoutMs(session);
                consentWait = new RoConsentWait(timeoutMs);

                // 同意已经有答案了 → 不该再等（否则会白报一次「超时」）。
                if (consentBusiness != RoHostConsentState.Unknown)
                {
                    consentWait.Settle();
                }
            }
        }

        /// <summary>结束同意等待（收到表态时调用；计时器还不存在时什么都不做）。</summary>
        private void SettleConsentWait()
        {
            lock (gate)
            {
                if (consentWait != null)
                {
                    consentWait.Settle();
                }
            }
        }

        /// <summary>
        /// 推进同意等待的计时（`spec/gate-semantics.md` §5.5）。
        /// </summary>
        /// <remarks>
        /// - **什么时候开始等**：第一次派发事件时，且计划里真的有 **启用的**
        ///   <c>requires: [consent]</c> 的 SDK，且同意态仍是 <c>unknown</c>。
        ///   同意早就有了答案 → 没有「等」这回事 → 不计时、不报超时。
        /// - **超时了怎么办**：上报 **一条** <c>ro.consent.state</c>
        ///   （<c>state=unknown</c> / <c>source=&lt;att|cmp|manual&gt;</c> /
        ///   <c>reason=consent_unknown</c>）。
        ///   **不改** Core 的同意值、**不碰** <c>skipped_mask</c>、**不** 重新派发 ——
        ///   超时前后的 Core 判定输入完全一样（理由见 <see cref="RoConsentWait"/>）。
        /// </remarks>
        private void ConsentWaitTick()
        {
            RoConsentWait wait;
            bool hasConsentGatedSdk;
            int consentMode;
            lock (gate)
            {
                wait = consentWait;
                if (wait == null || wait.TimeoutMs <= 0)
                {
                    return;
                }

                // 同意已经有答案 → 没有「等」这回事。
                if (consentBusiness != RoHostConsentState.Unknown)
                {
                    return;
                }

                hasConsentGatedSdk = HasConsentGatedSdk();
                consentMode = (degraded || session == 0) ? RoAbi.ConsentModeManual : bridge.GetConsentMode(session);
            }

            long now = clock.MonotonicMs;
            if (!wait.IsWaiting)
            {
                if (!hasConsentGatedSdk)
                {
                    // 没有 SDK 需要同意 → 同意来不来都无所谓 → 不值得等。
                    return;
                }

                wait.Begin(now);
                return;
            }

            if (wait.Poll(now))
            {
                if (telemetryForwarder != null)
                {
                    telemetryForwarder.ConsentState(
                        RoAbi.ConsentStateUnknown,
                        consentMode,
                        "consent_unknown",
                        RoHostConsentStates.TelemetryName(RoHostConsentState.Unknown));
                }
            }
        }

        /// <summary>
        /// 计划里是否存在 **启用的**、声明了 <c>requires: [consent]</c> 的 SDK。
        /// </summary>
        /// <remarks>
        /// ⚠️ C# 侧 **读不到 <c>enabled</c>**（它在 plan.bin 的动态段里，
        /// C# 侧只读静态段的 6 个 int）→ 所以这里只按 <c>RequiresConsent</c> 判断。
        /// 代价：被 **配置关掉** 的 SDK 会让宿主「白等一次同意超时」——
        /// 但那只是 **多报一条** <c>ro.consent.state</c>，不会改变任何 SDK 的动作
        /// （超时本来就不改变动作，见 <see cref="RoConsentWait"/>）。
        /// </remarks>
        private bool HasConsentGatedSdk()
        {
            for (int i = 0; i < entryCount; i++)
            {
                if (entries[i].RequiresConsent)
                {
                    return true;
                }
            }

            return false;
        }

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

                // 同意等待的计时（§5.5）：每次派发都顺带检查一次超时。
                ConsentWaitTick();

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

                        if (telemetryForwarder != null)
                        {
                            // 业务态（`granted` / `denied` / `revoked` / `unknown`）——
                            // Core 的三值测不出「撤回」，而 skip 事件必须报得出
                            // （`spec/gate-semantics.md` §4 的表：revoked → `consent_state=revoked`）。
                            telemetryForwarder.SdkInitSkipped(
                                sdkId,
                                reason,
                                state.ConsentState,
                                RoHostConsentStates.TelemetryName(consentBusiness));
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
                ReportInitEnd(entry.SdkId, 0, "exception", "adapter_not_found");

                LogWarn("找不到适配器: sdk_id=" + entry.SdkId + " adapter_id=" + entry.AdapterId);
                return;
            }

            ReportBudgetIfExhausted(entry.SdkId);

            if (telemetry != null)
            {
                telemetry.OnSdkInitBegin(entry.SdkId, entry.Trigger, entry.RequiresConsent);
            }

            if (telemetryForwarder != null)
            {
                telemetryForwarder.SdkInitBegin(
                    entry.SdkId,
                    entry.Trigger,
                    UnknownPriority,
                    entry.RequiresConsent);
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
        /// 预算耗尽时 **报一次** <c>ro.budget.exceeded</c>（遥测规范 §2 的事件目录）。
        /// </summary>
        /// <remarks>
        /// ⚠️ **只报，不改行为**：Unity 侧耗尽预算后的行为是「把超时压到 1ms」
        /// （见 <see cref="EffectiveTimeoutMs"/>），与 Kotlin 侧「直接跳过」不同。
        /// 本方法 **不** 改变这个行为——它只是让服务端 **看得见** 预算被耗尽过。
        ///
        /// 本会话 **只报一次**：预算耗尽后还剩几个 SDK 就会报几次，
        /// 那会把「一次预算耗尽」放大成 N 条事件。
        /// </remarks>
        private void ReportBudgetIfExhausted(int sdkId)
        {
            if (totalBudgetMs <= 0)
            {
                // 预算不限（0 = unlimited）。
                return;
            }

            int remaining = totalBudgetMs - spentInitMs;
            if (remaining > 0)
            {
                return;
            }

            lock (gate)
            {
                if (budgetReported)
                {
                    return;
                }

                budgetReported = true;
            }

            if (telemetryForwarder != null)
            {
                telemetryForwarder.BudgetExceeded("init", spentInitMs, totalBudgetMs, sdkId);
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
                    ReportInitEnd(entry.SdkId, (int)elapsed, "timeout", null);

                    LogWarn("init 超时: sdk_id=" + entry.SdkId + " budget=" + budget + "ms");
                    return;
                }

                ReportInitResult(entry, adapter, elapsed, failure);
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

            // ⚠️ **这里必须用 lambda，不能用 `delegate { … }`**：
            //    C# 的**无参匿名方法**同时可转 `ThreadStart` 与 `ParameterizedThreadStart`
            //    → 编译器报 **CS0121「二义性调用」**，整个工程编不过。
            //    （这个文件此前**从未被任何编译器编译过** —— 2026-10-30 本机真跑 Unity
            //    才第一次暴露出来；`Tests/Standalone` 编的是同一份源码，`dotnet test`
            //    也过不了。）
            //    `() => { … }` 零参 lambda **只能**绑定到零参委托 → 无歧义。
            Thread thread = new Thread(() =>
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
                ReportInitEnd(entry.SdkId, (int)elapsed, "timeout", null);

                LogWarn("init 超时: sdk_id=" + entry.SdkId + " budget=" + budget + "ms");
                return;
            }

            ReportInitResult(entry, adapter, elapsed, failure);
        }

        /// <summary>上报一次 init 的结果（成功 / 异常）。</summary>
        /// <param name="entry">被初始化的条目。</param>
        /// <param name="adapter">**本次**用的适配器实例（成功时留进实例表）。</param>
        /// <param name="elapsedMs">耗时（毫秒）。</param>
        /// <param name="failure">异常（为 <c>null</c> = 成功）。</param>
        private void ReportInitResult(RoPlanEntry entry, IRoAdapter adapter, long elapsedMs, Exception failure)
        {
            if (failure != null)
            {
                ReportInitEnd(entry.SdkId, (int)elapsedMs, "exception", failure.GetType().Name);

                LogError("init 抛异常（已隔离，游戏不受影响）: sdk_id=" + entry.SdkId
                    + " " + failure.GetType().Name + ": " + failure.Message);
                return;
            }

            lock (gate)
            {
                spentInitMs += (int)elapsedMs;

                // 留住这个适配器实例：**撤回同意时** 要通知它停用
                // （`spec/gate-semantics.md` §5.4 · 不变量 G-8）。
                // 工厂每次 `Create` 都会给新实例 → 不留住就再也找不到「那一个」了。
                initializedAdapters[entry.SdkId] = adapter;
            }

            ReportInitEnd(entry.SdkId, (int)elapsedMs, "ok", null);
        }

        /// <summary>
        /// 上报一次 init 的结果（**两个出口**）：宿主出口 + 遥测转发出口。
        /// </summary>
        /// <remarks>
        /// 顺带维护会话级聚合（遥测规范 §3.2.3）：
        /// <c>total_init_ms</c> ≡ **Σ 全部** <c>ro.sdk.init.end.duration_ms</c>（**含**失败与超时）；
        /// <c>sdk_count</c> = <c>result = ok</c> 的个数。
        /// </remarks>
        private void ReportInitEnd(int sdkId, int durationMs, string result, string resultDetail)
        {
            if (telemetry != null)
            {
                telemetry.OnSdkInitEnd(sdkId, durationMs, result, resultDetail);
            }

            if (telemetryForwarder != null)
            {
                telemetryForwarder.SdkInitEnd(sdkId, durationMs, result, resultDetail);
            }

            lock (gate)
            {
                totalInitMs += durationMs;
                if (result == "ok")
                {
                    succeededInitCount++;
                }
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

        // ------------------------------------------------------------------ 遥测

        /// <summary>
        /// 开启遥测（**宿主显式开启**；遥测规范 §6.3 —— 遥测 **默认关闭**）。
        /// </summary>
        /// <param name="options">宿主提供的配置（端点、会话上下文、SDK 版本表）。</param>
        /// <returns>是否真的开启了。</returns>
        /// <remarks>
        /// **没调本方法 = 没有任何遥测**：转发出口全程空操作，
        /// 不产生事件、不分配、不跨原生边界。
        /// </remarks>
        public bool EnableTelemetry(RoTelemetryOptions options)
        {
            if (telemetryForwarder == null)
            {
                LogWarn("没有遥测转发出口，遥测保持关闭");
                return false;
            }

            if (!telemetryForwarder.IsAvailable)
            {
                LogWarn("当前平台没有可用的原生遥测链路，遥测保持关闭");
                return false;
            }

            if (!telemetryForwarder.Install(options))
            {
                LogWarn("装上遥测失败（端点 / 平台 / 版本号缺失？），遥测保持关闭");
                return false;
            }

            // 会话声明：显式发一次，让宿主 **当场** 知道有没有产出
            //（规范 §3.2.1：遥测子系统在「第一条其它事件之前」也会自动补发，
            //  两条路径合起来 **只会有一条**）。
            telemetryForwarder.SessionStart();
            return true;
        }

        /// <summary>
        /// 结束遥测会话（发 <c>ro.session.end</c>；遥测规范 §3.2.2）。
        /// </summary>
        /// <returns>是否真的产出了会话结束事件。</returns>
        public bool EndTelemetrySession()
        {
            if (telemetryForwarder == null)
            {
                return false;
            }

            int total;
            int succeeded;
            int deferred;
            lock (gate)
            {
                total = totalInitMs;
                succeeded = succeededInitCount;
                deferred = DeferredSdkCount();
            }

            return telemetryForwarder.SessionEnd(total, succeeded, deferred);
        }

        /// <summary>冲一次遥测队列（P1 的「10 秒」规则需要宿主 **周期** 调用）。</summary>
        public void FlushTelemetry()
        {
            if (telemetryForwarder == null)
            {
                return;
            }

            telemetryForwarder.Flush();
        }

        /// <summary>
        /// 本会话结束时 **从未被调度** 的 SDK 个数（遥测规范 §3.2.3 的 <c>deferred_count</c>）。
        /// </summary>
        /// <remarks>
        /// ⚠️ **口径的已知偏差**：规范说的是「**从未被调度的 enabled** SDK 个数」，
        /// 而 Unity 的 C# 宿主层 **读不到 <c>enabled</c>**（它在 plan.bin 的动态段里，
        /// C# 侧只读静态段的 6 个 int）——因此被 **配置关掉** 的 SDK 会被 **算进** deferred。
        /// </remarks>
        private int DeferredSdkCount()
        {
            int count = entryCount - CountBits(state.ExecutedMask) - CountBits(state.SkippedMask);
            return count < 0 ? 0 : count;
        }

        /// <summary>数一个位掩码里有多少个位是 1（.NET Standard 2.1 没有 <c>BitOperations</c>）。</summary>
        private static int CountBits(ulong mask)
        {
            int count = 0;
            while (mask != 0UL)
            {
                mask &= mask - 1UL;
                count++;
            }

            return count;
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
