// =============================================================================
// RO Cocos 绑定 —— `plan.bin` 的 **严格解码器**（TypeScript 版）
//
// ## 这是什么
//
// Kotlin 端 `com.ro.core.host.PlanLoader` 的**逐行移植**（`spec/plan-layout.md`）。
// 端上加载规则是 **fail-safe、不可协商**（plan-layout.md §2.1）：
//
// 1. 校验 `magic` + `format_version` + `core_abi_version` → 任一不匹配 → **整份计划拒绝**；
// 2. 校验 `static_hash` 与包内静态段一致 → 不一致 → **整份计划拒绝**；
// 3. 以上任一失败 → 降级为「全部手动初始化」的老路径，**绝不允许崩溃**；
// 4. 动态段可缺省 → 按静态段正常工作；
// 5. 动态段只允许修改 `trigger` / `priority` / `enabled` / `condition_timeout_ms`。
//
// ## 「严格」的含义
//
// **任何一处对不上 → 整份计划拒绝**（返回 `{ ok: false, reason }`），
// **绝不部分加载**：半份计划比没有计划更危险 —— 它会让一部分 SDK 被编排、
// 另一部分被漏掉，而客户完全看不出发生了什么。
//
// ## 为什么这个解码器要放在 **JS 层**（而不是走原生桥）
//
// Cocos Creator 的 H5 场景要求 **零原生桥**，所以 plan 的解析必须在 JS 里完成 ——
// 包括这份严格校验（校验不过 = 走老路径，不该由原生层来决定）。
//
// ## u32 一律按**无符号**读（与 Kotlin 端已收敛）
//
// `DataView.getUint32(offset, true)`。
//
// ⚠️ **2026-11-04 订正**：本节原先写着「与 Kotlin 端**刻意不同** 的地方（唯一一处）」——
// 那是因为 Kotlin 的 `readU32` 用 `shl 24` 拼装，**最高位为 1 时会读出负数**
// （Kotlin 的 `Int` 是有符号 32 位）→ 对 u32 > 2^31 的畸形字段，
// **本实现拒绝、Kotlin 端接受**。
// → **Kotlin 端已修**（`readU32` 改为返回无符号 `Long`；长度算术也改到 Long 域，
// 不再回绕 → 负的 `entry_count` 现在返回「拒绝」而不是抛异常）。
// → **三端现在同口径**（TypeScript / Kotlin / Swift），这段「刻意不同」的历史只保留为**背景**。
//
// ⚠️ **2026-11-05**：三端都补上了**取值域判定**（`spec/plan-layout.md` §3.3）——
// `priority` ∈ [0, 999]、毫秒类字段 ≤ 2^31-1 → 超出即**整份拒绝**。
// 补这条的理由与上面那段是同一个：**「规范没写下来的上界，各端会各自猜」**
// —— 而「猜出来的上界」就是跨端数值差的起点。
//
// ⚠️ **教训留在这儿**：那段时间里，**两端的解码器都写着「我这边是对的、那边是缺陷」** ——
// 真相是「**两边都在实现同一份规范，其中一边有 bug**」。
// 而**单端视角的注释会把 bug 写成「设计」**，还会把「兼容一下」当成解决方案
// （兼容了就把缺陷复制成两份）。
// → **三端对齐时必须去读另一端的实现**，别只在自己的注释里找理由。
// =============================================================================

import type { RoPlan } from "../../../typescript/src/abi.ts";
import { sha256Hex } from "./sha256.ts";

// ---- 常量（与 Kotlin 端同名同值）-------------------------------------------

/** 魔数 `"ROPL"`。 */
export const PLAN_MAGIC = "ROPL";

/** 支持的物理格式版本。 */
export const PLAN_FORMAT_VERSION = 1;

/** 支持的 Core 逻辑契约版本。 */
export const PLAN_CORE_ABI_VERSION = 3;

/** 头部长度（字节）。 */
export const PLAN_HEADER_SIZE = 96;

/** 静态段头长度（10 个 u32）。 */
export const PLAN_STATIC_HEADER_SIZE = 40;

/** 单条 entry 的长度（11 个 u32）。 */
export const PLAN_ENTRY_SIZE = 44;

/** 单条 override 的长度（6 个 u32）。 */
export const PLAN_OVERRIDE_SIZE = 24;

/** entries 条数上限（`sdk_id` 位掩码宽度）。 */
export const PLAN_MAX_ENTRIES = 32;

/** `sdk_id` 取值上限。 */
export const PLAN_MAX_SDK_ID = 31;

/** `adapter_id` 取值上限（与 `spec/adapter-enum.json` 一致）。 */
export const PLAN_MAX_ADAPTER_ID = 31;

/**
 * `priority` 取值上限（真源：`spec/orchestrator.schema.json` 的 `priority.maximum`）。
 *
 * ⚠️ **这不是一条新规则** —— `spec/plan-layout.md` §3.2 一直写着 0–999，
 *    构建端也一直按它校验；只是**端上解码器一直漏判**（三端都漏）
 *    → 端上会把一个「规范明说非法」的字节照常加载。
 */
export const PLAN_PRIORITY_MAX = 999;

/**
 * 毫秒类字段的取值上限（2^31 − 1 = 有符号 32 位能承载的最大值）。
 *
 * ⚠️ **为什么是 2^31-1，而不是「一个业务上界」**（`spec/plan-layout.md` §3.3.1）：
 *    物理字段是 u32，而 Kotlin 端用**有符号 `Int`** 承载它
 *    （TS 是 `number`、Swift 是 `UInt32`）
 *    → u32 ≥ 2^31 时 **Kotlin 读成负数、另两端读成正数** = **跨端数值差**。
 *    2^31-1 恰好是「有符号 32 位能承载的最大值」→ 负数消失，且边界值本身仍合法。
 *    「超时最多 5 分钟」是**业务选择**，写进线格式等于替客户做决定 —— 本模块不干这事。
 */
export const PLAN_MS_MAX = 2147483647;

/**
 * `deps_mask` 的取值上限（2^31 − 1 = 有符号 32 位能承载的最大值）。
 *
 * ⚠️ **它和毫秒类字段是同一个病**（`spec/plan-layout.md` §3.3.6）：
 *    Kotlin 端用**有符号 `Int`** 承载 `deps_mask`
 *    （TS 是 `number`、Swift 是 `UInt32`）
 *    → bit31 置位时 **Kotlin 读成负数、另两端读成正数** = 跨端数值差；
 *    而它落在 **Core 的依赖判定**上（`deps.toLong()` 符号扩展
 *    → 依赖永远不满足 → **那个 SDK 永远不初始化**）。
 *    2^31-1 ⇒ **bit31 必须为 0**。代价：`sdk_id 31` 不能被依赖
 *    （今天零影响 —— 枚举只注册了 0-10）。
 */
export const PLAN_DEPS_MASK_MAX = 2147483647;

// ---- 内部常量 ---------------------------------------------------------------

/** `requires_mask` 的合法位（bit0=consent，bit1=login）。 */
const REQUIRES_MASK_ALLOWED = 0b11;

/** 动态段 `field_mask` 的合法位（trigger / priority / enabled / condition_timeout_ms）。 */
const FIELD_MASK_ALLOWED = 0b1111;

/** `trigger` 的取值个数（0=consent 1=firstFrame 2=idle 3=manual）。 */
const TRIGGER_COUNT = 4;

/** `consent_mode` 的取值个数（0=att 1=cmp 2=manual）。 */
const CONSENT_MODE_COUNT = 3;

/** `on_condition_timeout` 的取值个数（0=skip 1=init_anyway）。 */
const CONDITION_TIMEOUT_COUNT = 2;

/** 动态段头长度（1 个 u32 = `override_count`）。 */
const DYNAMIC_OVERRIDE_COUNT_SIZE = 4;

// ---- 头部字段偏移（plan-layout.md §2）--------------------------------------

const HEADER_FORMAT_VERSION = 4;
const HEADER_CORE_ABI_VERSION = 6;
const HEADER_FLAGS = 8;
const HEADER_STATIC_OFFSET = 12;
const HEADER_STATIC_LEN = 16;
const HEADER_DYNAMIC_OFFSET = 20;
const HEADER_DYNAMIC_LEN = 24;
const HEADER_PLAN_ID = 28;
const HEADER_STATIC_HASH = 44;

// ---- 静态段字段偏移（plan-layout.md §3.1）-----------------------------------

const STATIC_ENTRY_COUNT = 0;
const STATIC_CONSENT_MODE = 4;
const STATIC_CONSENT_TIMEOUT_MS = 8;
const STATIC_ON_TIMEOUT_DENY = 12;
const STATIC_BUDGET_INIT_MS = 28;

// ---- entry 字段偏移（plan-layout.md §3.2）------------------------------------

const ENTRY_SDK_ID = 0;
const ENTRY_ADAPTER_ID = 4;
const ENTRY_PRIORITY = 8;
const ENTRY_TRIGGER = 12;
const ENTRY_REQUIRES_MASK = 16;
const ENTRY_ON_MAIN_THREAD = 20;
const ENTRY_TIMEOUT_MS = 24;
const ENTRY_CONDITION_TIMEOUT_MS = 28;
const ENTRY_ON_CONDITION_TIMEOUT = 32;
const ENTRY_DEPS_MASK = 36;
const ENTRY_FLAGS = 40;

// ---- override 字段偏移（plan-layout.md §4.2）--------------------------------

const OVERRIDE_SDK_ID = 0;
const OVERRIDE_FIELD_MASK = 4;
const OVERRIDE_TRIGGER = 8;
const OVERRIDE_PRIORITY = 12;
const OVERRIDE_ENABLED = 16;
const OVERRIDE_CONDITION_TIMEOUT_MS = 20;

// ---- 对外类型 ---------------------------------------------------------------

/** plan.bin 的头部（96 字节）。 */
export interface PlanHeader {
  magic: string;
  formatVersion: number;
  coreAbiVersion: number;
  flags: number;
  staticOffset: number;
  staticLen: number;
  dynamicOffset: number;
  dynamicLen: number;
  /** 十六进制文本（16 字节 → 32 个字符）。 */
  planId: string;
  /** 十六进制文本（32 字节 → 64 个字符）。 */
  staticHash: string;
}

/** 加载成功的结果。 */
export interface LoadedPlan {
  /** 逻辑计划，交给 Core。 */
  plan: RoPlan;
  /** 每个 entry 对应的 adapter_id，下标与 plan.entries 一一对应。 */
  adapterIds: number[];
  /** plan_id（十六进制文本）。 */
  planId: string;
  /** 静态段 hash（十六进制文本）。 */
  staticHash: string;
  header: PlanHeader;
}

/** 解码结果：要么加载成功，要么**整份拒绝**。 */
export type PlanLoadResult =
  | { ok: true; loaded: LoadedPlan }
  | { ok: false; reason: string };

/** 一条 entry 的形状（取自 `RoPlan`，不必再多引一个类型名）。 */
type PlanEntry = RoPlan["entries"][number];

/** 动态段的一条覆盖。 */
interface PlanOverride {
  sdkId: number;
  fieldMask: number;
  trigger: number;
  priority: number;
  enabled: number;
  conditionTimeoutMs: number;
}

// ---- 解码 -------------------------------------------------------------------

/**
 * 从字节解码一份 `plan.bin`。**任何一处对不上 → 整份拒绝，绝不部分加载。**
 *
 * @param bytes plan.bin 的原始字节。
 * @returns `{ ok: true, loaded }` 或 `{ ok: false, reason }`；**绝不抛异常**。
 */
export function loadPlan(bytes: Uint8Array): PlanLoadResult {
  try {
    return decodePlan(bytes);
  } catch (error) {
    // 兜底网：解码器对外的契约是「绝不抛异常」（fail-safe 的最后一道）。
    // 正常的畸形输入全都在下面被逐条判掉，走不到这里。
    return {
      ok: false,
      reason: `解码异常: ${error instanceof Error ? error.message : String(error)}`,
    };
  }
}

/** 构造一个拒绝结果。 */
function reject(reason: string): PlanLoadResult {
  return { ok: false, reason };
}

/** 解码本体。 */
function decodePlan(bytes: Uint8Array): PlanLoadResult {
  const length = bytes.length;
  if (length < PLAN_HEADER_SIZE) {
    return reject(`plan 太短: ${length} < ${PLAN_HEADER_SIZE}`);
  }

  // ⚠️ `DataView` 必须带上 `byteOffset` / `byteLength` ——
  //    否则传进来的 `Uint8Array` 若是某个大缓冲区的**切片**，读到的就是别人的字节。
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);

  // ---- 头部 ----
  const magic = String.fromCharCode(bytes[0], bytes[1], bytes[2], bytes[3]);
  if (magic !== PLAN_MAGIC) {
    return reject(`magic 不匹配: '${magic}' != '${PLAN_MAGIC}'`);
  }
  const formatVersion = view.getUint16(HEADER_FORMAT_VERSION, true);
  if (formatVersion !== PLAN_FORMAT_VERSION) {
    return reject(`format_version 不支持: ${formatVersion} != ${PLAN_FORMAT_VERSION}`);
  }
  const coreAbiVersion = view.getUint16(HEADER_CORE_ABI_VERSION, true);
  if (coreAbiVersion !== PLAN_CORE_ABI_VERSION) {
    return reject(
      `core_abi_version 不支持: ${coreAbiVersion} != ${PLAN_CORE_ABI_VERSION}`,
    );
  }
  const flags = view.getUint32(HEADER_FLAGS, true);
  const staticOffset = view.getUint32(HEADER_STATIC_OFFSET, true);
  const staticLen = view.getUint32(HEADER_STATIC_LEN, true);
  const dynamicOffset = view.getUint32(HEADER_DYNAMIC_OFFSET, true);
  const dynamicLen = view.getUint32(HEADER_DYNAMIC_LEN, true);

  if (staticOffset !== PLAN_HEADER_SIZE) {
    return reject(`static_offset 必须是 ${PLAN_HEADER_SIZE}，实际 ${staticOffset}`);
  }
  if (staticLen < PLAN_STATIC_HEADER_SIZE) {
    return reject(`static_len 太小: ${staticLen}`);
  }
  if (staticOffset + staticLen > length) {
    return reject(`静态段越界: ${staticOffset + staticLen} > ${length}`);
  }
  if (dynamicOffset !== staticOffset + staticLen) {
    return reject(
      `dynamic_offset 必须是 ${staticOffset + staticLen}，实际 ${dynamicOffset}`,
    );
  }
  if (dynamicOffset + dynamicLen > length) {
    return reject(`动态段越界: ${dynamicOffset + dynamicLen} > ${length}`);
  }

  // ---- 静态段 hash 校验 ----
  // 打包时算一次、端上算一次；对不上说明包被改过或损坏 → **整份拒绝**。
  const expectedHash = readHex(bytes, HEADER_STATIC_HASH, 32);
  const actualHash = sha256Hex(
    bytes.subarray(staticOffset, staticOffset + staticLen),
  );
  if (expectedHash !== actualHash) {
    return reject(`static_hash 不匹配: 期望 ${expectedHash}，实际 ${actualHash}`);
  }

  // ---- 静态段头 ----
  const entryCount = view.getUint32(staticOffset + STATIC_ENTRY_COUNT, true);
  const consentMode = view.getUint32(staticOffset + STATIC_CONSENT_MODE, true);
  const consentTimeoutMs = view.getUint32(
    staticOffset + STATIC_CONSENT_TIMEOUT_MS,
    true,
  );
  const onTimeoutDeny = view.getUint32(staticOffset + STATIC_ON_TIMEOUT_DENY, true);
  const budgetInitMs = view.getUint32(staticOffset + STATIC_BUDGET_INIT_MS, true);

  if (entryCount > PLAN_MAX_ENTRIES) {
    return reject(`entry_count 越界: ${entryCount} > ${PLAN_MAX_ENTRIES}`);
  }
  const expectedStaticLen = PLAN_STATIC_HEADER_SIZE + PLAN_ENTRY_SIZE * entryCount;
  if (staticLen !== expectedStaticLen) {
    return reject(
      `static_len 与 entry_count 不匹配: ${staticLen} != ${expectedStaticLen}`,
    );
  }
  if (consentMode >= CONSENT_MODE_COUNT) {
    return reject(`consent_mode 非法: ${consentMode}`);
  }
  // ⚠️ **取值域也是契约**（`spec/plan-layout.md` §3.3）——
  //    一个字段超出它的取值域，端上就没有确定的语义 → **整份拒绝**；
  //    **绝不允许**「截断」「取低位」「按默认值兜底」
  //    （兜底是最坏的一种：端上看起来正常，客户完全看不出发生了什么）。
  if (consentTimeoutMs > PLAN_MS_MAX) {
    return reject(`consent.timeout_ms 越界: ${consentTimeoutMs}`);
  }
  if (budgetInitMs > PLAN_MS_MAX) {
    return reject(`budget.init_budget_ms 越界: ${budgetInitMs}`);
  }

  // ---- entries ----
  const entries: PlanEntry[] = [];
  const adapterIds: number[] = [];
  for (let i = 0; i < entryCount; i += 1) {
    const base = staticOffset + PLAN_STATIC_HEADER_SIZE + PLAN_ENTRY_SIZE * i;
    const sdkId = view.getUint32(base + ENTRY_SDK_ID, true);
    const adapterId = view.getUint32(base + ENTRY_ADAPTER_ID, true);
    const priority = view.getUint32(base + ENTRY_PRIORITY, true);
    const trigger = view.getUint32(base + ENTRY_TRIGGER, true);
    const requiresMask = view.getUint32(base + ENTRY_REQUIRES_MASK, true);
    const onMainThread = view.getUint32(base + ENTRY_ON_MAIN_THREAD, true);
    const timeoutMs = view.getUint32(base + ENTRY_TIMEOUT_MS, true);
    const conditionTimeoutMs = view.getUint32(
      base + ENTRY_CONDITION_TIMEOUT_MS,
      true,
    );
    const onConditionTimeout = view.getUint32(
      base + ENTRY_ON_CONDITION_TIMEOUT,
      true,
    );
    const depsMask = view.getUint32(base + ENTRY_DEPS_MASK, true);
    const entryFlags = view.getUint32(base + ENTRY_FLAGS, true);

    if (sdkId > PLAN_MAX_SDK_ID) {
      return reject(`sdk_id 越界: ${sdkId}`);
    }
    if (adapterId > PLAN_MAX_ADAPTER_ID) {
      return reject(`adapter_id 越界: ${adapterId}`);
    }
    if (priority > PLAN_PRIORITY_MAX) {
      return reject(`entry.priority 越界: ${priority}`);
    }
    if (trigger >= TRIGGER_COUNT) {
      return reject(`trigger 非法: ${trigger}`);
    }
    if (((requiresMask & ~REQUIRES_MASK_ALLOWED) >>> 0) !== 0) {
      return reject(`requires_mask 含未知位: ${requiresMask}`);
    }
    if (timeoutMs > PLAN_MS_MAX) {
      return reject(`entry.timeout_ms 越界: ${timeoutMs}`);
    }
    if (conditionTimeoutMs > PLAN_MS_MAX) {
      return reject(`entry.condition_timeout_ms 越界: ${conditionTimeoutMs}`);
    }
    if (onConditionTimeout >= CONDITION_TIMEOUT_COUNT) {
      return reject(`on_condition_timeout 非法: ${onConditionTimeout}`);
    }
    if (depsMask > PLAN_DEPS_MASK_MAX) {
      return reject(`entry.deps_mask 越界: ${depsMask}`);
    }

    adapterIds.push(adapterId);
    entries.push({
      sdkId,
      priority,
      trigger,
      // `requires_mask` 的两个布尔被**合并**成了一个位掩码（plan-layout.md §5）→ 这里拆回来。
      requiresConsent: requiresMask & 1,
      requiresLogin: (requiresMask >>> 1) & 1,
      onMainThread,
      timeoutMs,
      conditionTimeoutMs,
      onConditionTimeout,
      depsMask,
      // `enabled` 在物理布局里是 `flags` 的 bit0（位化）。
      enabled: entryFlags & 1,
    });
  }

  // ---- 动态段（可缺省）----
  const overrides: PlanOverride[] = [];
  if (dynamicLen > 0) {
    if (dynamicLen < DYNAMIC_OVERRIDE_COUNT_SIZE) {
      return reject(`动态段太短: ${dynamicLen}`);
    }
    const overrideCount = view.getUint32(dynamicOffset, true);
    const expectedDynamicLen =
      DYNAMIC_OVERRIDE_COUNT_SIZE + PLAN_OVERRIDE_SIZE * overrideCount;
    if (dynamicLen !== expectedDynamicLen) {
      return reject(
        `dynamic_len 与 override_count 不匹配: ${dynamicLen} != ${expectedDynamicLen}`,
      );
    }
    for (let i = 0; i < overrideCount; i += 1) {
      const base =
        dynamicOffset + DYNAMIC_OVERRIDE_COUNT_SIZE + PLAN_OVERRIDE_SIZE * i;
      const sdkId = view.getUint32(base + OVERRIDE_SDK_ID, true);
      const fieldMask = view.getUint32(base + OVERRIDE_FIELD_MASK, true);
      // ⚠️ **先把这 4 个槽位读出来，再做判定** ——
      //    取值域判定要用到它们，而判定必须排在「目标 SDK 存不存在」之后。
      const trigger = view.getUint32(base + OVERRIDE_TRIGGER, true);
      const priority = view.getUint32(base + OVERRIDE_PRIORITY, true);
      const enabled = view.getUint32(base + OVERRIDE_ENABLED, true);
      const conditionTimeoutMs = view.getUint32(
        base + OVERRIDE_CONDITION_TIMEOUT_MS,
        true,
      );
      // 动态段只允许改 4 个字段；出现未知位 = 想改静态字段 → **整段拒绝**。
      if (((fieldMask & ~FIELD_MASK_ALLOWED) >>> 0) !== 0) {
        return reject(`动态段试图覆盖静态字段（field_mask=${fieldMask}）`);
      }
      if (!entries.some((entry) => entry.sdkId === sdkId)) {
        return reject(`动态段覆盖了不存在的 sdk_id: ${sdkId}`);
      }
      // ⚠️ **只有 `field_mask` 置位的字段才判取值域**（`spec/plan-layout.md` §3.3.3）——
      //    未置位的槽位里放什么都无所谓（端上根本不会读它）。
      //    这与服务端的判定**同口径** —— 否则「服务端放行、端上拒绝」就成立。
      //    · bit1 = priority
      if ((fieldMask & 0b0010) !== 0 && priority > PLAN_PRIORITY_MAX) {
        return reject(`override.priority 越界: ${priority}`);
      }
      //    · bit3 = condition_timeout_ms
      if (
        (fieldMask & 0b1000) !== 0 &&
        conditionTimeoutMs > PLAN_MS_MAX
      ) {
        return reject(`override.condition_timeout_ms 越界: ${conditionTimeoutMs}`);
      }
      overrides.push({
        sdkId,
        fieldMask,
        trigger,
        priority,
        enabled,
        conditionTimeoutMs,
      });
    }
  }

  // ---- 应用动态段覆盖 ----
  // 只允许覆盖 trigger / priority / enabled / condition_timeout_ms；
  // 同一条 entry 被多条 override 命中时，**后一条赢**（与 Kotlin 端同口径）。
  const finalEntries = entries.map((entry) => {
    let result = entry;
    for (const override of overrides) {
      if (override.sdkId !== result.sdkId) continue;
      if ((override.fieldMask & 0b0001) !== 0) {
        result = { ...result, trigger: override.trigger };
      }
      if ((override.fieldMask & 0b0010) !== 0) {
        result = { ...result, priority: override.priority };
      }
      if ((override.fieldMask & 0b0100) !== 0) {
        result = { ...result, enabled: override.enabled & 1 };
      }
      if ((override.fieldMask & 0b1000) !== 0) {
        result = { ...result, conditionTimeoutMs: override.conditionTimeoutMs };
      }
    }
    return result;
  });

  const plan: RoPlan = {
    entries: finalEntries,
    // ⚠️ 取 **解码出来的条目数**，不是头部里的原始 `entry_count` ——
    //    后者必须与 `static_len` 自洽，否则早就被拒了。
    entryCount: finalEntries.length,
    consentMode,
    consentTimeoutMs,
    onTimeoutDeny,
    initBudgetMs: budgetInitMs,
  };

  const header: PlanHeader = {
    magic,
    formatVersion,
    coreAbiVersion,
    flags,
    staticOffset,
    staticLen,
    dynamicOffset,
    dynamicLen,
    planId: readHex(bytes, HEADER_PLAN_ID, 16),
    staticHash: expectedHash,
  };

  return {
    ok: true,
    loaded: {
      plan,
      adapterIds,
      planId: header.planId,
      staticHash: header.staticHash,
      header,
    },
  };
}

/** 读一段字节的小写十六进制文本。 */
function readHex(bytes: Uint8Array, offset: number, length: number): string {
  let out = "";
  for (let i = 0; i < length; i += 1) {
    out += (bytes[offset + i] & 0xff).toString(16).padStart(2, "0");
  }
  return out;
}
