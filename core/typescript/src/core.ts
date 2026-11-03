// =============================================================================
// RO Core —— **纯函数调度器**（TypeScript 第三份实现）
//
// 与 Kotlin（`com.ro.core.RoCore`）/ Swift（`RoCore`）**同构**：
// 同一份 `golden/core/vectors.json` 跑出来的输出必须 **逐字节相同**。
//
// ## 硬约束（core-abi.md §1）
//
// | 约束 | 本实现的保证 |
// |---|---|
// | 纯函数 | 相同 `(plan, event, now_ms, state)` → 相同输出序列；内部不持有任何状态 |
// | 零 I/O | 不读文件、不发网络、不打日志 |
// | 零线程 | 不起定时器、不用调度器 |
// | 零时钟 | 不读系统时钟；`now_ms` 由调用方传入 |
// | 不修改入参 | `state` / `plan` 只读；只有 `out` 被写 |
// | 不崩溃 | 任何非法输入 → 空动作集 + `false`，**绝不抛异常** |
// | 幂等 | 相同 `executed_mask` 下不会重复产出同一 SDK 的 init |
//
// ## 调度算法
//
// 严格实现 core-abi.md §5.1 的主算法，输出顺序 = `plan.entries` 的数组顺序
// （拓扑序），Core **不重排**。逐条对应关系：
//
// 1. `enabled == 0` → **不产出任何动作**（连 skip 都没有）；
// 2. 已执行 / 已跳过 → 不产出动作（幂等）；
// 3. 状态条件：同意不满足 → skip（**不再检查 trigger**）；
//    登录不满足 → 保持 pending（宿主用 `login_state = logged_out` 表示「等不到了」，
//    此时 `on_condition_timeout = init_anyway` → 直接 init 且**跳过 trigger 检查**）；
// 4. 顺序依赖未满足 → 保持 pending；被依赖方已被跳过 → skip(reason=7)；
// 5. trigger 未到达 → 保持 pending（trigger 是 **闩锁**，由宿主维护 `triggered_mask`）；
// 6. 以上都满足 → init(reason = 8 + trigger)。
//
// ## 关于 `event` 与 `now_ms`
//
// 两个入参 **不参与判定**：
//  - `event`：trigger 是闩锁条件，Core 只读 `state.triggeredMask`（core-abi.md §5.0）；
//  - `now_ms`：Core 不读时钟，条件超时由宿主计时后用 `login_state` 表达（core-abi.md §5.3）。
//
// 保留它们是为了满足 ABI 的入口签名（core-abi.md §3）。
// =============================================================================

import {
  RoActionType,
  RoConditionTimeout,
  RoConsentState,
  RoCore,
  RoLoginState,
  RoReason,
  triggerReason,
} from "./abi.ts";
import type { RoAction, RoPlan, RoState } from "./abi.ts";

/**
 * `sdk_id` 对应的位（**无符号 32 位**）。
 *
 * ⚠️ JavaScript 的位运算是 **32 位有符号** 的：
 * `1 << 31` 得到 `-2147483648`，直接拿去比较会错。
 * 因此这里统一用 `>>> 0` 归一到 **无符号 32 位**。
 *
 * ### 为什么 32 位就够（而掩码字段本身是 u64）
 *
 * `executed_mask` / `skipped_mask` 在 plan 里是 u64，但它们的位 **只可能**
 * 对应某个 `sdk_id`（`sdk_id ∈ [0,31]`）—— 所以 **bit 32 以上永远是 0**。
 * 而 Core 的三处掩码判定里，高位要么被 `& bit`（`bit ≤ 2^31`）滤掉，
 * 要么被 `& depsMask`（`depsMask` 是 u32）滤掉 ——
 * **高位的取值不影响任何一条判定**。
 * Kotlin 用 `Long`、Swift 用 `UInt64`，本实现用 uint32，
 * 三者的 **可观测行为完全一致**。
 */
function bitOf(sdkId: number): number {
  return (1 << sdkId) >>> 0;
}

/**
 * 计划是否合法。
 *
 * 判定口径与参考实现（`ro/tools/gen_core_vectors.py`）一致：
 * `entry_count > 32` 或 `entries.length > 32` 即非法 —— **不要求二者相等**，
 * 也 **不截断**：非法计划整体拒绝，绝不部分加载（core-abi.md §3）。
 */
export function isLegal(plan: RoPlan): boolean {
  return (
    plan.entryCount <= RoCore.MAX_ENTRIES &&
    plan.entries.length <= RoCore.MAX_ENTRIES
  );
}

/**
 * **唯一入口**（core-abi.md §3）。
 *
 * @param plan 计划；`null` 视为非法输入。
 * @param event 事件（不参与判定，见文件注释）。
 * @param nowMs 当前时刻（毫秒，不参与判定，见文件注释）。
 * @param state 运行期状态；`null` 视为非法输入。
 * @param out **调用方提供**的动作输出数组：函数会先清空它，再写入本次的动作序列。
 * @returns `true` = 正常完成；`false` = 非法输入（此时 `out` 为空）。
 */
export function onEvent(
  plan: RoPlan | null,
  event: number,
  nowMs: number,
  state: RoState | null,
  out: RoAction[],
): boolean {
  out.length = 0;
  if (plan === null || state === null) return false;
  if (!isLegal(plan)) return false;
  evaluate(plan, state, out);
  return true;
}

/**
 * 调度算法本体（core-abi.md §5.1）。
 *
 * ⚠️ 本函数 **不读时钟、不分配定时器、不做 I/O**。
 */
function evaluate(plan: RoPlan, state: RoState, out: RoAction[]): void {
  const executed = state.executedMask >>> 0;
  const skipped = state.skippedMask >>> 0;
  let localExec = executed;
  let localSkip = skipped;
  const entries = plan.entries;

  for (const entry of entries) {
    const sdkId = entry.sdkId;
    const bit = bitOf(sdkId);

    // (a) 被禁用 → 不产出动作（既不 init 也不 skip）
    if (entry.enabled === 0) continue;

    // (b) 幂等：已执行 / 已跳过 → 不产出动作
    if ((((localExec | executed) & bit) >>> 0) !== 0) continue;
    if ((((localSkip | skipped) & bit) >>> 0) !== 0) continue;

    // (c) 状态条件 —— 合规优先，**不再检查 trigger**
    if (entry.requiresConsent !== 0 && state.consentState !== RoConsentState.GRANTED) {
      const reason =
        state.consentState === RoConsentState.DENIED
          ? RoReason.CONSENT_DENIED
          : RoReason.CONSENT_UNKNOWN;
      out.push({ action: RoActionType.SKIP_SDK, sdkId, reason });
      localSkip = (localSkip | bit) >>> 0;
      continue;
    }

    if (entry.requiresLogin !== 0 && state.loginState !== RoLoginState.LOGGED_IN) {
      // 宿主用 login_state = logged_out 表示「等不到了」。
      // init_anyway：直接初始化，且 **跳过 trigger 检查**（core-abi.md §5.3）。
      // skip：仍然 pending —— 登出 ≠ 永久拒绝，用户可能稍后再登录。
      if (
        state.loginState === RoLoginState.LOGGED_OUT &&
        entry.onConditionTimeout === RoConditionTimeout.INIT_ANYWAY
      ) {
        out.push({
          action: RoActionType.INIT_SDK,
          sdkId,
          reason: triggerReason(entry.trigger),
        });
        localExec = (localExec | bit) >>> 0;
      }
      continue;
    }

    // (d) 顺序依赖
    const deps = entry.depsMask >>> 0;
    if (deps !== 0) {
      if ((((localExec | executed) & deps) >>> 0) !== deps) {
        // 被依赖方尚未执行 → pending；
        // 若被依赖方已被跳过 → 连带跳过（reason = depend_blocked）。
        if ((((localSkip | skipped) & deps) >>> 0) !== 0) {
          out.push({
            action: RoActionType.SKIP_SDK,
            sdkId,
            reason: RoReason.DEPEND_BLOCKED,
          });
          localSkip = (localSkip | bit) >>> 0;
        }
        continue;
      }
    }

    // (e) trigger 闩锁
    if ((state.triggeredMask & (1 << entry.trigger)) === 0) continue;

    // (f) 初始化
    out.push({
      action: RoActionType.INIT_SDK,
      sdkId,
      reason: triggerReason(entry.trigger),
    });
    localExec = (localExec | bit) >>> 0;
  }
}
