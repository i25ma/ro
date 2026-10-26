package com.ro.adapter

/**
 * **零反射**的适配器注册表（spec/adapter-interface.md §7）。
 *
 * ## 形态
 *
 * spec §7 展示的形态是「构建期生成的一段显式 `when`」：
 *
 * ```kotlin
 * object RoAdapterRegistry {
 *     fun create(sdkId: Int, adapterId: Int): RoAdapter? = when (adapterId) {
 *         0 -> AppsFlyerAdapter()   // ro-adapter-appsflyer-android
 *         2 -> MaxAdapter()
 *         else -> null
 *     }
 * }
 * ```
 *
 * 本仓把这层拆成两半：
 *  - **具体映射**（`adapter_id → 具体适配器类`）由适配器模块在 **构建期生成**，
 *    见 `ro/adapters/adapters/registry`（`com.ro.adapter.registry.RoAdapterRegistry`）；
 *  - **本类**是宿主侧的唯一入口：按 `adapter_id` 取出适配器，**运行时不碰反射**。
 *
 * ## 零反射为什么是硬要求
 *
 *  - 反射会让「未使用的 SDK 是否真的不进包体」变得 **不可验证**；
 *  - 反射本身有类加载开销，会直接吃掉 RO 的 8ms 冷启动预算。
 *
 * ## 契约
 *
 *  - `adapter_id` 来自 spec/adapter-enum.json，**只增不改**；
 *  - 未注册的 `adapter_id` → 返回 `null` → 宿主上报
 *    `ro.sdk.init.end(result=exception, result_detail="adapter_not_found")`，**不崩溃**；
 *  - `create(sdkId, adapterId)` 会额外校验二者自洽，不自洽返回 `null`。
 *
 * ## 归属
 *
 * 本类是 **适配器 SPI 的一部分**，因此与 [RoAdapter] / [RoContext] / [RoAdapterFactory]
 * 住在**同一个 artifact**（`com.ro.adapters:adapter-api`）里。
 *
 * 这不是随手放的：`com.ro.adapter` 包下的类型**全仓只允许存在一份**。
 * 两份定义同包同名的类一旦同时出现在 classpath 上，JVM 会抛
 * `NoSuchMethodError` / `ClassFormatError`——而且报错点离原因十万八千里，
 * 极难排查。因此「唯一真源」由构建拓扑保证：
 * 运行时（`ro/core/kotlin`）通过 Gradle composite build **依赖**本 artifact，
 * 而不是把源码复制一份或用 `srcDir` 内嵌（内嵌等于把 SPI 再打进运行时 jar，
 * 同样会和 adapter jar 里的那份重复）。
 */
object RoAdapterRegistry : RoAdapterFactory {

    /** spec/adapter-enum.json 的 `max_adapter_id`。 */
    const val MAX_ADAPTER_ID = 31

    /** 逐个 `adapter_id` 注册的提供者（宿主只带了少数适配器时用）。 */
    private val registered: Array<(() -> RoAdapter?)?> = arrayOfNulls(MAX_ADAPTER_ID + 1)

    /** 平台侧安装的整体工厂（通常是构建期生成的那份 `when` 注册表）。 */
    @Volatile
    private var platform: RoAdapterFactory? = null

    /**
     * 注册单个 `adapter_id` 的适配器提供者。
     *
     * @param adapterId spec/adapter-enum.json 里的编号。
     * @param provider  无参构造适配器；返回 `null` 表示「这个编号本机没有」。
     */
    fun register(adapterId: Int, provider: () -> RoAdapter?) {
        require(adapterId in 0..MAX_ADAPTER_ID) { "adapter_id 越界: $adapterId" }
        registered[adapterId] = provider
    }

    /**
     * 安装平台侧的整体工厂（构建期生成的那份注册表）。
     *
     * 逐个 [register] 的优先级更高。
     */
    fun install(factory: RoAdapterFactory) {
        platform = factory
    }

    /** 清空注册（测试用）。 */
    fun reset() {
        for (i in registered.indices) registered[i] = null
        platform = null
    }

    override fun create(adapterId: Int): RoAdapter? = when (adapterId) {
        in 0..MAX_ADAPTER_ID -> registered[adapterId]?.invoke() ?: platform?.create(adapterId)
        else -> null
    }

    override fun create(sdkId: Int, adapterId: Int): RoAdapter? {
        val adapter = create(adapterId) ?: return null
        // 编号不自洽 → null：宁可让宿主上报 adapter_not_found，
        // 也不要创建一个 sdk_id 对不上的适配器（那会让遥测里的 SDK 编号错位）。
        return if (adapter.sdkId == sdkId) adapter else null
    }
}
