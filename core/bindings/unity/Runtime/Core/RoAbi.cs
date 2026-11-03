// =============================================================================
// RO Unity 绑定 —— Core ABI 冻结常量
//
// 这是 `ro/spec/core-abi.md` §2 / §4 的 **C# 镜像**。
// 数值即 ABI：与 Kotlin（`com.ro.core.RoEnums`）、Swift（`RoCoreKit.RoEnums`）
// **逐值一致**，改任何一个数值都必须同时升 `core_abi_version` 并更新 golden vectors。
//
// ⚠️ **这里只放常量，不放判断。**
// 调度算法在 native 侧（Kotlin `RoCore` / Swift `RoCore`），
// C# 侧是**宿主执行层**（状态、闩锁、派发），不复制 Core 的判定逻辑。
//
// 语言级别：C# 7.3 兼容（Unity 2021.3 用 C# 8，2022.3 / 6000 用 C# 9；
// 统一降到 7.3 子集，保证三个 Unity 版本都能编译）。
// =============================================================================

namespace RoUnity.Core
{
    /// <summary>
    /// RO Core ABI 的冻结常量（`core-abi.md` §2 / §4）。
    /// </summary>
    public static class RoAbi
    {
        // ── 版本 ────────────────────────────────────────────────────────────

        /// <summary>Core 逻辑契约版本（`core-abi.md` §2 备注）。</summary>
        public const int CoreAbiVersion = 3;

        /// <summary>`plan.bin` 物理格式版本（`plan-layout.md` §1）。</summary>
        public const int PlanFormatVersion = 1;

        /// <summary>`plan.bin` 头部长度（字节，`plan-layout.md` §2）。</summary>
        public const int PlanHeaderSize = 96;

        /// <summary>entries 条数上限（`sdk_id` 位掩码宽度）。</summary>
        public const int MaxEntries = 32;

        /// <summary>`sdk_id` 取值上限。</summary>
        public const int MaxSdkId = 31;

        /// <summary>`adapter_id` 取值上限（`adapter-interface.md` §2）。</summary>
        public const int MaxAdapterId = 31;

        /// <summary>
        /// 桥接层每条 entry 传输的 int 个数：
        /// `sdk_id` / `adapter_id` / `trigger` / `requires_mask` / `on_main_thread` / `timeout_ms`。
        /// </summary>
        public const int EntryRecordInts = 6;

        // ── 事件（core-abi.md §4.1）──────────────────────────────────────────

        /// <summary>同意状态变化。</summary>
        public const int EventConsentChanged = 0;

        /// <summary>首帧渲染完成。</summary>
        public const int EventFirstFrame = 1;

        /// <summary>主机空闲。</summary>
        public const int EventIdle = 2;

        /// <summary>业务手动触发。</summary>
        public const int EventManual = 3;

        /// <summary>登录态变化。</summary>
        public const int EventLoginChanged = 4;

        /// <summary>事件总数（校验用）。</summary>
        public const int EventCount = 5;

        // ── 动作（core-abi.md §4.2）──────────────────────────────────────────

        /// <summary>无动作。</summary>
        public const int ActionNone = 0;

        /// <summary>请宿主初始化该 SDK。</summary>
        public const int ActionInitSdk = 1;

        /// <summary>决定不初始化该 SDK。</summary>
        public const int ActionSkipSdk = 2;

        /// <summary>上报一条编排元数据（**Core 不产出**，`core-abi.md` §5.4）。</summary>
        public const int ActionReport = 3;

        // ── 原因码（core-abi.md §4.3）────────────────────────────────────────

        /// <summary>无具体原因。</summary>
        public const int ReasonNone = 0;

        /// <summary>用户明确拒绝同意。</summary>
        public const int ReasonConsentDenied = 1;

        /// <summary>同意状态未知或超时（安全默认按拒绝处理）。</summary>
        public const int ReasonConsentUnknown = 2;

        /// <summary>等待登录态（**宿主产出**，Core 不产出）。</summary>
        public const int ReasonLoginPending = 3;

        /// <summary>预算耗尽（**宿主产出**）。</summary>
        public const int ReasonBudget = 4;

        /// <summary>该 SDK 已被熔断（**宿主产出**）。</summary>
        public const int ReasonCircuitOpen = 5;

        /// <summary>该 SDK 已被禁用。</summary>
        public const int ReasonDisabled = 6;

        /// <summary>被依赖方被跳过 → 连带跳过。</summary>
        public const int ReasonDependBlocked = 7;

        /// <summary>触发类原因码的基址（`REASON_TRIGGER_CONSENT` = 8）。</summary>
        public const int ReasonTriggerBase = 8;

        /// <summary>因 `trigger: consent` 触发。</summary>
        public const int ReasonTriggerConsent = 8;

        /// <summary>因 `trigger: firstFrame` 触发。</summary>
        public const int ReasonTriggerFirstFrame = 9;

        /// <summary>因 `trigger: idle` 触发。</summary>
        public const int ReasonTriggerIdle = 10;

        /// <summary>因 `trigger: manual` 触发。</summary>
        public const int ReasonTriggerManual = 11;

        /// <summary>原因码总数（校验用）。</summary>
        public const int ReasonCount = 12;

        // ── 触发器（core-abi.md §5.0 的位序定义）─────────────────────────────

        /// <summary>同意。</summary>
        public const int TriggerConsent = 0;

        /// <summary>首帧。</summary>
        public const int TriggerFirstFrame = 1;

        /// <summary>空闲。</summary>
        public const int TriggerIdle = 2;

        /// <summary>手动。</summary>
        public const int TriggerManual = 3;

        /// <summary>触发器总数（校验用）。</summary>
        public const int TriggerCount = 4;

        // ── 同意模式（core-abi.md §4.4）──────────────────────────────────────

        /// <summary>iOS ATT。</summary>
        public const int ConsentModeAtt = 0;

        /// <summary>Android CMP / UMP。</summary>
        public const int ConsentModeCmp = 1;

        /// <summary>手动。</summary>
        public const int ConsentModeManual = 2;

        /// <summary>同意模式总数（校验用）。</summary>
        public const int ConsentModeCount = 3;

        // ── 条件超时策略（core-abi.md §4.5）──────────────────────────────────

        /// <summary>跳过（保持 pending）。</summary>
        public const int ConditionTimeoutSkip = 0;

        /// <summary>超时也初始化（`requires` 含 `consent` 时禁止使用）。</summary>
        public const int ConditionTimeoutInitAnyway = 1;

        // ── 同意状态（core-abi.md §2 的 `RoState.consent_state`）──────────────

        /// <summary>未知（安全默认按拒绝处理）。</summary>
        public const int ConsentStateUnknown = 0;

        /// <summary>已同意。</summary>
        public const int ConsentStateGranted = 1;

        /// <summary>已拒绝 / 已撤销（Core 侧同义，`gate-semantics.md` §2.3）。</summary>
        public const int ConsentStateDenied = 2;

        /// <summary>同意状态总数（校验用）。</summary>
        public const int ConsentStateCount = 3;

        // ── 登录状态（core-abi.md §2 的 `RoState.login_state`）────────────────

        /// <summary>未知（还在等）。</summary>
        public const int LoginStateUnknown = 0;

        /// <summary>已登录。</summary>
        public const int LoginStateLoggedIn = 1;

        /// <summary>已登出（宿主给出的「等不到了」信号）。</summary>
        public const int LoginStateLoggedOut = 2;

        /// <summary>登录状态总数（校验用）。</summary>
        public const int LoginStateCount = 3;

        // ── `requires_mask` 的位（`plan-layout.md` §3.2）──────────────────────

        /// <summary>`requires_mask` 的 bit0：要求已同意。</summary>
        public const int RequiresConsentBit = 0x1;

        /// <summary>`requires_mask` 的 bit1：要求已登录。</summary>
        public const int RequiresLoginBit = 0x2;

        /// <summary>`requires_mask` 的合法位掩码。</summary>
        public const int RequiresMaskAllowed = 0x3;

        // ── 位运算helpers ────────────────────────────────────────────────────

        /// <summary>某个 trigger 在 `triggered_mask` 里的位。</summary>
        public static int TriggerBit(int trigger)
        {
            return 1 << trigger;
        }

        /// <summary>某个 `sdk_id` 在 `executed_mask` / `skipped_mask` 里的位。</summary>
        public static ulong MaskBit(int sdkId)
        {
            return 1UL << sdkId;
        }

        /// <summary>由 trigger 取对应的触发原因码（`8 + trigger`）。</summary>
        public static int TriggerReason(int trigger)
        {
            return ReasonTriggerBase + trigger;
        }

        /// <summary>trigger 是否是合法取值。</summary>
        public static bool IsValidTrigger(int trigger)
        {
            return trigger >= 0 && trigger < TriggerCount;
        }

        /// <summary>事件是否是合法取值。</summary>
        public static bool IsValidEvent(int eventId)
        {
            return eventId >= 0 && eventId < EventCount;
        }
    }
}
