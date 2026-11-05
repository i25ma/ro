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
 *
 * 「对不上」**也包括取值域**：`priority` > 999、毫秒类字段 > 2^31-1
 * → 同样整份拒绝（`plan-layout.md` §3.3；越界值**绝不**「截断」或「兜底」）。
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

    /** 32 位全 1 掩码（把 u32 的位宽钉死在 32 位，不让它渗进 Long 的高位）。 */
    private const val MASK32 = 0xFFFFFFFFL

    /** `requires_mask` 里「不允许出现的位」（32 位域内的补集）。 */
    private val REQUIRES_MASK_UNKNOWN = (REQUIRES_MASK_ALLOWED.toLong().inv()) and MASK32

    /** 动态段 `field_mask` 里「不允许出现的位」（32 位域内的补集）。 */
    private val FIELD_MASK_UNKNOWN = (FIELD_MASK_ALLOWED.toLong().inv()) and MASK32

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

        // ⚠️ 头部里的长度 / 偏移都是 **u32**，一律按 **无符号** 参与比较与加法（Long）。
        //    若读成有符号 Int，u32 ≥ 2^31 会变成负数 → 越界判断被绕过。
        if (staticOffset != HEADER_SIZE.toLong()) {
            return PlanLoadResult.Rejected("static_offset 必须是 $HEADER_SIZE，实际 $staticOffset")
        }
        if (staticLen < STATIC_HEADER_SIZE.toLong()) {
            return PlanLoadResult.Rejected("static_len 太小: $staticLen")
        }
        if (staticOffset + staticLen > bytes.size.toLong()) {
            return PlanLoadResult.Rejected("静态段越界: ${staticOffset + staticLen} > ${bytes.size}")
        }
        if (dynamicOffset != staticOffset + staticLen) {
            return PlanLoadResult.Rejected("dynamic_offset 必须是 ${staticOffset + staticLen}，实际 $dynamicOffset")
        }
        if (dynamicOffset + dynamicLen > bytes.size.toLong()) {
            return PlanLoadResult.Rejected("动态段越界: ${dynamicOffset + dynamicLen} > ${bytes.size}")
        }

        // 静态段 hash 校验：打包时算一次、端上算一次，对不上说明包被改过或损坏。
        // （static_offset 已锁定为 96、static_len 已锁定在文件长度内 → 转 Int 安全）
        val expectedHash = readHex(bytes, 44, 32)
        val actualHash = sha256Hex(bytes, staticOffset.toInt(), staticLen.toInt())
        if (expectedHash != actualHash) {
            return PlanLoadResult.Rejected("static_hash 不匹配: 期望 $expectedHash，实际 $actualHash")
        }

        // ---- 静态段头 ----
        val entryCount = readU32(bytes, staticOffset.toInt() + 0)
        val consentMode = readU32(bytes, staticOffset.toInt() + 4)
        val consentTimeoutMs = readU32(bytes, staticOffset.toInt() + 8)
        val onTimeoutDeny = readU32(bytes, staticOffset.toInt() + 12)
        val budgetInitMs = readU32(bytes, staticOffset.toInt() + 28)

        if (entryCount > MAX_ENTRIES.toLong()) {
            return PlanLoadResult.Rejected("entry_count 越界: $entryCount > $MAX_ENTRIES")
        }
        // entry_count ≤ 32 → 之后一律用 Int 算偏移 / 循环次数 / 数组容量（不会回绕，更不会负容量）。
        val entryCountInt = entryCount.toInt()
        // ⚠️ 期望长度用 **Long** 算：u32 × 44 在 Int 里会回绕 → 「长度自洽」检查会被绕过。
        val expectedStaticLen = STATIC_HEADER_SIZE.toLong() + ENTRY_SIZE.toLong() * entryCount
        if (staticLen != expectedStaticLen) {
            return PlanLoadResult.Rejected("static_len 与 entry_count 不匹配: $staticLen != $expectedStaticLen")
        }
        if (consentMode >= RoConsentMode.COUNT.toLong()) {
            return PlanLoadResult.Rejected("consent_mode 非法: $consentMode")
        }
        // ---- 静态段头的取值域（plan-layout.md §3.3.1）----
        // ⚠️ **越界即整份拒绝** —— 绝不允许「截断」「取低位」「按默认值兜底」
        //    （兜底是最坏的一种：端上看起来正常，客户完全看不出发生了什么）。
        if (consentTimeoutMs > MS_MAX.toLong()) {
            return PlanLoadResult.Rejected("consent.timeout_ms 越界: $consentTimeoutMs")
        }
        if (budgetInitMs > MS_MAX.toLong()) {
            return PlanLoadResult.Rejected("budget.init_budget_ms 越界: $budgetInitMs")
        }

        // ---- entries ----
        val entries = ArrayList<RoSdkEntry>(entryCountInt)
        val adapterIds = IntArray(entryCountInt)
        for (i in 0 until entryCountInt) {
            val base = staticOffset.toInt() + STATIC_HEADER_SIZE + ENTRY_SIZE * i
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

            if (sdkId > MAX_SDK_ID.toLong()) {
                return PlanLoadResult.Rejected("sdk_id 越界: $sdkId")
            }
            if (adapterId > MAX_ADAPTER_ID.toLong()) {
                return PlanLoadResult.Rejected("adapter_id 越界: $adapterId")
            }
            if (priority > PRIORITY_MAX.toLong()) {
                return PlanLoadResult.Rejected("entry.priority 越界: $priority")
            }
            if (trigger >= RoTrigger.COUNT.toLong()) {
                return PlanLoadResult.Rejected("trigger 非法: $trigger")
            }
            if (requiresMask and REQUIRES_MASK_UNKNOWN != 0L) {
                return PlanLoadResult.Rejected("requires_mask 含未知位: $requiresMask")
            }
            if (timeoutMs > MS_MAX.toLong()) {
                return PlanLoadResult.Rejected("entry.timeout_ms 越界: $timeoutMs")
            }
            if (conditionTimeoutMs > MS_MAX.toLong()) {
                return PlanLoadResult.Rejected("entry.condition_timeout_ms 越界: $conditionTimeoutMs")
            }
            if (onConditionTimeout >= RoConditionTimeout.COUNT.toLong()) {
                return PlanLoadResult.Rejected("on_condition_timeout 非法: $onConditionTimeout")
            }
            if (depsMask > DEPS_MASK_MAX.toLong()) {
                return PlanLoadResult.Rejected("entry.deps_mask 越界: $depsMask")
            }

            adapterIds[i] = adapterId.toInt()
            entries.add(
                RoSdkEntry(
                    sdkId = sdkId.toInt(),
                    // ⚠️ `priority` 有取值域（0-999）、毫秒类字段有上界（2^31-1）→
                    //    越界的畸形值在**上面**已经被整份拒绝（plan-layout.md §3.3），
                    //    所以这里的 `toInt()` 是**如实转换**（合法值不会被截断成负数）。
                    // ⚠️ `deps_mask` **有取值域**（0 - 2^31-1 ⇒ bit31 必须为 0，
                    //    真源：spec/plan-layout.md §3.3.6）→ 越界的畸形值在**上面**
                    //    已经被整份拒绝，所以这里的 `toInt()` 是**如实转换**
                    //    （合法值不会被截断成负数）。
                    //    ⚠️ 它**不判未知位、也不判存在性**：合法位由 `sdk_id ∈ [0,31]`
                    //    唯一确定（bit N = 依赖 `sdk_id` N），没有保留位；
                    //    指向不在计划里的 sdk 是 Core 的既定行为（一直 pending）。
                    priority = priority.toInt(),
                    trigger = trigger.toInt(),
                    requiresConsent = (requiresMask and 1L).toInt(),
                    requiresLogin = ((requiresMask shr 1) and 1L).toInt(),
                    onMainThread = onMainThread.toInt(),
                    timeoutMs = timeoutMs.toInt(),
                    conditionTimeoutMs = conditionTimeoutMs.toInt(),
                    onConditionTimeout = onConditionTimeout.toInt(),
                    depsMask = depsMask.toInt(),
                    enabled = (entryFlags and 1L).toInt(),
                ),
            )
        }

        // ---- 动态段（可缺省）----
        val overrides = ArrayList<Override>()
        if (dynamicLen > 0) {
            if (dynamicLen < 4) {
                return PlanLoadResult.Rejected("动态段太短: $dynamicLen")
            }
            val overrideCount = readU32(bytes, dynamicOffset.toInt())
            // ⚠️ 同上：期望长度用 Long 算，避免 24 × u32 在 Int 里回绕。
            val expectedDynamicLen = 4L + OVERRIDE_SIZE.toLong() * overrideCount
            if (dynamicLen != expectedDynamicLen) {
                return PlanLoadResult.Rejected("dynamic_len 与 override_count 不匹配: $dynamicLen != $expectedDynamicLen")
            }
            // 长度自洽 → override_count ≤ (dynamic_len - 4) / 24 → 转 Int 安全。
            val overrideCountInt = overrideCount.toInt()
            for (i in 0 until overrideCountInt) {
                val base = dynamicOffset.toInt() + 4 + OVERRIDE_SIZE * i
                val sdkId = readU32(bytes, base + 0)
                val fieldMask = readU32(bytes, base + 4)
                if (fieldMask and FIELD_MASK_UNKNOWN != 0L) {
                    return PlanLoadResult.Rejected("动态段试图覆盖静态字段（field_mask=$fieldMask）")
                }
                val index = entries.indexOfFirst { it.sdkId == sdkId.toInt() }
                if (index < 0) {
                    return PlanLoadResult.Rejected("动态段覆盖了不存在的 sdk_id: $sdkId")
                }
                // ---- 覆盖值的取值域（plan-layout.md §3.3.3）----
                // ⚠️ **mask 门控**：只有 `field_mask` **置位**的字段才是「生效的值」，
                //    才判它的取值域；未置位的槽位里放什么都无所谓（端上不会读它）。
                //    → 与服务端口径一致（否则「服务端放行、端上拒绝」就成立）。
                val overridePriority = readU32(bytes, base + 12)
                val overrideConditionTimeoutMs = readU32(bytes, base + 20)
                if (fieldMask and 0b0010 != 0L && overridePriority > PRIORITY_MAX.toLong()) {
                    return PlanLoadResult.Rejected("override.priority 越界: $overridePriority")
                }
                if (fieldMask and 0b1000 != 0L && overrideConditionTimeoutMs > MS_MAX.toLong()) {
                    return PlanLoadResult.Rejected(
                        "override.condition_timeout_ms 越界: $overrideConditionTimeoutMs",
                    )
                }
                overrides.add(
                    Override(
                        sdkId = sdkId.toInt(),
                        fieldMask = fieldMask.toInt(),
                        trigger = readU32(bytes, base + 8).toInt(),
                        priority = overridePriority.toInt(),
                        enabled = readU32(bytes, base + 16).toInt(),
                        conditionTimeoutMs = overrideConditionTimeoutMs.toInt(),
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
            consentMode = consentMode.toInt(),
            consentTimeoutMs = consentTimeoutMs.toInt(),
            onTimeoutDeny = onTimeoutDeny.toInt(),
            initBudgetMs = budgetInitMs.toInt(),
        )
        val header = PlanHeader(
            magic = magic,
            formatVersion = formatVersion,
            coreAbiVersion = coreAbiVersion,
            flags = flags.toInt(),
            staticOffset = staticOffset.toInt(),
            staticLen = staticLen.toInt(),
            dynamicOffset = dynamicOffset.toInt(),
            dynamicLen = dynamicLen.toInt(),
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

    /**
     * 读一个 **u32（无符号）**。
     *
     * ⚠️ **必须按无符号读**：Kotlin 的 `Int` 是有符号 32 位，
     * 用 `shl 24` 拼装会在最高字节 ≥ 0x80 时读出 **负数**——
     * 那会让「u32 ≥ 2^31」的畸形字段绕过取值域判定，长度算术也会回绕。
     * 另外两端（TS 的 `getUint32`、Swift 的 `UInt32`）都是无符号的，
     * 这里必须与它们 **同口径**。
     *
     * @return 取值 ∈ [0, 2^32-1]。
     */
    private fun readU32(bytes: ByteArray, offset: Int): Long =
        (bytes[offset].toLong() and 0xFFL) or
            ((bytes[offset + 1].toLong() and 0xFFL) shl 8) or
            ((bytes[offset + 2].toLong() and 0xFFL) shl 16) or
            ((bytes[offset + 3].toLong() and 0xFFL) shl 24)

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

    /** `priority` 取值上限（真源：spec 里 orchestrator schema 的 `priority.maximum`）。 */
    private const val PRIORITY_MAX = 999

    /**
     * 毫秒类字段的取值上限（2^31 - 1 = 有符号 32 位能承载的最大值）。
     *
     * ⚠️ 这个上界**不是业务上界**——它是「有符号 32 位能如实承载的最大值」，
     *    取它是为了消掉 Kotlin 用 `Int` 承载时的负数（跨端数值差），
     *    同时让边界值本身**合法**（不必拒绝一个本该被接受的时长）。
     */
    private const val MS_MAX = 2147483647

    /**
     * `deps_mask` 的取值上限（2^31 - 1 = 有符号 32 位能承载的最大值）。
     *
     * ⚠️ 它和毫秒类字段是**同一个病**：`deps_mask` 落在 `RoSdkEntry.depsMask`
     *    这个**有符号 `Int`** 上 → bit31 置位时它读成负数，而另两端（Swift `UInt32`、
     *    TS `>>> 0`）读成正数 → 同一个字节两个数。
     *    更糟的是它落在 **Core 的依赖判定**上：`deps.toLong()` 会把负数符号扩展
     *    成 `0xFFFFFFFF80000000` → 依赖永远不满足 → **那个 SDK 永远不初始化**。
     *
     * 取 2^31 - 1 ⇒ **bit31 必须为 0**。代价：`sdk_id 31` 不能被依赖
     *    （今天零影响——枚举只注册了 0-10；将来 `max_sdk_id` 长到 31 时要重新审议）。
     */
    private const val DEPS_MASK_MAX = 2147483647
}
