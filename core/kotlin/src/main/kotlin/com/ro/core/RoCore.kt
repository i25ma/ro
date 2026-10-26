package com.ro.core

/**
 * RO Core —— **纯函数调度器**（core-abi.md §3 / §5.1）。
 *
 * ## 硬约束（core-abi.md §1）
 *
 * | 约束 | 本实现的保证 |
 * |---|---|
 * | 纯函数 | 相同 `(plan, event, now_ms, state)` → 相同输出序列；内部不持有任何状态 |
 * | 零 I/O | 不读文件、不发网络、不打日志 |
 * | 零线程 | 不起线程、不用调度器 |
 * | 零分配 | 输出写入调用方提供的缓冲区；热路径用 [RoActionBuffer]（全原始类型） |
 * | 零时钟 | 不读系统时钟；`now_ms` 由调用方传入 |
 * | 不修改入参 | `state` / `plan` 只读 |
 * | 不崩溃 | 任何非法输入 → 空动作集 + `false`，**绝不抛异常** |
 * | 幂等 | 相同 `executed_mask` 下不会重复产出同一 SDK 的 init |
 *
 * > 这些约束由 `src/test/kotlin/com/ro/test/CorePurityScanTest.kt` **扫描本工程的源码**强制，
 * > 不是靠代码评审保证的。
 *
 * ## 调度算法
 *
 * 严格实现 core-abi.md §5.1 的主算法，输出顺序 = `plan.entries` 的数组顺序（拓扑序），
 * Core **不重排**。逐条对应关系：
 *
 * 1. `enabled == 0` → **不产出任何动作**（连 skip 都没有）；
 * 2. 已执行 / 已跳过 → 不产出动作（幂等）；
 * 3. 状态条件：同意不满足 → skip（并置 local_skip，**不再检查 trigger**）；
 *    登录不满足 → 保持 pending（宿主用 `login_state = logged_out` 表示「等不到了」，
 *    此时 `on_condition_timeout = init_anyway` → 直接 init 且**跳过 trigger 检查**）；
 * 4. 顺序依赖未满足 → 保持 pending；被依赖方已被跳过 → skip(reason=7)；
 * 5. trigger 未到达 → 保持 pending（trigger 是 **闩锁**，由宿主维护 `triggered_mask`）；
 * 6. 以上都满足 → init(reason = 8 + trigger)。
 *
 * ## 关于 `event` 与 `now_ms`
 *
 * 两个入参 **不参与判定**：
 *  - `event`：trigger 是闩锁条件，Core 只读 `state.triggeredMask`（core-abi.md §5.0）；
 *  - `now_ms`：Core 不读时钟，条件超时由宿主计时后用 `login_state` 表达（core-abi.md §5.3）。
 *
 * 保留它们是为了满足 ABI 的入口签名（core-abi.md §3）。
 */
object RoCore {

    /** entries 的条数上限（`sdk_id` 位掩码宽度，core-abi.md §2 备注）。 */
    const val MAX_ENTRIES = 32

    /** `sdk_id` 的取值上限。 */
    const val MAX_SDK_ID = 31

    /**
     * **唯一入口**（core-abi.md §3）。
     *
     * @param plan 计划；`null` 视为非法输入。
     * @param event 事件（不参与判定，见类注释）。
     * @param nowMs 当前时刻（毫秒，不参与判定，见类注释）。
     * @param state 运行期状态；`null` 视为非法输入。
     * @param out **调用方提供**的动作输出缓冲：函数会先清空它，再写入本次的动作序列。
     * @return `true` = 正常完成；`false` = 非法输入（此时 [out] 为空）。
     */
    @Suppress("UNUSED_PARAMETER")
    fun onEvent(
        plan: RoPlan?,
        event: Int,
        nowMs: Long,
        state: RoState?,
        out: MutableList<RoAction>,
    ): Boolean {
        out.clear()
        if (plan == null || state == null) return false
        if (!isLegal(plan)) return false
        evaluate(plan, state) { action, sdkId, reason ->
            out.add(RoAction(action, sdkId, reason))
        }
        return true
    }

    /**
     * [onEvent] 的 **零分配变体**：输出写入调用方拥有的 [RoActionBuffer]。
     *
     * 与 [onEvent] 的行为 **逐字节一致**（同一个算法体），区别只在输出载体：
     * 这里全程使用原始 `Int`，不产生任何值对象。
     *
     * @return `true` = 正常完成；`false` = 非法输入（此时缓冲为空）。
     */
    @Suppress("UNUSED_PARAMETER")
    fun onEventInto(
        plan: RoPlan?,
        event: Int,
        nowMs: Long,
        state: RoState?,
        out: RoActionBuffer,
    ): Boolean {
        out.clear()
        if (plan == null || state == null) return false
        if (!isLegal(plan)) return false
        evaluate(plan, state) { action, sdkId, reason ->
            out.push(action, sdkId, reason)
        }
        return true
    }

    /**
     * 计划是否合法。
     *
     * 判定口径与参考实现（`ro/tools/gen_core_vectors.py`）一致：
     * `entry_count > 32` 或 `entries.size > 32` 即非法 —— **不要求二者相等**，
     * 也 **不截断**：非法计划整体拒绝，绝不部分加载（core-abi.md §3）。
     */
    fun isLegal(plan: RoPlan): Boolean =
        plan.entryCount <= MAX_ENTRIES && plan.entries.size <= MAX_ENTRIES

    /**
     * 调度算法本体（core-abi.md §5.1）。
     *
     * `inline` + `sink` 回调：两个公开入口共用 **同一份算法**，
     * 且回调被内联进调用点 —— **不产生任何闭包对象**（零分配）。
     */
    private inline fun evaluate(plan: RoPlan, state: RoState, sink: (Int, Int, Int) -> Unit) {
        val executed = state.executedMask
        val skipped = state.skippedMask
        var localExec = executed
        var localSkip = skipped
        val entries = plan.entries

        for (i in entries.indices) {
            val entry = entries[i]
            val sdkId = entry.sdkId
            val bit = 1L shl sdkId

            // (a) 被禁用 → 不产出动作（既不 init 也不 skip）
            if (entry.enabled == 0) continue

            // (b) 幂等：已执行 / 已跳过 → 不产出动作
            if (((localExec or executed) and bit) != 0L) continue
            if (((localSkip or skipped) and bit) != 0L) continue

            // (c) 状态条件 —— 合规优先，**不再检查 trigger**
            if (entry.requiresConsent != 0 && state.consentState != RoConsentState.GRANTED) {
                val reason = if (state.consentState == RoConsentState.DENIED) {
                    RoReason.CONSENT_DENIED
                } else {
                    RoReason.CONSENT_UNKNOWN
                }
                sink(RoActionType.SKIP_SDK, sdkId, reason)
                localSkip = localSkip or bit
                continue
            }

            if (entry.requiresLogin != 0 && state.loginState != RoLoginState.LOGGED_IN) {
                // 宿主用 login_state = logged_out 表示「等不到了」。
                // init_anyway：直接初始化，且 **跳过 trigger 检查**（core-abi.md §5.3）。
                // skip：仍然 pending —— 登出 ≠ 永久拒绝，用户可能稍后再登录。
                if (state.loginState == RoLoginState.LOGGED_OUT &&
                    entry.onConditionTimeout == RoConditionTimeout.INIT_ANYWAY
                ) {
                    sink(RoActionType.INIT_SDK, sdkId, RoReason.triggerReason(entry.trigger))
                    localExec = localExec or bit
                }
                continue
            }

            // (d) 顺序依赖
            val deps = entry.depsMask
            if (deps != 0) {
                val depsMask = deps.toLong()
                if (((localExec or executed) and depsMask) != depsMask) {
                    // 被依赖方尚未执行 → pending；
                    // 若被依赖方已被跳过 → 连带跳过（reason = depend_blocked）。
                    if (((localSkip or skipped) and depsMask) != 0L) {
                        sink(RoActionType.SKIP_SDK, sdkId, RoReason.DEPEND_BLOCKED)
                        localSkip = localSkip or bit
                    }
                    continue
                }
            }

            // (e) trigger 闩锁
            if ((state.triggeredMask and (1 shl entry.trigger)) == 0) continue

            // (f) 初始化
            sink(RoActionType.INIT_SDK, sdkId, RoReason.triggerReason(entry.trigger))
            localExec = localExec or bit
        }
    }
}
