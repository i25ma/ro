// =============================================================================
// RO Unity 绑定 —— 原生桥工厂
//
// 按编译目标挑实现：
//
// | 编译目标 | 实现 | 通道 |
// |---|---|---|
// | Android 播放器 | `AndroidNativeBridge` | JNI（`AndroidJavaClass`） |
// | iOS 播放器 | `IosNativeBridge` | P/Invoke（`__Internal`） |
// | 编辑器 / 其它 | `UnavailableNativeBridge` | 无（**永不崩溃**） |
//
// ⚠️ 编辑器里 **不** 走原生桥：编辑器没有 Android VM，也没有 iOS 运行时，
//    调用只会抛异常。编辑器用兜底实现——`plan.bin` 在编辑器里**不会**被装配，
//    宿主自动降级为「全部手动初始化」。
//
// 同一份 C# 在两个编辑器下都能编译（平台差异全在 `#if` 里）。
// =============================================================================

using RoUnity.Core;

namespace RoUnity.Interop
{
    /// <summary>
    /// 原生桥工厂。
    /// </summary>
    internal static class RoNativeBridgeFactory
    {
        /// <summary>
        /// 建一个与当前编译目标匹配的桥。
        /// </summary>
        /// <returns>永远不返回 <c>null</c>——没有原生库时返回兜底实现。</returns>
        internal static IRoCoreBridge Create()
        {
#if UNITY_ANDROID && !UNITY_EDITOR
            return new AndroidNativeBridge();
#elif UNITY_IOS && !UNITY_EDITOR
            return new IosNativeBridge();
#else
            return new UnavailableNativeBridge();
#endif
        }

        /// <summary>
        /// 建一个与当前编译目标匹配的 **遥测转发** 出口。
        /// </summary>
        /// <remarks>
        /// 与 <see cref="Create"/> **同一套平台选择**：
        /// <list type="bullet">
        /// <item>Android 播放器：JNI → Kotlin 的 `com.ro.core.host.RoUnityTelemetry` 门面；</item>
        /// <item>iOS 播放器：**当前不可用**（`ro_core_*` C ABI 是冻结的公开合同，见
        /// <see cref="IosTelemetryForwarder"/> 的说明）；</item>
        /// <item>编辑器 / 其它：空操作实现（**永不崩溃**）。</item>
        /// </list>
        /// </remarks>
        /// <returns>永远不返回 <c>null</c>——没有原生库时返回兜底实现。</returns>
        internal static IRoTelemetryForwarder CreateTelemetry()
        {
#if UNITY_ANDROID && !UNITY_EDITOR
            return new AndroidTelemetryForwarder();
#elif UNITY_IOS && !UNITY_EDITOR
            return new IosTelemetryForwarder();
#else
            return new UnavailableTelemetryForwarder();
#endif
        }
    }
}
