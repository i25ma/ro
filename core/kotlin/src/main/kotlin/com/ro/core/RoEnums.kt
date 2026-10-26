package com.ro.core

/**
 * RO Core 的 **冻结枚举**（数值即 ABI，见 `spec/core-abi.md` §4）。
 *
 * 为什么用 `object + const val` 而不是 `enum class`：
 *  - ABI 里枚举是 **裸数字**，三端（Kotlin / Swift / TS）必须逐字节一致；
 *  - `const val` 是编译期常量：**零分配、零装箱**，符合 Core 的「零分配」约束。
 *
 * ⚠️ **既有数值不得改动**（core-abi.md §7）：改动必须同时升 `core_abi_version`
 * 并更新 `golden/core/vectors.json`。
 */

/** 事件（core-abi.md §4.1）。 */
object RoEvent {
    /** 同意状态变化（`state.consent_state` 已更新）。 */
    const val CONSENT_CHANGED = 0

    /** 首帧渲染完成。 */
    const val FIRST_FRAME = 1

    /** 主机空闲。 */
    const val IDLE = 2

    /** 业务手动触发。 */
    const val MANUAL = 3

    /** 登录态变化（`state.login_state` 已更新）。 */
    const val LOGIN_CHANGED = 4

    /** 事件总数（用于入参校验）。 */
    const val COUNT = 5
}

/** 动作（core-abi.md §4.2）。 */
object RoActionType {
    /** 无动作。 */
    const val NONE = 0

    /** 请宿主初始化该 SDK。 */
    const val INIT_SDK = 1

    /** 决定不初始化该 SDK。 */
    const val SKIP_SDK = 2

    /** 上报一条编排元数据。**Core 不产出该动作**（core-abi.md §5.4）。 */
    const val REPORT = 3

    /** 动作总数（用于入参校验）。 */
    const val COUNT = 4
}

/**
 * 原因码（core-abi.md §4.3）。
 *
 * 与遥测规范的 `reason` 枚举 **一一对应**（数值 1 ↔ `consent_denied` ……）。
 */
object RoReason {
    /** 无具体原因（`ACTION_INIT_SDK` 时用触发原因代替）。 */
    const val NONE = 0

    /** 用户明确拒绝同意。 */
    const val CONSENT_DENIED = 1

    /** 同意状态未知或超时（安全默认按拒绝处理）。 */
    const val CONSENT_UNKNOWN = 2

    /** 等待登录态。**宿主产出，Core 不产出**（core-abi.md §5.4）。 */
    const val LOGIN_PENDING = 3

    /** 预算耗尽。**宿主产出，Core 不产出**（core-abi.md §5.4）。 */
    const val BUDGET = 4

    /** 该 SDK 已被熔断。**宿主产出，Core 不产出**（core-abi.md §5.4）。 */
    const val CIRCUIT_OPEN = 5

    /** 该 SDK 被禁用（`enabled: false`）。 */
    const val DISABLED = 6

    /** 被依赖方被跳过 → 连带跳过。 */
    const val DEPEND_BLOCKED = 7

    /** 因 `trigger: consent` 触发。 */
    const val TRIGGER_CONSENT = 8

    /** 因 `trigger: firstFrame` 触发。 */
    const val TRIGGER_FIRST_FRAME = 9

    /** 因 `trigger: idle` 触发。 */
    const val TRIGGER_IDLE = 10

    /** 因 `trigger: manual` 触发。 */
    const val TRIGGER_MANUAL = 11

    /** 触发类原因码的基址：`TRIGGER_BASE + trigger`。 */
    const val TRIGGER_BASE = 8

    /** 原因码总数（用于校验）。 */
    const val COUNT = 12

    /**
     * 由 trigger 取对应的触发原因码。
     *
     * `trigger` 与 `triggered_mask` 的位序 **同序**（core-abi.md §5.0）：
     * trigger 0/1/2/3 → 原因码 8/9/10/11。
     */
    fun triggerReason(trigger: Int): Int = TRIGGER_BASE + trigger
}

/** 触发器（core-abi.md §4.1 备注 / §5.0）。 */
object RoTrigger {
    /** 同意。 */
    const val CONSENT = 0

    /** 首帧。 */
    const val FIRST_FRAME = 1

    /** 空闲。 */
    const val IDLE = 2

    /** 手动。 */
    const val MANUAL = 3

    /** 触发器总数（用于校验）。 */
    const val COUNT = 4
}

/** 同意模式（core-abi.md §4.4）。 */
object RoConsentMode {
    /** ATT（App Tracking Transparency）。 */
    const val ATT = 0

    /** CMP（同意管理平台）。 */
    const val CMP = 1

    /** 手动。 */
    const val MANUAL = 2

    /** 模式总数（用于校验）。 */
    const val COUNT = 3
}

/** 条件超时策略（core-abi.md §4.5）。 */
object RoConditionTimeout {
    /** 跳过（保持 pending，不产出动作）。 */
    const val SKIP = 0

    /** 超时也初始化（**`requires` 含 `consent` 时禁止使用**）。 */
    const val INIT_ANYWAY = 1

    /** 策略总数（用于校验）。 */
    const val COUNT = 2
}

/** 同意状态（`RoState.consent_state`）。 */
object RoConsentState {
    /** 未知（安全默认按拒绝处理）。 */
    const val UNKNOWN = 0

    /** 已同意。 */
    const val GRANTED = 1

    /** 已拒绝。 */
    const val DENIED = 2

    /** 状态总数（用于校验）。 */
    const val COUNT = 3
}

/** 登录状态（`RoState.login_state`）。 */
object RoLoginState {
    /** 未知（还在等）。 */
    const val UNKNOWN = 0

    /** 已登录。 */
    const val LOGGED_IN = 1

    /** 已登出（宿主给出的「等不到了」信号）。 */
    const val LOGGED_OUT = 2

    /** 状态总数（用于校验）。 */
    const val COUNT = 3
}
