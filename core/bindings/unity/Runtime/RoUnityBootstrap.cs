// =============================================================================
// RO Unity 绑定 —— 生命周期挂载
//
// ## 用了哪些 `RuntimeInitializeOnLoadMethod`
//
// | 加载时机 | 用途 | 为什么 |
// |---|---|---|
// | `SubsystemRegistration` | 重置静态状态 | 「Enter Play Mode Options / 禁用域重载」时，静态字段 **不会** 被清空——不重置就会出现上一个播放会话残留的实例 |
// | `AfterSceneLoad` | 创建运行时宿主 | 首个场景加载完之后才有可靠的 `MonoBehaviour` 生命周期 |
//
// ## 为什么 **不用** `BeforeSplashScreen`
//
// `BeforeSplashScreen` 在闪屏 **之前** 触发。它有两个问题：
//
// 1. **计划读不到**：`plan.bin` 在 Android 上必须走 `UnityWebRequest`（异步），
//    在闪屏之前根本来不及；
// 2. **伤冷启动**：RO 的预算就是「冷启动增量 ≤8ms」，
//    在闪屏前抢时间做初始化，等于把成本挪到最敏感的路径上。
//
// 因此本包 **不** 使用 `BeforeSplashScreen`。这不是遗漏，是取舍。
//
// ## 为什么 **不用** `AfterAssembliesLoaded`
//
// 那时还没有场景，也没有 `MonoBehaviour` 可以挂载，没有可做的事。
// =============================================================================

using UnityEngine;

namespace RoUnity.Runtime
{
    /// <summary>
    /// RO 的 Unity 生命周期挂载点。
    /// </summary>
    public static class RoUnityBootstrap
    {
        /// <summary>
        /// 重置静态状态（进入播放模式时）。
        /// </summary>
        /// <remarks>
        /// 「禁用域重载」（Domain Reload = false）时，静态字段在两次播放之间 **不会** 被清空。
        /// 不重置的话，第二次进入播放模式会拿到上一个会话残留的 <c>Instance</c>，
        /// 于是宿主不会被重新创建——表现为「改了代码但行为没变」，极难排查。
        /// </remarks>
        [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.SubsystemRegistration)]
        private static void OnSubsystemRegistration()
        {
            RoUnityRuntime.ResetStatics();
        }

        /// <summary>
        /// 首个场景加载完之后创建运行时宿主。
        /// </summary>
        [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.AfterSceneLoad)]
        private static void OnAfterSceneLoad()
        {
            RoUnityRuntime.CreateIfNeeded();
        }
    }
}
