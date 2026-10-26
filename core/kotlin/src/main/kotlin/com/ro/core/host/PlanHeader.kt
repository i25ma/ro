package com.ro.core.host

/**
 * `plan.bin` 的 **头部**（`spec/plan-layout.md` §2，96 字节定长定偏移）。
 *
 * | 偏移 | 字段 | 说明 |
 * |---:|---|---|
 * | 0 | `magic` | 固定 `"ROPL"` |
 * | 4 | `format_version` | u16 = 1（物理格式版本） |
 * | 6 | `core_abi_version` | u16 = 3（Core 逻辑契约版本） |
 * | 8 | `flags` | u32 = 0（reserved） |
 * | 12 | `static_offset` | u32 = 96 |
 * | 16 | `static_len` | u32 |
 * | 20 | `dynamic_offset` | u32 = 96 + static_len |
 * | 24 | `dynamic_len` | u32（可为 0） |
 * | 28 | `plan_id` | 16 字节 |
 * | 44 | `static_hash` | sha256(静态段) |
 * | 76 | `reserved` | 20 字节，全 0 |
 */
data class PlanHeader(
    /** 固定 `"ROPL"`。 */
    val magic: String,
    /** 物理格式版本（当前支持 1）。 */
    val formatVersion: Int,
    /** Core 逻辑契约版本（当前支持 3）。 */
    val coreAbiVersion: Int,
    /** 保留标志。 */
    val flags: Int,
    /** 静态段偏移（恒为 96）。 */
    val staticOffset: Int,
    /** 静态段字节数。 */
    val staticLen: Int,
    /** 动态段偏移。 */
    val dynamicOffset: Int,
    /** 动态段字节数（可为 0）。 */
    val dynamicLen: Int,
    /** plan_id（16 字节的十六进制文本）。 */
    val planId: String,
    /** 静态段的 sha256（32 字节的十六进制文本）。 */
    val staticHash: String,
)
