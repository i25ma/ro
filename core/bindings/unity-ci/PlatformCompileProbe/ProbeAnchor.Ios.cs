// =============================================================================
// RO Unity 绑定 —— **平台桥接编译探针**的编译锚点（iOS 那一半）
//
// ## 它解决什么
//
// 「探针编过了」这句话本身 **不能** 证明「它编的是桥接那一层」。
// MSBuild 的 glob 匹配到 0 个文件时 **不报错**，工程照样「编译成功」——
// 那正是 **假绿**。
//
// 所以本文件 **直接引用** 只存在于 iOS 桥接文件里的那个类型：
//
//   * 桥接文件 **被编进来了** → 类型解析成功 → 编译通过；
//   * 桥接文件 **没被编进来** → **CS0246** → 编译失败 → 门禁报红。
//
// ⚠️ 那个类型是 `internal` —— 但 **同一个程序集内部** 是可见的，
// 而探针把 `Runtime/Core` 与 `Runtime/Interop` 编进 **同一个** 程序集 ✓
// =============================================================================

namespace RoUnity.IosBridge.CompileProbe
{
    /// <summary>编译锚点（**不实例化**，只让编译器解析那个类型）。</summary>
    internal sealed class ProbeAnchor
    {
#pragma warning disable CS0169
        /// <summary>
        /// 只存在于 `Runtime/Interop/RoNativeBridge.iOS.cs` 的那个类型。
        /// 字段 **故意不用** —— 它只负责把那个类型拖进编译器的解析范围。
        /// </summary>
        private RoUnity.Interop.IosTelemetryForwarder forwarder;
#pragma warning restore CS0169
    }
}
