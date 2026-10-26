package com.ro.adapter

/**
 * RO 适配器接口 v1。
 *
 * 与 [`spec/adapter-interface.md`](../../../../spec/adapter-interface.md) §3.1 **逐字一致**，
 * 只有一处替换：`Context` → [RoContext]。
 *
 * 替换原因（**硬约束**）：适配器必须在 **没有 Android SDK** 的环境下编译，
 * 否则「未使用的 SDK 不进包体」这条承诺无法在 CI 里被验证。
 * 真机上 [RoContext.appContext] 承载的就是 `android.content.Context`。
 *
 * 约束（来自 spec §3.1 / §5.1）：
 *  - `init()` 必须 **可抛异常**：宿主据此做异常隔离（主计划 T4.3）。
 *  - `init()` **不得自行决定**「要不要初始化」——那是 RO 的门闩职责。
 *  - `init()` **不得读取系统时钟**做业务判断（RO 负责时间基准）。
 *  - `init()` **不得调用别的 SDK**；SDK 之间的顺序由 `dependsOn` 表达，由 RO Core 决定。
 */
interface RoAdapter {

    /** 适配器对应的 sdk_id（与 spec/sdk-enum.json 一致）。 */
    val sdkId: Int

    /**
     * 是否必须在主线程初始化。
     * 为 true 时宿主保证在主线程调用；为 false 时宿主可放到工作线程。
     */
    val requiresMainThread: Boolean

    /**
     * 执行初始化。
     *
     * @param context 宿主上下文（真机上承载 `android.content.Context`）。
     * @param timeoutMs 本次调用的超时预算（**宿主据此中断**，适配器自己不要读时钟）。
     * @throws RoAdapterException 初始化失败——宿主捕获、隔离、上报，不让游戏崩溃。
     */
    fun init(context: RoContext, timeoutMs: Int)
}
