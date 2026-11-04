package com.ro.core.govern

import com.ro.core.telemetry.TelemetryFaultDomain
import java.security.MessageDigest

/**
 * **故障域**（`spec/telemetry-spec.md` §3 的 `fault_domain` 枚举）。
 *
 * | 值 | 含义 | 谁来报 |
 * |---|---|---|
 * | `java` | JVM 异常（可捕获） | `HealthGuard` 路径 |
 * | `objc` | Objective-C 异常（可捕获） | `HealthGuard` 路径 |
 * | `native` | **native 崩溃（进程直接死）** | NDK 信号处理器 |
 *
 * ⚠️ **本对象是「转发」，不是「定义」** ——
 * 取值的**唯一真源**是 [TelemetryFaultDomain]（遥测层）：
 * 宿主执行层（`com.ro.core.host`）也要用它，
 * 而本对象在治理层 → 宿主层若直接引本对象就是**反向依赖**。
 * → 本对象**保留原样对外**（既有调用方不用改），值**转发**给遥测层。
 */
object RoFaultDomain {

    /** JVM 异常。 */
    const val JAVA = TelemetryFaultDomain.JAVA

    /** Objective-C 异常。 */
    const val OBJC = TelemetryFaultDomain.OBJC

    /** native 崩溃（进程被杀）。 */
    const val NATIVE = TelemetryFaultDomain.NATIVE
}

/**
 * **崩溃信号**（宿主注入）。
 *
 * ## 为什么是接口
 *
 * 真正的 native 崩溃只有 **NDK 信号处理器**（`SIGSEGV` / `SIGABRT` …）能捕获，
 * 而 NDK 代码 **无法在本仓库构建**（本机没有 NDK / Android SDK）。
 * 因此 RO 只声明契约，由宿主把信号喂进来：
 *
 * ```kotlin
 * // 宿主（Android 模块，有 NDK）里：
 * override fun onNativeCrash(sdkId: Int, stack: String) {
 *     breaker.recordCrash(RoCrashSignals.nativeCrash(sdkId, stack))
 * }
 * ```
 *
 * ## ⚠️ 原始堆栈的边界
 *
 * [rawStack] 只在 **本进程内** 存在：
 *
 * - RO **只取它的摘要**（sha256 → 十六进制），摘要才是唯一外传的东西；
 * - 原始堆栈 **绝不写盘、绝不上报**（`spec/telemetry-spec.md` §7.2 明确禁止）。
 *
 * @property sdkId 崩溃的 SDK（`-1` = 未知 / 与具体 SDK 无关）。
 * @property faultDomain 故障域（`RoFaultDomain.*`）。
 * @property rawStack 原始堆栈（可为空；RO 只取摘要）。
 */
interface CrashSignal {

    /** 崩溃的 SDK（`-1` = 未知）。 */
    val sdkId: Int

    /** 故障域（`RoFaultDomain.*`）。 */
    val faultDomain: String

    /** 原始堆栈（可为空；**RO 只会取它的摘要**）。 */
    val rawStack: String?
}

/**
 * 崩溃信号的工厂（省掉宿主写实现类的样板）。
 */
object RoCrashSignals {

    /** native 崩溃（进程被杀）。 */
    fun nativeCrash(sdkId: Int, rawStack: String? = null): CrashSignal =
        SimpleCrashSignal(sdkId, RoFaultDomain.NATIVE, rawStack)

    /** JVM 异常。 */
    fun javaException(sdkId: Int, rawStack: String? = null): CrashSignal =
        SimpleCrashSignal(sdkId, RoFaultDomain.JAVA, rawStack)

    /** Objective-C 异常。 */
    fun objcException(sdkId: Int, rawStack: String? = null): CrashSignal =
        SimpleCrashSignal(sdkId, RoFaultDomain.OBJC, rawStack)
}

/** 简单的 [CrashSignal] 实现。 */
class SimpleCrashSignal(
    override val sdkId: Int,
    override val faultDomain: String,
    override val rawStack: String? = null,
) : CrashSignal

/**
 * **堆栈摘要**（sha256 → 十六进制，截断到 64 个字符）。
 *
 * 对应遥测字段 `stack_digest`（`string(64)`，**仅摘要，不含原始堆栈**）。
 *
 * 没有堆栈时返回 `null`——**空串会污染服务端的语义**
 * （与 `TelemetryPayload` 「没值的可选字段完全不存在」是同一条规矩）。
 */
object RoStackDigest {

    /** 摘要的最大长度（与遥测字段 `stack_digest` 的 `string(64)` 对齐）。 */
    const val MAX_LENGTH = 64

    /** 计算摘要；`rawStack` 为空时返回 `null`。 */
    fun of(rawStack: String?): String? {
        if (rawStack.isNullOrEmpty()) return null
        val bytes = MessageDigest.getInstance("SHA-256").digest(rawStack.toByteArray(Charsets.UTF_8))
        val sb = StringBuilder(bytes.size * 2)
        for (b in bytes) {
            val v = b.toInt() and 0xFF
            sb.append(HEX[v ushr 4])
            sb.append(HEX[v and 0x0F])
        }
        return sb.toString().take(MAX_LENGTH)
    }

    private val HEX = "0123456789abcdef".toCharArray()
}
