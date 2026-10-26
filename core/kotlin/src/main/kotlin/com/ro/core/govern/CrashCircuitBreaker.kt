package com.ro.core.govern

import com.ro.core.RoReason
import com.ro.core.host.SdkDisableGate
import com.ro.core.telemetry.TelemetryClient
import com.ro.json.MiniJson

/**
 * **崩溃熔断器**（主计划 T4.4）—— 检测 → 上报 → **下次启动禁用该 SDK**。
 *
 * ## 状态机（持久化）
 *
 * 每个 SDK 独立记账：
 *
 * | 字段 | 含义 |
 * |---|---|
 * | `consecutive` | 连续崩溃次数（初始化成功一次即清零） |
 * | `permanent` | 是否 **永久熔断**（连续崩溃达到阈值；只能由客户手动复位） |
 * | `pending_disable` | **下次启动禁用**的标记（本次崩溃写下，下次启动消费） |
 * | `fault_domain` | 最近一次崩溃的故障域 |
 * | `stack_digest` | 最近一次崩溃的 **堆栈摘要**（**不是原始堆栈**） |
 *
 * ```
 *  崩溃 #1 ──► pending_disable = true ──┐
 *                                      │  下次启动
 *                                      ▼
 *                              本次启动禁用该 SDK ──► 游戏照常可玩
 *                                      │
 *  崩溃 #2 ──► consecutive = 2           │（若 SDK 在被禁用期间仍然崩溃，
 *                                      │   例如它在静态初始化里就炸）
 *  崩溃 #3 ──► consecutive = 3 ──► permanent = true ──► 永久熔断 + 告警
 * ```
 *
 * ## 为什么「连续 3 次」和「下次启动禁用」不矛盾
 *
 * 「下次启动禁用」拦得住 **正常路径** 的崩溃（不 init 它，它就不会崩）。
 * 但如果 SDK 在 **类静态初始化 / JNI 加载** 阶段就炸——那不是「init 失败」，
 * 而是「进程根本起不来」——此时禁用拦不住，崩溃会继续发生，
 * 连续计数才会涨到 3，触发 **永久熔断 + 告警**。
 *
 * ## 真机还需要什么（本仓库给不了）
 *
 * 1. **NDK 信号处理器**：`SIGSEGV` / `SIGABRT` / `SIGBUS` … 的 handler，
 *    取出崩溃栈并写进「上次崩溃」标记文件；
 * 2. **启动前写标记**：在 **任何 SDK init 之前** 写「本次启动标记」，
 *    下次启动发现标记还在 → 说明上次是异常终止；
 * 3. 本类的 [recordCrash] 由宿主在 **捕获到信号** 时调用
 *    （native 崩溃时进程要死，**记账必须发生在信号处理器里**）。
 *
 * @property store 状态持久化。
 * @property telemetry 遥测客户端（可为空 = 不上报）。
 * @property alertSink 告警出口（可为空 = 不告警）。
 * @property permanentThreshold 连续崩溃多少次后 **永久** 熔断。
 */
class CrashCircuitBreaker(
    private val store: CrashStateStore,
    private val telemetry: TelemetryClient? = null,
    private val alertSink: RoAlertSink? = null,
    private val permanentThreshold: Int = DEFAULT_PERMANENT_THRESHOLD,
) : SdkDisableGate {

    /** 每个 SDK 的记账。 */
    private class SdkState(
        var consecutive: Int = 0,
        var permanent: Boolean = false,
        var pendingDisable: Boolean = false,
        var faultDomain: String? = null,
        var stackDigest: String? = null,
    )

    private val states = LinkedHashMap<Int, SdkState>()

    /** **本次启动**被禁用的 SDK（`sdk_id` → reason）。 */
    private val disabledThisLaunch = LinkedHashMap<Int, Int>()

    /** 状态是否已从持久化载入。 */
    private var loaded = false

    // ------------------------------------------------------------------ 启动

    /**
     * **启动时调用**：读取上次的状态，把「上次崩溃的 SDK」标记为 **本次启动禁用**。
     *
     * @return 本次启动的禁用情况。
     */
    fun onLaunch(): LaunchState {
        load()
        for ((sdkId, st) in states) {
            if (st.pendingDisable) {
                // 消费标记：这次启动禁用它，且不再禁用下一次。
                st.pendingDisable = false
                disabledThisLaunch[sdkId] = RoReason.CIRCUIT_OPEN
            }
            if (st.permanent) {
                disabledThisLaunch[sdkId] = RoReason.CIRCUIT_OPEN
            }
        }
        persist()
        return launchState()
    }

    /** 本次启动的禁用情况。 */
    fun launchState(): LaunchState = LaunchState(
        disabledSdkIds = disabledThisLaunch.keys.toList(),
        permanentlyDisabledSdkIds = states.filter { it.value.permanent }.keys.toList(),
    )

    // ------------------------------------------------------------------ 崩溃

    /**
     * 记录一次崩溃。
     *
     * @param signal 崩溃信号（宿主注入）。
     * @return 判定结果。
     */
    fun recordCrash(signal: CrashSignal): CrashVerdict {
        ensureLoaded()
        val sdkId = signal.sdkId
        val st = states.getOrPut(sdkId) { SdkState() }
        st.consecutive++
        st.faultDomain = signal.faultDomain
        // ⚠️ 只留摘要：原始堆栈 **绝不落盘、绝不上报**。
        st.stackDigest = RoStackDigest.of(signal.rawStack)

        val wasPermanent = st.permanent
        val verdict: CrashVerdict = when {
            wasPermanent -> {
                // 已经永久熔断了：只记账，不再重复告警（避免告警风暴）。
                CrashVerdict.Recorded(sdkId, st.consecutive, permanent = true)
            }
            st.consecutive >= permanentThreshold -> {
                st.permanent = true
                CrashVerdict.PermanentlyTripped(sdkId, st.consecutive)
            }
            else -> {
                // 第一次崩溃：写下「下次启动禁用」。
                st.pendingDisable = true
                CrashVerdict.CircuitOpened(sdkId, st.consecutive)
            }
        }
        persist()

        when (verdict) {
            is CrashVerdict.CircuitOpened -> {
                // 熔断打开 → 上报（P0，遥测规范 §6.1）+ 告警。
                telemetry?.circuitOpen(sdkId, st.consecutive, signal.faultDomain, st.stackDigest)
                alertSink?.onAlert(
                    RoAlert(
                        kind = RoAlertKind.CRASH_CIRCUIT_OPEN,
                        sdkId = sdkId,
                        message = "SDK $sdkId 崩溃，熔断打开，下次启动将禁用该 SDK",
                        detail = "consecutive=${st.consecutive}, fault_domain=${signal.faultDomain}",
                    ),
                )
            }
            is CrashVerdict.PermanentlyTripped -> {
                telemetry?.circuitOpen(sdkId, st.consecutive, signal.faultDomain, st.stackDigest)
                alertSink?.onAlert(
                    RoAlert(
                        kind = RoAlertKind.CRASH_PERMANENT_TRIP,
                        sdkId = sdkId,
                        message = "SDK $sdkId 连续崩溃 ${st.consecutive} 次，已永久熔断",
                        detail = "fault_domain=${signal.faultDomain}",
                    ),
                )
            }
            else -> Unit
        }
        return verdict
    }

    /**
     * 该 SDK 初始化成功 → 连续失败计数清零。
     *
     * 「下次启动禁用」的标记 **也一并清掉**：它既然能正常初始化，就没必要禁用。
     */
    fun onSuccess(sdkId: Int) {
        ensureLoaded()
        val st = states[sdkId] ?: return
        if (st.consecutive == 0 && !st.pendingDisable) return
        st.consecutive = 0
        st.pendingDisable = false
        persist()
    }

    /**
     * 客户在设置页里手动复位（重新启用该 SDK）。
     *
     * **只有这一条路** 能解除永久熔断。
     */
    fun reset(sdkId: Int) {
        ensureLoaded()
        states.remove(sdkId)
        disabledThisLaunch.remove(sdkId)
        persist()
    }

    // ------------------------------------------------------------------ 查询

    /** 该 SDK 本次启动是否被禁用（[SdkDisableGate]）。 */
    override fun isDisabled(sdkId: Int): Boolean = disabledThisLaunch.containsKey(sdkId)

    /** 该 SDK 的禁用原因（[SdkDisableGate]）。 */
    override fun reasonOf(sdkId: Int): Int = disabledThisLaunch[sdkId] ?: RoReason.NONE

    /** 该 SDK 是否已 **永久** 熔断。 */
    fun isPermanentlyDisabled(sdkId: Int): Boolean = states[sdkId]?.permanent == true

    /** 该 SDK 的连续崩溃次数。 */
    fun consecutiveFailures(sdkId: Int): Int = states[sdkId]?.consecutive ?: 0

    // ------------------------------------------------------------------ 内部

    private fun ensureLoaded() {
        if (!loaded) load()
    }

    private fun load() {
        loaded = true
        states.clear()
        val text = store.read() ?: return
        val root = runCatching { MiniJson.parseObject(text) }.getOrNull() ?: return
        val version = (root["version"] as? Long)?.toInt() ?: return
        // 未知版本 → 当作空状态（**绝不猜测**）。
        if (version != STATE_VERSION) return
        val sdks = root["sdks"] as? Map<*, *> ?: return
        for ((key, value) in sdks) {
            val sdkId = key.toString().toIntOrNull() ?: continue
            val m = value as? Map<*, *> ?: continue
            states[sdkId] = SdkState(
                consecutive = (m["consecutive"] as? Long)?.toInt() ?: 0,
                permanent = m["permanent"] as? Boolean ?: false,
                pendingDisable = m["pending_disable"] as? Boolean ?: false,
                faultDomain = m["fault_domain"] as? String,
                stackDigest = m["stack_digest"] as? String,
            )
        }
    }

    private fun persist() {
        val sdks = LinkedHashMap<String, Any?>()
        for ((sdkId, st) in states) {
            if (st.consecutive == 0 && !st.permanent && !st.pendingDisable) continue
            val m = LinkedHashMap<String, Any?>()
            m["consecutive"] = st.consecutive
            m["permanent"] = st.permanent
            m["pending_disable"] = st.pendingDisable
            st.faultDomain?.let { m["fault_domain"] = it }
            st.stackDigest?.let { m["stack_digest"] = it }
            sdks[sdkId.toString()] = m
        }
        val root = LinkedHashMap<String, Any?>()
        root["version"] = STATE_VERSION
        root["sdks"] = sdks
        store.write(MiniJson.write(root))
    }

    companion object {
        /** 持久化状态格式版本。 */
        const val STATE_VERSION = 1

        /** 连续崩溃多少次后 **永久** 熔断。 */
        const val DEFAULT_PERMANENT_THRESHOLD = 3
    }
}

/**
 * **本次启动的禁用情况**。
 *
 * @property disabledSdkIds 本次启动被禁用的 SDK。
 * @property permanentlyDisabledSdkIds 已永久熔断的 SDK。
 */
class LaunchState(
    val disabledSdkIds: List<Int>,
    val permanentlyDisabledSdkIds: List<Int>,
) {
    override fun toString(): String =
        "LaunchState(disabled=$disabledSdkIds, permanent=$permanentlyDisabledSdkIds)"
}

/**
 * **崩溃判定结果**。
 */
sealed class CrashVerdict {

    /** 崩溃的 SDK。 */
    abstract val sdkId: Int

    /** 连续崩溃次数。 */
    abstract val consecutiveFailures: Int

    /** 是否已永久熔断。 */
    open val permanent: Boolean get() = false

    /** 已记录（尚未熔断，或早已永久熔断）。 */
    class Recorded(
        override val sdkId: Int,
        override val consecutiveFailures: Int,
        override val permanent: Boolean = false,
    ) : CrashVerdict()

    /** **熔断打开**：该 SDK 下次启动被禁用。 */
    class CircuitOpened(
        override val sdkId: Int,
        override val consecutiveFailures: Int,
    ) : CrashVerdict()

    /** **永久熔断**：连续崩溃达到阈值，已告警。 */
    class PermanentlyTripped(
        override val sdkId: Int,
        override val consecutiveFailures: Int,
    ) : CrashVerdict() {
        override val permanent: Boolean get() = true
    }
}
