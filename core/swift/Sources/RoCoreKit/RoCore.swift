/// RO Core —— **纯函数调度器**（core-abi.md §3 / §5.1）。
///
/// ## 硬约束（core-abi.md §1）
///
/// | 约束 | 本实现的保证 |
/// |---|---|
/// | 纯函数 | 相同 `(plan, event, now_ms, state)` → 相同输出序列；内部不持有任何状态 |
/// | 零 I/O | 不读文件、不发网络、不打日志（整个 target 连 Foundation 都不 import） |
/// | 零线程 | 不起线程、不用调度器 |
/// | 零分配 | 输出写入调用方提供的 `inout [RoAction]`；无中间数组 / 字典 / 字符串 |
/// | 零时钟 | 不读系统时钟；`now_ms` 由调用方传入 |
/// | 不修改入参 | `state` / `plan` 只读（struct 值语义天然不可变） |
/// | 不崩溃 | 任何非法输入 → 空动作集 + `false`，**绝不 trap** |
/// | 幂等 | 相同 `executed_mask` 下不会重复产出同一 SDK 的 init |
///
/// > 这些约束由 `Tests/RoCoreTests/CorePurityScanTests.swift` **扫描本 target 的源码**强制，
/// > 不是靠代码评审保证的。
///
/// ## 调度算法
///
/// 严格实现 core-abi.md §5.1 的主算法，输出顺序 = `plan.entries` 的数组顺序（拓扑序），
/// Core **不重排**。逐步骤的对应关系见 `PARITY.md`。
///
/// ## 关于 `event` 与 `nowMs`
///
/// 两个入参 **不参与判定**：
///  - `event`：trigger 是闩锁条件，Core 只读 `state.triggeredMask`（core-abi.md §5.0）；
///  - `nowMs`：Core 不读时钟，条件超时由宿主计时后用 `login_state` 表达（core-abi.md §5.3）。
///
/// 保留它们是为了满足 ABI 的入口签名（core-abi.md §3）。
public enum RoCore {

    /// entries 的条数上限（`sdk_id` 位掩码宽度，core-abi.md §2 备注）。
    public static let maxEntries: UInt32 = 32

    /// `sdk_id` 的取值上限。
    public static let maxSdkId: UInt32 = 31

    // MARK: - 唯一入口

    /// **唯一入口**（core-abi.md §3）。
    ///
    /// - Parameters:
    ///   - plan: 计划；`nil` 视为非法输入。
    ///   - event: 事件（**不参与判定**，见类型注释）。
    ///   - nowMs: 当前时刻（毫秒，**不参与判定**，见类型注释）。
    ///   - state: 运行期状态（**只读**）。
    ///   - out: **调用方提供**的动作输出缓冲：函数会先清空它，再写入本次的动作序列。
    /// - Returns: `true` = 正常完成；`false` = 非法输入（此时 `out` 为空）。
    @discardableResult
    public static func onEvent(
        plan: RoPlan?,
        event: RoEvent,
        nowMs: UInt64,
        state: RoState,
        into out: inout [RoAction]
    ) -> Bool {
        // 清空调用方的缓冲（保留容量 → 不重新分配）。
        out.removeAll(keepingCapacity: true)

        // 非法输入 1：plan 为空。
        guard let plan = plan else { return false }

        // 非法输入 2：条目数超过位掩码宽度。**整体拒绝，绝不部分加载**（core-abi.md §3）。
        guard isLegal(plan) else { return false }

        evaluate(plan: plan, state: state, into: &out)
        return true
    }

    /// 计划是否合法。
    ///
    /// 判定口径与参考实现（`ro/tools/gen_core_vectors.py`）一致：
    /// `entry_count > 32` 或 `entries.count > 32` 即非法 —— **不要求二者相等**，
    /// 也 **不截断**：非法计划整体拒绝，绝不部分加载（core-abi.md §3）。
    ///
    /// > ⚠️ `entryCount` 取自 **文件里的 `plan.entry_count`**，
    /// > 不是 `entries.count`——`v017_illegal_entry_count` 靠的就是这个差别。
    public static func isLegal(_ plan: RoPlan) -> Bool {
        plan.entryCount <= maxEntries && plan.entries.count <= 32
    }

    // MARK: - 位运算helpers

    /// `sdk_id` 对应的掩码位。
    ///
    /// `sdk_id ∈ [0,31]` 是硬约束（core-abi.md §2）。越界值 **不 trap**：
    /// 返回 `0`（表示「这个 sdk_id 没有对应的位」），与 Kotlin 的 `1L shl sdkId`
    /// 在合法输入上完全一致，在越界输入上更保守。
    @inline(__always)
    public static func maskBit(_ sdkId: UInt32) -> UInt32 {
        sdkId < 32 ? (UInt32(1) << sdkId) : 0
    }

    /// `trigger` 对应的 `triggered_mask` 位。
    ///
    /// 位序与 `trigger` 枚举 **同序**（core-abi.md §5.0）：
    /// trigger 0/1/2/3 → bit0/bit1/bit2/bit3。
    ///
    /// 越界 trigger 返回 `0` → 永远判为「trigger 未到达」→ 保持 pending（不产出动作）。
    /// 这是与 Kotlin（`1 shl trigger`，Int 移位量取模 32）在 **非法输入** 上的差异，
    /// 合法输入（0...3）上完全一致。详见 `PARITY.md`。
    @inline(__always)
    public static func triggerBit(_ trigger: UInt32) -> UInt32 {
        trigger < 32 ? (UInt32(1) << trigger) : 0
    }

    // MARK: - 算法本体

    /// 调度算法本体（core-abi.md §5.1）。
    ///
    /// 与 Kotlin 的 `RoCore.evaluate` **逐步骤一一对应**；
    /// `PARITY.md` 里给出逐步骤的表达式对照表。
    private static func evaluate(plan: RoPlan, state: RoState, into out: inout [RoAction]) {
        // §5.1 首行：local_exec / local_skip 由 state 的两个掩码初始化。
        //
        // ⚠️ 掩码按 **32 位** 处理（core-abi.md §5.5「实现必须忽略高位」）。
        let executed = UInt32(truncatingIfNeeded: state.executedMask)
        let skipped = UInt32(truncatingIfNeeded: state.skippedMask)
        let triggered = state.triggeredMask
        var localExec = executed
        var localSkip = skipped

        // entries 的顺序 = 拓扑序，Core 不重排。
        let entries = plan.entries

        for entry in entries {
            let sdkId = entry.sdkId
            let bit = maskBit(sdkId)

            // (a) 被禁用 → 不产出动作（既不 init 也不 skip）
            if entry.enabled == 0 { continue }

            // (b) 幂等：已执行 → 不产出动作
            if (localExec | executed) & bit != 0 { continue }

            // (b2) 幂等：已跳过 → 不产出动作（不重复上报 skip）
            if (localSkip | skipped) & bit != 0 { continue }

            // (c) 状态条件 —— 合规优先，**不再检查 trigger**
            if entry.requiresConsent != 0 && state.consentState != RoConsentState.granted.rawValue {
                let reason: UInt32 = (state.consentState == RoConsentState.denied.rawValue)
                    ? RoReason.consentDenied.rawValue
                    : RoReason.consentUnknown.rawValue
                out.append(RoAction(action: RoActionType.skipSdk.rawValue, sdkId: sdkId, reason: reason))
                localSkip |= bit
                continue
            }

            if entry.requiresLogin != 0 && state.loginState != RoLoginState.loggedIn.rawValue {
                // 宿主用 login_state = logged_out 表示「等不到了」（core-abi.md §5.3）。
                // init_anyway：直接初始化，且 **跳过 trigger 检查**（第 e 步）。
                // skip：仍然 pending —— 登出 ≠ 永久拒绝，用户可能稍后再登录。
                if state.loginState == RoLoginState.loggedOut.rawValue
                    && entry.onConditionTimeout == RoConditionTimeout.initAnyway.rawValue {
                    out.append(
                        RoAction(
                            action: RoActionType.initSdk.rawValue,
                            sdkId: sdkId,
                            reason: RoReason.triggerReason(entry.trigger)
                        )
                    )
                    localExec |= bit
                }
                continue
            }

            // (d) 顺序依赖
            let deps = entry.depsMask
            if deps != 0 {
                if (localExec | executed) & deps != deps {
                    // 被依赖方尚未执行 → pending；
                    // 若被依赖方已被跳过 → 连带跳过（reason = depend_blocked）。
                    if (localSkip | skipped) & deps != 0 {
                        out.append(
                            RoAction(
                                action: RoActionType.skipSdk.rawValue,
                                sdkId: sdkId,
                                reason: RoReason.dependBlocked.rawValue
                            )
                        )
                        localSkip |= bit
                    }
                    continue
                }
            }

            // (e) trigger 闩锁
            if triggered & triggerBit(entry.trigger) == 0 { continue }

            // (f) 初始化
            out.append(
                RoAction(
                    action: RoActionType.initSdk.rawValue,
                    sdkId: sdkId,
                    reason: RoReason.triggerReason(entry.trigger)
                )
            )
            localExec |= bit
        }
    }
}
