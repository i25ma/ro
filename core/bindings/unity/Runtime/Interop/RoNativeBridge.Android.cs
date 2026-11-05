// =============================================================================
// RO Unity 绑定 —— Android 原生桥（JNI）
//
// ## 调用链
//
//   C# `AndroidJavaClass.CallStatic` → `com.ro.unity.RoUnityBridge`（Java）
//     → `com.ro.core.RoCore` / `com.ro.core.host.PlanLoader`（Kotlin AAR）
//
// ## 三条硬规则
//
// 1. **异常绝不能穿回 native**：JNI 调用的 Java 方法若抛出未捕获异常，
//    Android 会直接杀掉进程。因此每个 Java 入口都 `catch (Throwable)`；
//    C# 侧同样对每次调用 `try/catch`——**不让托管异常逃逸到游戏**。
// 2. **会话用 `long` 传**：Java 侧用 `long`（不是 `int`）当句柄，
//    0 表示「未建立 / 已销毁」。
// 3. **掩码按位模式传递**：C# 的 `ulong` 在 JNI 里没有对应类型，
//    因此统一转成 `long` 传 **位模式**（高位为 0，见 `core-abi.md` §5.5），
//    Java 侧再用 `& 0xFFFFFFFFL` 还原成 32 位掩码。
// =============================================================================

#if UNITY_ANDROID && !UNITY_EDITOR

using System;
using System.Collections.Generic;
using RoUnity.Core;
using UnityEngine;

namespace RoUnity.Interop
{
    /// <summary>
    /// Android 侧的 Core 桥（走 JNI）。
    /// </summary>
    internal sealed class AndroidNativeBridge : IRoCoreBridge
    {
        /// <summary>Java 桥接类的完整名（必须与 `RoUnityBridge.java` 的包名 + 类名一致）。</summary>
        private const string BridgeClassName = "com.ro.unity.RoUnityBridge";

        /// <summary>动作输出缓冲的容量（int 个数）。</summary>
        private const int ActionBufferCapacity = RoAbi.MaxEntries * 3;

        /// <summary>条目输出缓冲的容量（int 个数）。</summary>
        private const int EntryBufferCapacity = RoAbi.MaxEntries * RoAbi.EntryRecordInts;

        private AndroidJavaClass bridgeClass;
        private bool unavailable;

        /// <inheritdoc />
        public bool IsAvailable
        {
            get { return !unavailable && GetBridgeClass() != null; }
        }

        /// <inheritdoc />
        public bool TryCreateSession(byte[] planBytes, out long session, out string error)
        {
            session = 0L;
            error = null;

            AndroidJavaClass cls = GetBridgeClass();
            if (cls == null)
            {
                error = "AndroidJavaClass 不可用: " + BridgeClassName;
                return false;
            }

            try
            {
                long handle = cls.CallStatic<long>(RoNativeNames.CreateSession, planBytes);
                if (handle == 0L)
                {
                    error = ReadLastError(cls);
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
                error = Describe("createSession", ex);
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

            AndroidJavaClass cls = GetBridgeClass();
            if (cls == null)
            {
                return;
            }

            try
            {
                cls.CallStatic(RoNativeNames.DestroySession, session);
            }
            catch (Exception ex)
            {
                Debug.LogError("[RO] destroySession 失败: " + Describe("destroySession", ex));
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

            AndroidJavaClass cls = GetBridgeClass();
            if (cls == null || session == 0L)
            {
                return -1;
            }

            try
            {
                return cls.CallStatic<int>(
                    RoNativeNames.Evaluate,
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
                Debug.LogError("[RO] evaluate 失败: " + Describe("evaluate", ex));
                return -1;
            }
        }

        /// <inheritdoc />
        public int GetEntryCount(long session)
        {
            AndroidJavaClass cls = GetBridgeClass();
            if (cls == null || session == 0L)
            {
                return -1;
            }

            try
            {
                return cls.CallStatic<int>(RoNativeNames.EntryCount, session);
            }
            catch (Exception ex)
            {
                Debug.LogError("[RO] entryCount 失败: " + Describe("entryCount", ex));
                return -1;
            }
        }

        /// <inheritdoc />
        public int GetEntries(long session, int[] outEntries)
        {
            if (outEntries == null)
            {
                return -1;
            }

            AndroidJavaClass cls = GetBridgeClass();
            if (cls == null || session == 0L)
            {
                return -1;
            }

            try
            {
                return cls.CallStatic<int>(
                    RoNativeNames.Entries,
                    session,
                    outEntries,
                    EntryBufferCapacity);
            }
            catch (Exception ex)
            {
                Debug.LogError("[RO] entries 失败: " + Describe("entries", ex));
                return -1;
            }
        }

        /// <inheritdoc />
        public string GetPlanId(long session)
        {
            AndroidJavaClass cls = GetBridgeClass();
            if (cls == null || session == 0L)
            {
                return string.Empty;
            }

            try
            {
                return cls.CallStatic<string>(RoNativeNames.PlanId, session) ?? string.Empty;
            }
            catch (Exception ex)
            {
                Debug.LogError("[RO] planId 失败: " + Describe("planId", ex));
                return string.Empty;
            }
        }

        /// <inheritdoc />
        public int GetConsentMode(long session)
        {
            AndroidJavaClass cls = GetBridgeClass();
            if (cls == null || session == 0L)
            {
                return RoAbi.ConsentModeManual;
            }

            try
            {
                return cls.CallStatic<int>(RoNativeNames.ConsentMode, session);
            }
            catch (Exception ex)
            {
                Debug.LogError("[RO] consentMode 失败: " + Describe("consentMode", ex));
                return RoAbi.ConsentModeManual;
            }
        }

        /// <inheritdoc />
        public int GetConsentTimeoutMs(long session)
        {
            AndroidJavaClass cls = GetBridgeClass();
            if (cls == null || session == 0L)
            {
                return 0;
            }

            try
            {
                return cls.CallStatic<int>(RoNativeNames.ConsentTimeoutMs, session);
            }
            catch (Exception ex)
            {
                Debug.LogError("[RO] consentTimeoutMs 失败: " + Describe("consentTimeoutMs", ex));
                return 0;
            }
        }

        /// <inheritdoc />
        public int GetInitBudgetMs(long session)
        {
            AndroidJavaClass cls = GetBridgeClass();
            if (cls == null || session == 0L)
            {
                return 0;
            }

            try
            {
                return cls.CallStatic<int>(RoNativeNames.InitBudgetMs, session);
            }
            catch (Exception ex)
            {
                Debug.LogError("[RO] initBudgetMs 失败: " + Describe("initBudgetMs", ex));
                return 0;
            }
        }

        /// <summary>取原生侧记录的最近一次失败原因。</summary>
        private string ReadLastError(AndroidJavaClass cls)
        {
            try
            {
                return cls.CallStatic<string>(RoNativeNames.LastError) ?? string.Empty;
            }
            catch (Exception ex)
            {
                return "读取 lastError 失败: " + Describe("lastError", ex);
            }
        }

        /// <summary>惰性创建 `AndroidJavaClass`（失败只记一次，不反复抛）。</summary>
        private AndroidJavaClass GetBridgeClass()
        {
            if (bridgeClass != null)
            {
                return bridgeClass;
            }

            if (unavailable)
            {
                return null;
            }

            try
            {
                bridgeClass = new AndroidJavaClass(BridgeClassName);
            }
            catch (Exception ex)
            {
                unavailable = true;
                Debug.LogError("[RO] 找不到原生桥接类 " + BridgeClassName + ": " + Describe("class", ex));
                return null;
            }

            return bridgeClass;
        }

        /// <summary>把异常压成一行可读文本（不抛、不泄漏栈）。</summary>
        private static string Describe(string op, Exception ex)
        {
            return op + ": " + ex.GetType().Name + ": " + ex.Message;
        }
    }

    /// <summary>
    /// Android 侧的 **遥测转发** 出口（走 JNI）。
    /// </summary>
    /// <remarks>
    /// ## 它 **不** 产出规范格式事件
    ///
    /// 它只把 **编排事实** 送到 Kotlin 的 `com.ro.core.host.RoUnityTelemetry` 门面，
    /// 由后者用现成的 `TelemetryClient` 产出 **规范格式** 的事件
    /// （`session_id` / `seq` / 双时钟 / `event_id` / `spec_version` 全在那边）。
    ///
    /// > 这正是主计划 T1.5 推荐的修法：**走原生桥**，
    /// > 而不是「在 C# 侧重写一份」（两套实现必然漂移）。
    ///
    /// ## 关闭时 **零成本**
    ///
    /// 没装上遥测时，<see cref="IsInstalled"/> 为 <c>false</c>，
    /// 每个方法 **立刻返回** —— 不分配、不序列化、**不跨 JNI 边界**。
    /// </remarks>
    internal sealed class AndroidTelemetryForwarder : IRoTelemetryForwarder
    {
        /// <summary>Java 桥接类的完整名（必须与 `RoUnityBridge.java` 的包名 + 类名一致）。</summary>
        private const string BridgeClassName = "com.ro.unity.RoUnityBridge";

        /// <summary>「冷启动」三态里的「未知」——JNI 没有可空布尔。</summary>
        private const int ColdStartUnknown = -1;

        /// <summary>「没有这个 SDK」——JNI 没有可空整数。</summary>
        private const int NoSdkId = -1;

        private AndroidJavaClass bridgeClass;
        private bool unavailable;
        private bool installed;

        /// <inheritdoc />
        public bool IsAvailable
        {
            get { return !unavailable && GetBridgeClass() != null; }
        }

        /// <summary>遥测是否已装上（宿主据此判断「遥测是否真的开着」）。</summary>
        public bool IsInstalled
        {
            get { return installed; }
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

            AndroidJavaClass cls = GetBridgeClass();
            if (cls == null)
            {
                return false;
            }

            int[] sdkIds;
            string[] sdkVersions;
            SplitSdkVersions(options.SdkVersions, out sdkIds, out sdkVersions);

            try
            {
                bool ok = cls.CallStatic<bool>(
                    RoNativeNames.TelemetryInstall,
                    endpoint,
                    platform,
                    appVersion,
                    ToColdStart(options.ColdStart),
                    options.DeviceClass ?? string.Empty,
                    sdkIds,
                    sdkVersions);
                installed = ok;
                return ok;
            }
            catch (Exception ex)
            {
                Debug.LogError("[RO] 装上遥测失败: " + Describe("telemetryInstall", ex));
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

            AndroidJavaClass cls = GetBridgeClass();
            if (cls == null)
            {
                return;
            }

            try
            {
                cls.CallStatic(RoNativeNames.TelemetryUninstall);
            }
            catch (Exception ex)
            {
                Debug.LogError("[RO] 卸下遥测失败: " + Describe("telemetryUninstall", ex));
            }
        }

        /// <inheritdoc />
        public bool SessionStart()
        {
            if (!installed)
            {
                return false;
            }

            AndroidJavaClass cls = GetBridgeClass();
            if (cls == null)
            {
                return false;
            }

            try
            {
                return cls.CallStatic<bool>(RoNativeNames.TelemetrySessionStart);
            }
            catch (Exception ex)
            {
                Debug.LogError("[RO] 会话声明失败: " + Describe("telemetrySessionStart", ex));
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

            AndroidJavaClass cls = GetBridgeClass();
            if (cls == null)
            {
                return;
            }

            try
            {
                cls.CallStatic(
                    RoNativeNames.TelemetrySdkInitBegin,
                    sdkId,
                    trigger,
                    priority,
                    requiresConsent);
            }
            catch (Exception ex)
            {
                Debug.LogError("[RO] init.begin 上报失败: " + Describe("telemetrySdkInitBegin", ex));
            }
        }

        /// <inheritdoc />
        public void SdkInitEnd(int sdkId, int durationMs, string result, string resultDetail)
        {
            if (!installed)
            {
                return;
            }

            AndroidJavaClass cls = GetBridgeClass();
            if (cls == null)
            {
                return;
            }

            try
            {
                cls.CallStatic(
                    RoNativeNames.TelemetrySdkInitEnd,
                    sdkId,
                    durationMs,
                    result ?? string.Empty,
                    resultDetail ?? string.Empty);
            }
            catch (Exception ex)
            {
                Debug.LogError("[RO] init.end 上报失败: " + Describe("telemetrySdkInitEnd", ex));
            }
        }

        /// <inheritdoc />
        public void SdkInitSkipped(int sdkId, int reason, int consentState, string businessState)
        {
            if (!installed)
            {
                return;
            }

            AndroidJavaClass cls = GetBridgeClass();
            if (cls == null)
            {
                return;
            }

            try
            {
                cls.CallStatic(
                    RoNativeNames.TelemetrySdkInitSkipped,
                    sdkId,
                    reason,
                    consentState,
                    businessState ?? string.Empty);
            }
            catch (Exception ex)
            {
                Debug.LogError("[RO] init.skipped 上报失败: " + Describe("telemetrySdkInitSkipped", ex));
            }
        }

        /// <inheritdoc />
        public void ConsentState(int consentState, int consentSource, string reason, string businessState)
        {
            if (!installed)
            {
                return;
            }

            AndroidJavaClass cls = GetBridgeClass();
            if (cls == null)
            {
                return;
            }

            try
            {
                cls.CallStatic(
                    RoNativeNames.TelemetryConsentState,
                    consentState,
                    consentSource,
                    reason ?? string.Empty,
                    businessState ?? string.Empty);
            }
            catch (Exception ex)
            {
                Debug.LogError("[RO] 同意状态上报失败: " + Describe("telemetryConsentState", ex));
            }
        }

        /// <inheritdoc />
        public void BudgetExceeded(string budgetKind, int actual, int limit, int sdkId)
        {
            if (!installed)
            {
                return;
            }

            AndroidJavaClass cls = GetBridgeClass();
            if (cls == null)
            {
                return;
            }

            try
            {
                cls.CallStatic(
                    RoNativeNames.TelemetryBudgetExceeded,
                    budgetKind ?? string.Empty,
                    actual,
                    limit,
                    sdkId < 0 ? NoSdkId : sdkId);
            }
            catch (Exception ex)
            {
                Debug.LogError("[RO] 预算超限上报失败: " + Describe("telemetryBudgetExceeded", ex));
            }
        }

        /// <inheritdoc />
        public bool SessionEnd(int totalInitMs, int sdkCount, int deferredCount)
        {
            if (!installed)
            {
                return false;
            }

            AndroidJavaClass cls = GetBridgeClass();
            if (cls == null)
            {
                return false;
            }

            try
            {
                return cls.CallStatic<bool>(
                    RoNativeNames.TelemetrySessionEnd,
                    totalInitMs,
                    sdkCount,
                    deferredCount);
            }
            catch (Exception ex)
            {
                Debug.LogError("[RO] 会话结束上报失败: " + Describe("telemetrySessionEnd", ex));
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

            AndroidJavaClass cls = GetBridgeClass();
            if (cls == null)
            {
                return;
            }

            try
            {
                cls.CallStatic(RoNativeNames.TelemetryFlush);
            }
            catch (Exception ex)
            {
                Debug.LogError("[RO] 冲队列失败: " + Describe("telemetryFlush", ex));
            }
        }

        /// <summary>把 <c>bool?</c> 转成 JNI 能传的三态整数。</summary>
        private static int ToColdStart(bool? value)
        {
            if (!value.HasValue)
            {
                return ColdStartUnknown;
            }

            return value.Value ? 1 : 0;
        }

        /// <summary>
        /// 把 <c>sdk_id → 版本号</c> 对照拆成两个平行数组（JNI 只能传基本类型数组）。
        /// </summary>
        /// <remarks>
        /// 拆开是 **一次性** 的（装上遥测时做一次），**不在热路径上**。
        /// </remarks>
        private static void SplitSdkVersions(
            System.Collections.Generic.IDictionary<int, string> source,
            out int[] sdkIds,
            out string[] versions)
        {
            if (source == null || source.Count == 0)
            {
                sdkIds = new int[0];
                versions = new string[0];
                return;
            }

            sdkIds = new int[source.Count];
            versions = new string[source.Count];
            int index = 0;
            foreach (KeyValuePair<int, string> pair in source)
            {
                sdkIds[index] = pair.Key;
                versions[index] = pair.Value ?? string.Empty;
                index++;
            }
        }

        /// <summary>惰性创建 `AndroidJavaClass`（失败只记一次，不反复抛）。</summary>
        private AndroidJavaClass GetBridgeClass()
        {
            if (bridgeClass != null)
            {
                return bridgeClass;
            }

            if (unavailable)
            {
                return null;
            }

            try
            {
                bridgeClass = new AndroidJavaClass(BridgeClassName);
            }
            catch (Exception ex)
            {
                unavailable = true;
                Debug.LogError("[RO] 找不到原生桥接类 " + BridgeClassName + ": " + Describe("class", ex));
                return null;
            }

            return bridgeClass;
        }

        /// <summary>把异常压成一行可读文本（不抛、不泄漏栈）。</summary>
        private static string Describe(string op, Exception ex)
        {
            return op + ": " + ex.GetType().Name + ": " + ex.Message;
        }
    }
}

#endif
