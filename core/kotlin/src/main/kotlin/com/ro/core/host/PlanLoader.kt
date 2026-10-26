package com.ro.core.host

import com.ro.core.RoConditionTimeout
import com.ro.core.RoConsentMode
import com.ro.core.RoPlan
import com.ro.core.RoSdkEntry
import com.ro.core.RoTrigger
import java.io.File
import java.security.MessageDigest

/**
 * `plan.bin` 的 **严格解码器**（`spec/plan-layout.md`）。
 *
 * ## 端上加载规则（fail-safe，不可协商 —— plan-layout.md §2.1）
 *
 * 1. 校验 `magic` + `format_version` + `core_abi_version` → 任一不匹配 → **整个 plan 拒绝**；
 * 2. 校验 `static_hash` 与包内静态段一致 → 不一致 → **整个 plan 拒绝**；
 * 3. 以上任一失败 → **降级为「全部手动初始化」**（客户的老路径兜底），**绝不允许崩溃**；
 * 4. 动态段可缺省 → 按静态段正常工作；
 * 5. 动态段只允许修改 `trigger` / `priority` / `enabled` / `condition_timeout_ms`。
 *
 * ## 「严格」的含义
 *
 * **任何一处对不上 → 整份计划拒绝**（返回 [PlanLoadResult.Rejected]），
 * **绝不部分加载**：半份计划比没有计划更危险——它会让一部分 SDK 被编排、
 * 另一部分被漏掉，而客户完全看不出发生了什么。
 */
object PlanLoader {

    /** 魔数 `"ROPL"`。 */
    const val MAGIC = "ROPL"

    /** 支持的物理格式版本。 */
    const val FORMAT_VERSION = 1

    /** 支持的 Core 逻辑契约版本。 */
    const val CORE_ABI_VERSION = 3

    /** 头部长度（字节）。 */
    const val HEADER_SIZE = 96

    /** 静态段头长度（10 个 u32）。 */
    const val STATIC_HEADER_SIZE = 40

    /** 单条 entry 的长度（11 个 u32）。 */
    const val ENTRY_SIZE = 44

    /** 单条 override 的长度（6 个 u32）。 */
    const val OVERRIDE_SIZE = 24

    /** entries 条数上限（`sdk_id` 位掩码宽度）。 */
    const val MAX_ENTRIES = 32

    /** `requires_mask` 的合法位。 */
    private const val REQUIRES_MASK_ALLOWED = 0b11

    /** 动态段 `field_mask` 的合法位（trigger / priority / enabled / condition_timeout_ms）。 */
    private const val FIELD_MASK_ALLOWED = 0b1111

    /** 解码结果。 */
    sealed class PlanLoadResult {
        /** 加载成功。 */
        class Loaded(
            /** 逻辑计划（交给 Core）。 */
            val plan: RoPlan,
            /** 头部。 */
            val header: PlanHeader,
            /** 每个 entry 对应的 `adapter_id`（下标与 `plan.entries` 一一对应）。 */
            val adapterIds: IntArray,
            /** plan_id（十六进制文本）。 */
            val planId: String,
        ) : PlanLoadResult()

        /**
         * 加载失败 → **fail-safe 降级**：宿主改走「全部手动初始化」的老路径。
         *
         * @property reason 人类可读的拒绝原因（只用于日志，不影响 SDK 功能）。
         */
        class Rejected(val reason: String) : PlanLoadResult()
    }

    /** 从文件加载。 */
    fun load(file: File): PlanLoadResult {
        if (!file.isFile) return PlanLoadResult.Rejected("plan 文件不存在: ${file.path}")
        return load(file.readBytes())
    }

    /** 从字节数组加载。 */
    fun load(bytes: ByteArray): PlanLoadResult {
        if (bytes.size < HEADER_SIZE) {
            return PlanLoadResult.Rejected("plan 太短: ${bytes.size} < $HEADER_SIZE")
        }

        val magic = String(bytes, 0, 4, Charsets.US_ASCII)
        if (magic != MAGIC) {
            return PlanLoadResult.Rejected("magic 不匹配: '$magic' != '$MAGIC'")
        }
        val formatVersion = readU16(bytes, 4)
        if (formatVersion != FORMAT_VERSION) {
            return PlanLoadResult.Rejected("format_version 不支持: $formatVersion != $FORMAT_VERSION")
        }
        val coreAbiVersion = readU16(bytes, 6)
        if (coreAbiVersion != CORE_ABI_VERSION) {
            return PlanLoadResult.Rejected("core_abi_version 不支持: $coreAbiVersion != $CORE_ABI_VERSION")
        }
        val flags = readU32(bytes, 8)
        val staticOffset = readU32(bytes, 12)
        val staticLen = readU32(bytes, 16)
        val dynamicOffset = readU32(bytes, 20)
        val dynamicLen = readU32(bytes, 24)

        if (staticOffset != HEADER_SIZE) {
            return PlanLoadResult.Rejected("static_offset 必须是 $HEADER_SIZE，实际 $staticOffset")
        }
        if (staticLen < STATIC_HEADER_SIZE) {
            return PlanLoadResult.Rejected("static_len 太小: $staticLen")
        }
        if (staticOffset + staticLen > bytes.size) {
            return PlanLoadResult.Rejected("静态段越界: ${staticOffset + staticLen} > ${bytes.size}")
        }
        if (dynamicOffset != staticOffset + staticLen) {
            return PlanLoadResult.Rejected("dynamic_offset 必须是 ${staticOffset + staticLen}，实际 $dynamicOffset")
        }
        if (dynamicOffset + dynamicLen > bytes.size) {
            return PlanLoadResult.Rejected("动态段越界: ${dynamicOffset + dynamicLen} > ${bytes.size}")
        }

        // 静态段 hash 校验：打包时算一次、端上算一次，对不上说明包被改过或损坏。
        val expectedHash = readHex(bytes, 44, 32)
        val actualHash = sha256Hex(bytes, staticOffset, staticLen)
        if (expectedHash != actualHash) {
            return PlanLoadResult.Rejected("static_hash 不匹配: 期望 $expectedHash，实际 $actualHash")
        }

        // ---- 静态段头 ----
        val entryCount = readU32(bytes, staticOffset + 0)
        val consentMode = readU32(bytes, staticOffset + 4)
        val consentTimeoutMs = readU32(bytes, staticOffset + 8)
        val onTimeoutDeny = readU32(bytes, staticOffset + 12)
        val budgetInitMs = readU32(bytes, staticOffset + 28)

        if (entryCount > MAX_ENTRIES) {
            return PlanLoadResult.Rejected("entry_count 越界: $entryCount > $MAX_ENTRIES")
        }
        val expectedStaticLen = STATIC_HEADER_SIZE + ENTRY_SIZE * entryCount
        if (staticLen != expectedStaticLen) {
            return PlanLoadResult.Rejected("static_len 与 entry_count 不匹配: $staticLen != $expectedStaticLen")
        }
        if (consentMode >= RoConsentMode.COUNT) {
            return PlanLoadResult.Rejected("consent_mode 非法: $consentMode")
        }

        // ---- entries ----
        val entries = ArrayList<RoSdkEntry>(entryCount)
        val adapterIds = IntArray(entryCount)
        for (i in 0 until entryCount) {
            val base = staticOffset + STATIC_HEADER_SIZE + ENTRY_SIZE * i
            val sdkId = readU32(bytes, base + 0)
            val adapterId = readU32(bytes, base + 4)
            val priority = readU32(bytes, base + 8)
            val trigger = readU32(bytes, base + 12)
            val requiresMask = readU32(bytes, base + 16)
            val onMainThread = readU32(bytes, base + 20)
            val timeoutMs = readU32(bytes, base + 24)
            val conditionTimeoutMs = readU32(bytes, base + 28)
            val onConditionTimeout = readU32(bytes, base + 32)
            val depsMask = readU32(bytes, base + 36)
            val entryFlags = readU32(bytes, base + 40)

            if (sdkId > MAX_SDK_ID) {
                return PlanLoadResult.Rejected("sdk_id 越界: $sdkId")
            }
            if (adapterId > MAX_ADAPTER_ID) {
                return PlanLoadResult.Rejected("adapter_id 越界: $adapterId")
            }
            if (trigger >= RoTrigger.COUNT) {
                return PlanLoadResult.Rejected("trigger 非法: $trigger")
            }
            if (requiresMask and REQUIRES_MASK_ALLOWED.inv() != 0) {
                return PlanLoadResult.Rejected("requires_mask 含未知位: $requiresMask")
            }
            if (onConditionTimeout >= RoConditionTimeout.COUNT) {
                return PlanLoadResult.Rejected("on_condition_timeout 非法: $onConditionTimeout")
            }

            adapterIds[i] = adapterId
            entries.add(
                RoSdkEntry(
                    sdkId = sdkId,
                    priority = priority,
                    trigger = trigger,
                    requiresConsent = requiresMask and 1,
                    requiresLogin = (requiresMask shr 1) and 1,
                    onMainThread = onMainThread,
                    timeoutMs = timeoutMs,
                    conditionTimeoutMs = conditionTimeoutMs,
                    onConditionTimeout = onConditionTimeout,
                    depsMask = depsMask,
                    enabled = entryFlags and 1,
                ),
            )
        }

        // ---- 动态段（可缺省）----
        val overrides = ArrayList<Override>()
        if (dynamicLen > 0) {
            if (dynamicLen < 4) {
                return PlanLoadResult.Rejected("动态段太短: $dynamicLen")
            }
            val overrideCount = readU32(bytes, dynamicOffset)
            val expectedDynamicLen = 4 + OVERRIDE_SIZE * overrideCount
            if (dynamicLen != expectedDynamicLen) {
                return PlanLoadResult.Rejected("dynamic_len 与 override_count 不匹配: $dynamicLen != $expectedDynamicLen")
            }
            for (i in 0 until overrideCount) {
                val base = dynamicOffset + 4 + OVERRIDE_SIZE * i
                val sdkId = readU32(bytes, base + 0)
                val fieldMask = readU32(bytes, base + 4)
                if (fieldMask and FIELD_MASK_ALLOWED.inv() != 0) {
                    return PlanLoadResult.Rejected("动态段试图覆盖静态字段（field_mask=$fieldMask）")
                }
                val index = entries.indexOfFirst { it.sdkId == sdkId }
                if (index < 0) {
                    return PlanLoadResult.Rejected("动态段覆盖了不存在的 sdk_id: $sdkId")
                }
                overrides.add(
                    Override(
                        sdkId = sdkId,
                        fieldMask = fieldMask,
                        trigger = readU32(bytes, base + 8),
                        priority = readU32(bytes, base + 12),
                        enabled = readU32(bytes, base + 16),
                        conditionTimeoutMs = readU32(bytes, base + 20),
                    ),
                )
            }
        }

        // 应用动态段覆盖（只允许 trigger / priority / enabled / condition_timeout_ms）。
        val finalEntries = entries.map { entry ->
            var e = entry
            for (override in overrides) {
                if (override.sdkId != e.sdkId) continue
                if (override.fieldMask and 0b0001 != 0) e = e.copy(trigger = override.trigger)
                if (override.fieldMask and 0b0010 != 0) e = e.copy(priority = override.priority)
                if (override.fieldMask and 0b0100 != 0) e = e.copy(enabled = override.enabled and 1)
                if (override.fieldMask and 0b1000 != 0) e = e.copy(conditionTimeoutMs = override.conditionTimeoutMs)
            }
            e
        }.toTypedArray()

        val plan = RoPlan(
            entries = finalEntries,
            entryCount = finalEntries.size,
            consentMode = consentMode,
            consentTimeoutMs = consentTimeoutMs,
            onTimeoutDeny = onTimeoutDeny,
            initBudgetMs = budgetInitMs,
        )
        val header = PlanHeader(
            magic = magic,
            formatVersion = formatVersion,
            coreAbiVersion = coreAbiVersion,
            flags = flags,
            staticOffset = staticOffset,
            staticLen = staticLen,
            dynamicOffset = dynamicOffset,
            dynamicLen = dynamicLen,
            planId = readHex(bytes, 28, 16),
            staticHash = expectedHash,
        )
        return PlanLoadResult.Loaded(plan, header, adapterIds, header.planId)
    }

    /** 动态段的一条覆盖。 */
    private data class Override(
        val sdkId: Int,
        val fieldMask: Int,
        val trigger: Int,
        val priority: Int,
        val enabled: Int,
        val conditionTimeoutMs: Int,
    )

    private fun readU16(bytes: ByteArray, offset: Int): Int =
        (bytes[offset].toInt() and 0xFF) or ((bytes[offset + 1].toInt() and 0xFF) shl 8)

    private fun readU32(bytes: ByteArray, offset: Int): Int =
        (bytes[offset].toInt() and 0xFF) or
            ((bytes[offset + 1].toInt() and 0xFF) shl 8) or
            ((bytes[offset + 2].toInt() and 0xFF) shl 16) or
            ((bytes[offset + 3].toInt() and 0xFF) shl 24)

    private fun readHex(bytes: ByteArray, offset: Int, length: Int): String {
        val sb = StringBuilder(length * 2)
        for (i in 0 until length) {
            val b = bytes[offset + i].toInt() and 0xFF
            if (b < 0x10) sb.append('0')
            sb.append(Integer.toHexString(b))
        }
        return sb.toString()
    }

    private fun sha256Hex(bytes: ByteArray, offset: Int, length: Int): String {
        val digest = MessageDigest.getInstance("SHA-256")
        digest.update(bytes, offset, length)
        val hash = digest.digest()
        val sb = StringBuilder(64)
        for (b in hash) {
            val v = b.toInt() and 0xFF
            if (v < 0x10) sb.append('0')
            sb.append(Integer.toHexString(v))
        }
        return sb.toString()
    }

    /** `sdk_id` 上限（与 Core ABI 一致）。 */
    private const val MAX_SDK_ID = 31

    /** `adapter_id` 上限（与 spec 里的适配器枚举表一致）。 */
    private const val MAX_ADAPTER_ID = 31
}
