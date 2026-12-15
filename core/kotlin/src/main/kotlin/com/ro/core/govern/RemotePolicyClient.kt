package com.ro.core.govern

import com.ro.core.RoPlan
import com.ro.core.RoReason
import com.ro.core.telemetry.TelemetryClient
import java.io.File
import java.util.concurrent.Executors
import java.util.concurrent.ScheduledExecutorService
import java.util.concurrent.TimeUnit

/**
 * **策略来源**（宿主实现 HTTP / 长连接）。
 *
 * 返回 `null` = 「拿不到」（离线 / 服务端没新版本）——
 * 这两种情况在端上 **没有区别**：都回退到本地缓存。
 */
fun interface RemotePolicyFetcher {

    /** 拉一份策略文本（线格式，见 [RemotePolicyCodec]）。 */
    fun fetch(): String?
}

/**
 * **策略缓存**（持久化「最后一次已知可用策略」）。
 *
 * 离线时端上靠它继续工作——这就是「远程降级与开关」的 **本地兜底**。
 */
interface RemotePolicyCache {

    /** 读缓存；没有缓存时返回 `null`。 */
    fun read(): String?

    /** 写缓存（只写 **通过校验** 的策略）。 */
    fun write(text: String)
}

/** 内存缓存（测试 / 不落盘场景）。 */
class InMemoryRemotePolicyCache(initial: String? = null) : RemotePolicyCache {

    private var text: String? = initial

    override fun read(): String? = text

    override fun write(text: String) {
        this.text = text
    }
}

/** 文件缓存（真机：写到 app 私有目录）。 */
class FileRemotePolicyCache(private val file: File) : RemotePolicyCache {

    override fun read(): String? {
        if (!file.isFile) return null
        return runCatching { file.readText(Charsets.UTF_8) }.getOrNull()
    }

    override fun write(text: String) {
        val parent = file.parentFile
        if (parent != null && !parent.isDirectory) parent.mkdirs()
        // ⚠️ **原子写**（先写临时文件再改名）。
        //   直接 `file.writeText(...)` 会**先截断**目标文件 —— 进程在写一半被杀
        //   就留下一个**截断的**缓存文件 → `RemotePolicyCodec.parse` 解析失败 →
        //   `pollOnce()` 返回 `PollOutcome.None` → **缓存里的 kill_switch 丢失**
        //   → 应用退回编译期计划：那个本该被关掉的 SDK 继续活着。
        //   兄弟实现 `FileCrashStateStore.write()` 已经是这个写法
        //   （crash-handler.md §3.4 的原子写规则），这里保持一致。
        val tmp = File(file.parentFile, file.name + ".tmp")
        tmp.writeText(text, Charsets.UTF_8)
        if (!tmp.renameTo(file)) {
            // 改名失败（跨设备 / 权限）→ 退化成直接覆盖。
            file.writeText(text, Charsets.UTF_8)
            tmp.delete()
        }
    }
}

/**
 * **策略应用器** —— 把一份策略落到运行期。
 *
 * | 字段 | 落地方式 | 生效时机 |
 * |---|---|---|
 * | `enabled = 0` | 写进 [SdkDisableRegistry] | **立即**（≤1 个轮询周期） |
 * | `kill_switch = true` | 写进 [SdkDisableRegistry] | **立即** |
 * | `trigger` / `priority` / `condition_timeout_ms` | 存起来，由宿主用 [RemotePlanOverlay] 装进新计划 | 宿主重装计划时 |
 *
 * @property gate 禁用登记表（远程策略独占）。
 * @property onApplied 策略生效后的回调（宿主在这里重装计划 / 通知游戏）。
 */
class RemotePolicyApplier(
    private val gate: SdkDisableRegistry? = null,
    private val onApplied: (RemotePolicy) -> Unit = {},
) {

    /**
     * 串行化 `apply` 与状态读取（见 [apply] 的线程安全说明）。
     *
     * ⚠️ 锁的边界是**设计决定**：
     * - `current` / `disabledByPolicy` 与闸门落点（`enable` / `disable` /
     *   `setKillSwitch`）必须在**同一个临界区**里 —— 否则两个并发 `apply`
     *   会交错，出现「状态是新策略、闸门还是旧策略」，或解锁之后才
     *   `setKillSwitch` 的窗口（Swift 端仍有这个窗口，不在本次 Android
     *   局部修复范围内）；
     * - `onApplied` 在**锁外**调用 —— 它是宿主代码（可能重装计划 / 通知游戏），
     *   放锁内会把宿主的耗时变成其他线程读写策略的等待，宿主跨线程等待时
     *   还会死锁。代价是：并发 `apply` 时回调的**先后不保证与进入顺序一致**
     *   → 宿主应当从 [currentPolicy] / [overlay] 读**当前**状态，
     *   不要把回调参数当作「最新」默默覆盖本地状态。
     */
    private val lock = Any()

    private var current: RemotePolicy? = null

    /** 本策略禁用了哪些 SDK（用于「策略更新后精确回收」）。 */
    private val disabledByPolicy = LinkedHashSet<Int>()

    /** 应用一份策略（线程安全：状态与闸门在同一个临界区内更新）。 */
    fun apply(policy: RemotePolicy) {
        synchronized(lock) {
            val previousDisabled = LinkedHashSet(disabledByPolicy)
            current = policy
            disabledByPolicy.clear()

            // ① 精确回收：上一份策略禁用、这一份没禁用的 → 重新启用。
            val nowDisabled = LinkedHashSet<Int>()
            for (ov in policy.overrides) {
                if (ov.enabled == false) nowDisabled.add(ov.sdkId)
            }
            for (sdkId in previousDisabled) {
                if (sdkId !in nowDisabled) gate?.enable(sdkId)
            }

            // ② 落闸。
            for (sdkId in nowDisabled) {
                gate?.disable(sdkId, RoReason.DISABLED)
            }
            disabledByPolicy.addAll(nowDisabled)

            // ③ 全局急停：与 ①② 同临界区（不留 unlock 之后才 setKillSwitch 的窗口）。
            gate?.setKillSwitch(policy.killSwitch)
        }

        onApplied(policy)
    }

    /** 当前生效的策略（线程安全快照）。 */
    fun currentPolicy(): RemotePolicy? = synchronized(lock) { current }

    /** 当前生效的覆盖表（线程安全快照）。 */
    fun currentOverrides(): List<RemoteOverride> =
        synchronized(lock) { current?.overrides ?: emptyList() }

    /** 用当前覆盖表生成新计划（宿主重装计划时调用）。 */
    fun overlay(plan: RoPlan): RoPlan = RemotePlanOverlay.apply(plan, currentOverrides())
}

/**
 * **轮询结果**。
 */
sealed class PollOutcome {

    /** 应用了一份新策略。 */
    class Applied(val policy: RemotePolicy) : PollOutcome()

    /** 离线 → 回退到本地缓存的策略。 */
    class Fallback(val policy: RemotePolicy, val reason: String) : PollOutcome()

    /** 策略被拒（静态段护栏 / 校验失败）→ **保留上一份缓存策略**。 */
    class Rejected(val reason: String) : PollOutcome()

    /** 没有任何策略（首次启动且离线）→ 沿用编译期计划。 */
    object None : PollOutcome()
}

/**
 * **远程降级与开关** 的 **设备端客户端**（主计划 T4.5）。
 *
 * ## 硬规则
 *
 * 1. **只允许改动态段**（`trigger` / `priority` / `enabled` / `condition_timeout_ms`）。
 *    任何试图改静态段的策略 **整份拒绝并告警**（`spec/plan-layout.md` §4.3）。
 * 2. **≤60s 生效**：轮询间隔默认 60s，且 **上限就是 60s**（见 [pollIntervalMs]）。
 * 3. **离线回退本地缓存**：拿不到策略时用最后一次 **通过校验** 的缓存策略；
 *    连缓存都没有 → 沿用编译期计划（fail-safe）。
 *
 * ## 真机还需要什么
 *
 * - HTTP 客户端（宿主实现 [RemotePolicyFetcher]）；
 * - 鉴权（token 由宿主注入，**RO 不碰凭据**）；
 * - 后台轮询的保活（Android 建议用 `WorkManager` 或前台服务，而不是常驻线程）。
 *
 * @property fetcher 策略来源（宿主注入）。
 * @property cache 策略缓存（宿主注入）。
 * @property applier 应用器。
 * @property localPlanId 本地编译计划的 `plan_id`。
 * @property localStaticHash 本地编译计划静态段的 sha256。
 * @property alertSink 告警出口。
 * @property telemetry 遥测客户端（可为空 = 不上报）。
 * @property intervalMs 轮询间隔（毫秒）；会被夹到 `[1_000, 60_000]`。
 */
class RemotePolicyClient(
    private val fetcher: RemotePolicyFetcher,
    private val cache: RemotePolicyCache,
    private val applier: RemotePolicyApplier,
    private val localPlanId: String,
    private val localStaticHash: String,
    private val alertSink: RoAlertSink? = null,
    private val telemetry: TelemetryClient? = null,
    intervalMs: Long = DEFAULT_INTERVAL_MS,
) {

    /** 实际生效的轮询间隔（毫秒）——**永远 ≤ 60s**。 */
    val pollIntervalMs: Long = intervalMs.coerceIn(MIN_INTERVAL_MS, MAX_INTERVAL_MS)

    private var scheduler: ScheduledExecutorService? = null

    /**
     * 拉一次并应用。
     *
     * 可 **同步** 调用（测试友好），也可由 [start] 的定时器调用。
     */
    fun pollOnce(): PollOutcome {
        val text = try {
            fetcher.fetch()
        } catch (t: Throwable) {
            null // 拉取失败 = 离线
        }

        if (text == null) {
            // ① 离线 → 本地缓存兜底。
            val cached = cache.read()
            if (cached == null) {
                alertSink?.onAlert(
                    RoAlert(
                        kind = RoAlertKind.REMOTE_POLICY_OFFLINE,
                        message = "离线且没有本地缓存策略，沿用编译期计划",
                    ),
                )
                return PollOutcome.None
            }
            val parsedCached = RemotePolicyCodec.parse(cached)
            if (parsedCached is RemotePolicyCodec.ParseResult.Rejected) {
                alertSink?.onAlert(
                    RoAlert(
                        kind = RoAlertKind.REMOTE_POLICY_REJECTED,
                        message = "本地缓存策略也校验不过：${parsedCached.reason}",
                    ),
                )
                return PollOutcome.None
            }
            val policy = (parsedCached as RemotePolicyCodec.ParseResult.Ok).policy
            val guardCached = guardAgainstLocalPlan(policy)
            if (guardCached != null) {
                alertSink?.onAlert(
                    RoAlert(
                        kind = RoAlertKind.REMOTE_POLICY_REJECTED,
                        message = "本地缓存策略与本地计划不匹配：$guardCached",
                    ),
                )
                return PollOutcome.None
            }
            applier.apply(policy)
            alertSink?.onAlert(
                RoAlert(
                    kind = RoAlertKind.REMOTE_POLICY_OFFLINE,
                    message = "离线，已回退到本地缓存策略",
                    detail = "overrides=${policy.overrides.size}",
                ),
            )
            return PollOutcome.Fallback(policy, "离线，回退到本地缓存策略")
        }

        // ② 在线：先校验（静态段护栏），再应用。
        val parsed = RemotePolicyCodec.parse(text)
        if (parsed is RemotePolicyCodec.ParseResult.Rejected) {
            alertSink?.onAlert(
                RoAlert(
                    kind = RoAlertKind.REMOTE_POLICY_REJECTED,
                    message = "远程策略被拒：${parsed.reason}",
                ),
            )
            return PollOutcome.Rejected(parsed.reason)
        }
        val policy = (parsed as RemotePolicyCodec.ParseResult.Ok).policy

        val guard = guardAgainstLocalPlan(policy)
        if (guard != null) {
            alertSink?.onAlert(
                RoAlert(
                    kind = RoAlertKind.REMOTE_POLICY_REJECTED,
                    message = "远程策略被拒：$guard",
                ),
            )
            return PollOutcome.Rejected(guard)
        }

        applier.apply(policy)
        cache.write(text)
        alertSink?.onAlert(
            RoAlert(
                kind = RoAlertKind.REMOTE_POLICY_APPLIED,
                message = "远程策略已生效",
                detail = "overrides=${policy.overrides.size}, kill_switch=${policy.killSwitch}",
            ),
        )
        return PollOutcome.Applied(policy)
    }

    /**
     * 启动轮询（立即拉一次，然后按 [pollIntervalMs] 周期拉）。
     */
    fun start() {
        if (scheduler != null) return
        val service = Executors.newSingleThreadScheduledExecutor { runnable ->
            Thread(runnable, "ro-policy-poll").apply { isDaemon = true }
        }
        scheduler = service
        service.scheduleWithFixedDelay(
            {
                try {
                    pollOnce()
                } catch (t: Throwable) {
                    // 轮询线程 **绝不允许死掉**：否则策略永远不再更新。
                }
            },
            0L,
            pollIntervalMs,
            TimeUnit.MILLISECONDS,
        )
    }

    /** 停止轮询。 */
    fun stop() {
        scheduler?.shutdownNow()
        scheduler = null
    }

    /**
     * **静态段护栏**：策略必须属于本地这份计划。
     *
     * - `plan_id` 不一致 → 这份策略是给别的计划的；
     * - `static_hash` 不一致 → 静态段不一样（本地换过版本 / 策略配错了）。
     *
     * 两种情况都 **整份拒绝**（不部分应用）。
     */
    private fun guardAgainstLocalPlan(policy: RemotePolicy): String? {
        if (policy.planId != localPlanId) {
            return "plan_id 不匹配（策略属于另一份计划）"
        }
        if (policy.staticHash != localStaticHash) {
            return "static_hash 不匹配（静态段不一致）"
        }
        return null
    }

    companion object {
        /** 默认轮询间隔：60 秒（满足「≤60s 生效」）。 */
        const val DEFAULT_INTERVAL_MS = 60_000L

        /** 轮询间隔上限：60 秒。 */
        const val MAX_INTERVAL_MS = 60_000L

        /** 轮询间隔下限：1 秒（再密也没有意义）。 */
        const val MIN_INTERVAL_MS = 1_000L
    }
}
