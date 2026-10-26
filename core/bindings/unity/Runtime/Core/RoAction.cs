// =============================================================================
// RO Unity 绑定 —— 动作与条目（`core-abi.md` §2 的 `RoAction` / `RoSdkEntry`）
//
// 两个结构都是 **值类型**：与 Kotlin data class / Swift struct 语义一致。
// 字段语义与 ABI 逐项对齐；物理内存布局不要求一致（`core-abi.md` §2 开头）。
// =============================================================================

namespace RoUnity.Core
{
    /// <summary>
    /// 一条编排动作（`core-abi.md` §2 的 `RoAction`）。
    /// </summary>
    public struct RoAction
    {
        /// <summary>动作：0=none 1=init_sdk 2=skip_sdk 3=report（Core 只产出 1 和 2）。</summary>
        public int Action;

        /// <summary>目标 SDK 编号。</summary>
        public int SdkId;

        /// <summary>原因码（`core-abi.md` §4.3）。</summary>
        public int Reason;

        /// <summary>是否为「请宿主初始化」。</summary>
        public bool IsInit
        {
            get { return Action == RoAbi.ActionInitSdk; }
        }

        /// <summary>是否为「决定不初始化」。</summary>
        public bool IsSkip
        {
            get { return Action == RoAbi.ActionSkipSdk; }
        }

        /// <summary>构造一条动作。</summary>
        public RoAction(int action, int sdkId, int reason)
        {
            Action = action;
            SdkId = sdkId;
            Reason = reason;
        }
    }

    /// <summary>
    /// 一条 SDK 编排条目在 **桥接层** 的投影。
    /// </summary>
    /// <remarks>
    /// ⚠️ 这不是 `core-abi.md` §2 的逻辑 `RoSdkEntry`——它少了
    /// `priority` / `condition_timeout_ms` / `on_condition_timeout` / `deps_mask` / `enabled`，
    /// 因为**这些字段只影响 Core 的判定，宿主执行时用不到**。
    /// 宿主真正需要的是「这个 SDK 归谁、要不要主线程、超时多少」——
    /// 也就是下面这 6 个字段。
    /// </remarks>
    public struct RoPlanEntry
    {
        /// <summary>`sdk_id`（∈ [0,31]）。</summary>
        public int SdkId;

        /// <summary>`adapter_id`（∈ [0,31]），决定用哪个适配器。</summary>
        public int AdapterId;

        /// <summary>触发器：0=consent 1=firstFrame 2=idle 3=manual。</summary>
        public int Trigger;

        /// <summary>状态条件位图：bit0=consent，bit1=login。</summary>
        public int RequiresMask;

        /// <summary>是否必须在主线程初始化（0/1）。</summary>
        public int OnMainThread;

        /// <summary>单次 init 的超时预算（毫秒）。</summary>
        public int TimeoutMs;

        /// <summary>是否要求已同意。</summary>
        public bool RequiresConsent
        {
            get { return (RequiresMask & RoAbi.RequiresConsentBit) != 0; }
        }

        /// <summary>是否要求已登录。</summary>
        public bool RequiresLogin
        {
            get { return (RequiresMask & RoAbi.RequiresLoginBit) != 0; }
        }

        /// <summary>是否必须落在主线程初始化。</summary>
        public bool IsMainThread
        {
            get { return OnMainThread != 0; }
        }

        /// <summary>构造一条条目投影。</summary>
        public RoPlanEntry(int sdkId, int adapterId, int trigger, int requiresMask, int onMainThread, int timeoutMs)
        {
            SdkId = sdkId;
            AdapterId = adapterId;
            Trigger = trigger;
            RequiresMask = requiresMask;
            OnMainThread = onMainThread;
            TimeoutMs = timeoutMs;
        }
    }
}
