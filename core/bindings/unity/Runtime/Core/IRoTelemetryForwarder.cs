// =============================================================================
// RO Unity 绑定 —— 遥测 **转发** 出口（纯 C#，无 UnityEngine 依赖）
//
// ## 它是什么
//
// 「把 **编排事实** 交给原生侧」的通道。
//
// **它不是**规范格式事件的出口——`session_id` / `seq` / `t_mono` / `t_wall` /
// `event_id` / `event_type` 这六个字段的 **唯一归属** 在遥测子系统
// （`telemetry-spec.md` §4.1 / §4.4），C# 侧 **拼不出** 一条规范格式事件。
//
// ## 它与 `IRoTelemetrySink` 的区别（**别搞混**）
//
// | | `IRoTelemetrySink` | 本接口 |
// |---|---|---|
// | 是什么 | **宿主出口**（把编排结果告诉宿主） | **转发出口**（把编排事实交给原生侧） |
// | 谁能拼出规范格式事件 | **不能**（签名里没有那六个字段） | **不能**（它也不拼）——但原生侧能 |
// | 事件最终形态 | 由宿主自己决定 | 由原生遥测子系统按 `telemetry-spec.md` 产出 |
//
// > ⚠️ `IRoTelemetrySink` **一个方法都没有加**（主计划 T1.5 明确否决：
// > 「给 `IRoTelemetrySink` 加方法」是破坏性变更，且签名里仍然没有那些字段）。
// > 已接入的宿主 **完全不受影响**。
//
// ## 为什么不在 C# 侧重写一份规范格式实现
//
// 主计划 T1.5 明确否决：「两套实现必然漂移，而『逐事件携带者』这种合同一旦漂移
// **没人会发现**」。规范格式的事件 **只在原生侧**（Kotlin `TelemetryClient` /
// Swift `RoTelemetry`）产出——本接口只是把事实送过去。
//
// ## 关闭时 **零成本**
//
// 实现方在「没装上遥测」时 **必须** 让每个方法都是空操作
// （不分配、不序列化、不跨 JNI 边界）。
// =============================================================================

namespace RoUnity.Core
{
    /// <summary>
    /// 遥测 **转发** 出口：把编排事实交给原生侧的遥测子系统。
    /// </summary>
    /// <remarks>
    /// 实现方：
    /// <list type="bullet">
    /// <item>Android：`RoUnity.Interop.AndroidTelemetryForwarder`（JNI → Kotlin 门面）</item>
    /// <item>iOS：`RoUnity.Interop.IosTelemetryForwarder`（**当前不可用**，见该类的说明）</item>
    /// <item>编辑器 / 其它平台：`RoUnity.Interop.UnavailableTelemetryForwarder`（空操作）</item>
    /// </list>
    /// </remarks>
    public interface IRoTelemetryForwarder
    {
        /// <summary>原生侧的遥测链路是否可用（编辑器 / 当前平台未接通时为 <c>false</c>）。</summary>
        bool IsAvailable { get; }

        /// <summary>遥测是否已装上（宿主据此判断「遥测是否真的开着」）。</summary>
        bool IsInstalled { get; }

        /// <summary>
        /// 装上遥测（**宿主显式开启**）。
        /// </summary>
        /// <param name="options">宿主提供的配置（端点、会话上下文、SDK 版本表）。</param>
        /// <returns>是否装上成功。</returns>
        bool Install(RoTelemetryOptions options);

        /// <summary>卸下遥测（幂等）。</summary>
        void Uninstall();

        /// <summary>
        /// `ro.session.start`（遥测规范 §3.2.1）。
        /// </summary>
        /// <returns>是否真的产出了会话声明。</returns>
        bool SessionStart();

        /// <summary>
        /// `ro.sdk.init.begin`。
        /// </summary>
        /// <param name="sdkId">SDK 编号。</param>
        /// <param name="trigger">触发源（`core-abi.md` §5.0 的位序）。</param>
        /// <param name="priority">调度优先级（0–999）。</param>
        /// <param name="requiresConsent">该 SDK 是否声明了 <c>requires: [consent]</c>。</param>
        void SdkInitBegin(int sdkId, int trigger, int priority, bool requiresConsent);

        /// <summary>
        /// `ro.sdk.init.end`。
        /// </summary>
        /// <param name="sdkId">SDK 编号。</param>
        /// <param name="durationMs">耗时（毫秒）。</param>
        /// <param name="result"><c>ok</c> / <c>timeout</c> / <c>exception</c> / <c>native_crash</c>。</param>
        /// <param name="resultDetail">细节（可为空）。</param>
        void SdkInitEnd(int sdkId, int durationMs, string result, string resultDetail);

        /// <summary>
        /// `ro.sdk.init.skipped`。
        /// </summary>
        /// <param name="sdkId">SDK 编号。</param>
        /// <param name="reason">原因码（`core-abi.md` §4.3）。</param>
        /// <param name="consentState">当时的同意状态（0=unknown 1=granted 2=denied）。</param>
        /// <param name="businessState">
        /// 同意 **业务态**（<c>granted</c> / <c>denied</c> / <c>revoked</c> / <c>unknown</c>）；
        /// 空串 = 未提供 → 由原生侧按 <paramref name="consentState"/> 派生。
        /// </param>
        /// <remarks>
        /// ⚠️ **为什么要多这一个槽**：Core 的三值 **测不出** 「撤回」
        /// （`spec/gate-semantics.md` §2.3：revoked ≡ denied(2)），
        /// 而 skip 事件 **必须** 报得出 `consent_state=revoked`（不变量 G-7 的后半段）。
        /// → 宿主必须把业务态 **单独** 送过去。
        /// </remarks>
        void SdkInitSkipped(int sdkId, int reason, int consentState, string businessState);

        /// <summary>
        /// `ro.consent.state`。
        /// </summary>
        /// <param name="consentState">同意状态（0=unknown 1=granted 2=denied）。</param>
        /// <param name="consentSource">同意来源（0=att 1=cmp 2=manual）。</param>
        /// <param name="reason">原因（可为空）。</param>
        /// <param name="businessState">
        /// 同意 **业务态**（<c>granted</c> / <c>denied</c> / <c>revoked</c> / <c>unknown</c>）；
        /// 空串 = 未提供 → 由原生侧按 <paramref name="consentState"/> 派生。
        /// </param>
        /// <remarks>
        /// ⚠️ **为什么要多这一个槽**：Core 的三值 **测不出** 「撤回」
        /// （`spec/gate-semantics.md` §2.3：revoked ≡ denied(2)），
        /// 而 `ro.consent.state` 的 `state` 字段 **必须** 报得出 `revoked`（不变量 G-7）。
        /// → 宿主必须把业务态 **单独** 送过去。
        /// </remarks>
        void ConsentState(int consentState, int consentSource, string reason, string businessState);

        /// <summary>
        /// `ro.budget.exceeded`。
        /// </summary>
        /// <param name="budgetKind">预算种类（遥测规范 §3 的 <c>budget_kind</c>）。</param>
        /// <param name="actual">实际值。</param>
        /// <param name="limit">上限值。</param>
        /// <param name="sdkId">相关的 SDK 编号（没有则为 -1）。</param>
        void BudgetExceeded(string budgetKind, int actual, int limit, int sdkId);

        /// <summary>
        /// `ro.session.end`（遥测规范 §3.2.2 / §3.2.3）。
        /// </summary>
        /// <param name="totalInitMs">Σ 同会话全部 <c>ro.sdk.init.end.duration_ms</c>。</param>
        /// <param name="sdkCount"><c>result = ok</c> 的 SDK 个数。</param>
        /// <param name="deferredCount">从未被调度的 enabled SDK 个数。</param>
        /// <returns>是否真的产出了会话结束事件。</returns>
        /// <remarks>
        /// ⚠️ <c>partial</c> **不由调用方传**：它只能在「试发之后」才判得出来，
        /// 因此由 **原生侧** 的遥测子系统自己判（规范 §3.2.2 的顺序 ②）。
        /// </remarks>
        bool SessionEnd(int totalInitMs, int sdkCount, int deferredCount);

        /// <summary>
        /// 冲一次队列（**不**强制）。
        /// </summary>
        /// <remarks>
        /// P1 的「攒够 5 条」规则因此在每条事件之后都会被检查一次；
        /// 「10 秒」规则需要宿主 **周期** 调用本方法。
        /// </remarks>
        void Flush();
    }
}
