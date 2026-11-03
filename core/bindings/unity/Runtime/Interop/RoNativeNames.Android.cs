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

        /// <summary>取同意等待超时（毫秒；0 = 不计时）。</summary>
        internal const string ConsentTimeoutMs = "consentTimeoutMs";

        /// <summary>取 init 预算。</summary>
        internal const string InitBudgetMs = "initBudgetMs";

        /// <summary>取最近一次失败的原因。</summary>
        internal const string LastError = "lastError";

        // ── 遥测转发（T1.5 欠账② · 走原生桥）────────────────────────────────
        //
        // 这批名字对应 Kotlin 的 `com.ro.core.host.RoUnityTelemetry` 门面
        // （**规范格式事件在原生侧产出**，C# 侧只转发编排事实）。
        //
        // 命名规则：`telemetry` 前缀 + 事件名 —— 与门面方法名一一对应
        // （`sessionStart` → `telemetrySessionStart`）。
        // `tools/check_unity_telemetry.py` 会把 **四层**（C# / Java / Kotlin / Swift）
        // 的方法名按这套规则对账。

        /// <summary>装上遥测（宿主显式开启）。</summary>
        internal const string TelemetryInstall = "telemetryInstall";

        /// <summary>卸下遥测。</summary>
        internal const string TelemetryUninstall = "telemetryUninstall";

        /// <summary>遥测是否已装上。</summary>
        internal const string TelemetryInstalled = "telemetryInstalled";

        /// <summary>ro.session.start。</summary>
        internal const string TelemetrySessionStart = "telemetrySessionStart";

        /// <summary>ro.sdk.init.begin。</summary>
        internal const string TelemetrySdkInitBegin = "telemetrySdkInitBegin";

        /// <summary>ro.sdk.init.end。</summary>
        internal const string TelemetrySdkInitEnd = "telemetrySdkInitEnd";

        /// <summary>ro.sdk.init.skipped。</summary>
        internal const string TelemetrySdkInitSkipped = "telemetrySdkInitSkipped";

        /// <summary>ro.consent.state。</summary>
        internal const string TelemetryConsentState = "telemetryConsentState";

        /// <summary>ro.budget.exceeded。</summary>
        internal const string TelemetryBudgetExceeded = "telemetryBudgetExceeded";

        /// <summary>ro.session.end。</summary>
        internal const string TelemetrySessionEnd = "telemetrySessionEnd";

        /// <summary>冲一次队列。</summary>
        internal const string TelemetryFlush = "telemetryFlush";
    }
}

#endif
