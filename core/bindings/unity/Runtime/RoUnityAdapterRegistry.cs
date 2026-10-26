// =============================================================================
// RO Unity 绑定 —— 适配器注册表
//
// ## 为什么是「零反射」的
//
// `adapter-interface.md` §7 要求 **运行时零反射**：
//   * 反射会让「未使用的 SDK 是否真的不进包体」变得不可验证；
//   * 反射本身有类加载开销（会吃掉 RO 的冷启动预算）。
//
// 因此注册表就是一个 **显式列表**——客户在启动前把用到的适配器 `Register` 进来。
//
// ## 匹配规则
//
// 1. 先按 `(sdk_id, adapter_id)` **精确**匹配；
// 2. 找不到再按 `sdk_id` 单独匹配（容忍计划里的 `adapter_id` 与客户注册的不一致）。
//
// ⚠️ **适配器不得自行判断同意状态**（`adapter-interface.md` §5.1 红线）：
//    本注册表只做「找到适配器」这一件事。
// =============================================================================

using System.Collections.Generic;
using RoUnity.Core;

namespace RoUnity.Runtime
{
    /// <summary>
    /// 适配器注册表（零反射）。
    /// </summary>
    public sealed class RoUnityAdapterRegistry : IRoAdapterFactory
    {
        private readonly List<IRoAdapter> adapters = new List<IRoAdapter>();

        /// <summary>已注册的适配器数量。</summary>
        public int Count
        {
            get { return adapters.Count; }
        }

        /// <summary>
        /// 注册一个适配器。重复注册同一个 `(sdk_id, adapter_id)` 会 **替换** 旧的。
        /// </summary>
        public void Register(IRoAdapter adapter)
        {
            if (adapter == null)
            {
                return;
            }

            for (int i = 0; i < adapters.Count; i++)
            {
                if (adapters[i].SdkId == adapter.SdkId && adapters[i].AdapterId == adapter.AdapterId)
                {
                    adapters[i] = adapter;
                    return;
                }
            }

            adapters.Add(adapter);
        }

        /// <inheritdoc />
        public IRoAdapter Create(int sdkId, int adapterId)
        {
            // ① 精确匹配 `(sdk_id, adapter_id)`。
            for (int i = 0; i < adapters.Count; i++)
            {
                if (adapters[i].SdkId == sdkId && adapters[i].AdapterId == adapterId)
                {
                    return adapters[i];
                }
            }

            // ② 退化：只按 `sdk_id` 匹配（容忍 `adapter_id` 不一致）。
            for (int i = 0; i < adapters.Count; i++)
            {
                if (adapters[i].SdkId == sdkId)
                {
                    return adapters[i];
                }
            }

            // ③ 找不到 → 宿主上报 `adapter_not_found`，**不崩溃**。
            return null;
        }
    }
}
