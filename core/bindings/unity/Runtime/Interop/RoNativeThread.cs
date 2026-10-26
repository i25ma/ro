// =============================================================================
// RO Unity 绑定 —— 原生调用的线程准备
//
// ## 为什么需要它
//
// Android 上，从 **非 Unity 主线程** 做 JNI 调用前，必须先把该线程挂到 JVM 上：
//
//     AndroidJNI.AttachCurrentThread();
//
// Unity 只会自动挂载 **它自己创建的线程**（含主线程）。
// 空闲检测跑在我们自己创建的线程上——不挂载就直接调 JNI，会在真机上
// 抛 `JNI DETECTED ERROR IN APPLICATION`，且表现为 **随机崩溃**，极难定位。
//
// ## 生命周期
//
// 挂载在 **线程启动时** 一次，卸载在 **线程退出时** 一次。
// 中途不反复挂载/卸载（那既慢又容易出问题）。
// =============================================================================

using System;
using UnityEngine;

namespace RoUnity.Interop
{
    /// <summary>
    /// 原生调用前的线程准备（Android 需要把线程挂到 JVM 上）。
    /// </summary>
    internal static class RoNativeThread
    {
        /// <summary>当前线程是否已经挂载过（每个线程一份）。</summary>
        [ThreadStatic]
        private static bool attached;

        /// <summary>
        /// 确保当前线程可以安全地做 JNI 调用。**在任何原生调用之前调用一次**。
        /// </summary>
        internal static void EnsureAttached()
        {
            if (attached)
            {
                return;
            }

#if UNITY_ANDROID && !UNITY_EDITOR
            try
            {
                AndroidJNI.AttachCurrentThread();
                attached = true;
            }
            catch (Exception)
            {
                // 挂载失败 → 后续 JNI 调用会失败，但 **不能让游戏崩在这里**。
                attached = false;
            }
#else
            // 其它平台无需处理（iOS 的 P/Invoke 没有 JVM 概念）。
            attached = true;
#endif
        }

        /// <summary>
        /// 卸载当前线程（线程退出前调用一次）。
        /// </summary>
        internal static void Detach()
        {
            if (!attached)
            {
                return;
            }

#if UNITY_ANDROID && !UNITY_EDITOR
            try
            {
                AndroidJNI.DetachCurrentThread();
            }
            catch (Exception)
            {
                // 同上：卸载失败不影响游戏，但也不能抛。
            }
#endif
            attached = false;
        }
    }
}
