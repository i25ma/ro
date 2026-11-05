// =============================================================================
// RO Unity 绑定 —— iOS 原生桥（P/Invoke）
//
// ## 调用链
//
//   C# `[DllImport("__Internal")]` → `RoUnityBridge.mm`（`extern "C"` 符号）
//     → `ro_core_*`（**预编译 XCFramework** 导出的 C ABI）
//       → Swift `RoCore` / `RoCoreHost`
//
// ## 为什么中间是 C ABI，而不是一层 Swift 薄壳
//
// Swift 的 `RoEvent` / `RoPlan` / `RoState` 是 **纯 Swift 类型**
// （`public enum` / `public struct`，没有 `@objc`），
// **不能** 从 Objective-C 直接调用。
//
// 以前这层翻译由 **随包提供的 Swift 薄壳**（`RoUnityBridgeSwift.swift`）承担，
// 而 **Unity 不保证** 编译 `Assets/Plugins/iOS/` 下的 `.swift` 源文件——
// 薄壳缺席时 `.mm` 照样能编译，但运行时才报「原生 Core 不可用」。
//
// 现在这层翻译在 **Swift 包本身**（`core/swift` 的 `RoCoreC` target），
// 用 `@_cdecl` 导出成 **真正的 C ABI**（`ro_core_*`）：
// Unity 工程里 **一个 `.swift` 都不需要**，只需
// `RoUnityBridge.mm` + `ro_core.h` + 预编译 XCFramework。
//
// 规范见 `spec/c-abi.md`；C# 侧 **一行都不用改**（`ro_unity_*` 符号名与签名不变）。
//
// ## 编码约定
//
// 原生侧返回的字符串一律 **ASCII**（`plan_id` 是十六进制；错误信息用英文），
// 因此 C# 侧用 `Marshal.PtrToStringAnsi` 读取——
// 它在所有 Unity 支持的平台上都可用，而 `Marshal.PtrToStringUTF8` 不是。
// =============================================================================

#if UNITY_IOS && !UNITY_EDITOR

using System;
using System.Runtime.InteropServices;

namespace RoUnity.Interop
{
    /// <summary>
    /// iOS 侧的 Core 桥（走 P/Invoke）。
    /// </summary>
    internal sealed class IosNativeBridge : IRoCoreBridge
    {
        /// <summary>动作输出缓冲的容量（int 个数）。</summary>
        private const int ActionBufferCapacity = RoAbi.MaxEntries * 3;

        /// <summary>条目输出缓冲的容量（int 个数）。</summary>
        private const int EntryBufferCapacity = RoAbi.MaxEntries * RoAbi.EntryRecordInts;

        // ── 原生符号（与 Plugins/iOS/RoUnityBridge.mm 一一对应）───────────────

        [DllImport("__Internal", EntryPoint = "ro_unity_create_session")]
        private static extern long NativeCreateSession(byte[] planBytes, int length);

        [DllImport("__Internal", EntryPoint = "ro_unity_destroy_session")]
        private static extern void NativeDestroySession(long session);

        [DllImport("__Internal", EntryPoint = "ro_unity_evaluate")]
        private static extern int NativeEvaluate(
            long session,
            int eventId,
            long nowMs,
            int consentState,
            int loginState,
            long executedMask,
            long skippedMask,
            int triggeredMask,
            int[] outActions,
            int outCapacity);

        [DllImport("__Internal", EntryPoint = "ro_unity_entry_count")]
        private static extern int NativeEntryCount(long session);

        [DllImport("__Internal", EntryPoint = "ro_unity_entries")]
        private static extern int NativeEntries(long session, int[] outEntries, int outCapacity);

        [DllImport("__Internal", EntryPoint = "ro_unity_plan_id")]
        private static extern IntPtr NativePlanId(long session);

        [DllImport("__Internal", EntryPoint = "ro_unity_consent_mode")]
        private static extern int NativeConsentMode(long session);

        [DllImport("__Internal", EntryPoint = "ro_unity_consent_timeout")]
        private static extern int NativeConsentTimeoutMs(long session);

        [DllImport("__Internal", EntryPoint = "ro_unity_init_budget_ms")]
        private static extern int NativeInitBudgetMs(long session);

        [DllImport("__Internal", EntryPoint = "ro_unity_last_error")]
        private static extern IntPtr NativeLastError();

        /// <inheritdoc />
        public bool IsAvailable
        {
            get { return true; }
        }

        /// <inheritdoc />
        public bool TryCreateSession(byte[] planBytes, out long session, out string error)
        {
            session = 0L;
            error = null;

            if (planBytes == null)
            {
                error = "plan 字节为 null";
                return false;
            }

            try
            {
                long handle = NativeCreateSession(planBytes, planBytes.Length);
                if (handle == 0L)
                {
                    error = ReadLastError();
                    if (string.IsNullOrEmpty(error))
                    {
                        error = "plan 被拒绝（原生侧未给出原因）";
                    }

                    return false;
                }

                session = handle;
                return true;
            }
            catch (Exception ex)
            {
                error = Describe("ro_unity_create_session", ex);
                return false;
            }
        }

        /// <inheritdoc />
        public void DestroySession(long session)
        {
            if (session == 0L)
            {
                return;
            }

            try
            {
                NativeDestroySession(session);
            }
            catch (Exception ex)
            {
                UnityEngine.Debug.LogError("[RO] ro_unity_destroy_session 失败: " + Describe("destroy", ex));
            }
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
            if (outActions == null)
            {
                return -1;
            }

            if (session == 0L)
            {
                return -1;
            }

            try
            {
                return NativeEvaluate(
                    session,
                    eventId,
                    nowMs,
                    consentState,
                    loginState,
                    (long)executedMask,
                    (long)skippedMask,
                    triggeredMask,
                    outActions,
                    ActionBufferCapacity);
            }
            catch (Exception ex)
            {
                UnityEngine.Debug.LogError("[RO] ro_unity_evaluate 失败: " + Describe("evaluate", ex));
                return -1;
            }
        }

        /// <inheritdoc />
        public int GetEntryCount(long session)
        {
            if (session == 0L)
            {
                return -1;
            }

            try
            {
                return NativeEntryCount(session);
            }
            catch (Exception ex)
            {
                UnityEngine.Debug.LogError("[RO] ro_unity_entry_count 失败: " + Describe("entryCount", ex));
                return -1;
            }
        }

        /// <inheritdoc />
        public int GetEntries(long session, int[] outEntries)
        {
            if (outEntries == null || session == 0L)
            {
                return -1;
            }

            try
            {
                return NativeEntries(session, outEntries, EntryBufferCapacity);
            }
            catch (Exception ex)
            {
                UnityEngine.Debug.LogError("[RO] ro_unity_entries 失败: " + Describe("entries", ex));
                return -1;
            }
        }

        /// <inheritdoc />
        public string GetPlanId(long session)
        {
            if (session == 0L)
            {
                return string.Empty;
            }

            try
            {
                IntPtr pointer = NativePlanId(session);
                return pointer == IntPtr.Zero ? string.Empty : Marshal.PtrToStringAnsi(pointer);
            }
            catch (Exception ex)
            {
                UnityEngine.Debug.LogError("[RO] ro_unity_plan_id 失败: " + Describe("planId", ex));
                return string.Empty;
            }
        }

        /// <inheritdoc />
        public int GetConsentMode(long session)
        {
            if (session == 0L)
            {
                return RoAbi.ConsentModeManual;
            }

            try
            {
                return NativeConsentMode(session);
            }
            catch (Exception ex)
            {
                UnityEngine.Debug.LogError("[RO] ro_unity_consent_mode 失败: " + Describe("consentMode", ex));
                return RoAbi.ConsentModeManual;
            }
        }

        /// <inheritdoc />
        public int GetConsentTimeoutMs(long session)
        {
            if (session == 0L)
            {
                return 0;
            }

            try
            {
                return NativeConsentTimeoutMs(session);
            }
            catch (Exception ex)
            {
                UnityEngine.Debug.LogError("[RO] ro_unity_consent_timeout 失败: " + Describe("consentTimeoutMs", ex));
                return 0;
            }
        }

        /// <inheritdoc />
        public int GetInitBudgetMs(long session)
        {
            if (session == 0L)
            {
                return 0;
            }

            try
            {
                return NativeInitBudgetMs(session);
            }
            catch (Exception ex)
            {
                UnityEngine.Debug.LogError("[RO] ro_unity_init_budget_ms 失败: " + Describe("initBudgetMs", ex));
                return 0;
            }
        }

        /// <summary>取原生侧记录的最近一次失败原因。</summary>
        private string ReadLastError()
        {
            try
            {
                IntPtr pointer = NativeLastError();
                return pointer == IntPtr.Zero ? string.Empty : Marshal.PtrToStringAnsi(pointer);
            }
            catch (Exception ex)
            {
                return "读取 last_error 失败: " + Describe("lastError", ex);
            }
        }

        /// <summary>把异常压成一行可读文本（不抛、不泄漏栈）。</summary>
        private static string Describe(string op, Exception ex)
        {
            return op + ": " + ex.GetType().Name + ": " + ex.Message;
        }
    }

    /// <summary>
    /// iOS 侧的 **遥测转发** 出口 —— **当前不可用**（明确写下的边界，不是「还没测到」）。
    /// </summary>
    /// <remarks>
    /// ## 为什么不可用
    ///
    /// iOS 的原生侧是 Swift，而 Unity 只能通过 **C ABI**（<c>ro_core_*</c>）调到 Swift。
    /// 而那套 C ABI 是 **冻结的公开合同**：改了它，客户的旧工程就会在链接期炸。
    ///
    /// 1. <c>spec/c-abi.md</c> §11 写死：「新增函数（追加在末尾）→ <c>RO_CORE_ABI_VERSION</c> **+1**」；
    /// 2. <c>scripts/check-c-abi.sh</c> 把 <c>RO_CORE_ABI_VERSION</c> 与 Swift 导出、
    ///    C 头、<c>spec/c-abi.md</c> **四方对账**；
    /// 3. 宿主（<c>RoUnityBridge.mm</c>）在 **建会话前** 核对版本号，
    ///    **不一致就拒绝建会话**。
    ///
    /// ### ⚠️ 2026-11-04 订正：扩 C ABI **不会**作废冻结向量
    ///
    /// 此前这里写着「扩 C ABI 必须让 <c>RO_CORE_ABI_VERSION</c> +1，
    /// 而它会改动 plan.bin 头里的 <c>core_abi_version</c> → 冻结向量失效」——
    /// **那一句是错的**。<c>RO_CORE_ABI_VERSION</c>（C 函数签名）与
    /// <c>core_abi_version</c>（plan.bin 的逻辑契约）是 **两个版本号**，
    /// **各自独立演进**；门禁曾把两者 **强制相等**，
    /// 那才是「扩 C ABI 被迫作废冻结向量」的真正原因。
    /// 现在门禁已 **拆成两条独立断言**，扩 C ABI 只升 C ABI 版本，
    /// plan.bin 与 <c>golden/</c> 的冻结向量 **一个字都不动**。
    ///
    /// 先例：<c>ro_core_session_consent_timeout</c>（2026-11-04 加）
    /// 只让 <c>RO_CORE_ABI_VERSION</c> 3 → 4。
    ///
    /// ### 因此本类的行为是
    ///
    /// * <see cref="IsAvailable"/> 恒为 <c>false</c>；
    /// * <see cref="Install"/> 恒返回 <c>false</c>（**遥测保持关闭**）；
    /// * 其余方法全是空操作。
    ///
    /// ### 关闭 iOS 这条缺口的最小动作
    ///
    /// 给 <c>ro_core_*</c> **追加**一组遥测符号（只读 getter 的形状，
    /// 照 <c>ro_core_session_consent_timeout</c> 抄），
    /// 让 <c>RO_CORE_ABI_VERSION</c> +1，**不动** <c>core_abi_version</c>。
    /// </remarks>
    internal sealed class IosTelemetryForwarder : IRoTelemetryForwarder
    {
        /// <summary>统一的原因（宿主能直接看到「为什么没数据」）。</summary>
        private const string Reason =
            "iOS 的遥测链路尚未接通：ro_core_* C ABI 里还没有遥测符号，"
            + "接遥测需要追加 C ABI 导出并升 RO_CORE_ABI_VERSION"
            + "（plan 契约版本与冻结向量不受影响）";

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
            UnityEngine.Debug.LogWarning("[RO] " + Reason);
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
            // 遥测未接通——不产生任何事件。
        }

        /// <inheritdoc />
        public void SdkInitEnd(int sdkId, int durationMs, string result, string resultDetail)
        {
            // 遥测未接通——不产生任何事件。
        }

        /// <inheritdoc />
        public void SdkInitSkipped(int sdkId, int reason, int consentState, string businessState)
        {
            // 遥测未接通——不产生任何事件。
        }

        /// <inheritdoc />
        public void ConsentState(int consentState, int consentSource, string reason, string businessState)
        {
            // 遥测未接通——不产生任何事件。
        }

        /// <inheritdoc />
        public void BudgetExceeded(string budgetKind, int actual, int limit, int sdkId)
        {
            // 遥测未接通——不产生任何事件。
        }

        /// <inheritdoc />
        public bool SessionEnd(int totalInitMs, int sdkCount, int deferredCount)
        {
            return false;
        }

        /// <inheritdoc />
        public void Flush()
        {
            // 遥测未接通——没有队列可冲。
        }
    }
}

#endif
