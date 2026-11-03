// =============================================================================
// RO Unity 绑定 —— iOS 原生方法名表
//
// ## 为什么单独一张表
//
// 与 Android 同理：`[DllImport("__Internal", EntryPoint = "...")]` 的
// `EntryPoint` 写错，编译期 **不会报错**，只会在真机上抛
// `EntryPointNotFoundException`——而且往往是在游戏启动的关键路径上。
//
// 因此本表是 **唯一的名字真源**：C# 的调用点引用本表的常量，
// `tools/check_unity_conformance.py` 会把本表与
// `Plugins/iOS/RoUnityBridge.mm` 的 `extern "C"` 符号 **逐个比对**。
//
// ⚠️ 命名约定：iOS 侧的 C 符号一律带 `ro_unity_` 前缀——
//    C 符号是 **全局命名空间**（没有模块隔离），不加前缀迟早与别的库撞名。
// =============================================================================

#if UNITY_IOS && !UNITY_EDITOR

namespace RoUnity.Interop
{
    /// <summary>
    /// iOS 原生桥接的方法名（与 `Plugins/iOS/RoUnityBridge.mm` 的 `extern "C"` 符号一一对应）。
    /// </summary>
    internal static class RoNativeNames
    {
        /// <summary>建立会话（解码 plan.bin）。</summary>
        internal const string CreateSession = "ro_unity_create_session";

        /// <summary>销毁会话。</summary>
        internal const string DestroySession = "ro_unity_destroy_session";

        /// <summary>调用 Core 求值。</summary>
        internal const string Evaluate = "ro_unity_evaluate";

        /// <summary>取条目数。</summary>
        internal const string EntryCount = "ro_unity_entry_count";

        /// <summary>取条目表。</summary>
        internal const string Entries = "ro_unity_entries";

        /// <summary>取 plan_id。</summary>
        internal const string PlanId = "ro_unity_plan_id";

        /// <summary>取同意模式。</summary>
        internal const string ConsentMode = "ro_unity_consent_mode";

        /// <summary>取同意等待超时（毫秒；0 = 不计时）。</summary>
        internal const string ConsentTimeoutMs = "ro_unity_consent_timeout";

        /// <summary>取 init 预算。</summary>
        internal const string InitBudgetMs = "ro_unity_init_budget_ms";

        /// <summary>取最近一次失败的原因。</summary>
        internal const string LastError = "ro_unity_last_error";
    }
}

#endif
