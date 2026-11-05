package com.ro.adapter.registry

import com.ro.adapter.RoAdapter
import com.ro.adapter.RoAdapterFactory
import com.ro.adapter.appsflyer.android.AppsFlyerAndroidAdapter
import com.ro.adapter.appsflyer.ios.AppsFlyerIosAdapter
import com.ro.adapter.crashlytics.android.CrashlyticsAndroidAdapter
import com.ro.adapter.firebase.android.FirebaseAnalyticsAndroidAdapter
import com.ro.adapter.firebase.ios.FirebaseAnalyticsIosAdapter
import com.ro.adapter.max.android.MaxAndroidAdapter
import com.ro.adapter.max.ios.MaxIosAdapter
import com.ro.adapter.onesignal.android.OneSignalAndroidAdapter
import com.ro.adapter.onesignal.ios.OneSignalIosAdapter

/**
 * 适配器注册表（**构建期生成风格**，运行时 **零反射**）。
 *
 * 形态与 spec/adapter-interface.md §7 的示例一致：一份显式的 `when` 映射。
 * 真实项目里，这段代码由 **构建期代码生成** 产出（只包含宿主真正依赖的那几个适配器）；
 * 本仓把它手写出来，让 conformance 能直接校验编号映射。
 *
 * ## 零反射为什么是硬要求
 *
 *  - 反射会让「未使用的 SDK 是否真的不进包体」变得 **不可验证**；
 *  - 反射的类加载开销会直接吃掉 RO 的 8ms 冷启动预算。
 *
 * ## 契约
 *
 *  - `adapter_id` 来自 spec/adapter-enum.json，**只增不改**；
 *  - 未注册的 `adapter_id` → 返回 `null` → 宿主上报
 *    `ro.sdk.init.end(result=exception, result_detail="adapter_not_found")`，**不崩溃**；
 *  - `create(sdkId, adapterId)` 会额外校验二者自洽，不自洽返回 `null`。
 */
object RoAdapterRegistry : RoAdapterFactory {

    /**
     * 本仓已实现的 adapter_id 全集。
     *
     * ⚠️ 这个集合与 conformance 的「被测清单」必须 **逐个相等** ——
     *    conformance 有一条断言专门守这件事：
     *    **注册了却没被 conformance 覆盖的适配器 = 逃逸**（它进了包体，却没人验过它）。
     */
    val registeredAdapterIds: Set<Int> = setOf(0, 1, 2, 3, 4, 5, 6, 7, 8)

    override fun create(adapterId: Int): RoAdapter? = when (adapterId) {
        0 -> AppsFlyerAndroidAdapter()   // ro-adapter-appsflyer-android
        1 -> AppsFlyerIosAdapter()       // ro-adapter-appsflyer-ios
        2 -> MaxAndroidAdapter()         // ro-adapter-max-android
        3 -> MaxIosAdapter()             // ro-adapter-max-ios
        4 -> OneSignalAndroidAdapter()   // ro-adapter-onesignal-android
        5 -> OneSignalIosAdapter()       // ro-adapter-onesignal-ios
        6 -> FirebaseAnalyticsAndroidAdapter()  // ro-adapter-firebase-analytics-android
        7 -> FirebaseAnalyticsIosAdapter()      // ro-adapter-firebase-analytics-ios
        8 -> CrashlyticsAndroidAdapter()        // ro-adapter-crashlytics-android
        else -> null
    }

    /**
     * 按 `sdk_id` + `adapter_id` 创建（spec §7 的签名）。
     *
     * 编号不自洽时返回 `null`——宁可让宿主上报 `adapter_not_found`，
     * 也不要创建一个 `sdk_id` 对不上的适配器（那会让遥测里的 SDK 编号错位）。
     */
    override fun create(sdkId: Int, adapterId: Int): RoAdapter? {
        val adapter = create(adapterId) ?: return null
        return if (adapter.sdkId == sdkId) adapter else null
    }
}
