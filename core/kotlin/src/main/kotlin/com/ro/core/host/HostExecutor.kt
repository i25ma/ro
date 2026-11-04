package com.ro.core.host

import com.ro.adapter.RoAdapter
import com.ro.adapter.RoAdapterFactory
import com.ro.adapter.RoConsentHook
import com.ro.adapter.RoContext
import com.ro.core.RoReason
import com.ro.core.RoSdkEntry
import com.ro.core.telemetry.RoClock
import com.ro.core.telemetry.TelemetryClient
import com.ro.core.telemetry.TelemetryFaultDomain
import com.ro.core.telemetry.TelemetryNames
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.CountDownLatch
import java.util.concurrent.ExecutorService
import java.util.concurrent.Executors
import java.util.concurrent.Future
import java.util.concurrent.TimeUnit
import java.util.concurrent.TimeoutException

/**
 * **主线程调度器**（宿主注入）。
 *
 * 适配器只声明「要不要主线程」，**切换由宿主做**（adapter-interface.md §4.1）。
 * Android 宿主用 `Handler(Looper.getMainLooper())` 实现；测试里用同步实现。
 */
interface MainThreadDispatcher {

    /** 把任务投递到主线程。 */
    fun post(block: () -> Unit)

    /** 当前是否已经在主线程。 */
    val isMainThread: Boolean
}

/** 同步执行的调度器（测试 / 无 UI 环境下使用）。 */
class ImmediateMainThreadDispatcher : MainThreadDispatcher {

    override fun post(block: () -> Unit) {
        block()
    }

    override val isMainThread: Boolean = true
}

/**
 * **宿主执行层**：把 Core 产出的动作真正执行掉（主计划 T4.1 / T4.3）。
 *
 * 宿主必须保证的三件事（adapter-interface.md §4.1）：
 *  1. **异常必须被捕获** —— 一个 SDK 崩了不能带崩游戏；
 *  2. **必须设置超时并可中断** —— 单 SDK 超时不能吃掉整个 init 预算；
 *  3. **主线程切换由宿主做** —— 适配器只声明需求。
 *
 * @property adapterFactory 适配器工厂（**零反射**，见 `com.ro.adapter.RoAdapterRegistry`）。
 * @property healthGuard 熔断器 + 异常隔离。
 * @property budget init 预算。
 * @property mainThread 主线程调度器。
 * @property background 工作线程池；`null` = 同步执行（此时超时 **无法中断**，仅用于测试）。
 * @property clock 双时钟（**由遥测子系统持有**，宿主不自己实现一套）。
 * @property disableGate SDK 禁用闸门；`null` = 没有闸门（崩溃熔断 / 远程 kill-switch 未接入）。
 */
class HostExecutor(
    private val adapterFactory: RoAdapterFactory,
    private val healthGuard: HealthGuard = HealthGuard(),
    private val budget: BudgetExecutor,
    private val mainThread: MainThreadDispatcher = ImmediateMainThreadDispatcher(),
    private val background: ExecutorService? = null,
    private val clock: RoClock,
    private val telemetry: TelemetryClient? = null,
    private val context: RoContext = RoContext(null),
    private val disableGate: SdkDisableGate? = null,
) {

    /**
     * 本次会话累计初始化耗时（毫秒）—— 遥测规范 §3.2.3 的 `total_init_ms`。
     *
     * **口径**：≡ Σ 同会话全部 `ro.sdk.init.end.duration_ms`（**含**失败与超时）。
     * 所以它**必须**与上报出去的 `duration_ms` 用**同一个数** ——
     * 这里是唯一的记账点，**不在别处重算**（否则就出现了两个真源，迟早漂移）。
     */
    var totalInitMs: Int = 0
        private set

    /**
     * 本次会话**成功**初始化的 SDK 数量 —— 遥测规范 §3.2.3 的 `sdk_count`。
     *
     * **口径**：`ro.sdk.init.end` 且 `result = ok` 的 SDK 个数。
     */
    var succeededInitCount: Int = 0
        private set

    /**
     * **已成功初始化**的适配器实例（`sdk_id` → 实例）。
     *
     * 存在的唯一理由：**撤回同意**时要通知它们停用
     * （`spec/gate-semantics.md` §5.4 · 不变量 G-8）。
     * 工厂的 `create()` **每次都返回新实例** → 不留住就找不到「那一个」。
     *
     * 用 `ConcurrentHashMap` 而不是 `mutableMapOf`：通知可能来自任意线程
     * （游戏在主线程回调同意变化，而 init 在工作线程上跑）。
     */
    private val initializedAdapters = ConcurrentHashMap<Int, RoAdapter>()

    /** 一次 init 的结果。 */
    enum class InitOutcome {
        /** 成功。 */
        OK,

        /** 超时（已中断）。 */
        TIMEOUT,

        /** 抛了异常（已隔离，游戏不受影响）。 */
        EXCEPTION,

        /** 该 SDK 已熔断。 */
        CIRCUIT_OPEN,

        /** 预算耗尽。 */
        BUDGET_EXCEEDED,

        /** 找不到对应的适配器（`adapter_id` 未注册）。 */
        ADAPTER_NOT_FOUND;

        /**
         * 适配器的 `init` **有没有被真的调用**。
         *
         * 这是宿主回写位图的**唯一判据**（core-abi.md §5.2.2）：
         * - `false`（宿主在动手之前就否决了：禁用闸门 / 熔断 / 预算 / 适配器未注册）
         *   → 这一位要**从 `executed_mask` 撤回**并改记 `skipped_mask`；
         * - `true`（调用过了，哪怕超时或抛异常）
         *   → 保持 `executed_mask`（初始化机会已经用掉，不许再试第二次）。
         *
         * 三端必须**逐条对齐**（Swift `HostExecutor.Outcome.adapterInvoked` /
         * TS `RoOrchestrator.executeInit` 的返回值）。
         */
        val adapterInvoked: Boolean
            get() = when (this) {
                OK, TIMEOUT, EXCEPTION -> true
                CIRCUIT_OPEN, BUDGET_EXCEEDED, ADAPTER_NOT_FOUND -> false
            }
    }

    /** 执行一次 init。 */
    fun executeInit(entry: RoSdkEntry, adapterId: Int): InitOutcome {
        val sdkId = entry.sdkId

        // ⚠️ **下面 ⓿①②③ 这三种否决一律不记 init 预算**（它们的共同点是
        //    「**适配器根本没被调用**」→ 压根没有耗时 → 没有东西可扣）：
        //      · ⓿ 禁用闸门 / ① 熔断打开 / ② 预算已耗尽 / ③ 适配器未注册；
        //      · 前三者宿主**主动**否决，③ 连实例都拿不到 —— 都不是「跑过但失败」。
        //    Swift 端同理（`HostExecutor.swift` 的 circuit_open / budget /
        //    adapter_not_found 三个分支都在 `budget.consume(...)` **之前**就 return 了）。
        //    → 记预算的口径只有一条：**适配器被调用过了**（成功 / 超时 / 抛异常 都算）。

        // ⓿ 禁用闸门：崩溃熔断 / 远程 kill-switch 命中的 SDK 本次不初始化。
        //    原因码由闸门给出（circuit_open / disabled），遥测只报一条 skipped。
        val gate = disableGate
        if (gate != null && gate.isDisabled(sdkId)) {
            val reason = gate.reasonOf(sdkId)
            telemetry?.sdkInitSkipped(sdkId, reason, null)
            return InitOutcome.CIRCUIT_OPEN
        }

        // ① 熔断：已熔断的 SDK 本次会话不再尝试。
        if (healthGuard.isCircuitOpen(sdkId)) {
            telemetry?.sdkInitSkipped(sdkId, RoReason.CIRCUIT_OPEN, null)
            return InitOutcome.CIRCUIT_OPEN
        }

        // ② 预算：预算耗尽就不再 init（budget 是宿主职责，Core 不管）。
        if (budget.isExhausted()) {
            telemetry?.budgetExceeded("init_total", budget.spentMs, budget.totalBudgetMs, sdkId)
            telemetry?.sdkInitSkipped(sdkId, RoReason.BUDGET, null)
            return InitOutcome.BUDGET_EXCEEDED
        }

        // ③ 找适配器：未注册 → 上报 adapter_not_found，不崩溃。
        //
        //    ⚠️ **这里也要记一次连续失败**（`healthGuard.onFailure(sdkId)`）——
        //    **2026-11-04 合同裁决**：「触发这个分支的，**不管什么端**都要记」。
        //    Swift 端一直记（`HostExecutor.swift` 的 adapter_not_found 分支
        //    在 `budget.consume(...)` 之前就 `healthGuard.recordFailure(sdkId:)`），
        //    Kotlin 端此前**不记** → 两端的连续失败计数与**熔断时机**分叉：
        //    同一个「漏注册」的包，Android 永远不熔断，iOS 记满 3 次就熔断。
        //
        //    为什么「适配器压根没被调用」也要记（这一条最容易判错）：
        //    熔断计数器的输入是「**这个 SDK 的初始化没成功**」，
        //    不是「适配器跑了没跑」→ 熔断要解决的是
        //    「这个 SDK 在这台设备上一直起不来」——
        //    「没注册适配器」正是「永远起不来」的一种，**不该**被排除在外。
        //
        //    ⚠️ 与「init 预算」的口径**不同**，别混成一条：
        //    预算记的是**耗时** → 没调用就没耗时 → **不记**；
        //    熔断记的是**失败** → 没调用照样是失败 → **要记**。
        //    **两笔账不是一回事**（预算 = 冷启动时间；熔断 = 这个 SDK 坏没坏）。
        //
        //    ⚠️ **上报点在「熔断打开」，不是在这个分支上** ——
        //    `spec/core-abi.md` §5.6：「熔断打开时上报 `ro.sdk.circuit.open`
        //    （P0，立即发送，必填 `sdk_id` / `consecutive_failures` / `fault_domain`）」。
        //    → 这条义务**没有限定失败来源**：本分支（适配器压根没注册）也会把熔断打开
        //    （§3.17 裁决：没注册适配器也是「这个 SDK 一直起不来」，一样记连续失败）
        //    → 所以它**同样**要在打开的那一刻上报 → 统一走 [onInitFailure]。
        val adapter = adapterFactory.create(sdkId, adapterId)
        if (adapter == null) {
            telemetry?.sdkInitEnd(sdkId, 0, TelemetryNames.RESULT_EXCEPTION, "adapter_not_found")
            recordInitResult(0, false)
            onInitFailure(sdkId)
            return InitOutcome.ADAPTER_NOT_FOUND
        }

        val timeoutMs = budget.effectiveTimeoutMs(entry.timeoutMs)
        telemetry?.sdkInitBegin(sdkId, entry.trigger, entry.priority, entry.requiresConsent != 0)

        val startedAt = safeMonoMs()

        // ④ 真正去调适配器（成功 / 超时 / 抛异常 都从这里出来）。
        //    兜底：连「执行 init」这一步本身都炸了，也不许把游戏带崩
        //    （例如适配器抛了 `VirtualMachineError` —— 那也是「跑过了」）。
        val result = try {
            runInit(adapter, timeoutMs)
        } catch (t: Throwable) {
            RunResult.EXCEPTION
        }
        val elapsed = elapsedSince(startedAt)

        // ⑤ **init 预算的记账点：无论成败都累加**。
        //
        //    规范真源（`spec/adapter-interface.md` §4）：
        //        「无论成败 → 累加 init 预算；预算耗尽 → 上报 ro.budget.exceeded」
        //
        //    ⚠️ **为什么抛异常也必须记账**：
        //      规范的口径是「**调用过了就占预算**」——一个炸掉的 SDK 照样吃掉了冷启动时间，
        //      放它「免费」＝ 让一份坏 SDK 白白拖长冷启动（预算被无限架空）。
        //      Swift 端**早就**是这么做的（`core/swift/Sources/RoCoreHost/HostExecutor.swift:280`
        //      在分支判断**之前**无条件 `budget.consume(elapsed)`，注释写着「无论成败都累加 init 预算（spec §4）」），
        //      TS 端也在同一条位置记 —— 三端必须同口径。
        //      → 本仓真的踩过这一刀：Kotlin 端此前**只有** OK / TIMEOUT 分支记预算，
        //        EXCEPTION 分支只调 `onAdapterFailure()`（那是**遥测会话级汇总**
        //        `total_init_ms` / `sdk_count` 的记账点，**不是** init 预算），
        //        于是**抛异常的 SDK 的耗时没进预算** → 同一份计划、同样耗时，
        //        Android 会比 iOS **多初始化几个 SDK** 才耗尽预算（三端行为分叉）。
        //
        //    ⚠️ **为什么记账点必须在分支之前、且只记一次**：
        //      放在「适配器已经跑过」之后、分支之前 → 成功 / 超时 / 异常 三条分支
        //      都**已经**记过了 → 分支里**不再**记第二次（否则同一笔耗时会被扣两遍）；
        //      下面的兜底 `catch` 也**不**再记（它接的是宿主自己的代码炸了，
        //      那次 init 的耗时已经记在上面这一条里了）。
        //      ⚠️ 注意：**不要动** `recordInitResult` —— 那是遥测会话级汇总
        //      （`total_init_ms` / `sdk_count`），它的口径是「含失败与超时」，
        //      本来就在**正确地**累加，与 init 预算是**两笔不同的账**。
        budget.record(elapsed)

        return try {
            when (result) {
                RunResult.OK -> {
                    healthGuard.onSuccess(sdkId)
                    telemetry?.sdkInitEnd(sdkId, elapsed, TelemetryNames.RESULT_OK)
                    recordInitResult(elapsed, true)
                    // 留住这个适配器实例：**撤回同意时**要通知它停用
                    // （`spec/gate-semantics.md` §5.4 · 不变量 G-8）。
                    // 工厂每次 `create` 都会给新实例 → 不留住就再也找不到「那一个」了。
                    initializedAdapters[sdkId] = adapter
                    InitOutcome.OK
                }
                RunResult.TIMEOUT -> {
                    telemetry?.sdkInitEnd(sdkId, elapsed, TelemetryNames.RESULT_TIMEOUT)
                    recordInitResult(elapsed, false)
                    onInitFailure(sdkId)
                    InitOutcome.TIMEOUT
                }
                RunResult.EXCEPTION -> {
                    onAdapterFailure(sdkId, elapsed)
                    InitOutcome.EXCEPTION
                }
            }
        } catch (t: Throwable) {
            // 兜底：宿主自己的代码（熔断 / 遥测）炸了，也不许把游戏带崩。
            // init 预算**已经**在上面记过了（适配器确实跑过）→ 这里不重复记。
            onAdapterFailure(sdkId, elapsed)
            InitOutcome.EXCEPTION
        }
    }

    /**
     * 安全地读一次单调时钟；宿主时钟自己炸了 → 返回 `null`。
     *
     * ⚠️ **为什么不能直接调 `clock.monoMs()`**：
     * 时钟是**宿主注入**的（[RoClock]），宿主实现自己坏掉也是可能的；
     * 而 `executeInit()` 的承诺是「**连 init 这一步炸了也不许把游戏带崩**」。
     * 一旦时钟抛异常而没人接，这个承诺就破了——
     * 此前正是这样：兜底 `catch` 里**又调了一次** `clock.monoMs()`，
     * 时钟一炸，异常就从 `executeInit()` **逃了出去**。
     *
     * 读不到时间就**记 0**（而不是让异常逃出去）。
     */
    private fun safeMonoMs(): Long? = try {
        clock.monoMs()
    } catch (t: Throwable) {
        null
    }

    /** 距 `startedAt` 过了多少毫秒；读不到时间就记 0。 */
    private fun elapsedSince(startedAt: Long?): Int {
        if (startedAt == null) return 0
        val now = safeMonoMs() ?: return 0
        return (now - startedAt).toInt()
    }

    /** 关掉工作线程池。 */
    fun close() {
        background?.shutdownNow()
    }

    /**
     * 记一次初始化失败，并在**熔断打开的那一刻**上报 `ro.sdk.circuit.open`。
     *
     * ⚠️ **上报点是「熔断打开」，不是「失败」** ——
     *    `spec/core-abi.md` §5.6：「熔断打开时上报 `ro.sdk.circuit.open`
     *    （P0，立即发送，必填 `sdk_id` / `consecutive_failures` / `fault_domain`）」。
     *    这条义务**没有限定失败来源** → 适配器抛异常 / init 超时 / 适配器没注册，
     *    **三条路径任何一条**打开熔断都要报。
     *    （此前只有「适配器抛异常」那条报，另外两条漏报 → 同一个 SDK
     *    因为失败来源不同而**上报与否不同** = 遥测在骗人。）
     *
     * ⚠️ **为什么 `fault_domain` 这里恒为 `java`** ——
     *    遥测规范 §3 的闭集是 `java` / `objc` / `native`：
     *    `native` 归**崩溃熔断器**（进程直接死那条路），
     *    `java` / `objc` 才是**可捕获异常**（进程存活）这条路的取值 ——
     *    而本端是 JVM → `java`。
     *
     * ⚠️ **只有「这一次刚好打开」才报**（`HealthGuard.onFailure` 的返回值）——
     *    熔断打开后该 SDK 不再被初始化 → 不会重复报；
     *    客户手动 `reset()` 之后重新计数、再打开 → 那是**另一次**熔断事件，再报一次。
     */
    private fun onInitFailure(sdkId: Int) {
        val opened = healthGuard.onFailure(sdkId)
        if (!opened) return
        telemetry?.circuitOpen(
            sdkId,
            healthGuard.failureCount(sdkId),
            TelemetryFaultDomain.JAVA,
        )
    }

    private fun onAdapterFailure(sdkId: Int, elapsedMs: Int) {
        telemetry?.sdkInitEnd(sdkId, elapsedMs, TelemetryNames.RESULT_EXCEPTION, "exception")
        recordInitResult(elapsedMs, false)
        onInitFailure(sdkId)
    }

    /**
     * 撤回同意：通知**已初始化**的适配器停用。
     *
     * `spec/gate-semantics.md` §5.4 第 2 步 · 不变量 **G-8**：
     * 「撤回之后，已初始化的 SDK 收到 `onConsentDenied()`」。
     *
     * ## 契约（`RoConsentHook`，**可选扩展**）
     * -----------------------------------------
     *   · 适配器**只做转发**，不自行判断同意状态（红线：不能出现第二个门闩）；
     *   · 没实现该钩子 → **no-op**，仍然合规（很多 SDK 根本没有停用 API）。
     *
     * ## 为什么要留住适配器实例
     * --------------------------
     * 工厂的 `create(sdkId, adapterId)` **每次都返回新实例** →
     * 不留住「初始化时那个」，撤回时就**找不到该通知谁**。
     * 所以这里留一份**成功初始化**的实例表（失败的 / 没初始化的不在表里 ——
     * 「已初始化」是 §5.4 的原话）。
     *
     * ⚠️ **适配器抛异常不许把游戏带崩** —— 与 init 路径同一条底线。
     *
     * @return 实际收到通知的适配器个数。
     */
    fun notifyConsentDenied(): Int {
        var notified = 0
        for ((_sdkId, adapter) in initializedAdapters) {
            val hook = adapter as? RoConsentHook ?: continue
            try {
                hook.onConsentDenied()
                notified++
            } catch (t: Throwable) {
                // 适配器自己炸了也不许影响宿主（与 init 路径同一条底线）。
            }
        }
        return notified
    }

    /**
     * 记一次 init 结果（遥测规范 §3.2.3 的 `total_init_ms` / `sdk_count`）。
     *
     * ⚠️ **必须在与 [TelemetryClient.sdkInitEnd] 同一个位置调用**，
     * 且**用同一个 `elapsedMs`** —— 会话级汇总必须能与逐条 `duration_ms` 对账。
     */
    private fun recordInitResult(elapsedMs: Int, succeeded: Boolean) {
        totalInitMs += elapsedMs
        if (succeeded) succeededInitCount += 1
    }

    private enum class RunResult { OK, TIMEOUT, EXCEPTION }

    private fun runInit(adapter: RoAdapter, timeoutMs: Int): RunResult {
        // 同步模式（无工作线程池）：直接在当前线程跑；此时 **无法中断**，
        // 超时只是「记账」——真机必须提供工作线程池。
        if (background == null) {
            return try {
                adapter.init(context, timeoutMs)
                RunResult.OK
            } catch (t: Throwable) {
                if (t is VirtualMachineError) throw t
                RunResult.EXCEPTION
            }
        }

        val future: Future<*> = background.submit {
            if (adapter.requiresMainThread) {
                // 需要主线程：投递过去，并等它完成（超时由等待方负责）。
                val latch = CountDownLatch(1)
                mainThread.post {
                    try {
                        adapter.init(context, timeoutMs)
                    } finally {
                        latch.countDown()
                    }
                }
                latch.await()
            } else {
                adapter.init(context, timeoutMs)
            }
        }
        return try {
            future.get(timeoutMs.toLong(), TimeUnit.MILLISECONDS)
            RunResult.OK
        } catch (e: TimeoutException) {
            future.cancel(true)
            RunResult.TIMEOUT
        } catch (e: InterruptedException) {
            future.cancel(true)
            Thread.currentThread().interrupt()
            RunResult.EXCEPTION
        } catch (e: java.util.concurrent.ExecutionException) {
            val cause = e.cause
            if (cause is VirtualMachineError) throw cause
            RunResult.EXCEPTION
        }
    }

    companion object {
        /**
         * 建一个后台工作线程池（宿主用）。
         *
         * 线程数很少：RO 的 init 是 **低频、低并发** 的，不需要大池子。
         */
        fun defaultBackgroundPool(threads: Int = 2): ExecutorService =
            Executors.newFixedThreadPool(threads) { runnable ->
                Thread(runnable, "ro-init").apply { isDaemon = true }
            }
    }
}
