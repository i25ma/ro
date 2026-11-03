// =============================================================================
// RO Core —— ABI 冻结常量与数据形状（TypeScript 第三份实现）
//
// ## 这份文件是「契约的镜像」
//
// 数值与 Kotlin（`com.ro.core.RoEnums`）、Swift（`RoCoreKit.RoEnums`）**逐值一致**。
// 改任何一个数值都必须同时升 `core_abi_version` 并更新 golden 向量 ——
// 见 [`spec/core-abi.md`](../../../spec/core-abi.md) §7。
//
// ⚠️ **这里只放常量与形状，不放判断。**
// 调度算法在 `core.ts`（纯函数），本文件是它的 **输入形状**。
//
// ## 为什么常量是「分组对象」而不是扁平命名
//
// Kotlin 用 `object RoReason { const val CONSENT_DENIED = 1 }`，
// Swift 用 `enum RoReason: UInt32 { case consentDenied = 1 }` ——
// 两端都是 **按语义分组的容器**。本实现照抄这个结构：
//
// ```ts
// export const RoReason = { CONSENT_DENIED: 1, ... } as const;
// ```
//
// 理由是 **机械可对账**：跨端对账脚本可以直接按
// 「容器名 → 成员名 → 数值」三方比对，**不需要任何名字映射表**。
// 若改成扁平命名（`REASON_CONSENT_DENIED`），就得维护一张映射表 ——
// 那张表自己会漂，而且没人会发现。
//
// ⚠️ **为什么用 `const` 对象而不是 `enum`**：
// Node 的 TypeScript 类型擦除（type stripping）**只支持「可擦除语法」** ——
// `enum` / `namespace` / 构造器参数属性都不行（它们会改变运行期语义）。
// 用 `const` 对象 + `as const` 既拿到同样的字面量类型推断，又满足可擦除要求。
//
// ⚠️ **组内成员的命名用 SCREAMING_CASE**（与 Kotlin 一致），
//    而 Swift 端用 camelCase —— 对账脚本会把 Swift 的 `consentDenied`
//    规范化成 `CONSENT_DENIED` 再比。
// =============================================================================

/** 事件（core-abi.md §4.1）。 */
export const RoEvent = {
  /** 同意状态变化（`state.consent_state` 已更新）。 */
  CONSENT_CHANGED: 0,
  /** 首帧渲染完成。 */
  FIRST_FRAME: 1,
  /** 主机空闲。 */
  IDLE: 2,
  /** 业务手动触发。 */
  MANUAL: 3,
  /** 登录态变化（`state.login_state` 已更新）。 */
  LOGIN_CHANGED: 4,
  /** 事件总数（用于入参校验）。 */
  COUNT: 5,
} as const;

/** 动作（core-abi.md §4.2）。 */
export const RoActionType = {
  /** 无动作。 */
  NONE: 0,
  /** 请宿主初始化该 SDK。 */
  INIT_SDK: 1,
  /** 决定不初始化该 SDK。 */
  SKIP_SDK: 2,
  /** 上报一条编排元数据。**Core 不产出该动作**（core-abi.md §5.4）。 */
  REPORT: 3,
  /** 动作总数（用于校验）。 */
  COUNT: 4,
} as const;

/**
 * 原因码（core-abi.md §4.3）。
 *
 * 与遥测规范的 `reason` 枚举 **一一对应**（数值 1 ↔ `consent_denied` ……）。
 */
export const RoReason = {
  /** 无具体原因（`ACTION_INIT_SDK` 时用触发原因代替）。 */
  NONE: 0,
  /** 用户明确拒绝同意。 */
  CONSENT_DENIED: 1,
  /** 同意状态未知或超时（安全默认按拒绝处理）。 */
  CONSENT_UNKNOWN: 2,
  /** 等待登录态。**宿主产出，Core 不产出**（core-abi.md §5.4）。 */
  LOGIN_PENDING: 3,
  /** 预算耗尽。**宿主产出，Core 不产出**（core-abi.md §5.4）。 */
  BUDGET: 4,
  /** 该 SDK 已被熔断。**宿主产出，Core 不产出**（core-abi.md §5.4）。 */
  CIRCUIT_OPEN: 5,
  /** 该 SDK 被禁用（`enabled: false`）。 */
  DISABLED: 6,
  /** 被依赖方被跳过 → 连带跳过。 */
  DEPEND_BLOCKED: 7,
  /** 因 `trigger: consent` 触发。 */
  TRIGGER_CONSENT: 8,
  /** 因 `trigger: firstFrame` 触发。 */
  TRIGGER_FIRST_FRAME: 9,
  /** 因 `trigger: idle` 触发。 */
  TRIGGER_IDLE: 10,
  /** 因 `trigger: manual` 触发。 */
  TRIGGER_MANUAL: 11,
  /** 触发类原因码的基址（`TRIGGER_BASE + trigger`）。 */
  TRIGGER_BASE: 8,
  /** 原因码总数（用于校验）。 */
  COUNT: 12,
} as const;

/** 触发器（core-abi.md §4.1 备注 / §5.0）。 */
export const RoTrigger = {
  /** 同意。 */
  CONSENT: 0,
  /** 首帧。 */
  FIRST_FRAME: 1,
  /** 空闲。 */
  IDLE: 2,
  /** 手动。 */
  MANUAL: 3,
  /** 触发器总数（用于校验）。 */
  COUNT: 4,
} as const;

/** 同意模式（core-abi.md §4.4）。 */
export const RoConsentMode = {
  /** ATT（App Tracking Transparency）。 */
  ATT: 0,
  /** CMP（同意管理平台）。 */
  CMP: 1,
  /** 手动。 */
  MANUAL: 2,
  /** 模式总数（用于校验）。 */
  COUNT: 3,
} as const;

/** 条件超时策略（core-abi.md §4.5）。 */
export const RoConditionTimeout = {
  /** 跳过（保持 pending，不产出动作）。 */
  SKIP: 0,
  /** 超时也初始化（**`requires` 含 `consent` 时禁止使用**）。 */
  INIT_ANYWAY: 1,
  /** 策略总数（用于校验）。 */
  COUNT: 2,
} as const;

/** 同意状态（`RoState.consent_state`）。 */
export const RoConsentState = {
  /** 未知（安全默认按拒绝处理）。 */
  UNKNOWN: 0,
  /** 已同意。 */
  GRANTED: 1,
  /** 已拒绝。 */
  DENIED: 2,
  /** 状态总数（用于校验）。 */
  COUNT: 3,
} as const;

/** 登录状态（`RoState.login_state`）。 */
export const RoLoginState = {
  /** 未知（还在等）。 */
  UNKNOWN: 0,
  /** 已登录。 */
  LOGGED_IN: 1,
  /** 已登出（宿主给出的「等不到了」信号）。 */
  LOGGED_OUT: 2,
  /** 状态总数（用于校验）。 */
  COUNT: 3,
} as const;

/**
 * Core 的 **类级常量**（对应 Kotlin `RoCore` / Swift `RoCore` 的同名常量）。
 *
 * 数值与两端**逐值一致**（由 `tools/check_typescript.py` 的 `constants` 子命令对账）。
 */
export const RoCore = {
  /** entries 的条数上限（`sdk_id` 位掩码宽度，core-abi.md §2 备注）。 */
  MAX_ENTRIES: 32,
  /** `sdk_id` 的取值上限。 */
  MAX_SDK_ID: 31,
} as const;

/**
 * 由 trigger 取对应的触发原因码（`TRIGGER_BASE + trigger`）。
 *
 * 与 Kotlin 的 `RoReason.triggerReason(trigger)` / Swift 的
 * `RoReason.triggerReason(_:)` 同口径。
 */
export function triggerReason(trigger: number): number {
  return RoReason.TRIGGER_BASE + trigger;
}

/** 计划里的一条条目（core-abi.md §2 的 `RoSdkEntry`）。 */
export interface RoSdkEntry {
  /** SDK 编号（`0..31`）。 */
  sdkId: number;
  /** 优先级（数值大的先？—— 语义见 core-abi.md §5.1；Core **不**按它排序）。 */
  priority: number;
  /** 触发器：`0=consent 1=firstFrame 2=idle 3=manual`。 */
  trigger: number;
  /** 是否需要同意（0/1）。 */
  requiresConsent: number;
  /** 是否需要登录（0/1）。 */
  requiresLogin: number;
  /** 是否必须在主线程初始化（0/1）。 */
  onMainThread: number;
  /** 本次 init 的超时预算（毫秒）。 */
  timeoutMs: number;
  /** 条件超时（毫秒）。 */
  conditionTimeoutMs: number;
  /** 条件超时策略：`0=skip 1=init_anyway`。 */
  onConditionTimeout: number;
  /** 顺序依赖位图（bit N = 依赖 `sdk_id N`）。 */
  depsMask: number;
  /** 是否启用（`0` = 禁用，**连 skip 都不产出**）。 */
  enabled: number;
}

/** 逻辑计划（core-abi.md §2 的 `RoPlan`）。 */
export interface RoPlan {
  /** 条目数组；**顺序即拓扑序**，Core 不重排。 */
  entries: RoSdkEntry[];
  /**
   * 声明的条目数。
   *
   * ⚠️ **必须取自 JSON 的 `plan.entry_count`**，不能用 `entries.length` 代替 ——
   * 语料里有 **故意非法** 的向量（`v017_illegal_entry_count` 声明 99 却只有 1 条），
   * Core 正是靠 `entry_count > 32` 判定「非法输入 → 返回空动作集」。
   */
  entryCount: number;
  /** 同意模式：`0=att 1=cmp 2=manual`。 */
  consentMode: number;
  /** 同意等待超时（毫秒；`0` = 不计时）。 */
  consentTimeoutMs: number;
  /** 超时是否按拒绝处理（0/1）。 */
  onTimeoutDeny: number;
  /** init 总预算（毫秒）。 */
  initBudgetMs: number;
}

/** 运行期状态（core-abi.md §2 的 `RoState`）。 */
export interface RoState {
  /** 同意状态。 */
  consentState: number;
  /** 登录状态。 */
  loginState: number;
  /** 已执行过的 `sdk_id` 位图。 */
  executedMask: number;
  /** 已被跳过的 `sdk_id` 位图。 */
  skippedMask: number;
  /** 已到达的 trigger 位图（bit0=consent bit1=firstFrame bit2=idle bit3=manual）。 */
  triggeredMask: number;
}

/** 一条动作（core-abi.md §4.2 的 `RoAction`）。 */
export interface RoAction {
  /** 动作类型。 */
  action: number;
  /** SDK 编号。 */
  sdkId: number;
  /** 原因码。 */
  reason: number;
}
