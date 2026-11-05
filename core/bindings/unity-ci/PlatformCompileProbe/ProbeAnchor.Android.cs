// =============================================================================
// RO Unity 绑定 —— **平台桥接编译探针**的编译锚点（Android 那一半）
//
// 与 iOS 那一半 **同构**（理由见 `ProbeAnchor.Ios.cs` 的文件头）：
// 直接引用只存在于 Android 桥接文件里的那个类型，
// 于是「桥接文件没被编进来」→ **CS0246** → 门禁报红，杜绝假绿。
// =============================================================================

namespace RoUnity.AndroidBridge.CompileProbe
{
    /// <summary>编译锚点（**不实例化**，只让编译器解析那个类型）。</summary>
    internal sealed class ProbeAnchor
    {
#pragma warning disable CS0169
        /// <summary>
        /// 只存在于 `Runtime/Interop/RoNativeBridge.Android.cs` 的那个类型。
        /// 字段 **故意不用** —— 它只负责把那个类型拖进编译器的解析范围。
        /// </summary>
        private RoUnity.Interop.AndroidTelemetryForwarder forwarder;
#pragma warning restore CS0169
    }
}
