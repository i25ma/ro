// =============================================================================
// RO Unity 绑定 —— 宿主侧接口（纯 C#，无 UnityEngine 依赖）
//
// 这一层是「宿主执行层」的**全部抽象**：
//   * `IRoCoreBridge`  —— 通往 native Core 的唯一通道（JNI / P/Invoke）
//   * `IRoAdapter`     —— 适配器（怎么初始化某个 SDK）
//   * `IRoMainThreadDispatcher` —— 主线程切换（宿主做，适配器只声明需求）
//   * `IRoClock`       —— 单调时钟（Core 不读时钟，时间由宿主给）
//   * `IRoLogger`      —— 日志
//   * `IRoTelemetrySink` —— 编排元数据出口（可选）
//
// ⚠️ **全部是纯 C# 接口**，因此 `RoUnity.Core` 程序集
//    （`noEngineReferences: true`）可以在 **没有 Unity 的机器上** 用
//    `dotnet` / `mono` 直接编译并单测（见 `Tests/Standalone/README.md`）。
// =============================================================================

namespace RoUnity.Core
{
    /// <summary>
    /// 通往 native RO Core 的唯一通道。
    /// </summary>
    /// <remarks>
    /// 实现有两个：
    /// <list type="bullet">
    /// <item>Android：JNI（`AndroidJavaClass` → `RoUnityBridge.java` → Kotlin `RoCore`）</item>
    /// <item>iOS：P/Invoke（`DllImport("__Internal")` → `RoUnityBridge.mm` → Swift `RoCore`）</item>
    /// </list>
    /// 编辑器 / 无原生库时用**不可用实现**兜底（`RoUnity.Interop`）——绝不崩溃。
    /// </remarks>
    public interface IRoCoreBridge
    {
        /// <summary>原生 Core 是否可用（编辑器里通常为 `false`）。</summary>
        bool IsAvailable { get; }

        /// <summary>
        /// 解码 `plan.bin` 并建立会话。
        /// </summary>
        /// <param name="planBytes">`plan.bin` 的完整字节。</param>
        /// <param name="session">会话句柄；失败时为 0。</param>
        /// <param name="error">失败原因（人类可读，仅用于日志）。</param>
        /// <returns>成功返回 `true`。</returns>
        bool TryCreateSession(byte[] planBytes, out long session, out string error);

        /// <summary>销毁会话（幂等）。</summary>
        void DestroySession(long session);

        /// <summary>
        /// 调用 Core 的唯一入口（`core-abi.md` §3）。
        /// </summary>
        /// <param name="session">会话句柄。</param>
        /// <param name="eventId">事件（不参与判定，只用于诊断）。</param>
        /// <param name="nowMs">当前时刻（毫秒，不参与判定）。</param>
        /// <param name="consentState">同意状态。</param>
        /// <param name="loginState">登录状态。</param>
        /// <param name="executedMask">已执行掩码。</param>
        /// <param name="skippedMask">已跳过掩码。</param>
        /// <param name="triggeredMask">已到达的 trigger 掩码。</param>
        /// <param name="outActions">输出缓冲，每条动作 3 个 int：action / sdk_id / reason。</param>
        /// <returns>动作条数；<c>-1</c> 表示非法输入（Core 不崩溃，只是不产出动作）。</returns>
        int Evaluate(
            long session,
            int eventId,
            long nowMs,
            int consentState,
            int loginState,
            ulong executedMask,
            ulong skippedMask,
            int triggeredMask,
            int[] outActions);

        /// <summary>取计划的条目数。</summary>
        int GetEntryCount(long session);

        /// <summary>
        /// 取计划的条目投影。
        /// </summary>
        /// <param name="session">会话句柄。</param>
        /// <param name="outEntries">输出缓冲，每条 6 个 int（见 <see cref="RoAbi.EntryRecordInts"/>）。</param>
        /// <returns>条目条数；<c>-1</c> 表示失败。</returns>
        int GetEntries(long session, int[] outEntries);

        /// <summary>取 `plan_id`（32 位十六进制文本；失败时为空串）。</summary>
        string GetPlanId(long session);

        /// <summary>取同意模式（0=att 1=cmp 2=manual）。</summary>
        int GetConsentMode(long session);

        /// <summary>
        /// 取同意等待超时（毫秒）。
        /// </summary>
        /// <remarks>
        /// 供宿主实现「同意等待计时器」用（<c>gate-semantics.md</c> §5.5）：
        /// C# 侧的 plan 数据 **全部来自原生桥**（它不自己解析 <c>plan.bin</c>），
        /// 所以「同意还没到，等到什么时候为止」这个上限 **只能**从这里取。
        /// <para>
        /// <c>0</c> = **不计时**（与 <c>condition_timeout_ms</c> 同约定）。
        /// </para>
        /// </remarks>
        /// <param name="session">会话句柄。</param>
        /// <returns>等待上限（毫秒）；未知句柄返回 <c>0</c>。</returns>
        int GetConsentTimeoutMs(long session);

        /// <summary>取 init 总预算（毫秒）。</summary>
        int GetInitBudgetMs(long session);
    }

    /// <summary>
    /// RO 适配器（`adapter-interface.md` §3）。
    /// </summary>
    /// <remarks>
    /// ⚠️ **适配器不得自行判断同意状态**（`adapter-interface.md` §5.1 红线）：
    /// 「要不要初始化」由 Core 判定，适配器只负责「怎么初始化」。
    /// </remarks>
    public interface IRoAdapter
    {
        /// <summary>适配器对应的 `sdk_id`。</summary>
        int SdkId { get; }

        /// <summary>适配器对应的 `adapter_id`。</summary>
        int AdapterId { get; }

        /// <summary>是否必须在主线程初始化。</summary>
        bool RequiresMainThread { get; }

        /// <summary>
        /// 执行初始化。失败时抛异常，由宿主捕获、隔离、上报。
        /// </summary>
        /// <param name="timeoutMs">本次调用的超时预算（毫秒）。</param>
        void Init(int timeoutMs);
    }

    /// <summary>
    /// 适配器工厂（**零反射**，见 `adapter-interface.md` §7）。
    /// </summary>
    public interface IRoAdapterFactory
    {
        /// <summary>
        /// 找到适配器；找不到返回 <c>null</c>（宿主上报 `adapter_not_found`，不崩溃）。
        /// </summary>
        IRoAdapter Create(int sdkId, int adapterId);
    }

    /// <summary>
    /// 主线程调度器（宿主注入，`adapter-interface.md` §4.1）。
    /// </summary>
    /// <remarks>
    /// ⚠️ 实现必须是 **线程安全** 的：工作线程会调用 <see cref="Post"/>。
    /// </remarks>
    public interface IRoMainThreadDispatcher
    {
        /// <summary>当前是否已经在主线程。</summary>
        bool IsMainThread { get; }

        /// <summary>把任务投递到主线程。</summary>
        void Post(System.Action action);
    }

    /// <summary>
    /// 单调时钟（Core 不读时钟，`now_ms` 由调用方传入）。
    /// </summary>
    public interface IRoClock
    {
        /// <summary>单调递增的毫秒数。</summary>
        long MonotonicMs { get; }
    }

    /// <summary>日志出口。</summary>
    public interface IRoLogger
    {
        /// <summary>普通信息。</summary>
        void Info(string message);

        /// <summary>告警。</summary>
        void Warn(string message);

        /// <summary>错误。</summary>
        void Error(string message);
    }

    /// <summary>
    /// 编排元数据出口（对应遥测目录里的 `ro.*` 事件）。
    /// </summary>
    /// <remarks>
    /// 可为空 = 不上报。RO **只报编排元数据**，不碰业务事件
    /// （`telemetry-spec.md` §1、ADR-008）。
    /// </remarks>
    public interface IRoTelemetrySink
    {
        /// <summary>某个 SDK 被跳过（`ro.sdk.init.skipped`）。</summary>
        void OnSdkInitSkipped(int sdkId, int reason, int consentState);

        /// <summary>开始初始化某个 SDK（`ro.sdk.init.begin`）。</summary>
        void OnSdkInitBegin(int sdkId, int trigger, bool requiresConsent);

        /// <summary>初始化结束（`ro.sdk.init.end`）。</summary>
        /// <param name="sdkId">SDK 编号。</param>
        /// <param name="durationMs">耗时（毫秒）。</param>
        /// <param name="result">`ok` / `timeout` / `exception`。</param>
        /// <param name="resultDetail">细节（可为空）。</param>
        void OnSdkInitEnd(int sdkId, int durationMs, string result, string resultDetail);

        /// <summary>同意状态变化（`ro.consent.state`）。</summary>
        void OnConsentState(int consentState, int consentMode);
    }
}
