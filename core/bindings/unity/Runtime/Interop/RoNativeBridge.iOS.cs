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
using System.Collections.Generic;
using System.Runtime.InteropServices;
using RoUnity.Core;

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
    /// iOS 侧的 **遥测转发** 出口（走 P/Invoke → C ABI → Swift 门面）。
    /// </summary>
    /// <remarks>
    /// ## 它与 Android 侧的 **对等物**
    ///
    /// Android：JNI → Kotlin 的 <c>com.ro.core.host.RoUnityTelemetry</c> 门面。
    /// iOS：P/Invoke → <c>ro_core_telemetry_*</c>（C ABI）→ Swift 的
    /// <c>RoUnityTelemetry</c> 门面。
    ///
    /// 两边转发的 **都是编排事实** —— 规范格式事件由原生侧的遥测子系统产出
    /// （<c>session_id</c> / <c>seq</c> / 双时钟 / <c>event_id</c> / <c>spec_version</c>
    /// 全在那边）。C# 侧 **拼不出** 规范格式事件，也 **不许** 拼。
    ///
    /// ## 2026-11-05：这条链路 **接通了**
    ///
    /// 此前本类是 **显式不可用** 的桩（<see cref="IsAvailable"/> 恒 <c>false</c>），
    /// 原因是 <c>ro_core_*</c> C ABI 里 **没有** 遥测符号，而那套 ABI 是冻结的公开合同。
    /// 现在 C ABI **追加** 了 <c>ro_core_telemetry_*</c> 这一组
    /// （C ABI 版本 4 → 5），plan 契约版本与冻结向量 **一个字都不动</c>。
    ///
    /// ## 失败模式
    ///
    /// XCFramework 版本不对（少了遥测符号）→ **链接期** 就失败，
    /// 而不是「编译通过、运行时才报『原生遥测不可用』」。
    ///
    /// ## 关闭时 **零成本**
    ///
    /// 没装上遥测时，<see cref="IsInstalled"/> 为 <c>false</c>，
    /// 每个方法 **立刻返回** —— 不分配、不序列化、**不跨 P/Invoke 边界**。
    ///
    /// ## 文本怎么传
    ///
    /// 原生侧一律 **ASCII** + **显式长度**（不要求 NUL 结尾），
    /// 与 C ABI 的口径一致（见 <c>spec/c-abi.md</c> §3.12）。
    /// </remarks>
    internal sealed class IosTelemetryForwarder : IRoTelemetryForwarder
    {
        /// <summary>
        /// 「**不提供**」的三态值（与 C ABI 的 <c>coldStart == -1</c> 同口径）。
        /// </summary>
        private const int NotProvided = -1;

        /// <summary>
        /// 「**没有关联的 SDK**」的值（与 C ABI 的 <c>sdkId == -1</c> 同口径）。
        /// </summary>
        private const int NoSdkId = -1;

        /// <summary>遥测是否已装上（本进程内的事实）。</summary>
        private bool installed;

        // ── 原生符号（与 Plugins/iOS/RoUnityBridge.mm 一一对应）───────────────

        [DllImport("__Internal", EntryPoint = "ro_unity_telemetry_is_installed")]
        private static extern int NativeTelemetryIsInstalled();

        [DllImport("__Internal", EntryPoint = "ro_unity_telemetry_install")]
        private static extern int NativeTelemetryInstall(
            byte[] endpoint,
            int endpointLen,
            byte[] platform,
            int platformLen,
            byte[] appVersion,
            int appVersionLen,
            int coldStart,
            byte[] deviceClass,
            int deviceClassLen,
            byte[] sdkVersions,
            int sdkVersionsLen);

        [DllImport("__Internal", EntryPoint = "ro_unity_telemetry_uninstall")]
        private static extern void NativeTelemetryUninstall();

        [DllImport("__Internal", EntryPoint = "ro_unity_telemetry_session_start")]
        private static extern int NativeTelemetrySessionStart();

        [DllImport("__Internal", EntryPoint = "ro_unity_telemetry_sdk_init_begin")]
        private static extern int NativeTelemetrySdkInitBegin(
            int sdkId,
            int trigger,
            int priority,
            int requiresConsent);

        [DllImport("__Internal", EntryPoint = "ro_unity_telemetry_sdk_init_end")]
        private static extern int NativeTelemetrySdkInitEnd(
            int sdkId,
            int durationMs,
            byte[] result,
            int resultLen,
            byte[] resultDetail,
            int resultDetailLen);

        [DllImport("__Internal", EntryPoint = "ro_unity_telemetry_sdk_init_skipped")]
        private static extern int NativeTelemetrySdkInitSkipped(
            int sdkId,
            int reason,
            int consentState,
            byte[] businessState,
            int businessStateLen);

        [DllImport("__Internal", EntryPoint = "ro_unity_telemetry_consent_state")]
        private static extern int NativeTelemetryConsentState(
            int consentState,
            int consentSource,
            byte[] reason,
            int reasonLen,
            byte[] businessState,
            int businessStateLen);

        [DllImport("__Internal", EntryPoint = "ro_unity_telemetry_budget_exceeded")]
        private static extern int NativeTelemetryBudgetExceeded(
            byte[] budgetKind,
            int budgetKindLen,
            int actual,
            int limit,
            int sdkId);

        [DllImport("__Internal", EntryPoint = "ro_unity_telemetry_session_end")]
        private static extern int NativeTelemetrySessionEnd(
            int totalInitMs,
            int sdkCount,
            int deferredCount);

        [DllImport("__Internal", EntryPoint = "ro_unity_telemetry_flush")]
        private static extern void NativeTelemetryFlush();

        /// <inheritdoc />
        public bool IsAvailable
        {
            // 原生侧的符号 **在链接期** 就必须存在（`.mm` 引用了 `ro_core_telemetry_*`）：
            // XCFramework 版本不对 → **链接期** 失败，而不是运行时才发现。
            get { return true; }
        }

        /// <inheritdoc />
        public bool IsInstalled
        {
            get
            {
                if (!installed)
                {
                    return false;
                }

                // **问原生侧**，而不是只信本地标志：
                // 本地标志只说明「本进程调过 install」，
                // 而「遥测现在是不是真的开着」是原生侧的事实。
                // 顺带让 `ro_core_telemetry_is_installed` 这个符号 **真的** 被用到
                // —— 否则它就是一段「声明了但没人调」的死代码。
                try
                {
                    return NativeTelemetryIsInstalled() == 1;
                }
                catch (Exception ex)
                {
                    UnityEngine.Debug.LogError("[RO] 查询遥测状态失败: " + Describe("telemetryIsInstalled", ex));
                    return false;
                }
            }
        }

        /// <inheritdoc />
        public bool Install(RoTelemetryOptions options)
        {
            if (options == null)
            {
                return false;
            }

            string endpoint = options.Endpoint ?? string.Empty;
            string platform = options.Platform ?? string.Empty;
            string appVersion = options.AppVersion ?? string.Empty;

            // 端点 / 平台 / 版本号缺一不可：缺了产不出合法的 `ro.session.start`
            // （`platform` / `app_version` 是必填字段，缺了服务端整批拒收）。
            if (endpoint.Length == 0 || platform.Length == 0 || appVersion.Length == 0)
            {
                return false;
            }

            byte[] endpointBytes = ToAscii(endpoint);
            byte[] platformBytes = ToAscii(platform);
            byte[] appVersionBytes = ToAscii(appVersion);
            byte[] deviceClassBytes = ToAscii(options.DeviceClass ?? string.Empty);
            byte[] sdkVersionsBytes = PackSdkVersions(options.SdkVersions);

            int coldStart = NotProvided;
            if (options.ColdStart.HasValue)
            {
                coldStart = options.ColdStart.Value ? 1 : 0;
            }

            try
            {
                int ok = NativeTelemetryInstall(
                    endpointBytes,
                    endpointBytes.Length,
                    platformBytes,
                    platformBytes.Length,
                    appVersionBytes,
                    appVersionBytes.Length,
                    coldStart,
                    deviceClassBytes,
                    deviceClassBytes.Length,
                    sdkVersionsBytes,
                    sdkVersionsBytes.Length);
                installed = ok == 1;
                return installed;
            }
            catch (Exception ex)
            {
                UnityEngine.Debug.LogError("[RO] 装上遥测失败: " + Describe("telemetryInstall", ex));
                installed = false;
                return false;
            }
        }

        /// <inheritdoc />
        public void Uninstall()
        {
            if (!installed)
            {
                return;
            }

            installed = false;

            try
            {
                NativeTelemetryUninstall();
            }
            catch (Exception ex)
            {
                UnityEngine.Debug.LogError("[RO] 卸下遥测失败: " + Describe("telemetryUninstall", ex));
            }
        }

        /// <inheritdoc />
        public bool SessionStart()
        {
            if (!installed)
            {
                return false;
            }

            try
            {
                return NativeTelemetrySessionStart() == 1;
            }
            catch (Exception ex)
            {
                UnityEngine.Debug.LogError("[RO] 会话声明失败: " + Describe("telemetrySessionStart", ex));
                return false;
            }
        }

        /// <inheritdoc />
        public void SdkInitBegin(int sdkId, int trigger, int priority, bool requiresConsent)
        {
            if (!installed)
            {
                return;
            }

            try
            {
                NativeTelemetrySdkInitBegin(sdkId, trigger, priority, requiresConsent ? 1 : 0);
            }
            catch (Exception ex)
            {
                UnityEngine.Debug.LogError("[RO] init.begin 上报失败: " + Describe("telemetrySdkInitBegin", ex));
            }
        }

        /// <inheritdoc />
        public void SdkInitEnd(int sdkId, int durationMs, string result, string resultDetail)
        {
            if (!installed)
            {
                return;
            }

            byte[] resultBytes = ToAscii(result ?? string.Empty);
            byte[] detailBytes = ToAscii(resultDetail ?? string.Empty);

            try
            {
                NativeTelemetrySdkInitEnd(
                    sdkId,
                    durationMs,
                    resultBytes,
                    resultBytes.Length,
                    detailBytes,
                    detailBytes.Length);
            }
            catch (Exception ex)
            {
                UnityEngine.Debug.LogError("[RO] init.end 上报失败: " + Describe("telemetrySdkInitEnd", ex));
            }
        }

        /// <inheritdoc />
        public void SdkInitSkipped(int sdkId, int reason, int consentState, string businessState)
        {
            if (!installed)
            {
                return;
            }

            byte[] businessBytes = ToAscii(businessState ?? string.Empty);

            try
            {
                NativeTelemetrySdkInitSkipped(
                    sdkId,
                    reason,
                    consentState,
                    businessBytes,
                    businessBytes.Length);
            }
            catch (Exception ex)
            {
                UnityEngine.Debug.LogError("[RO] init.skipped 上报失败: " + Describe("telemetrySdkInitSkipped", ex));
            }
        }

        /// <inheritdoc />
        public void ConsentState(int consentState, int consentSource, string reason, string businessState)
        {
            if (!installed)
            {
                return;
            }

            byte[] reasonBytes = ToAscii(reason ?? string.Empty);
            byte[] businessBytes = ToAscii(businessState ?? string.Empty);

            try
            {
                NativeTelemetryConsentState(
                    consentState,
                    consentSource,
                    reasonBytes,
                    reasonBytes.Length,
                    businessBytes,
                    businessBytes.Length);
            }
            catch (Exception ex)
            {
                UnityEngine.Debug.LogError("[RO] 同意状态上报失败: " + Describe("telemetryConsentState", ex));
            }
        }

        /// <inheritdoc />
        public void BudgetExceeded(string budgetKind, int actual, int limit, int sdkId)
        {
            if (!installed)
            {
                return;
            }

            byte[] kindBytes = ToAscii(budgetKind ?? string.Empty);

            try
            {
                NativeTelemetryBudgetExceeded(
                    kindBytes,
                    kindBytes.Length,
                    actual,
                    limit,
                    sdkId < 0 ? NoSdkId : sdkId);
            }
            catch (Exception ex)
            {
                UnityEngine.Debug.LogError("[RO] 预算超限上报失败: " + Describe("telemetryBudgetExceeded", ex));
            }
        }

        /// <inheritdoc />
        public bool SessionEnd(int totalInitMs, int sdkCount, int deferredCount)
        {
            if (!installed)
            {
                return false;
            }

            try
            {
                return NativeTelemetrySessionEnd(totalInitMs, sdkCount, deferredCount) == 1;
            }
            catch (Exception ex)
            {
                UnityEngine.Debug.LogError("[RO] 会话结束上报失败: " + Describe("telemetrySessionEnd", ex));
                return false;
            }
        }

        /// <inheritdoc />
        public void Flush()
        {
            if (!installed)
            {
                return;
            }

            try
            {
                NativeTelemetryFlush();
            }
            catch (Exception ex)
            {
                UnityEngine.Debug.LogError("[RO] 遥测队列冲刷失败: " + Describe("telemetryFlush", ex));
            }
        }

        // ── 内部工具 ────────────────────────────────────────────────────────

        /// <summary>
        /// 把一段文本转成 **ASCII** 字节（非 ASCII 字符一律换成 <c>'?'</c>）。
        /// </summary>
        /// <remarks>
        /// 原生侧只收 ASCII（见 C ABI 的约定），所以这里 **不** 用 UTF-8 ——
        /// 一个多字节字符会让「字节长度」与「字符个数」对不上。
        /// </remarks>
        private static byte[] ToAscii(string text)
        {
            if (string.IsNullOrEmpty(text))
            {
                return new byte[0];
            }

            byte[] bytes = new byte[text.Length];
            for (int index = 0; index < text.Length; index++)
            {
                char value = text[index];
                bytes[index] = value > 0x7F ? (byte)'?' : (byte)value;
            }
            return bytes;
        }

        /// <summary>
        /// 把 <c>sdk_id → 版本号</c> 打包成原生侧的字节表
        /// （编码见 <c>spec/c-abi.md</c> §3.12）。
        /// </summary>
        /// <remarks>
        /// 每条记录 = <c>int32 sdk_id</c> + <c>int32 版本号字节数</c> + 版本号字节，
        /// **小端**、**不对齐填充**。
        /// </remarks>
        private static byte[] PackSdkVersions(IDictionary<int, string> sdkVersions)
        {
            if (sdkVersions == null || sdkVersions.Count == 0)
            {
                return new byte[0];
            }

            List<byte> buffer = new List<byte>();
            foreach (KeyValuePair<int, string> pair in sdkVersions)
            {
                if (pair.Key < 0)
                {
                    continue;
                }

                byte[] version = ToAscii(pair.Value ?? string.Empty);
                AppendInt32(buffer, pair.Key);
                AppendInt32(buffer, version.Length);
                buffer.AddRange(version);
            }
            return buffer.ToArray();
        }

        /// <summary>追加一个 **小端** int32。</summary>
        private static void AppendInt32(List<byte> buffer, int value)
        {
            buffer.Add((byte)(value & 0xFF));
            buffer.Add((byte)((value >> 8) & 0xFF));
            buffer.Add((byte)((value >> 16) & 0xFF));
            buffer.Add((byte)((value >> 24) & 0xFF));
        }

        /// <summary>把异常压成一行可读文本（不抛、不泄漏栈）。</summary>
        private static string Describe(string op, Exception ex)
        {
            return op + ": " + ex.GetType().Name + ": " + ex.Message;
        }
    }
}

#endif
