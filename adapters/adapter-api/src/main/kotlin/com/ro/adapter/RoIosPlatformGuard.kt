package com.ro.adapter

/**
 * iOS 平台守卫标记。
 *
 * ## 为什么 iOS 侧是「守卫」而不是真适配器
 *
 * iOS 的 **可交付产物是 Swift 实现**（`ro/core/swift`，由 core owner 负责）。
 * 本仓里的 Kotlin iOS 适配器是 **契约锚点**，职责只有三个：
 *
 * 1. 固定 `sdk_id` / `adapter_id` / 入口符号与签名，
 *    让 conformance 能 **自动** 校验 Swift 侧必须实现同一个入口；
 * 2. 让 iOS 与 Android 复用 **同一套** conformance 规则（C1–C7）；
 * 3. 给出「这个 SDK 在 iOS 上到底该调什么」的 **可执行参考**。
 *
 * 它 **不进 iOS 产物**（XCFramework 由 Swift 侧构建），详见
 * `adapters/README.md`「iOS 适配器的形态」一节。
 *
 * @see RoAdapterDeclaration
 */
interface RoIosPlatformGuard {

    /** Swift 侧必须实现的入口符号，例如 `AppsFlyerLib`。 */
    val swiftSymbol: String

    /** Swift 侧必须实现的入口签名，与 sdk-enum.json 的 iOS `init_anchors` 一致。 */
    val swiftEntryPoint: String

    /** Swift 实现所在的目标名（XCFramework 的 module / target）。 */
    val swiftTarget: String
}
