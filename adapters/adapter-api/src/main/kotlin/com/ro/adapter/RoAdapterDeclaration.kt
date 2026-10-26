package com.ro.adapter

/**
 * 平台标识。与 spec/adapter-enum.json 的 `platform` 字段取值一致。
 */
enum class RoPlatform(val wireName: String) {
    ANDROID("android"),
    IOS("ios"),
    ;

    companion object {
        fun fromWireName(name: String): RoPlatform? = entries.firstOrNull { it.wireName == name }
    }
}

/**
 * 适配器的 **声明式元数据**。
 *
 * ⚠️ **不属于 spec §3.1 的 [RoAdapter] 接口**——它不会破坏 `RoAdapter` 的契约，
 * 存在的唯一目的是让 conformance 能 **自动** 校验：
 *  - `adapterId` / `artifactName` / `platform` 是否与 spec/adapter-enum.json 一致；
 *  - `sdkId` / `sdkKey` 是否与 spec/sdk-enum.json 一致；
 *  - `entryPointSymbol` / `entryPointSignature` 是否就是该 SDK 在该平台的 **初始化锚点**。
 *
 * 适配器应当实现它；实现它 **不等于** 绕过门闩——它只是声明，不做任何判断。
 */
interface RoAdapterDeclaration {

    /** spec/adapter-enum.json 里的 `adapter_id`。 */
    val adapterId: Int

    /** artifact 名，格式固定为 `ro-adapter-<sdk>-<platform>`。 */
    val artifactName: String

    /** 目标平台。 */
    val platform: RoPlatform

    /** spec/sdk-enum.json 里的 `id` 字段（例如 `appsflyer`）。 */
    val sdkKey: String

    /** 该 SDK 在本平台的初始化锚点符号（与 sdk-enum.json 的 init_anchors 一致）。 */
    val entryPointSymbol: String

    /** 该 SDK 在本平台的初始化锚点签名（与 sdk-enum.json 的 init_anchors 一致）。 */
    val entryPointSignature: String
}
