// =============================================================================
// RO Cocos 绑定 —— `plan.bin` 严格解码器的单测
//
// ## 这条测试锁住什么
//
// `loadPlan` 的契约是 **fail-safe**：**任何一处对不上 → 整份计划拒绝**。
// 半份计划比没有计划更危险 —— 它会让一部分 SDK 被编排、另一部分被漏掉，
// 而客户完全看不出发生了什么。
//
// 所以测试是 **两半**：
//
// 1. **正例**：一条 / 多条 / 带动态段覆盖 → 解出来的每个字段都要对；
// 2. **反例**：每一个可能的畸形点各一条用例 → 必须 `ok === false`，
//    且 `reason` 里带对应的**关键词**（关键词是给日志看的，必须能一眼定位）。
//
// ## 为什么要自己写 plan.bin 构造器
//
// Kotlin 端有 `PlanBinaryBuilder`（`core/kotlin/src/test/.../PlanBinaryBuilder.kt`），
// 这里是它的 **TS 等价物** —— 有了它才能真正测到「严格解码」：
// **改一个字节，loader 就必须拒绝整份计划**。
//
// ⚠️ 构造器里算 `static_hash` 用的是 **Node 的 `node:crypto`**，
//    不是本包自己的 SHA-256 ——
//    这样「被测的 hash 实现」与「造 hash 的实现」是 **两个独立实现**，
//    对不上就会红。（`node:crypto` 只允许出现在测试文件里，`src/` 里没有。）
//
// ## 头部字段可以「撒谎」
//
// 构造器允许把 `static_offset` / `static_len` / `dynamic_offset` / `dynamic_len`
// 写成与真实段长不一致的值 —— 这正是畸形 plan 的来源。
// 但 **文件本身的长度只由真实段长决定** —— 头部说谎不会让文件凭空变长，
// 否则「越界」这一类用例就永远触发不了。
// =============================================================================

import { test } from "node:test";
import assert from "node:assert/strict";
import { createHash } from "node:crypto";

import {
  PLAN_CORE_ABI_VERSION,
  PLAN_ENTRY_SIZE,
  PLAN_FORMAT_VERSION,
  PLAN_HEADER_SIZE,
  PLAN_MAGIC,
  PLAN_MAX_ADAPTER_ID,
  PLAN_MAX_ENTRIES,
  PLAN_MAX_SDK_ID,
  PLAN_OVERRIDE_SIZE,
  PLAN_STATIC_HEADER_SIZE,
  loadPlan,
} from "../src/plan.ts";
import type { PlanLoadResult } from "../src/plan.ts";

// =============================================================================
// plan.bin 构造器（等价于 Kotlin 的 `PlanBinaryBuilder`）
// =============================================================================

/** 一条 entry 的构造参数。 */
interface BuilderEntry {
  sdkId: number;
  adapterId?: number;
  priority?: number;
  trigger?: number;
  requiresMask?: number;
  onMainThread?: number;
  timeoutMs?: number;
  conditionTimeoutMs?: number;
  onConditionTimeout?: number;
  depsMask?: number;
  flags?: number;
}

/** 一条动态段覆盖的构造参数。 */
interface BuilderOverride {
  sdkId: number;
  fieldMask: number;
  trigger?: number;
  priority?: number;
  enabled?: number;
  conditionTimeoutMs?: number;
}

/** 构造器的可选项。 */
interface BuildOptions {
  entries: BuilderEntry[];
  /** 头部里的 `entry_count`（可以故意写错，用来测非法计划）。 */
  entryCount?: number;
  consentMode?: number;
  consentTimeoutMs?: number;
  onTimeoutDeny?: number;
  budgetInitMs?: number;
  formatVersion?: number;
  coreAbiVersion?: number;
  magic?: string;
  /** `plan_id` 的十六进制文本（32 个字符）。 */
  planId?: string;
  /** 头部里写的 `static_offset`（默认 96）。 */
  staticOffset?: number;
  /** 头部里写的 `static_len`（默认 = 真实长度）。 */
  staticLen?: number;
  /** 头部里写的 `dynamic_offset`（默认 = `static_offset + static_len`）。 */
  dynamicOffset?: number;
  /** 头部里写的 `dynamic_len`（默认 = 真实长度）。 */
  dynamicLen?: number;
  dynamicOverrides?: BuilderOverride[];
  /** 把 `static_hash` 写错（模拟包被改过）。 */
  corruptHash?: boolean;
}

/** 字节写入器（只写小端，与 plan.bin 的端序一致）。 */
class ByteWriter {
  private readonly bytes: number[] = [];

  /** 写一个 u32（小端）。 */
  u32(value: number): void {
    const v = value >>> 0;
    this.bytes.push(v & 0xff, (v >>> 8) & 0xff, (v >>> 16) & 0xff, (v >>> 24) & 0xff);
  }

  /** 写一个 u16（小端）。 */
  u16(value: number): void {
    const v = value & 0xffff;
    this.bytes.push(v & 0xff, (v >>> 8) & 0xff);
  }

  /** 结果。 */
  toUint8Array(): Uint8Array {
    return Uint8Array.from(this.bytes);
  }
}

/** 把十六进制文本写进字节数组（定长，不足补 0，超出截断）。 */
function writeHex(target: Uint8Array, offset: number, hex: string, byteLength: number): void {
  for (let i = 0; i < byteLength; i += 1) {
    const pair = hex.slice(i * 2, i * 2 + 2);
    target[offset + i] = pair.length === 2 ? parseInt(pair, 16) & 0xff : 0;
  }
}

/** 拼出一份 `plan.bin`。 */
function buildPlan(options: BuildOptions): Uint8Array {
  // ---- 静态段 ----
  const staticWriter = new ByteWriter();
  staticWriter.u32(options.entryCount ?? options.entries.length);
  staticWriter.u32(options.consentMode ?? 0);
  staticWriter.u32(options.consentTimeoutMs ?? 800);
  staticWriter.u32(options.onTimeoutDeny ?? 1);
  staticWriter.u32(0); // on_deny
  staticWriter.u32(0); // on_revoke
  staticWriter.u32(0); // budget_cold_start_p95_ms
  staticWriter.u32(options.budgetInitMs ?? 350); // budget_init_ms
  staticWriter.u32(0); // budget_size_kb
  staticWriter.u32(0); // budget_init_timeout_ms
  for (const entry of options.entries) {
    staticWriter.u32(entry.sdkId);
    staticWriter.u32(entry.adapterId ?? 0);
    staticWriter.u32(entry.priority ?? 100);
    staticWriter.u32(entry.trigger ?? 1);
    staticWriter.u32(entry.requiresMask ?? 0);
    staticWriter.u32(entry.onMainThread ?? 0);
    staticWriter.u32(entry.timeoutMs ?? 200);
    staticWriter.u32(entry.conditionTimeoutMs ?? 0);
    staticWriter.u32(entry.onConditionTimeout ?? 0);
    staticWriter.u32(entry.depsMask ?? 0);
    staticWriter.u32(entry.flags ?? 1);
  }
  const staticSegment = staticWriter.toUint8Array();

  // ---- 动态段 ----
  const dynamicWriter = new ByteWriter();
  const overrides = options.dynamicOverrides ?? [];
  if (overrides.length > 0) {
    dynamicWriter.u32(overrides.length);
    for (const override of overrides) {
      dynamicWriter.u32(override.sdkId);
      dynamicWriter.u32(override.fieldMask);
      dynamicWriter.u32(override.trigger ?? 0);
      dynamicWriter.u32(override.priority ?? 0);
      dynamicWriter.u32(override.enabled ?? 1);
      dynamicWriter.u32(override.conditionTimeoutMs ?? 0);
    }
  }
  const dynamicSegment = dynamicWriter.toUint8Array();

  // ---- 头部 ----
  const staticOffset = options.staticOffset ?? PLAN_HEADER_SIZE;
  const staticLen = options.staticLen ?? staticSegment.length;
  const dynamicOffset = options.dynamicOffset ?? staticOffset + staticLen;
  const dynamicLen = options.dynamicLen ?? dynamicSegment.length;

  // 文件总长由 **真实段长** 决定 —— 头部说谎不会让文件凭空变长。
  const total = Math.max(
    PLAN_HEADER_SIZE,
    staticOffset + staticSegment.length,
    dynamicOffset + dynamicSegment.length,
  );
  const out = new Uint8Array(total);
  const view = new DataView(out.buffer);

  const magic = options.magic ?? PLAN_MAGIC;
  for (let i = 0; i < 4; i += 1) {
    out[i] = magic.charCodeAt(i) & 0xff;
  }
  view.setUint16(4, options.formatVersion ?? PLAN_FORMAT_VERSION, true);
  view.setUint16(6, options.coreAbiVersion ?? PLAN_CORE_ABI_VERSION, true);
  view.setUint32(8, 0, true); // flags
  view.setUint32(12, staticOffset, true);
  view.setUint32(16, staticLen, true);
  view.setUint32(20, dynamicOffset, true);
  view.setUint32(24, dynamicLen, true);
  writeHex(out, 28, options.planId ?? "0".repeat(32), 16); // plan_id
  // static_hash 稍后填（必须对 **头部声称的** 那一段算）。
  // reserved（76..96）保持全 0。

  out.set(staticSegment, staticOffset);
  if (dynamicSegment.length > 0) {
    out.set(dynamicSegment, dynamicOffset);
  }

  // ---- static_hash ----
  // 对 **头部声称的** `[static_offset, static_offset + static_len)` 算 ——
  // 端上 loader 也是这么算的，两者必须同口径。
  const hash = createHash("sha256")
    .update(out.subarray(staticOffset, Math.min(staticOffset + staticLen, out.length)))
    .digest();
  if (options.corruptHash) {
    hash[0] = (hash[0] + 1) & 0xff;
  }
  out.set(hash, 44);

  return out;
}

/** 改写头部里的一个 u32 字段（用来制造「头部与真实段长不一致」）。 */
function patchU32(bytes: Uint8Array, offset: number, value: number): Uint8Array {
  const copy = bytes.slice();
  new DataView(copy.buffer).setUint32(offset, value, true);
  return copy;
}

/** 在文件尾部追加若干字节（让文件比头部声称的更长）。 */
function withTail(bytes: Uint8Array, extra: number): Uint8Array {
  const out = new Uint8Array(bytes.length + extra);
  out.set(bytes);
  return out;
}

/** 断言「整份拒绝」，并检查 `reason` 里带上了预期的关键词。 */
function assertRejected(result: PlanLoadResult, keyword: string): string {
  if (result.ok) {
    assert.fail("本应被拒绝，却加载成功了");
  }
  assert.ok(
    result.reason.includes(keyword),
    `拒绝原因里没有关键词「${keyword}」：${result.reason}`,
  );
  return result.reason;
}

// =============================================================================
// 正例
// =============================================================================

test("常量与 Kotlin 端同名同值", () => {
  assert.equal(PLAN_MAGIC, "ROPL");
  assert.equal(PLAN_FORMAT_VERSION, 1);
  assert.equal(PLAN_CORE_ABI_VERSION, 3);
  assert.equal(PLAN_HEADER_SIZE, 96);
  assert.equal(PLAN_STATIC_HEADER_SIZE, 40);
  assert.equal(PLAN_ENTRY_SIZE, 44);
  assert.equal(PLAN_OVERRIDE_SIZE, 24);
  assert.equal(PLAN_MAX_ENTRIES, 32);
  assert.equal(PLAN_MAX_SDK_ID, 31);
  assert.equal(PLAN_MAX_ADAPTER_ID, 31);
});

test("正例：一条 entry —— 每个字段都要对上", () => {
  const bytes = buildPlan({
    entries: [
      {
        sdkId: 3,
        adapterId: 7,
        priority: 42,
        trigger: 2,
        requiresMask: 0b11,
        onMainThread: 1,
        timeoutMs: 1500,
        conditionTimeoutMs: 250,
        onConditionTimeout: 1,
        depsMask: 0b101,
        flags: 0b1,
      },
    ],
    planId: "0123456789abcdef0123456789abcdef",
  });
  const result = loadPlan(bytes);
  if (!result.ok) assert.fail(`本应加载成功：${result.reason}`);
  const { loaded } = result;

  assert.deepEqual(loaded.plan.entries, [
    {
      sdkId: 3,
      priority: 42,
      trigger: 2,
      // requires_mask 的两个布尔被合并成一个位掩码 → 这里要拆回来。
      requiresConsent: 1,
      requiresLogin: 1,
      onMainThread: 1,
      timeoutMs: 1500,
      conditionTimeoutMs: 250,
      onConditionTimeout: 1,
      depsMask: 0b101,
      enabled: 1,
    },
  ]);
  assert.deepEqual(loaded.adapterIds, [7]);
  assert.equal(loaded.plan.entryCount, 1);
  assert.equal(loaded.plan.entryCount, loaded.plan.entries.length);
  assert.equal(loaded.plan.consentMode, 0);
  assert.equal(loaded.plan.consentTimeoutMs, 800);
  assert.equal(loaded.plan.onTimeoutDeny, 1);
  assert.equal(loaded.plan.initBudgetMs, 350);

  assert.equal(loaded.planId, "0123456789abcdef0123456789abcdef");
  assert.equal(loaded.header.magic, "ROPL");
  assert.equal(loaded.header.formatVersion, 1);
  assert.equal(loaded.header.coreAbiVersion, 3);
  assert.equal(loaded.header.flags, 0);
  assert.equal(loaded.header.staticOffset, 96);
  assert.equal(loaded.header.staticLen, PLAN_STATIC_HEADER_SIZE + PLAN_ENTRY_SIZE);
  assert.equal(loaded.header.dynamicOffset, 96 + PLAN_STATIC_HEADER_SIZE + PLAN_ENTRY_SIZE);
  assert.equal(loaded.header.dynamicLen, 0);
  assert.equal(loaded.header.planId, loaded.planId);
  assert.equal(loaded.header.staticHash, loaded.staticHash);
  assert.match(loaded.staticHash, /^[0-9a-f]{64}$/);
  // static_hash 必须等于 **真实静态段** 的 sha256（Node 独立算一遍）。
  const expectedHash = createHash("sha256")
    .update(bytes.subarray(96, 96 + PLAN_STATIC_HEADER_SIZE + PLAN_ENTRY_SIZE))
    .digest("hex");
  assert.equal(loaded.staticHash, expectedHash);
});

test("正例：多条 entry —— 顺序原样保留，requires_mask / flags 的位要拆对", () => {
  const bytes = buildPlan({
    entries: [
      {
        sdkId: 0,
        adapterId: 1,
        priority: 100,
        trigger: 0,
        requiresMask: 0b01,
        timeoutMs: 200,
        depsMask: 0,
        flags: 1,
      },
      {
        sdkId: 1,
        adapterId: 2,
        priority: 200,
        trigger: 1,
        requiresMask: 0b10,
        onMainThread: 1,
        timeoutMs: 500,
        conditionTimeoutMs: 300,
        onConditionTimeout: 1,
        depsMask: 0b01,
        flags: 1,
      },
      {
        sdkId: 2,
        adapterId: 3,
        priority: 50,
        trigger: 3,
        requiresMask: 0,
        timeoutMs: 100,
        depsMask: 0b10,
        flags: 0,
      },
    ],
  });
  const result = loadPlan(bytes);
  if (!result.ok) assert.fail(`本应加载成功：${result.reason}`);
  const { loaded } = result;

  assert.equal(loaded.plan.entries.length, 3);
  assert.equal(loaded.plan.entryCount, 3);
  assert.equal(loaded.plan.entryCount, loaded.plan.entries.length);
  // 顺序 = 物理顺序（拓扑序），Core 不重排。
  assert.deepEqual(
    loaded.plan.entries.map((entry) => entry.sdkId),
    [0, 1, 2],
  );
  assert.deepEqual(loaded.adapterIds, [1, 2, 3]);

  assert.equal(loaded.plan.entries[0].requiresConsent, 1);
  assert.equal(loaded.plan.entries[0].requiresLogin, 0);
  assert.equal(loaded.plan.entries[1].requiresConsent, 0);
  assert.equal(loaded.plan.entries[1].requiresLogin, 1);
  assert.equal(loaded.plan.entries[2].requiresConsent, 0);
  assert.equal(loaded.plan.entries[2].requiresLogin, 0);

  // `enabled` 是物理 `flags` 的 bit0（位化）—— flags 全 0 → 禁用。
  assert.equal(loaded.plan.entries[0].enabled, 1);
  assert.equal(loaded.plan.entries[1].enabled, 1);
  assert.equal(loaded.plan.entries[2].enabled, 0);

  assert.equal(loaded.plan.entries[1].onMainThread, 1);
  assert.equal(loaded.plan.entries[1].conditionTimeoutMs, 300);
  assert.equal(loaded.plan.entries[1].onConditionTimeout, 1);
  assert.equal(loaded.plan.entries[1].depsMask, 0b01);
  assert.equal(loaded.plan.entries[2].depsMask, 0b10);
});

test("正例：动态段只改被允许的字段（trigger / priority / enabled / condition_timeout_ms）", () => {
  const base = buildPlan({
    entries: [{ sdkId: 0, adapterId: 4, priority: 100, trigger: 1, conditionTimeoutMs: 0, flags: 1 }],
  });
  const patched = buildPlan({
    entries: [{ sdkId: 0, adapterId: 4, priority: 100, trigger: 1, conditionTimeoutMs: 0, flags: 1 }],
    dynamicOverrides: [
      {
        sdkId: 0,
        // bit0=trigger bit1=priority bit2=enabled bit3=condition_timeout_ms
        fieldMask: 0b1111,
        trigger: 3,
        priority: 500,
        enabled: 0,
        conditionTimeoutMs: 1234,
      },
    ],
  });

  const before = loadPlan(base);
  if (!before.ok) assert.fail(`本应加载成功：${before.reason}`);
  assert.equal(before.loaded.plan.entries[0].trigger, 1);
  assert.equal(before.loaded.plan.entries[0].priority, 100);
  assert.equal(before.loaded.plan.entries[0].enabled, 1);
  assert.equal(before.loaded.plan.entries[0].conditionTimeoutMs, 0);
  assert.equal(before.loaded.header.dynamicLen, 0);

  const after = loadPlan(patched);
  if (!after.ok) assert.fail(`本应加载成功：${after.reason}`);
  const entry = after.loaded.plan.entries[0];
  assert.equal(entry.trigger, 3, "trigger 没被覆盖");
  assert.equal(entry.priority, 500, "priority 没被覆盖");
  assert.equal(entry.enabled, 0, "enabled 没被覆盖");
  assert.equal(entry.conditionTimeoutMs, 1234, "condition_timeout_ms 没被覆盖");
  // 未被覆盖的字段保持原值。
  assert.equal(entry.sdkId, 0);
  assert.equal(entry.timeoutMs, 200);
  assert.equal(entry.requiresConsent, 0);
  assert.equal(entry.requiresLogin, 0);
  assert.equal(entry.depsMask, 0);
  // `adapter_id` 不属于可覆盖字段 → 原样透出。
  assert.deepEqual(after.loaded.adapterIds, [4]);
  // 动态段的长度要写进头部。
  assert.equal(after.loaded.header.dynamicLen, 4 + PLAN_OVERRIDE_SIZE);
  assert.equal(after.loaded.plan.entryCount, 1);
});

test("正例：动态段只覆盖部分字段时，其余字段保持原值", () => {
  const bytes = buildPlan({
    entries: [
      { sdkId: 0, priority: 100, trigger: 1, conditionTimeoutMs: 77, flags: 1 },
    ],
    dynamicOverrides: [{ sdkId: 0, fieldMask: 0b0010, priority: 321 }],
  });
  const result = loadPlan(bytes);
  if (!result.ok) assert.fail(`本应加载成功：${result.reason}`);
  const entry = result.loaded.plan.entries[0];
  assert.equal(entry.priority, 321, "priority 没被覆盖");
  assert.equal(entry.trigger, 1, "trigger 不该被改");
  assert.equal(entry.conditionTimeoutMs, 77, "condition_timeout_ms 不该被改");
  assert.equal(entry.enabled, 1, "enabled 不该被改");
});

// =============================================================================
// 反例：每一个畸形点一条用例
// =============================================================================

test("反例：字节太短", () => {
  assertRejected(loadPlan(new Uint8Array(10)), "太短");
  assertRejected(loadPlan(new Uint8Array(0)), "太短");
});

test("反例：magic 错", () => {
  const bytes = buildPlan({ entries: [{ sdkId: 0 }], magic: "ROPX" });
  assertRejected(loadPlan(bytes), "magic");
});

test("反例：format_version 不支持", () => {
  const bytes = buildPlan({ entries: [{ sdkId: 0 }], formatVersion: 2 });
  assertRejected(loadPlan(bytes), "format_version");
});

test("反例：core_abi_version 不支持", () => {
  const bytes = buildPlan({ entries: [{ sdkId: 0 }], coreAbiVersion: 2 });
  assertRejected(loadPlan(bytes), "core_abi_version");
});

test("反例：static_offset 不是 96", () => {
  const bytes = buildPlan({ entries: [{ sdkId: 0 }], staticOffset: 100 });
  assertRejected(loadPlan(bytes), "static_offset");
});

test("反例：static_len 太小", () => {
  const bytes = buildPlan({ entries: [{ sdkId: 0 }], staticLen: 8 });
  assertRejected(loadPlan(bytes), "static_len");
});

test("反例：静态段越界（文件比头部声称的短）", () => {
  const bytes = buildPlan({ entries: [{ sdkId: 0 }] });
  assertRejected(loadPlan(bytes.slice(0, bytes.length - 1)), "静态段越界");
});

test("反例：dynamic_offset 不对", () => {
  const bytes = buildPlan({
    entries: [{ sdkId: 0 }],
    dynamicOffset: PLAN_HEADER_SIZE + PLAN_STATIC_HEADER_SIZE + PLAN_ENTRY_SIZE + 4,
  });
  assertRejected(loadPlan(bytes), "dynamic_offset");
});

test("反例：动态段越界（文件比头部声称的短）", () => {
  const bytes = buildPlan({
    entries: [{ sdkId: 0 }],
    dynamicOverrides: [{ sdkId: 0, fieldMask: 0b0001, trigger: 2 }],
  });
  // 只改头部里的 dynamic_len → 文件长度不变，但头部声称的动态段更长。
  const patched = patchU32(bytes, 24, 100);
  assertRejected(loadPlan(patched), "动态段越界");
});

test("反例：static_hash 不匹配（包被改过一个字节）", () => {
  const bytes = buildPlan({ entries: [{ sdkId: 0 }], corruptHash: true });
  assertRejected(loadPlan(bytes), "static_hash");
});

test("反例：entry_count 越界", () => {
  const bytes = buildPlan({ entries: [{ sdkId: 0 }], entryCount: 33 });
  assertRejected(loadPlan(bytes), "entry_count");
});

test("反例：static_len 与 entry_count 不匹配", () => {
  const bytes = buildPlan({
    entries: [{ sdkId: 0 }],
    // 真实静态段是 40 + 44 字节，头里写 40 → 与 entry_count = 1 自相矛盾。
    staticLen: PLAN_STATIC_HEADER_SIZE,
  });
  assertRejected(loadPlan(bytes), "static_len");
});

test("反例：consent_mode 非法", () => {
  const bytes = buildPlan({ entries: [{ sdkId: 0 }], consentMode: 3 });
  assertRejected(loadPlan(bytes), "consent_mode");
});

test("反例：sdk_id 越界", () => {
  const bytes = buildPlan({ entries: [{ sdkId: PLAN_MAX_SDK_ID + 1 }] });
  assertRejected(loadPlan(bytes), "sdk_id");
});

test("反例：adapter_id 越界", () => {
  const bytes = buildPlan({ entries: [{ sdkId: 0, adapterId: PLAN_MAX_ADAPTER_ID + 1 }] });
  assertRejected(loadPlan(bytes), "adapter_id");
});

test("反例：trigger 非法", () => {
  const bytes = buildPlan({ entries: [{ sdkId: 0, trigger: 4 }] });
  assertRejected(loadPlan(bytes), "trigger");
});

test("反例：requires_mask 含未知位", () => {
  const bytes = buildPlan({ entries: [{ sdkId: 0, requiresMask: 0b100 }] });
  assertRejected(loadPlan(bytes), "requires_mask");
});

test("反例：on_condition_timeout 非法", () => {
  const bytes = buildPlan({ entries: [{ sdkId: 0, onConditionTimeout: 2 }] });
  assertRejected(loadPlan(bytes), "on_condition_timeout");
});

test("反例：动态段 field_mask 含未知位（试图覆盖静态字段）", () => {
  const bytes = buildPlan({
    entries: [{ sdkId: 0 }],
    // bit4 不存在：deps_mask / requires_mask 等静态字段 **没有** 可覆盖位。
    dynamicOverrides: [{ sdkId: 0, fieldMask: 0b10000 }],
  });
  const reason = assertRejected(loadPlan(bytes), "field_mask");
  assert.ok(reason.includes("静态字段"), `拒绝原因应说明是静态字段：${reason}`);
});

test("反例：动态段覆盖了不存在的 sdk_id", () => {
  const bytes = buildPlan({
    entries: [{ sdkId: 0 }],
    dynamicOverrides: [{ sdkId: 7, fieldMask: 0b0001, trigger: 2 }],
  });
  const reason = assertRejected(loadPlan(bytes), "sdk_id");
  assert.ok(reason.includes("不存在"), `拒绝原因应说明是不存在的 sdk_id：${reason}`);
});

test("反例：dynamic_len 与 override_count 不匹配", () => {
  const bytes = buildPlan({
    entries: [{ sdkId: 0 }],
    dynamicOverrides: [{ sdkId: 0, fieldMask: 0b0001, trigger: 2 }],
  });
  // 头部说 dynamic_len = 32，段里写的 override_count = 1（= 4 + 24 = 28）。
  // 文件尾部补 4 字节 → 不触发「动态段越界」，而是触发长度自洽性检查。
  const patched = withTail(patchU32(bytes, 24, 32), 4);
  assertRejected(loadPlan(patched), "override_count");
});

test("反例：动态段太短（装不下 override_count）", () => {
  const bytes = buildPlan({ entries: [{ sdkId: 0 }] });
  // 头部说 dynamic_len = 2，文件尾部补 2 字节 → 不触发「动态段越界」，
  // 而是触发「动态段装不下 override_count」。
  const patched = withTail(patchU32(bytes, 24, 2), 2);
  assertRejected(loadPlan(patched), "动态段太短");
});

test("反例：第二条 entry 非法 → 整份拒绝（绝不部分加载）", () => {
  const bytes = buildPlan({
    entries: [
      { sdkId: 0, adapterId: 1 },
      { sdkId: 1, adapterId: 2, trigger: 99 },
    ],
  });
  const reason = assertRejected(loadPlan(bytes), "trigger");
  assert.ok(reason.length > 0);
});

test("反例：任意垃圾字节 → 拒绝且不抛异常", () => {
  const garbage = new Uint8Array(200);
  for (let i = 0; i < garbage.length; i += 1) {
    garbage[i] = (i * 37 + 11) & 0xff;
  }
  assertRejected(loadPlan(garbage), "magic");
});
