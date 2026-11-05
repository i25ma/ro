// =============================================================================
// RO Unity 绑定 —— 原生桥兜底实现（编辑器 / 无原生库时）
//
// ## 它为什么存在
//
// `RoOrchestrator` 需要一个 `IRoCoreBridge`。在没有原生 Core 的环境里
// （Unity 编辑器、非移动平台），如果返回 `null`，宿主就会在装配时 NPE。
//
// 兜底实现的语义是 **「明确地不可用」**：
//   * `IsAvailable` 恒为 `false`；
//   * `TryCreateSession` 恒为 `false`（宿主据此降级为「全部手动初始化」）；
//   * 其余方法恒返回「空 / 失败」值。
//
// **绝不抛异常**——这是全包的第一原则（`core-abi.md` §1「不崩溃」）。
// =============================================================================

using RoUnity.Core;

namespace RoUnity.Interop
{
    /// <summary>
    /// 不可用的原生桥（编辑器 / 非移动平台）。
    /// </summary>
    internal sealed class UnavailableNativeBridge : IRoCoreBridge
    {
        /// <summary>统一的失败原因。</summary>
        private const string Reason = "当前编译目标没有原生 RO Core（编辑器 / 非 Android / iOS 平台）";

        /// <inheritdoc />
        public bool IsAvailable
        {
            get { return false; }
        }

        /// <inheritdoc />
        public bool TryCreateSession(byte[] planBytes, out long session, out string error)
        {
            session = 0L;
            error = Reason;
            return false;
        }

        /// <inheritdoc />
        public void DestroySession(long session)
        {
            // 无会话可销毁——空实现即可。
        }

        /// <inheritdoc />
        public int Evaluate(
            long session,
            int eventId,
            long nowMs,
            int consentState,
            int loginState,
            ulong executedMask,
            ulong skippedMask,
            int triggeredMask,
            int[] outActions)
        {
            return -1;
        }

        /// <inheritdoc />
        public int GetEntryCount(long session)
        {
            return -1;
        }

        /// <inheritdoc />
        public int GetEntries(long session, int[] outEntries)
        {
            return -1;
        }

        /// <inheritdoc />
        public string GetPlanId(long session)
        {
            return string.Empty;
        }

        /// <inheritdoc />
        public int GetConsentMode(long session)
        {
            return RoAbi.ConsentModeManual;
        }

        /// <inheritdoc />
        public int GetConsentTimeoutMs(long session)
        {
            return 0;
        }

        /// <inheritdoc />
        public int GetInitBudgetMs(long session)
        {
            return 0;
        }
    }

    /// <summary>
    /// 不可用的遥测转发出口（编辑器 / 非 Android、iOS 平台）。
    /// </summary>
    /// <remarks>
    /// 语义是 **「明确地不可用」**：
    /// <list type="bullet">
    /// <item><see cref="IsAvailable"/> 恒为 <c>false</c>；</item>
    /// <item><see cref="Install"/> 恒返回 <c>false</c>（遥测保持关闭）；</item>
    /// <item>其余方法恒是空操作——**不产生任何事件、不分配、不抛异常**。</item>
    /// </list>
    /// </remarks>
    internal sealed class UnavailableTelemetryForwarder : IRoTelemetryForwarder
    {
        /// <inheritdoc />
        public bool IsAvailable
        {
            get { return false; }
        }

        /// <inheritdoc />
        public bool IsInstalled
        {
            get { return false; }
        }

        /// <inheritdoc />
        public bool Install(RoTelemetryOptions options)
        {
            return false;
        }

        /// <inheritdoc />
        public void Uninstall()
        {
            // 从来没装上过——没有可卸的东西。
        }

        /// <inheritdoc />
        public bool SessionStart()
        {
            return false;
        }

        /// <inheritdoc />
        public void SdkInitBegin(int sdkId, int trigger, int priority, bool requiresConsent)
        {
            // 没有原生遥测子系统——不产生任何事件。
        }

        /// <inheritdoc />
        public void SdkInitEnd(int sdkId, int durationMs, string result, string resultDetail)
        {
            // 没有原生遥测子系统——不产生任何事件。
        }

        /// <inheritdoc />
        public void SdkInitSkipped(int sdkId, int reason, int consentState, string businessState)
        {
            // 没有原生遥测子系统——不产生任何事件。
        }

        /// <inheritdoc />
        public void ConsentState(int consentState, int consentSource, string reason, string businessState)
        {
            // 没有原生遥测子系统——不产生任何事件。
        }

        /// <inheritdoc />
        public void BudgetExceeded(string budgetKind, int actual, int limit, int sdkId)
        {
            // 没有原生遥测子系统——不产生任何事件。
        }

        /// <inheritdoc />
        public bool SessionEnd(int totalInitMs, int sdkCount, int deferredCount)
        {
            return false;
        }

        /// <inheritdoc />
        public void Flush()
        {
            // 没有原生遥测子系统——没有队列可冲。
        }
    }
}
