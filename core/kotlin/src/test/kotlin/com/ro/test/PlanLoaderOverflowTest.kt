package com.ro.test

import com.ro.core.host.PlanLoader
import com.ro.testkit.Check
import com.ro.testkit.TestRegistry

/**
 * **`plan.bin` 解码器的「u32 符号溢出」用例**。
 *
 * `plan.bin` 里的长度 / 计数 / 枚举字段全是 **u32**；
 * Kotlin 的 `Int` 是有符号 32 位，用 `shl 24` 拼装在最高字节 ≥ 0x80 时会读出 **负数**：
 *
 * - 取值域判定（`entry_count` / `consent_mode` / `sdk_id` / `adapter_id` /
 *   `trigger` / `on_condition_timeout`）会被 **绕过**；
 * - 长度算术会 **回绕**（`44 × 2^31 ≡ 0 (mod 2^32)`）→ 「长度自洽」检查失效；
 * - 计数变负 → 循环体一次都不执行 / 数组容量为负 → **抛异常**
 *   （违反 plan-layout.md §2.1「绝不允许崩溃」的约定）。
 *
 * 另外两端（TS 的 `getUint32`、Swift 的 `UInt32`）都是无符号的，
 * 所以这里要求 Kotlin 端 **同口径**：u32 ≥ 2^31 的畸形字段一律 **整份拒绝**，
 * 且 **绝不抛异常**。
 */

/** u32 的最高位（0x80000000）：有符号 Int 读出来是 `Int.MIN_VALUE`。 */
private const val U32_HIGH_BIT = 0x80000000.toInt()

/** u32 的最大值（0xFFFFFFFF）。 */
private const val U32_MAX = 0xFFFFFFFF.toInt()

/**
 * **`plan.bin` 解码器的 u32 溢出套件**。
 */
fun planLoaderOverflowSuite(r: TestRegistry) {

    /**
     * 断言这份畸形 plan 被 **整份拒绝**，并且：
     *
     * 1. **不抛异常**——解码器的对外契约是「绝不抛异常」（fail-safe 的最后一道）；
     * 2. 拒绝理由里能看出是 **哪个字段** 出问题（不是笼统的「长度不匹配」）。
     */
    fun assertRejected(bytes: ByteArray, keyword: String, what: String) {
        val result = try {
            PlanLoader.load(bytes)
        } catch (t: Throwable) {
            Check.fail(
                "$what：解码器抛了异常（必须返回 Rejected，绝不抛）——" +
                    "${t::class.java.simpleName}: ${t.message}",
            )
        }
        Check.assertTrue(
            result is PlanLoader.PlanLoadResult.Rejected,
            "$what：必须被整份拒绝，实际：$result",
        )
        val reason = (result as PlanLoader.PlanLoadResult.Rejected).reason
        Check.assertTrue(
            reason.contains(keyword),
            "$what：拒绝理由里必须点名 '$keyword'，实际：$reason",
        )
    }

    r.suite("PlanLoaderOverflow") {

        test("plan.bin：consent_mode = 0x80000000 → 整份拒绝（不抛异常）") {
            val bytes = PlanBinaryBuilder().build(
                entries = listOf(PlanBinaryBuilder.Entry(sdkId = 0)),
                consentMode = U32_HIGH_BIT,
            )
            assertRejected(bytes, "consent_mode", "consent_mode = 0x80000000")
        }

        test("plan.bin：sdk_id = 0x80000000 → 整份拒绝（不抛异常）") {
            val bytes = PlanBinaryBuilder().build(
                entries = listOf(PlanBinaryBuilder.Entry(sdkId = U32_HIGH_BIT)),
            )
            assertRejected(bytes, "sdk_id", "sdk_id = 0x80000000")
        }

        test("plan.bin：sdk_id = 0xFFFFFFFF（u32 上界）→ 整份拒绝（不抛异常）") {
            val bytes = PlanBinaryBuilder().build(
                entries = listOf(PlanBinaryBuilder.Entry(sdkId = U32_MAX)),
            )
            assertRejected(bytes, "sdk_id", "sdk_id = 0xFFFFFFFF")
        }

        test("plan.bin：adapter_id = 0x80000000 → 整份拒绝（不抛异常）") {
            val bytes = PlanBinaryBuilder().build(
                entries = listOf(PlanBinaryBuilder.Entry(sdkId = 0, adapterId = U32_HIGH_BIT)),
            )
            assertRejected(bytes, "adapter_id", "adapter_id = 0x80000000")
        }

        test("plan.bin：trigger = 0x80000000 → 整份拒绝（不抛异常）") {
            val bytes = PlanBinaryBuilder().build(
                entries = listOf(PlanBinaryBuilder.Entry(sdkId = 0, trigger = U32_HIGH_BIT)),
            )
            assertRejected(bytes, "trigger", "trigger = 0x80000000")
        }

        test("plan.bin：on_condition_timeout = 0x80000000 → 整份拒绝（不抛异常）") {
            val bytes = PlanBinaryBuilder().build(
                entries = listOf(PlanBinaryBuilder.Entry(sdkId = 0, onConditionTimeout = U32_HIGH_BIT)),
            )
            assertRejected(bytes, "on_condition_timeout", "on_condition_timeout = 0x80000000")
        }

        test("plan.bin：entry_count = 0x80000000 → 整份拒绝（不抛异常，也不许负容量）") {
            // 静态段里 **一条 entry 都没有**（static_len = 40），只把段头的 entry_count
            // 写成 0x80000000：有符号读法会算出「期望长度 = 40」
            // （44 × 2^31 在 Int 里回绕成 0）→ 长度自洽检查被绕过，
            // 接着 ArrayList(-2147483648) 直接抛 IllegalArgumentException。
            val bytes = PlanBinaryBuilder().build(
                entries = emptyList(),
                entryCount = U32_HIGH_BIT,
            )
            assertRejected(bytes, "entry_count 越界", "entry_count = 0x80000000")
        }

        test("plan.bin：override_count = 0x80000000 → 整份拒绝（不抛异常）") {
            // 动态段只有段头那 4 个字节（dynamic_len = 4），override_count 写成 0x80000000：
            // 有符号读法会算出「期望长度 = 4」（24 × 2^31 回绕成 0）→ 检查被绕过，
            // 循环体一次都不执行 → 这份畸形计划会被「正常加载」。
            val bytes = PlanBinaryBuilder().build(
                entries = listOf(PlanBinaryBuilder.Entry(sdkId = 0)),
                dynamicOverrideCount = U32_HIGH_BIT,
            )
            assertRejected(bytes, "override_count", "override_count = 0x80000000")
        }

        test("回归：合法计划仍然正常加载（取值域判定没误伤）") {
            val bytes = PlanBinaryBuilder().build(
                entries = listOf(
                    PlanBinaryBuilder.Entry(sdkId = 0, adapterId = 2, priority = 999, trigger = 1, requiresMask = 1),
                    PlanBinaryBuilder.Entry(sdkId = 3, adapterId = 4, priority = 10, trigger = 2),
                ),
                budgetInitMs = 350,
            )
            val result = PlanLoader.load(bytes)
            Check.assertTrue(result is PlanLoader.PlanLoadResult.Loaded, "合法计划必须加载成功，实际：$result")
            val loaded = result as PlanLoader.PlanLoadResult.Loaded
            Check.assertEquals(2, loaded.plan.entries.size, "entries 条数不对")
            Check.assertEquals(2, loaded.plan.entryCount, "entry_count 不对")
            Check.assertEquals(999, loaded.plan.entries[0].priority, "priority 不对")
            Check.assertEquals(1, loaded.plan.entries[0].requiresConsent, "requires_mask 的 bit0 应当映射成 requires_consent")
            Check.assertEquals(2, loaded.adapterIds[0], "adapter_id 不对")
            Check.assertEquals(4, loaded.adapterIds[1], "adapter_id 不对")
            Check.assertEquals(350, loaded.plan.initBudgetMs, "init 预算不对")
        }

        test("回归：动态段覆盖（trigger / priority）仍然生效") {
            val bytes = PlanBinaryBuilder().build(
                entries = listOf(PlanBinaryBuilder.Entry(sdkId = 0, trigger = 1, priority = 10)),
                dynamicOverrides = listOf(
                    PlanBinaryBuilder.Override(sdkId = 0, fieldMask = 0b0001, trigger = 2),
                    PlanBinaryBuilder.Override(sdkId = 0, fieldMask = 0b0010, priority = 99),
                ),
            )
            val result = PlanLoader.load(bytes)
            Check.assertTrue(result is PlanLoader.PlanLoadResult.Loaded, "合法动态段必须加载成功，实际：$result")
            val entry = (result as PlanLoader.PlanLoadResult.Loaded).plan.entries[0]
            Check.assertEquals(2, entry.trigger, "trigger 覆盖没生效")
            Check.assertEquals(99, entry.priority, "priority 覆盖没生效")
        }

        test("回归：deps_mask 的 bit31 → 整份拒绝（上界 2^31-1 ⇒ bit31 必须为 0）") {
            // ⚠️ **2026-11-05：这一条的期望值被改写了** ——
            //    旧口径是「bit31 是合法位，必须被如实承载」；
            //    新口径是「`deps_mask` 的上界 = 2^31-1 ⇒ **bit31 必须为 0**」
            //    （真源：`spec/plan-layout.md` §3.3.6）。
            //
            //    为什么：Kotlin 端用**有符号 `Int`** 承载 `deps_mask` → bit31 置位时
            //    它读成**负数**（另两端读成正数）= 一份计划两个数；
            //    而且 `RoCore` 的 `deps.toLong()` 会**符号扩展**
            //    → 依赖**永远不满足** → 那个 SDK **永远不初始化**。
            //
            //    代价（已认下）：`sdk_id 31` 不能被依赖 —— 今天**零影响**
            //    （枚举只注册了 0-10）；将来 id 表长到 31 必须重新审议。
            val bytes = PlanBinaryBuilder().build(
                entries = listOf(PlanBinaryBuilder.Entry(sdkId = 0, depsMask = U32_HIGH_BIT)),
            )
            assertRejected(bytes, "entry.deps_mask", "deps_mask = 0x80000000")
        }

        test("回归：deps_mask 刚好等于上界 2^31-1 → 加载成功（上界是闭区间）") {
            // 只钉「越界就拒绝」的话，解码器把上界写成 2^31-2 也会全绿
            // → **上界本身从没被验过**。「刚好等于上界 → 放行」才是钉死边界的那一条。
            val bytes = PlanBinaryBuilder().build(
                entries = listOf(PlanBinaryBuilder.Entry(sdkId = 0, depsMask = 0x7FFFFFFF)),
            )
            val result = PlanLoader.load(bytes)
            Check.assertTrue(
                result is PlanLoader.PlanLoadResult.Loaded,
                "上界本身是合法值，必须加载成功，实际：$result",
            )
            val depsMask = (result as PlanLoader.PlanLoadResult.Loaded).plan.entries[0].depsMask
            Check.assertEquals(0x7FFFFFFF, depsMask, "deps_mask 必须被如实承载")
        }
    }
}
