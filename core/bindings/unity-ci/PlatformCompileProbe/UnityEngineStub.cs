// =============================================================================
// RO Unity 绑定 —— **平台桥接编译探针**的 `UnityEngine` 桩
//
// ## 它是什么
//
// 一个 **最小** 的 `UnityEngine` 替身，只提供本仓 **真正用到** 的那几个成员：
//
//   * `UnityEngine.Debug.LogError / LogWarning / Log`
//   * `UnityEngine.AndroidJavaClass`（Android 桥接那一半才用）
//
// ## 它 **不是** Unity
//
// UnityEngine 的真身来自 Unity 的托管程序集（`UnityEngine.CoreModule` 等）。
// 这里只是为了让「**平台桥接层至少能编过**」这件事在 **没有 Unity 的机器上**
// 可验证 —— 见 `scripts/check-unity-platform-compile.sh`。
//
// ## ⚠️ 两条边界（**别把它当编译器**）
//
// 1. **它比真身松**：桩上有、Unity 上没有的成员，Unity 里会编不过；
//    桩上与 Unity 签名不一致的成员，这里可能编得过。
//    → 所以它 **只能** 挡住「语法错误 / 类型不存在的粗错」，
//    **挡不住** 「Unity API 用错了」这一类。
// 2. **它只编平台桥接那一层**：`Runtime/Core`（纯程序集）本来就编得过，
//    真正需要这份探针的是 `Runtime/Interop/RoNativeBridge.{iOS,Android}.cs`
//    —— 那两个文件被 `#if UNITY_IOS/UNITY_ANDROID && !UNITY_EDITOR` 排除在
//    **编辑器构建**之外，而本仓的 Unity CI **不构建** Android / iOS 播放器
//    → 它们在 CI 里 **一次都没被编译过**。
//
// ## 多给一个成员就多一份风险
//
// 桩的成员 **只覆盖真正用到的那几个** —— 多写一个「也许以后用得上」的成员，
// 就是在给探针引入一份与真身不一致的可能。
// =============================================================================

namespace UnityEngine
{
    /// <summary>`UnityEngine.Debug` 的桩。</summary>
    public static class Debug
    {
        /// <summary>桩：什么也不做。</summary>
        public static void LogError(object message)
        {
            // 桩：故意留空（真身会写进 Unity 的日志）。
        }

        /// <summary>桩：什么也不做。</summary>
        public static void LogWarning(object message)
        {
            // 桩：故意留空（真身会写进 Unity 的日志）。
        }

        /// <summary>桩：什么也不做。</summary>
        public static void Log(object message)
        {
            // 桩：故意留空（真身会写进 Unity 的日志）。
        }
    }

    /// <summary>`UnityEngine.AndroidJavaClass` 的桩（Android 桥接那一半）。</summary>
    public class AndroidJavaClass
    {
        /// <summary>桩：构造什么也不做。</summary>
        public AndroidJavaClass(string className)
        {
            // 桩：故意留空（真身会解析并绑定那个 Java 类）。
        }

        /// <summary>桩：返回默认值。</summary>
        public T CallStatic<T>(string methodName, params object[] args)
        {
            // 桩：故意留空（真身会走 JNI）。
            return default(T);
        }

        /// <summary>桩：什么也不做。</summary>
        public void CallStatic(string methodName, params object[] args)
        {
            // 桩：故意留空（真身会走 JNI）。
        }

        /// <summary>桩：返回默认值。</summary>
        public T Call<T>(string methodName, params object[] args)
        {
            // 桩：故意留空（真身会走 JNI）。
            return default(T);
        }
    }
}
