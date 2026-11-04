package com.ro.test

import com.ro.testkit.TestRegistry

/**
 * **测试套件总入口**。
 *
 * 由 `com.ro.testkit.RoTestMain` 调用；Gradle 的 `roTest` 任务负责拉起它。
 */
fun registerAllSuites(r: TestRegistry) {
    coreGoldenVectorSuite(r)
    coreAlgorithmSuite(r)
    sourceScanSuite(r)
    hostSuite(r)
    telemetrySuite(r)
    sessionLifecycleSuite(r) // 遥测规范 §3.2 · 会话生命周期与聚合字段口径
    eventIdVectorSuite(r) // 遥测规范 §5.1 · event_id 冻结向量
    wireFormatVectorSuite(r) // 遥测规范 §6.5 · 线格式冻结向量
    crashDigestVectorSuite(r) // 遥测规范 §3.1 · stack_digest 摘要冻结向量
    // 主计划 M1 / M3 / M4 / M5 的端上组件：
    triggerSuite(r)   // T1.7 触发源
    loginSuite(r)     // T3.9 登录态来源抽象
    governSuite(r)    // T4.4 崩溃熔断 + T4.5 远程降级与开关
    contentSuite(r)   // T5.4 运行期内容通道（客户端一半）
    // T1.2 的覆盖率补齐：把「几乎没被测过」的四个包补上（详见各文件的说明）。
    goldenCoverageSuite(r)     // com.ro.golden + com.ro.json
    governCoverageSuite(r)     // com.ro.core.govern
    coreCoverageSuite(r)       // com.ro.core + com.ro.core.host + com.ro.core.trigger
    telemetryCoverageSuite(r)  // com.ro.core.telemetry
    unityTelemetrySuite(r)     // T1.5 欠账② · Unity 遥测链路（走原生桥）
    planLoaderOverflowSuite(r) // T7.7 · plan.bin 解码器的 u32 符号溢出
    planRunnerVectorSuite(r)  // T7.7 · plan.bin 冻结向量的逐条复现（Kotlin 端）
}
