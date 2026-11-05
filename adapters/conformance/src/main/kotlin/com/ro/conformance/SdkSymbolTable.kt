package com.ro.conformance

/**
 * 第三方 SDK 符号表 —— **C6（不得调用其它 SDK）** 的判据。
 *
 * 每个 SDK 的「自有符号」= 该 SDK 在两个平台上的替身类名。
 * 扫描某个适配器时：**除了它自己 SDK 的符号，其它 SDK 的符号一律不允许出现**。
 *
 * 局限（必须写进交付物）：这是 **简单名** 级别的文本扫描，
 * 无法区分同名符号来自哪个包（Android 的 `AppsFlyerLib` 与 iOS 的 `AppsFlyerLib` 简单名相同，
 * 但它们同属 AppsFlyer，因此不影响 C6 的判定）。
 */
object SdkSymbolTable {

    const val APPSFLYER = "appsflyer"
    const val MAX = "max"
    const val ONESIGNAL = "onesignal"
    const val FIREBASE_ANALYTICS = "firebase_analytics"
    const val CRASHLYTICS = "crashlytics"
    const val TEMPLATE = "template"

    /** 每个 SDK 的自有符号。 */
    val BY_SDK: Map<String, Set<String>> = mapOf(
        APPSFLYER to setOf("AppsFlyerLib", "AppsFlyerConversionConfig", "AppsFlyerOptions"),
        MAX to setOf("AppLovinSdk", "ALSdk"),
        ONESIGNAL to setOf("OneSignal", "OneSignalPush"),
        FIREBASE_ANALYTICS to setOf("FirebaseAnalytics", "FIRAnalytics"),
        CRASHLYTICS to setOf("FirebaseCrashlytics"),
        TEMPLATE to setOf("ExampleSdk"),
    )

    /** 该 SDK 的自有符号。 */
    fun ownSymbols(sdkKey: String): Set<String> = BY_SDK[sdkKey] ?: emptySet()

    /** 该 SDK **不允许** 出现的其它 SDK 符号。 */
    fun forbiddenSymbols(sdkKey: String): Set<String> =
        BY_SDK.values.flatten().toSet() - ownSymbols(sdkKey)
}
