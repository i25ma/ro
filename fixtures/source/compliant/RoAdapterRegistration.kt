package com.example.game.bootstrap

import com.ro.adapter.appsflyer.RoAppsFlyerAdapter
import com.ro.adapter.max.RoMaxAdapter
import com.ro.core.RoAdapterRegistry

/**
 * 合规样本：adapter 注册。
 *
 * 注册的是**我们自己的 adapter 类**，不是第三方 SDK 的类型——
 * 注意 `RoAppsFlyerAdapter` 里带 "AppsFlyer" 字样，但它不是锚点符号
 * `com.appsflyer.AppsFlyerLib`，因此不应被判定为 init 调用。
 *
 * adapter 是独立 artifact：客户没引入的 adapter 根本不进包体。
 */
object Bootstrap {

    fun install() {
        RoAdapterRegistry.register(RoAppsFlyerAdapter)
        RoAdapterRegistry.register(RoMaxAdapter)
    }
}
