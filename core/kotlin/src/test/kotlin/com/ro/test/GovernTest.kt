package com.ro.test

import com.ro.core.RoPlan
import com.ro.core.RoReason
import com.ro.core.RoSdkEntry
import com.ro.core.RoTrigger
import com.ro.core.govern.CrashCircuitBreaker
import com.ro.core.govern.CrashVerdict
import com.ro.core.govern.InMemoryCrashStateStore
import com.ro.core.govern.InMemoryRemotePolicyCache
import com.ro.core.govern.PollOutcome
import com.ro.core.govern.RoAlert
import com.ro.core.govern.RoAlertKind
import com.ro.core.govern.RoCrashSignals
import com.ro.core.govern.RoFaultDomain
import com.ro.core.govern.RemotePolicy
import com.ro.core.govern.RemotePolicyApplier
import com.ro.core.govern.RemotePolicyClient
import com.ro.core.govern.RemotePolicyCodec
import com.ro.core.govern.RemoteOverride
import com.ro.core.govern.RemotePlanOverlay
import com.ro.core.govern.SdkDisableRegistry
import com.ro.core.host.BudgetExecutor
import com.ro.core.host.HostExecutor
import com.ro.core.host.RoOrchestrator
import com.ro.core.telemetry.SessionContext
import com.ro.core.telemetry.TelemetryClient
import com.ro.testkit.Check
import com.ro.testkit.TestRegistry
import java.util.concurrent.ConcurrentLinkedQueue
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicReference

/**
 * **崩溃熔断**（主计划 T4.4）与 **远程降级 / 开关**（主计划 T4.5）的测试。
 */
fun governSuite(r: TestRegistry) {

    r.suite("Govern") {

        test("native 崩溃：本次进程崩溃 → **下次启动自动禁用该 SDK**，游戏仍可玩") {
            val store = InMemoryCrashStateStore()

            // ── 启动 1：SDK 0 初始化后崩溃（进程直接死）。
            val launch1 = CrashCircuitBreaker(store)
            launch1.onLaunch()
            val verdict = launch1.recordCrash(RoCrashSignals.nativeCrash(0, "#00 pc 0000 SIGSEGV"))
            Check.assertTrue(verdict is CrashVerdict.CircuitOpened, "第一次崩溃应当打开熔断，实际：$verdict")

            // ── 启动 2：新进程，同一份持久化状态。
            val launch2 = CrashCircuitBreaker(store)
            val launchState = launch2.onLaunch()
            Check.assertTrue(launchState.disabledSdkIds.contains(0), "下次启动必须禁用崩溃的 SDK")
            Check.assertTrue(launch2.isDisabled(0), "闸门应当拦下 SDK 0")
            Check.assertEquals(RoReason.CIRCUIT_OPEN, launch2.reasonOf(0), "禁用原因应当是 circuit_open")

            // ── 端到端：SDK 0 不初始化，SDK 1 照常初始化（游戏可玩）。
            val adapter0 = FakeAdapter(sdkId = 0)
            val adapter1 = FakeAdapter(sdkId = 1)
            val clock = FakeClock()
            val orchestrator = RoOrchestrator(
                plan = RoPlan(
                    entries = arrayOf(
                        RoSdkEntry(sdkId = 0, trigger = RoTrigger.FIRST_FRAME),
                        RoSdkEntry(sdkId = 1, trigger = RoTrigger.FIRST_FRAME),
                    ),
                ),
                adapterIds = intArrayOf(0, 1),
                executor = HostExecutor(
                    adapterFactory = FakeFactory(mapOf(0 to adapter0, 1 to adapter1)),
                    budget = BudgetExecutor(350),
                    clock = clock,
                    disableGate = launch2,
                ),
                clock = clock,
            )
            orchestrator.onFirstFrame()
            Check.assertEquals(0, adapter0.initCount, "被禁用的 SDK 不得初始化")
            Check.assertEquals(1, adapter1.initCount, "其它 SDK 照常初始化（游戏仍可玩）")
        }

        test("连续 3 次崩溃 → **永久** 熔断 + 告警") {
            val store = InMemoryCrashStateStore()
            val alerts = ArrayList<RoAlert>()
            val breaker = CrashCircuitBreaker(store, alertSink = { alerts.add(it) })
            breaker.onLaunch()

            breaker.recordCrash(RoCrashSignals.nativeCrash(0, "stack-1"))
            breaker.recordCrash(RoCrashSignals.nativeCrash(0, "stack-2"))
            val third = breaker.recordCrash(RoCrashSignals.nativeCrash(0, "stack-3"))

            Check.assertTrue(third is CrashVerdict.PermanentlyTripped, "第 3 次应当永久熔断，实际：$third")
            Check.assertTrue(breaker.isPermanentlyDisabled(0), "应当已永久熔断")
            Check.assertEquals(3, breaker.consecutiveFailures(0), "连续失败次数应当是 3")
            Check.assertTrue(
                alerts.any { it.kind == RoAlertKind.CRASH_PERMANENT_TRIP },
                "永久熔断必须告警，实际告警：$alerts",
            )

            // 永久熔断后 **任何一次启动** 都禁用它。
            val nextLaunch = CrashCircuitBreaker(store)
            val state = nextLaunch.onLaunch()
            Check.assertTrue(state.disabledSdkIds.contains(0), "永久熔断的 SDK 每次启动都要禁用")
            Check.assertTrue(state.permanentlyDisabledSdkIds.contains(0), "应当记为永久禁用")
        }

        test("崩溃上报 ro.sdk.circuit.open（consecutive_failures / fault_domain / stack_digest）") {
            val clock = FakeClock()
            val transport = RecordingTransport()
            val telemetry = TelemetryClient(session = SessionContext("crash-session", clock), transport = transport)
            val breaker = CrashCircuitBreaker(InMemoryCrashStateStore(), telemetry = telemetry)
            breaker.onLaunch()
            breaker.recordCrash(RoCrashSignals.nativeCrash(2, "stack"))
            telemetry.flush(force = true)

            val events = transport.sent.filter { it.type.eventType == "ro.sdk.circuit.open" }
            Check.assertEquals(1, events.size, "应当上报一条 ro.sdk.circuit.open")
            val payload = events[0].payload
            Check.assertEquals(1, payload.consecutiveFailures, "consecutive_failures 应当是 1")
            Check.assertEquals(RoFaultDomain.NATIVE, payload.faultDomain, "fault_domain 应当是 native")
            Check.assertNotNull(payload.stackDigest, "stack_digest 应当存在")
            Check.assertEquals(2, payload.sdkId, "sdk_id 应当正确")
        }

        test("stack_digest **只上报摘要**：原始堆栈绝不出现在事件里，也绝不落盘") {
            val clock = FakeClock()
            val transport = RecordingTransport()
            val telemetry = TelemetryClient(session = SessionContext("crash-session-2", clock), transport = transport)
            val store = InMemoryCrashStateStore()
            val breaker = CrashCircuitBreaker(store, telemetry = telemetry)
            breaker.onLaunch()

            val rawStack = "#00 pc 0000 libnative.so (crash+32) SIGSEGV code=1 addr=0"
            breaker.recordCrash(RoCrashSignals.nativeCrash(2, rawStack))
            telemetry.flush(force = true)

            val event = transport.sent.single { it.type.eventType == "ro.sdk.circuit.open" }
            Check.assertFalse(event.toJson().contains("SIGSEGV"), "事件里绝不能出现原始堆栈")
            Check.assertFalse(event.toJson().contains("libnative"), "事件里绝不能出现原始堆栈")
            Check.assertNotEquals(rawStack, event.payload.stackDigest, "stack_digest 必须是摘要而不是原文")

            val persisted = store.read()
            Check.assertNotNull(persisted, "状态应当落盘")
            Check.assertFalse(persisted!!.contains("SIGSEGV"), "落盘状态里不能有原始堆栈")
            Check.assertFalse(persisted.contains("libnative"), "落盘状态里不能有原始堆栈")
        }

        test("java 故障域也走同一套熔断状态机（与 HealthGuard 互补）") {
            val breaker = CrashCircuitBreaker(InMemoryCrashStateStore())
            breaker.onLaunch()
            val verdict = breaker.recordCrash(RoCrashSignals.javaException(1, "java.lang.IllegalStateException"))
            Check.assertTrue(verdict is CrashVerdict.CircuitOpened, "java 故障域同样打开熔断")
            Check.assertEquals(1, breaker.consecutiveFailures(1), "java 故障域也要记账")
        }

        test("远程策略：轮询间隔默认 60s，且 **上限就是 60s**（≤60s 生效）") {
            val client = newPolicyClient(intervalMs = RemotePolicyClient.DEFAULT_INTERVAL_MS)
            Check.assertEquals(60_000L, client.pollIntervalMs, "默认间隔应当是 60s")
            Check.assertEquals(60_000L, RemotePolicyClient.MAX_INTERVAL_MS, "上限应当是 60s")

            val tooLong = newPolicyClient(intervalMs = 600_000L)
            Check.assertEquals(60_000L, tooLong.pollIntervalMs, "超过 60s 的间隔必须被夹到 60s")

            val tooShort = newPolicyClient(intervalMs = 10L)
            Check.assertEquals(1_000L, tooShort.pollIntervalMs, "过短的间隔必须被夹到下限")
        }

        test("远程策略：合法的动态覆盖被接受、应用并缓存") {
            val cache = InMemoryRemotePolicyCache()
            val gate = SdkDisableRegistry()
            val applier = RemotePolicyApplier(gate)
            val client = RemotePolicyClient(
                fetcher = {
                    RemotePolicyCodec.encode(
                        RemotePolicy(
                            planId = LOCAL_PLAN_ID,
                            staticHash = LOCAL_STATIC_HASH,
                            overrides = listOf(
                                RemoteOverride(sdkId = 1, enabled = false),
                            ),
                        ),
                    )
                },
                cache = cache,
                applier = applier,
                localPlanId = LOCAL_PLAN_ID,
                localStaticHash = LOCAL_STATIC_HASH,
                intervalMs = 60_000L,
            )

            val outcome = client.pollOnce()
            Check.assertTrue(outcome is PollOutcome.Applied, "应当被接受，实际：$outcome")
            Check.assertNotNull(cache.read(), "通过校验的策略应当被缓存")
            Check.assertTrue(gate.isDisabled(1), "enabled = 0 的 SDK 应当被禁用")
            Check.assertEquals(RoReason.DISABLED, gate.reasonOf(1), "禁用原因应当是 disabled")
        }

        test("远程策略：离线 → 回退到 **本地缓存策略**") {
            val cache = InMemoryRemotePolicyCache()
            val gate = SdkDisableRegistry()
            val applier = RemotePolicyApplier(gate)
            val policyText = RemotePolicyCodec.encode(
                RemotePolicy(
                    planId = LOCAL_PLAN_ID,
                    staticHash = LOCAL_STATIC_HASH,
                    overrides = listOf(RemoteOverride(sdkId = 1, enabled = false)),
                ),
            )
            cache.write(policyText)

            var offline = true
            val client = RemotePolicyClient(
                fetcher = { if (offline) null else policyText },
                cache = cache,
                applier = applier,
                localPlanId = LOCAL_PLAN_ID,
                localStaticHash = LOCAL_STATIC_HASH,
            )
            val outcome = client.pollOnce()
            Check.assertTrue(outcome is PollOutcome.Fallback, "离线应当回退到缓存策略，实际：$outcome")
            Check.assertTrue(gate.isDisabled(1), "缓存策略应当仍然生效")

            offline = false
            val online = client.pollOnce()
            Check.assertTrue(online is PollOutcome.Applied, "恢复在线后应当应用策略")
        }

        test("远程策略：试图修改静态段 → **整份拒绝 + 告警**，缓存策略保留") {
            val cache = InMemoryRemotePolicyCache()
            val gate = SdkDisableRegistry()
            val applier = RemotePolicyApplier(gate)
            val alerts = ArrayList<RoAlert>()

            // 先放一份合法缓存策略（SDK 1 被禁用）。
            val goodText = RemotePolicyCodec.encode(
                RemotePolicy(
                    planId = LOCAL_PLAN_ID,
                    staticHash = LOCAL_STATIC_HASH,
                    overrides = listOf(RemoteOverride(sdkId = 1, enabled = false)),
                ),
            )
            cache.write(goodText)
            applier.apply(
                RemotePolicy(
                    planId = LOCAL_PLAN_ID,
                    staticHash = LOCAL_STATIC_HASH,
                    overrides = listOf(RemoteOverride(sdkId = 1, enabled = false)),
                ),
            )

            // 恶意策略：试图改静态段（requires_mask）。
            val badText = """
                {"protocol_version":1,"plan_id":"$LOCAL_PLAN_ID","static_hash":"$LOCAL_STATIC_HASH",
                 "overrides":[{"sdk_id":1,"requires_mask":3}]}
            """.trimIndent()

            val client = RemotePolicyClient(
                fetcher = { badText },
                cache = cache,
                applier = applier,
                localPlanId = LOCAL_PLAN_ID,
                localStaticHash = LOCAL_STATIC_HASH,
                alertSink = { alerts.add(it) },
            )
            val outcome = client.pollOnce()
            Check.assertTrue(outcome is PollOutcome.Rejected, "改静态段的策略必须被拒绝，实际：$outcome")
            Check.assertTrue(
                alerts.any { it.kind == RoAlertKind.REMOTE_POLICY_REJECTED },
                "被拒绝必须告警，实际告警：$alerts",
            )
            Check.assertEquals(goodText, cache.read(), "被拒绝的策略不许覆盖缓存")
            Check.assertTrue(gate.isDisabled(1), "上一份合法策略必须继续生效")
        }

        test("远程策略：plan_id / static_hash 与本地计划不一致 → 整份拒绝") {
            val gate = SdkDisableRegistry()
            val client = RemotePolicyClient(
                fetcher = {
                    RemotePolicyCodec.encode(
                        RemotePolicy(planId = "other-plan", staticHash = LOCAL_STATIC_HASH, overrides = emptyList()),
                    )
                },
                cache = InMemoryRemotePolicyCache(),
                applier = RemotePolicyApplier(gate),
                localPlanId = LOCAL_PLAN_ID,
                localStaticHash = LOCAL_STATIC_HASH,
            )
            val outcome = client.pollOnce()
            Check.assertTrue(outcome is PollOutcome.Rejected, "不属于本地计划的策略必须被拒绝")
        }

        test("远程 kill-switch 生效 → 全部 SDK 都不初始化（游戏本体照常）") {
            val gate = SdkDisableRegistry()
            val applier = RemotePolicyApplier(gate)
            val client = RemotePolicyClient(
                fetcher = {
                    RemotePolicyCodec.encode(
                        RemotePolicy(
                            planId = LOCAL_PLAN_ID,
                            staticHash = LOCAL_STATIC_HASH,
                            overrides = emptyList(),
                            killSwitch = true,
                        ),
                    )
                },
                cache = InMemoryRemotePolicyCache(),
                applier = applier,
                localPlanId = LOCAL_PLAN_ID,
                localStaticHash = LOCAL_STATIC_HASH,
            )
            client.pollOnce()
            Check.assertTrue(gate.killSwitch, "全局急停应当打开")
            Check.assertTrue(gate.isDisabled(0), "急停时任何 SDK 都不该初始化")
            Check.assertEquals(RoReason.DISABLED, gate.reasonOf(0), "禁用原因应当是 disabled")

            // 端到端：执行层拦下所有 init。
            val adapter = FakeAdapter(sdkId = 0)
            val clock = FakeClock()
            val orchestrator = RoOrchestrator(
                plan = RoPlan(entries = arrayOf(RoSdkEntry(sdkId = 0, trigger = RoTrigger.FIRST_FRAME))),
                adapterIds = intArrayOf(0),
                executor = HostExecutor(
                    adapterFactory = FakeFactory(mapOf(0 to adapter)),
                    budget = BudgetExecutor(350),
                    clock = clock,
                    disableGate = gate,
                ),
                clock = clock,
            )
            orchestrator.onFirstFrame()
            Check.assertEquals(0, adapter.initCount, "急停时不得初始化任何 SDK")
        }

        test("远程策略：动态覆盖能改 trigger / priority（只改动态段）") {
            val plan = RoPlan(
                entries = arrayOf(
                    RoSdkEntry(sdkId = 0, trigger = RoTrigger.FIRST_FRAME, priority = 10),
                ),
            )
            val overlaid = RemotePlanOverlay.apply(
                plan,
                listOf(RemoteOverride(sdkId = 0, trigger = RoTrigger.IDLE, priority = 99)),
            )
            Check.assertEquals(RoTrigger.IDLE, overlaid.entries[0].trigger, "trigger 覆盖应当生效")
            Check.assertEquals(99, overlaid.entries[0].priority, "priority 覆盖应当生效")
            // 原计划不受影响（**不改入参**）。
            Check.assertEquals(RoTrigger.FIRST_FRAME, plan.entries[0].trigger, "原计划不许被改")
            Check.assertEquals(10, plan.entries[0].priority, "原计划不许被改")
        }

        test("策略应用器：并发 apply 与读策略 → 无异常、闸门与最终策略一致（线程安全回归）") {
            val gate = SdkDisableRegistry(intArrayOf(0, 1, 2, 3))
            val applier = RemotePolicyApplier(gate)
            val plan = RoPlan(
                entries = arrayOf(
                    RoSdkEntry(sdkId = 0, trigger = RoTrigger.FIRST_FRAME, priority = 10),
                    RoSdkEntry(sdkId = 1, trigger = RoTrigger.IDLE, priority = 20),
                ),
            )
            val policyA = RemotePolicy(
                planId = LOCAL_PLAN_ID,
                staticHash = LOCAL_STATIC_HASH,
                overrides = listOf(RemoteOverride(sdkId = 1, enabled = false, priority = 11)),
                killSwitch = false,
            )
            val policyB = RemotePolicy(
                planId = LOCAL_PLAN_ID,
                staticHash = LOCAL_STATIC_HASH,
                overrides = listOf(
                    RemoteOverride(sdkId = 2, enabled = false, priority = 22),
                    RemoteOverride(sdkId = 3, priority = 33),
                ),
                killSwitch = true,
            )
            val errors = ConcurrentLinkedQueue<Throwable>()
            val start = CountDownLatch(1)
            val stop = AtomicBoolean(false)

            val writers = (0 until 2).map { writerId ->
                Thread {
                    try {
                        start.await()
                        repeat(1_500) { i ->
                            applier.apply(if ((i + writerId) % 2 == 0) policyA else policyB)
                        }
                    } catch (t: Throwable) {
                        errors.add(t)
                    }
                }.apply {
                    isDaemon = true
                    name = "ro-test-policy-writer-$writerId"
                }
            }
            val readers = (0 until 2).map { readerId ->
                Thread {
                    try {
                        start.await()
                        while (!stop.get()) {
                            val policy = applier.currentPolicy()
                            if (policy != null) {
                                Check.assertTrue(
                                    policy === policyA || policy === policyB,
                                    "读策略不许读到半更新对象：$policy",
                                )
                                // ⚠️ 覆盖表快照必须**在「已经读到策略」的同一个分支里**断言：
                                //    读线程与写线程同时起跑，第一个 apply 之前 `current` 还是 null，
                                //    `currentOverrides()` 会返回 `emptyList()` —— 它不是任何一份策略。
                                //    原来这条断言在 `if (policy != null)` 之外 → 偶发红（2026-12-26 本机实测 5 次里 3 次）。
                                //    `apply` 只会把 `current` 赋成非 null 的策略，所以读到策略之后
                                //    再读覆盖表不可能是空表，这个分支不会放宽任何判据。
                                val overrides = applier.currentOverrides()
                                Check.assertTrue(
                                    overrides == policyA.overrides || overrides == policyB.overrides,
                                    "覆盖表快照必须是某一整份策略：$overrides",
                                )
                            }
                            applier.overlay(plan)
                        }
                    } catch (t: Throwable) {
                        errors.add(t)
                    }
                }.apply {
                    isDaemon = true
                    name = "ro-test-policy-reader-$readerId"
                }
            }

            writers.forEach { it.start() }
            readers.forEach { it.start() }
            start.countDown()
            for (t in writers) {
                t.join(10_000)
                Check.assertFalse(t.isAlive, "并发 apply 线程 ${t.name} 未在 10s 内结束")
            }
            stop.set(true)
            for (t in readers) {
                t.join(10_000)
                Check.assertFalse(t.isAlive, "并发读线程 ${t.name} 未在 10s 内结束")
            }
            Check.assertTrue(
                errors.isEmpty(),
                "并发访问策略应用器不得抛异常，实际：${errors.toList()}",
            )

            // 收敛到最后一份确定性策略：闸门必须与最终策略逐项一致（不许有陈旧禁用残留）。
            val finalPolicy = RemotePolicy(
                planId = LOCAL_PLAN_ID,
                staticHash = LOCAL_STATIC_HASH,
                overrides = listOf(RemoteOverride(sdkId = 1, enabled = false)),
                killSwitch = false,
            )
            applier.apply(finalPolicy)
            Check.assertEquals(
                listOf(1),
                gate.snapshot().keys.toList(),
                "闸门只应保留最终策略禁用的 SDK",
            )
            Check.assertFalse(gate.killSwitch, "最终策略 kill_switch=false 必须落闸")
            Check.assertEquals(finalPolicy, applier.currentPolicy(), "当前策略必须是最后应用的那一份")
            Check.assertEquals(finalPolicy.overrides, applier.currentOverrides(), "当前覆盖表必须是最后一份")
        }

        test("策略应用器：onApplied 在锁外 → 回调阻塞期间其他线程仍能读策略（锁边界回归）") {
            val gate = SdkDisableRegistry()
            val callbackEntered = CountDownLatch(1)
            val releaseCallback = CountDownLatch(1)
            val applier = RemotePolicyApplier(gate, onApplied = {
                callbackEntered.countDown()
                releaseCallback.await(5, TimeUnit.SECONDS)
            })
            val policy = RemotePolicy(
                planId = LOCAL_PLAN_ID,
                staticHash = LOCAL_STATIC_HASH,
                overrides = listOf(RemoteOverride(sdkId = 1, enabled = false)),
            )
            val applyThread = Thread {
                applier.apply(policy)
            }.apply {
                isDaemon = true
                name = "ro-test-policy-apply"
            }
            var readOk = false
            var observed: RemotePolicy? = null
            try {
                applyThread.start()
                Check.assertTrue(
                    callbackEntered.await(5, TimeUnit.SECONDS),
                    "onApplied 应当被调用",
                )
                // 回调还阻塞着：如果 onApplied 持锁调用，下面的读策略线程会卡住。
                val readDone = CountDownLatch(1)
                val ref = AtomicReference<RemotePolicy?>()
                Thread {
                    try {
                        ref.set(applier.currentPolicy())
                    } finally {
                        readDone.countDown()
                    }
                }.apply {
                    isDaemon = true
                    name = "ro-test-policy-reader-during-callback"
                }.start()
                readOk = readDone.await(2, TimeUnit.SECONDS)
                observed = ref.get()
            } finally {
                releaseCallback.countDown()
                applyThread.join(5_000)
            }
            Check.assertTrue(
                readOk,
                "onApplied 回调阻塞期间 currentPolicy() 必须仍可读（回调必须在锁外）",
            )
            Check.assertEquals(policy, observed, "读到的应当是刚应用的那份策略")
        }
    }
}

// ---------------------------------------------------------------------- 辅助

private const val LOCAL_PLAN_ID = "0f9a1b2c3d4e5f60718293a4b5c6d7e8"
private const val LOCAL_STATIC_HASH =
    "9ab1c2d3e4f5061728394a5b6c7d8e9f00112233445566778899aabbccddeeff"

/** 建一个只关心轮询间隔的客户端。 */
private fun newPolicyClient(intervalMs: Long): RemotePolicyClient = RemotePolicyClient(
    fetcher = { null },
    cache = InMemoryRemotePolicyCache(),
    applier = RemotePolicyApplier(SdkDisableRegistry()),
    localPlanId = LOCAL_PLAN_ID,
    localStaticHash = LOCAL_STATIC_HASH,
    intervalMs = intervalMs,
)
