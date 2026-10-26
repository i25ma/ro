package com.ro.adapter.template

import com.ro.adapter.RoAdapter

/**
 * 注册片段示例。
 *
 * 真实项目里，注册表是 **构建期生成** 的（spec/adapter-interface.md §7），
 * 生成器会为宿主真正依赖的每个适配器产出一行 `when` 分支。
 *
 * 复制本模板后，把这段搬进你的注册表生成器（或直接手写进宿主工程）。
 *
 * 形态保持 **零反射**：一张显式映射表，不做类名反射、不做 ServiceLoader。
 */
object TemplateRegistration {

    /** TODO(适配器作者)：改成 spec/adapter-enum.json 里分配到的 adapter_id。 */
    const val ADAPTER_ID: Int = TemplateAdapter.ADAPTER_ID_PLACEHOLDER

    /**
     * 把适配器登记进构建期生成的注册表。
     *
     * @param into 编号 → 工厂函数的映射表。
     */
    fun register(into: MutableMap<Int, () -> RoAdapter>) {
        into[ADAPTER_ID] = { TemplateAdapter() }
    }
}
