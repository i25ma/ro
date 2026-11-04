package com.ro.test

import java.io.ByteArrayOutputStream

/**
 * **测试用的 `plan.bin` 构造器**（按 `spec/plan-layout.md` 的字节布局）。
 *
 * 有了它才能真正测到「严格解码」：改一个字节，loader 就必须拒绝整份计划。
 */
class PlanBinaryBuilder {

    /** 一条 entry。 */
    data class Entry(
        val sdkId: Int,
        val adapterId: Int = 0,
        val priority: Int = 100,
        val trigger: Int = 1,
        val requiresMask: Int = 0,
        val onMainThread: Int = 0,
        val timeoutMs: Int = 200,
        val conditionTimeoutMs: Int = 0,
        val onConditionTimeout: Int = 0,
        val depsMask: Int = 0,
        val flags: Int = 1,
    )

    /** 一条动态段覆盖。 */
    data class Override(
        val sdkId: Int,
        val fieldMask: Int,
        val trigger: Int = 0,
        val priority: Int = 0,
        val enabled: Int = 1,
        val conditionTimeoutMs: Int = 0,
    )

    /**
     * 拼出一份 `plan.bin`。
     *
     * @param entryCount 头部里的 `entry_count`（可以故意写错，用来测非法计划）。
     * @param dynamicOverrideCount 动态段头里的 `override_count`（`null` = 按实际条数写；
     *   可以故意写错，用来测非法计划——比如写一个 u32 ≥ 2^31 的回绕值）。
     * @param corruptHash 把 `static_hash` 写错（模拟包被改过）。
     * @param overrides 动态段覆盖（空 = 无动态段）。
     */
    fun build(
        entries: List<Entry>,
        entryCount: Int = entries.size,
        consentMode: Int = 0,
        consentTimeoutMs: Int = 800,
        onTimeoutDeny: Int = 1,
        budgetInitMs: Int = 350,
        formatVersion: Int = 1,
        coreAbiVersion: Int = 3,
        dynamicOverrides: List<Override> = emptyList(),
        dynamicOverrideCount: Int? = null,
        corruptHash: Boolean = false,
    ): ByteArray {
        // ---- 静态段 ----
        val staticOut = ByteArrayOutputStream()
        writeU32(staticOut, entryCount)
        writeU32(staticOut, consentMode)
        writeU32(staticOut, consentTimeoutMs)
        writeU32(staticOut, onTimeoutDeny)
        writeU32(staticOut, 0) // on_deny
        writeU32(staticOut, 0) // on_revoke
        writeU32(staticOut, 0) // budget_cold_start_p95_ms
        writeU32(staticOut, budgetInitMs) // budget_init_ms
        writeU32(staticOut, 0) // budget_size_kb
        writeU32(staticOut, 0) // budget_init_timeout_ms
        for (e in entries) {
            writeU32(staticOut, e.sdkId)
            writeU32(staticOut, e.adapterId)
            writeU32(staticOut, e.priority)
            writeU32(staticOut, e.trigger)
            writeU32(staticOut, e.requiresMask)
            writeU32(staticOut, e.onMainThread)
            writeU32(staticOut, e.timeoutMs)
            writeU32(staticOut, e.conditionTimeoutMs)
            writeU32(staticOut, e.onConditionTimeout)
            writeU32(staticOut, e.depsMask)
            writeU32(staticOut, e.flags)
        }
        val staticSegment = staticOut.toByteArray()

        // ---- 动态段 ----
        val dynamicOut = ByteArrayOutputStream()
        if (dynamicOverrides.isNotEmpty() || dynamicOverrideCount != null) {
            // `dynamicOverrideCount` 允许故意写错（测非法计划）；`null` = 按实际条数写。
            writeU32(dynamicOut, dynamicOverrideCount ?: dynamicOverrides.size)
            for (o in dynamicOverrides) {
                writeU32(dynamicOut, o.sdkId)
                writeU32(dynamicOut, o.fieldMask)
                writeU32(dynamicOut, o.trigger)
                writeU32(dynamicOut, o.priority)
                writeU32(dynamicOut, o.enabled)
                writeU32(dynamicOut, o.conditionTimeoutMs)
            }
        }
        val dynamicSegment = dynamicOut.toByteArray()

        // ---- 头部 ----
        val out = ByteArrayOutputStream()
        out.write("ROPL".toByteArray(Charsets.US_ASCII))
        writeU16(out, formatVersion)
        writeU16(out, coreAbiVersion)
        writeU32(out, 0) // flags
        writeU32(out, 96) // static_offset
        writeU32(out, staticSegment.size) // static_len
        writeU32(out, 96 + staticSegment.size) // dynamic_offset
        writeU32(out, dynamicSegment.size) // dynamic_len
        out.write(ByteArray(16)) // plan_id
        val hash = sha256(staticSegment)
        if (corruptHash) hash[0] = (hash[0] + 1).toByte()
        out.write(hash)
        out.write(ByteArray(20)) // reserved
        out.write(staticSegment)
        out.write(dynamicSegment)
        return out.toByteArray()
    }

    private fun writeU16(out: ByteArrayOutputStream, value: Int) {
        out.write(value and 0xFF)
        out.write((value ushr 8) and 0xFF)
    }

    private fun writeU32(out: ByteArrayOutputStream, value: Int) {
        out.write(value and 0xFF)
        out.write((value ushr 8) and 0xFF)
        out.write((value ushr 16) and 0xFF)
        out.write((value ushr 24) and 0xFF)
    }

    private fun sha256(bytes: ByteArray): ByteArray {
        val digest = java.security.MessageDigest.getInstance("SHA-256")
        return digest.digest(bytes)
    }
}
