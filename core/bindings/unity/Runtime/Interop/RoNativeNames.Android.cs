// =============================================================================
// RO Unity 绑定 —— Android 原生方法名表
//
// ## 为什么单独一张表
//
// C# 侧调用 Android 原生代码有两条路：
//   * `AndroidJavaClass.CallStatic<T>("名字", ...)` —— 名字是 **字符串**，写错了
//     只会在真机上抛 `AndroidJavaException`，编译期与 CI 全都发现不了；
//   * JNI 直调 —— 需要 C 符号，Unity 侧不适用。
//
// 因此本表是 **唯一的名字真源**：C# 的调用点引用本表的常量，
// `tools/check_unity_conformance.py` 会把本表与
// `Plugins/Android/RoUnityBridge.java` 的方法签名 **逐个比对**。
//
// ⚠️ 改名字 = 改 ABI。改名必须同时改三处：C# 本表、Java 文件、checker 的期望。
// =============================================================================

#if UNITY_ANDROID && !UNITY_EDITOR

namespace RoUnity.Interop
{
    /// <summary>
    /// Android 原生桥接的方法名（与 `Plugins/Android/RoUnityBridge.java` 一一对应）。
    /// </summary>
    internal static class RoNativeNames
    {
        /// <summary>建立会话（解码 plan.bin）。</summary>
        internal const string CreateSession = "createSession";

        /// <summary>销毁会话。</summary>
        internal const string DestroySession = "destroySession";

        /// <summary>调用 Core 求值。</summary>
        internal const string Evaluate = "evaluate";

        /// <summary>取条目数。</summary>
        internal const string EntryCount = "entryCount";

        /// <summary>取条目表。</summary>
        internal const string Entries = "entries";

        /// <summary>取 plan_id。</summary>
        internal const string PlanId = "planId";

        /// <summary>取同意模式。</summary>
        internal const string ConsentMode = "consentMode";

        /// <summary>取 init 预算。</summary>
        internal const string InitBudgetMs = "initBudgetMs";

        /// <summary>取最近一次失败的原因。</summary>
        internal const string LastError = "lastError";
    }
}

#endif
