// =============================================================================
// RO Unity 绑定 —— 登录态来源 / 同意来源（形状无关的接口）
//
// ## 设计立场
//
// RO **不提供账号系统**，只 **消费状态**（`core-abi.md` §2 的 `RoState.login_state`）。
// 客户用什么账号系统、用什么同意弹窗，是客户的事——
// 所以这里只定义 **形状无关的接口**，由客户（或后续的 RO 适配包）实现。
//
// ## 与主计划 T3.9 的关系
//
// T3.9（登录态来源抽象，≥3 种来源可注入）属于 **Kotlin 运行时**，
// 截至本包落地时 `core/kotlin/.../core/login/` 尚不存在。
// 本文件是 **Unity 绑定侧**的对应接口，命名与 Kotlin 侧最终形态可能不同，
// 详见 [`docs/client-profiles.md`](../../../../../docs/client-profiles.md)。
//
// ⚠️ **RO 永不索取**：user_id、token、密码、任何 PII。
//    回调只携带一个三值状态（unknown / logged_in / logged_out）。
// =============================================================================

using System;

namespace RoUnity.Core
{
    /// <summary>
    /// 登录态来源（形状无关）。
    /// </summary>
    /// <remarks>
    /// 实现方在登录态变化时调用 <see cref="OnLoginChanged"/> 的回调，
    /// 回调参数是 <see cref="RoAbi.LoginStateLoggedIn"/> 等三值常量。
    /// </remarks>
    public interface IRoLoginStateSource
    {
        /// <summary>
        /// 来源名称（用于日志与遥测的 `source` 字段）：
        /// `own` / `playfab` / `firebase_auth` / `token` / `polled` / `pushed`。
        /// </summary>
        string SourceName { get; }

        /// <summary>
        /// 开始监听。实现方在状态变化时调用 <paramref name="onLoginChanged"/>。
        /// </summary>
        void Start(Action<int> onLoginChanged);

        /// <summary>停止监听（必须幂等）。</summary>
        void Stop();
    }

    /// <summary>
    /// 同意状态来源（形状无关）。
    /// </summary>
    /// <remarks>
    /// 平台形态与 `consent_mode` 对应：
    /// iOS ATT → <see cref="RoAbi.ConsentModeAtt"/>；
    /// Android CMP / UMP → <see cref="RoAbi.ConsentModeCmp"/>；
    /// 游戏内手动开关 → <see cref="RoAbi.ConsentModeManual"/>。
    /// </remarks>
    public interface IRoConsentSource
    {
        /// <summary>来源名称：`att` / `cmp` / `manual`（遥测的 `source` 字段）。</summary>
        string SourceName { get; }

        /// <summary>同意模式（0=att 1=cmp 2=manual）。</summary>
        int ConsentMode { get; }

        /// <summary>
        /// 请求用户表态。实现方在拿到结果时调用 <paramref name="onConsentChanged"/>，
        /// 参数是 <see cref="RoAbi.ConsentStateGranted"/> 等三值常量。
        /// </summary>
        void RequestConsent(Action<int> onConsentChanged);
    }

    /// <summary>
    /// 「客户自有账号系统回调」形状的登录态来源（最常见的一种）。
    /// </summary>
    /// <remarks>
    /// 用法：客户在自己的登录 / 登出回调里调用 <see cref="ReportLoggedIn"/> /
    /// <see cref="ReportLoggedOut"/>。**登出也必须上报**——
    /// 否则 `requires: [login]` 的 SDK 在登出后仍保持已初始化。
    /// </remarks>
    public sealed class RoCallbackLoginSource : IRoLoginStateSource
    {
        private Action<int> callback;

        /// <summary>建一个回调式登录态来源。</summary>
        /// <param name="sourceName">来源名称（默认 `own`）。</param>
        public RoCallbackLoginSource(string sourceName)
        {
            SourceName = string.IsNullOrEmpty(sourceName) ? "own" : sourceName;
        }

        /// <inheritdoc />
        public string SourceName { get; private set; }

        /// <inheritdoc />
        public void Start(Action<int> onLoginChanged)
        {
            callback = onLoginChanged;
        }

        /// <inheritdoc />
        public void Stop()
        {
            callback = null;
        }

        /// <summary>报告「已登录」。</summary>
        public void ReportLoggedIn()
        {
            Report(RoAbi.LoginStateLoggedIn);
        }

        /// <summary>报告「已登出」。</summary>
        public void ReportLoggedOut()
        {
            Report(RoAbi.LoginStateLoggedOut);
        }

        /// <summary>报告一个登录状态（三值之一）。</summary>
        public void Report(int loginState)
        {
            Action<int> target = callback;
            if (target == null)
            {
                return;
            }

            target(loginState);
        }
    }

    /// <summary>
    /// 「客户回调」形状的同意来源（iOS ATT / Android CMP / 手动开关都用它）。
    /// </summary>
    public sealed class RoCallbackConsentSource : IRoConsentSource
    {
        private Action<int> callback;

        /// <summary>建一个回调式同意来源。</summary>
        /// <param name="sourceName">来源名称：`att` / `cmp` / `manual`。</param>
        /// <param name="consentMode">同意模式（0=att 1=cmp 2=manual）。</param>
        public RoCallbackConsentSource(string sourceName, int consentMode)
        {
            SourceName = string.IsNullOrEmpty(sourceName) ? "manual" : sourceName;
            ConsentMode = consentMode;
        }

        /// <inheritdoc />
        public string SourceName { get; private set; }

        /// <inheritdoc />
        public int ConsentMode { get; private set; }

        /// <inheritdoc />
        public void RequestConsent(Action<int> onConsentChanged)
        {
            callback = onConsentChanged;
        }

        /// <summary>报告「已同意」。</summary>
        public void ReportGranted()
        {
            Report(RoAbi.ConsentStateGranted);
        }

        /// <summary>报告「已拒绝 / 已撤销」。</summary>
        public void ReportDenied()
        {
            Report(RoAbi.ConsentStateDenied);
        }

        /// <summary>报告一个同意状态（三值之一）。</summary>
        public void Report(int consentState)
        {
            Action<int> target = callback;
            if (target == null)
            {
                return;
            }

            target(consentState);
        }
    }
}
