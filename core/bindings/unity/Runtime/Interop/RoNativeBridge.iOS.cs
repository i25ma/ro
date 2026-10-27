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
}

#endif
