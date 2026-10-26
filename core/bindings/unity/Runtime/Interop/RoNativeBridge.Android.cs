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
}

#endif
