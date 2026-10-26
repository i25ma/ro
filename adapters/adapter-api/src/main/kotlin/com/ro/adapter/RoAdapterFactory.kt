package com.ro.adapter

/**
 * 适配器工厂（构建期生成，**运行时零反射**）。
 *
 * 为什么零反射（spec §7）：
 *  - 反射会让「未使用的 SDK 是否真的不进包」变得不可验证；
 *  - 反射本身有类加载开销，会直接吃掉 RO 的 8ms 冷启动预算。
 *
 * 未注册的 `adapter_id` → 返回 `null` → 宿主上报
 * `ro.sdk.init.end(result=exception, result_detail="adapter_not_found")`，**不崩溃**。
 */
interface RoAdapterFactory {

    /**
     * 按 `adapter_id` 创建适配器实例。
     *
     * @param adapter_id 来自 spec/adapter-enum.json 的编号。
     * @return 未注册时返回 `null`（不抛异常）。
     */
    fun create(adapterId: Int): RoAdapter?

    /**
     * 按 `sdk_id` + `adapter_id` 创建适配器实例（spec §7 的签名）。
     *
     * 默认实现忽略 `sdkId`；生成的注册表会 **额外校验** 二者是否自洽，
     * 不自洽时返回 `null`（而不是创建一个 sdk_id 对不上的适配器）。
     */
    fun create(sdkId: Int, adapterId: Int): RoAdapter? = create(adapterId)
}
