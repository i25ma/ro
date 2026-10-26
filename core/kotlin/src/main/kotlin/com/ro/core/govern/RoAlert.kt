package com.ro.core.govern

/**
 * **告警种类**（宿主回调用，**不是遥测事件**）。
 *
 * > ⚠️ 遥测事件目录是 **闭集**（8 个，见 `spec/telemetry-spec.md` §2），
 * > 因此「熔断永久打开」「策略被拒」这类 **告警** 走 **宿主回调**，
 * > 由宿主决定接崩溃收集 SDK / 日志 / 工单系统。
 * > RO **不擅自新增遥测事件**（那要升规范版本）。
 */
enum class RoAlertKind(val wireName: String) {

    /** 崩溃熔断打开（该 SDK 下次启动被禁用）。 */
    CRASH_CIRCUIT_OPEN("crash_circuit_open"),

    /** 崩溃熔断 **永久** 打开（连续失败达到阈值）。 */
    CRASH_PERMANENT_TRIP("crash_permanent_trip"),

    /** 远程策略已应用。 */
    REMOTE_POLICY_APPLIED("remote_policy_applied"),

    /** 远程策略被拒（静态段护栏 / 校验失败）。 */
    REMOTE_POLICY_REJECTED("remote_policy_rejected"),

    /** 远程策略不可用（离线），已回退到本地缓存。 */
    REMOTE_POLICY_OFFLINE("remote_policy_offline"),
}

/**
 * 一条告警。
 *
 * @property kind 告警种类。
 * @property sdkId 相关 SDK（可为空 = 与具体 SDK 无关）。
 * @property message 人类可读的摘要（中文）。
 * @property detail 补充细节（**不含用户标识、不含原始堆栈**）。
 */
data class RoAlert(
    val kind: RoAlertKind,
    val sdkId: Int? = null,
    val message: String,
    val detail: String? = null,
)

/**
 * **告警出口**（宿主注入）。
 *
 * RO **不决定**告警发给谁：崩溃收集 SDK、日志、工单、客服弹窗……
 * 全部由宿主决定。
 */
fun interface RoAlertSink {

    /** 收到一条告警。 */
    fun onAlert(alert: RoAlert)
}
