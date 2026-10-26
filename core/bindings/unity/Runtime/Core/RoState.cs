// =============================================================================
// RO Unity 绑定 —— 运行期状态（`core-abi.md` §2 的 `RoState`）
//
// ⚠️ **状态由宿主持有，Core 不持有、不修改**（`core-abi.md` §5.0 / §5.2）。
// C# 侧的 `RoOrchestrator` 就是这个「宿主」——它持有状态、
// 每次调用 Core **之前**置 trigger 位、每次收到动作**之后**更新掩码。
//
// 位数：`sdk_id ∈ [0,31]`，两个掩码各需 32 位即可；ABI 用 64 位是给未来扩展留空间，
// **实现必须忽略高位**（`core-abi.md` §5.5）。
// =============================================================================

namespace RoUnity.Core
{
    /// <summary>
    /// RO 的运行期状态（`core-abi.md` §2 的 `RoState`）。
    /// </summary>
    /// <remarks>
    /// 这是 **struct**（值语义）：Core 拿到的是一份拷贝，
    /// 因此 Core **不可能**篡改宿主的状态——不需要额外的防御性拷贝。
    /// </remarks>
    public struct RoState
    {
        /// <summary>同意状态：0=unknown 1=granted 2=denied。</summary>
        public int ConsentState;

        /// <summary>登录状态：0=unknown 1=logged_in 2=logged_out。</summary>
        public int LoginState;

        /// <summary>已执行过的 `sdk_id` 位图（幂等去重）。</summary>
        public ulong ExecutedMask;

        /// <summary>已被跳过的 `sdk_id` 位图（跨事件的「连带跳过」语义）。</summary>
        public ulong SkippedMask;

        /// <summary>已到达的 trigger 位图：bit0=consent bit1=firstFrame bit2=idle bit3=manual。</summary>
        public int TriggeredMask;

        /// <summary>初始状态：同意未知 / 登录未知 / 三个掩码全 0。</summary>
        public static RoState CreateInitial()
        {
            RoState state = new RoState();
            state.ConsentState = RoAbi.ConsentStateUnknown;
            state.LoginState = RoAbi.LoginStateUnknown;
            state.ExecutedMask = 0UL;
            state.SkippedMask = 0UL;
            state.TriggeredMask = 0;
            return state;
        }

        /// <summary>该 `sdk_id` 是否已执行。</summary>
        public bool IsExecuted(int sdkId)
        {
            return (ExecutedMask & RoAbi.MaskBit(sdkId)) != 0UL;
        }

        /// <summary>该 `sdk_id` 是否已被跳过。</summary>
        public bool IsSkipped(int sdkId)
        {
            return (SkippedMask & RoAbi.MaskBit(sdkId)) != 0UL;
        }

        /// <summary>该 trigger 是否已到达（闩锁语义，`core-abi.md` §5.0）。</summary>
        public bool IsTriggered(int trigger)
        {
            return (TriggeredMask & RoAbi.TriggerBit(trigger)) != 0;
        }

        /// <summary>置入一个已到达的 trigger（宿主职责，`core-abi.md` §5.2）。</summary>
        public void LatchTrigger(int trigger)
        {
            TriggeredMask |= RoAbi.TriggerBit(trigger);
        }

        /// <summary>标记某个 `sdk_id` 已执行。</summary>
        public void MarkExecuted(int sdkId)
        {
            ExecutedMask |= RoAbi.MaskBit(sdkId);
        }

        /// <summary>标记某个 `sdk_id` 已被跳过。</summary>
        public void MarkSkipped(int sdkId)
        {
            SkippedMask |= RoAbi.MaskBit(sdkId);
        }

        /// <summary>
        /// 清空整个 `skipped_mask` —— **门闩回升**（`core-abi.md` §5.2.1）。
        /// </summary>
        /// <remarks>
        /// 只在「同意状态从「不可初始化」迁移到 `granted`」时调用一次。
        /// 清空整个掩码与「精确清除同意相关的位」等价，但不会漏
        /// （掩码里只可能有 reason 1/2 的直接跳过与 reason 7 的连带跳过，两者都应失效）。
        /// </remarks>
        public void ClearSkippedMask()
        {
            SkippedMask = 0UL;
        }
    }
}
