// =============================================================================
// RO Unity 绑定 —— 宿主级同意**业务态**（`spec/gate-semantics.md` §2.1）
//
// ## 为什么需要它（Core 的三值不够用）
// ------------------------------------------------
// Core 的 `state.consent_state` 只有 **三值**（unknown / granted / denied）——
// 因为 Core 只关心「能不能初始化」，不关心「为什么不能」。
// 但业务上有 **四态**（unknown / granted / denied / **revoked**），
// 而「revoked」与「denied」的差别 **只存在于宿主这一层**：
//
//   · **Core 侧两者同义**：都是 `denied(2)` → `ACTION_SKIP_SDK`，reason = 1；
//   · **遥测侧必须区分**：`ro.consent.state` 的 `state` 字段的值域是
//     `granted` / `denied` / `revoked` / `unknown`（`telemetry-spec.md` §3）
//     ——「用户撤回」和「用户拒绝」是 **两件不同的事**，归因上不能混；
//   · **宿主还得停用已初始化的 SDK**（§5.4）：拒绝时没什么可停的（本来就没初始化），
//     撤回时 **有** —— 这是「撤回」比「拒绝」严格的地方。
//
// → 所以这个枚举住在 **宿主层**，不在 Core 层。
//
// ## 它是那一处映射的 **唯一真源**
// ------------------------------
// §2.3 的映射（业务态 → Core 值 / 遥测字符串）**只在这里写一次**。
// 两端各写各的 → 迟早漂 → 「同一个业务态在 Android 上报 denied、在 iOS 上报 revoked」
// 这种差异 **没有任何机制会发现**。
//
// ## 与两端的对等物
// ----------------
// Kotlin：`core/kotlin/src/main/kotlin/com/ro/core/host/RoHostConsentState.kt`
// Swift ：`core/swift/Sources/RoCoreHost/RoHostConsentState.swift`
// 三者的 **四态、Core 值、遥测字符串** 逐条一致。
// =============================================================================

namespace RoUnity.Core
{
    /// <summary>
    /// 宿主级同意 **业务态**（`spec/gate-semantics.md` §2.1）。
    /// </summary>
    /// <remarks>
    /// ⚠️ **Core 的值域仍然是三值**（`RoAbi.ConsentStateCount = 3`）——
    /// 本枚举 **不是** Core 的值域，它是 **宿主层** 的概念。
    /// 写进 Core 的永远是 <see cref="CoreValue"/>，而
    /// <c>REVOKED.CoreValue == DENIED.CoreValue == 2</c>。
    /// </remarks>
    public enum RoHostConsentState
    {
        /// <summary>还没表态（**含超时** —— 超时是 unknown 的一种成因，§2.2）。</summary>
        Unknown = 0,

        /// <summary>用户明确同意。</summary>
        Granted = 1,

        /// <summary>用户明确拒绝。</summary>
        Denied = 2,

        /// <summary>
        /// **曾经同意，之后撤回**（§5.4）。
        ///
        /// Core 侧同 denied，但：遥测要记 `revoked`，且宿主要 **停用已初始化的 SDK**。
        /// </summary>
        Revoked = 3,
    }

    /// <summary>
    /// 业务态 → Core 值 / 遥测字符串的映射（§2.3 的 **唯一真源**）。
    /// </summary>
    public static class RoHostConsentStates
    {
        /// <summary>
        /// 写进 <c>state.consent_state</c> 的 **Core 值**。
        /// </summary>
        /// <remarks>
        /// ⚠️ **revoked ≡ denied(2)**（§2.3）—— Core 侧 **测不出** 两者的区别。
        /// </remarks>
        public static int CoreValue(RoHostConsentState state)
        {
            switch (state)
            {
                case RoHostConsentState.Granted:
                    return RoAbi.ConsentStateGranted;
                case RoHostConsentState.Denied:
                case RoHostConsentState.Revoked:
                    return RoAbi.ConsentStateDenied;
                default:
                    return RoAbi.ConsentStateUnknown;
            }
        }

        /// <summary>
        /// 遥测 <c>state</c> / <c>consent_state</c> 字段的 **字符串**
        /// （`telemetry-spec.md` §3 的值域）。
        /// </summary>
        public static string TelemetryName(RoHostConsentState state)
        {
            switch (state)
            {
                case RoHostConsentState.Granted:
                    return "granted";
                case RoHostConsentState.Denied:
                    return "denied";
                case RoHostConsentState.Revoked:
                    return "revoked";
                default:
                    return "unknown";
            }
        }

        /// <summary>
        /// 由 Core 值反推业务态。
        /// </summary>
        /// <remarks>
        /// ⚠️ <c>denied(2)</c> 只能反推成 **Denied** —— Core 侧 **测不出** revoked 与 denied
        /// 的区别（§7 的说明：「那是宿主的账」）。
        /// 要报 revoked，宿主必须 **显式** 调 <c>OnConsentRevoked</c>。
        /// </remarks>
        public static RoHostConsentState FromCoreValue(int value)
        {
            switch (value)
            {
                case RoAbi.ConsentStateGranted:
                    return RoHostConsentState.Granted;
                case RoAbi.ConsentStateDenied:
                    return RoHostConsentState.Denied;
                default:
                    return RoHostConsentState.Unknown;
            }
        }
    }
}
