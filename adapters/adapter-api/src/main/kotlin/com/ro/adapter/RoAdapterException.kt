package com.ro.adapter

/**
 * 适配器初始化失败时抛出。
 *
 * 约定：
 *  - 适配器把第三方 SDK 抛出的异常 **包装** 成 [RoAdapterException]，原始异常保留在 `cause` 链上。
 *  - 宿主只需要捕获 [RoAdapterException]（或更宽的 `Exception`）即可完成隔离与上报，
 *    无需知道是哪个 SDK、哪个版本、哪个方法炸的。
 *  - `timeoutMs` 超时 **不由适配器判断**：超时由宿主中断（spec §4.1）。
 */
class RoAdapterException(
    message: String,
    cause: Throwable? = null,
) : RuntimeException(message, cause)
