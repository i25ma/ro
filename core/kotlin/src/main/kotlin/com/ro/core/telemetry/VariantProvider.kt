package com.ro.core.telemetry

/**
 * 实验变体的 **只读回调**（telemetry-spec.md §8.2）。
 *
 * ```kotlin
 * orchestrator.setVariantProvider {
 *     myExperimentPlatform.currentVariantFor(userId)   // 返回 "exp_2026q3_sku_b" 或 null
 * }
 * ```
 *
 * 约定：
 *  - **只读**：RO 只消费结果，不改客户的分组；
 *  - **可选**：没设置 → 不上报 `variant_id`；
 *  - **惰性调用**：只在真的要发事件时才问一次；
 *  - **绝不缓存**：每次需要时都问客户，避免与客户平台的口径漂移
 *    （telemetry-spec.md §8.2）。
 *
 * > RO **不做分桶**，也 **不内置任何实验平台集成**（§8.1）。
 */
fun interface VariantProvider {

    /**
     * 当前用户所属的变体分组名。
     *
     * @return 分组名（例如 `exp_2026q3_sku_b`）；未参与实验时返回 `null`。
     */
    fun currentVariant(): String?
}
