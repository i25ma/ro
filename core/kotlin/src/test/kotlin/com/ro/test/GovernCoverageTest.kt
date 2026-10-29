package com.ro.test

import com.ro.core.RoPlan
import com.ro.core.RoReason
import com.ro.core.RoSdkEntry
import com.ro.core.RoTrigger
import com.ro.core.govern.CrashCircuitBreaker
import com.ro.core.govern.CrashVerdict
import com.ro.core.govern.FileCrashStateStore
import com.ro.core.govern.FileRemotePolicyCache
import com.ro.core.govern.InMemoryCrashStateStore
import com.ro.core.govern.InMemoryRemotePolicyCache
import com.ro.core.govern.PollOutcome
import com.ro.core.govern.RoAlert
import com.ro.core.govern.RoAlertKind
import com.ro.core.govern.RoAlertSink
import com.ro.core.govern.RoCrashSignals
import com.ro.core.govern.RoFaultDomain
import com.ro.core.govern.RemotePlanOverlay
import com.ro.core.govern.RemotePolicy
import com.ro.core.govern.RemotePolicyApplier
import com.ro.core.govern.RemotePolicyCache
import com.ro.core.govern.RemotePolicyClient
import com.ro.core.govern.RemotePolicyCodec
import com.ro.core.govern.RemotePolicyFetcher
import com.ro.core.govern.RemoteOverride
import com.ro.core.govern.SdkDisableRegistry
import com.ro.core.govern.SimpleCrashSignal
import com.ro.core.telemetry.SessionContext
import com.ro.core.telemetry.TelemetryClient
import com.ro.testkit.Check
import com.ro.testkit.SourceScan
import com.ro.testkit.TestRegistry
import java.io.File
import java.io.FileInputStream
import java.nio.file.Files
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger

/**
 * **`com.ro.core.govern` 的覆盖率补齐套件**。
 *
 * 缺口最大的三块：
 * · `RemotePolicyClient`（远程策略轮询：本地缓存优先 / 网络兜底 / 静态段护栏 / 越权告警）；
 * · `RemotePolicyCodec`（线格式编解码的**拒绝**分支）；
 * · `FileCrashStateStore` / `FileRemotePolicyCache`（落盘版实现，此前**完全没被测过**）。
 *
 * ## 为什么这些用例必须存在
 *
 * 1. **远程降级与开关**（主计划 T4.5）的价值全在「**该拒的拒掉、该兜的兜住**」上：
 *    - 静态段护栏（`spec/upload-protocol.md` §7「静态段不可变」）必须 **整份拒绝**，
 *      半份策略比没有策略更危险；
 *    - 离线必须回退到 **最后一次通过校验** 的缓存策略（上传协议 §4「离线」）；
 *    - 连缓存都没有时必须 **沿用编译期计划**（fail-safe），而不是崩溃。
 * 2. **崩溃熔断**（主计划 T4.4 / `spec/crash-handler.md` §5.2）的状态必须 **跨启动** 存活，
 *    所以落盘实现（`FileCrashStateStore`）必须被真的跑过一遍：
 *    写进去 → 换一个进程读出来 → 语义不变。
 * 3. **线格式**（`RemotePolicyCodec`）是服务端与设备端的唯一契约面：
 *    每一条 **拒绝理由** 都要有断言，否则服务端改了格式、端上悄悄放行，是最难查的一类事故。
 */
fun governCoverageSuite(r: TestRegistry) {
    r.suite("GovernCoverage") {

        // ────────────────────────────────────────────── 远程策略客户端（轮询）

        test("远程策略：拉取抛异常 = 离线（异常不外泄），回退本地缓存策略") {
            val alerts = ArrayList<RoAlert>()
            val gate = SdkDisableRegistry()
            val client = newClient(
                fetcher = { throw IllegalStateException("网络炸了") },
                cache = InMemoryRemotePolicyCache(validPolicyText()),
                gate = gate,
                alertSink = RoAlertSink { alerts.add(it) },
            )

            val outcome = client.pollOnce()

            Check.assertTrue(outcome is PollOutcome.Fallback, "拉取异常必须按离线处理，实际：$outcome")
            Check.assertTrue(gate.isDisabled(1), "回退的缓存策略仍然生效")
            Check.assertEquals(RoAlertKind.REMOTE_POLICY_OFFLINE, alerts[0].kind, "离线必须告警")
            Check.assertEquals("离线，已回退到本地缓存策略", alerts[0].message, "告警文案")
            Check.assertEquals("overrides=1", alerts[0].detail, "告警细节要带上覆盖条数")
        }

        test("远程策略：离线且没有本地缓存 → 沿用编译期计划（None）+ 告警") {
            val alerts = ArrayList<RoAlert>()
            val client = newClient(fetcher = { null }, alertSink = RoAlertSink { alerts.add(it) })

            val outcome = client.pollOnce()

            Check.assertTrue(outcome is PollOutcome.None, "没有任何策略时必须沿用编译期计划，实际：$outcome")
            Check.assertEquals(1, alerts.size, "离线且无缓存必须告警一次")
            Check.assertEquals(RoAlertKind.REMOTE_POLICY_OFFLINE, alerts[0].kind, "告警种类")
            Check.assertEquals("离线且没有本地缓存策略，沿用编译期计划", alerts[0].message, "告警文案")
        }

        test("远程策略：离线 + 本地缓存也校验不过 → None + 拒绝告警（不许落闸）") {
            val alerts = ArrayList<RoAlert>()
            val gate = SdkDisableRegistry()
            val client = newClient(
                fetcher = { null },
                cache = InMemoryRemotePolicyCache("{ 这不是 JSON"),
                gate = gate,
                alertSink = RoAlertSink { alerts.add(it) },
            )

            val outcome = client.pollOnce()

            Check.assertTrue(outcome is PollOutcome.None, "缓存也坏掉时必须沿用编译期计划，实际：$outcome")
            Check.assertEquals(RoAlertKind.REMOTE_POLICY_REJECTED, alerts[0].kind, "坏缓存必须报「被拒」")
            Check.assertTrue(
                alerts[0].message.startsWith("本地缓存策略也校验不过"),
                "告警文案要说明是缓存坏了：${alerts[0].message}",
            )
            Check.assertEquals(0, gate.snapshot().size, "坏缓存不许落闸")
        }

        test("远程策略：离线 + 缓存策略属于别的计划 → None + 拒绝告警（护栏对缓存同样生效）") {
            val alerts = ArrayList<RoAlert>()
            val client = newClient(
                fetcher = { null },
                cache = InMemoryRemotePolicyCache(validPolicyText(planId = "别的计划")),
                alertSink = RoAlertSink { alerts.add(it) },
            )

            val outcome = client.pollOnce()

            Check.assertTrue(outcome is PollOutcome.None, "护栏拦下的缓存策略不许生效，实际：$outcome")
            Check.assertEquals(RoAlertKind.REMOTE_POLICY_REJECTED, alerts[0].kind, "告警种类")
            Check.assertTrue(
                alerts[0].message.contains("本地缓存策略与本地计划不匹配"),
                "告警文案：${alerts[0].message}",
            )
            Check.assertTrue(
                alerts[0].message.contains("plan_id 不匹配"),
                "告警文案要说明是 plan_id 对不上：${alerts[0].message}",
            )
        }

        test("远程策略：离线 + 缓存策略 static_hash 不匹配 → None + 拒绝告警") {
            val alerts = ArrayList<RoAlert>()
            val client = newClient(
                fetcher = { null },
                cache = InMemoryRemotePolicyCache(validPolicyText(staticHash = "0000000000000000")),
                alertSink = RoAlertSink { alerts.add(it) },
            )

            val outcome = client.pollOnce()

            Check.assertTrue(outcome is PollOutcome.None, "静态段不一致的缓存策略不许生效，实际：$outcome")
            Check.assertEquals(RoAlertKind.REMOTE_POLICY_REJECTED, alerts[0].kind, "告警种类")
            Check.assertTrue(
                alerts[0].message.contains("static_hash 不匹配"),
                "告警文案要说明是静态段不一致：${alerts[0].message}",
            )
        }

        test("远程策略：在线 + 合法策略 → Applied + 「已生效」告警（含 overrides 与 kill_switch）") {
            val alerts = ArrayList<RoAlert>()
            val gate = SdkDisableRegistry()
            val cache = InMemoryRemotePolicyCache()
            val client = newClient(
                fetcher = { validPolicyText() },
                cache = cache,
                gate = gate,
                alertSink = RoAlertSink { alerts.add(it) },
            )

            val outcome = client.pollOnce()

            Check.assertTrue(outcome is PollOutcome.Applied, "合法策略必须被应用，实际：$outcome")
            Check.assertEquals(RoAlertKind.REMOTE_POLICY_APPLIED, alerts[0].kind, "告警种类")
            Check.assertEquals("远程策略已生效", alerts[0].message, "告警文案")
            Check.assertEquals("overrides=1, kill_switch=false", alerts[0].detail, "告警细节")
            Check.assertEquals(validPolicyText(), cache.read(), "通过校验的策略必须落缓存")
            Check.assertTrue(gate.isDisabled(1), "enabled = 0 的 SDK 必须被落闸")
        }

        test("远程策略：在线 + 静态段护栏不匹配 → Rejected + 告警，且**不覆盖缓存**") {
            val alerts = ArrayList<RoAlert>()
            val cache = InMemoryRemotePolicyCache(validPolicyText())
            val client = newClient(
                fetcher = { validPolicyText(planId = "别的计划") },
                cache = cache,
                alertSink = RoAlertSink { alerts.add(it) },
            )

            val outcome = client.pollOnce()

            Check.assertTrue(outcome is PollOutcome.Rejected, "改静态段的策略必须整份拒绝，实际：$outcome")
            Check.assertEquals(
                "plan_id 不匹配（策略属于另一份计划）",
                (outcome as PollOutcome.Rejected).reason,
                "拒绝理由",
            )
            Check.assertEquals(RoAlertKind.REMOTE_POLICY_REJECTED, alerts[0].kind, "告警种类")
            Check.assertEquals(
                "远程策略被拒：plan_id 不匹配（策略属于另一份计划）",
                alerts[0].message,
                "告警文案",
            )
            Check.assertEquals(validPolicyText(), cache.read(), "被拒的策略不许覆盖缓存")
        }

        test("远程策略：在线 + static_hash 不一致 → Rejected（整份拒绝，不部分应用）") {
            val gate = SdkDisableRegistry()
            val client = newClient(
                fetcher = { validPolicyText(staticHash = "0000000000000000") },
                gate = gate,
            )

            val outcome = client.pollOnce()

            Check.assertTrue(outcome is PollOutcome.Rejected, "静态段不一致必须整份拒绝，实际：$outcome")
            Check.assertEquals(
                "static_hash 不匹配（静态段不一致）",
                (outcome as PollOutcome.Rejected).reason,
                "拒绝理由",
            )
            Check.assertEquals(0, gate.snapshot().size, "被拒的策略一个旋钮都不许落闸")
        }

        test("远程策略：在线 + 策略不是合法 JSON → Rejected + 告警（半份策略比没有策略更危险）") {
            val alerts = ArrayList<RoAlert>()
            val client = newClient(
                fetcher = { "{ 这不是 JSON" },
                alertSink = RoAlertSink { alerts.add(it) },
            )

            val outcome = client.pollOnce()

            Check.assertTrue(outcome is PollOutcome.Rejected, "坏策略必须被拒，实际：$outcome")
            Check.assertTrue(
                (outcome as PollOutcome.Rejected).reason.startsWith("策略不是合法 JSON"),
                "拒绝理由：${outcome.reason}",
            )
            Check.assertEquals(RoAlertKind.REMOTE_POLICY_REJECTED, alerts[0].kind, "告警种类")
        }

        test("远程策略：start() 立刻拉一次；轮询线程遇到异常也不许死（否则策略永远不再更新）") {
            val polls = AtomicInteger()
            val firstPoll = CountDownLatch(1)
            val secondAlert = CountDownLatch(1)
            val alertCount = AtomicInteger()
            val client = newClient(
                fetcher = {
                    polls.incrementAndGet()
                    firstPoll.countDown()
                    validPolicyText()
                },
                // 告警出口故意抛异常：pollOnce 不兜它，必须由轮询线程兜住
                alertSink = RoAlertSink {
                    val n = alertCount.incrementAndGet()
                    if (n >= 2) secondAlert.countDown()
                    throw IllegalStateException("告警出口炸了")
                },
                intervalMs = 1_000L,
            )
            try {
                client.start()
                Check.assertTrue(firstPoll.await(20, TimeUnit.SECONDS), "start() 必须立刻拉一次策略")
                // 第一次告警抛了异常；如果轮询线程死了，就不会有第二次告警。
                Check.assertTrue(secondAlert.await(20, TimeUnit.SECONDS), "轮询线程遇到异常也必须继续轮询")
            } finally {
                client.stop()
            }
        }

        test("远程策略：stop() 必须中断正在进行的轮询（否则关不掉）") {
            val entered = CountDownLatch(1)
            val interrupted = CountDownLatch(1)
            val client = newClient(
                fetcher = {
                    entered.countDown()
                    try {
                        Thread.sleep(30_000L) // 模拟长耗时的网络请求
                    } catch (e: InterruptedException) {
                        interrupted.countDown()
                        throw e
                    }
                    null
                },
                intervalMs = 1_000L,
            )
            client.start()
            Check.assertTrue(entered.await(20, TimeUnit.SECONDS), "start() 必须立刻拉一次策略")
            client.stop()
            Check.assertTrue(interrupted.await(20, TimeUnit.SECONDS), "stop() 必须中断在途的轮询线程")
        }

        // ────────────────────────────────────────────────────────── 策略线格式

        test("策略线格式：不是合法 JSON → 整份拒绝") {
            val reason = rejectReason("{ 这不是 JSON")
            Check.assertTrue(reason.startsWith("策略不是合法 JSON"), "拒绝理由：$reason")
        }

        test("策略线格式：顶层出现静态段字段 → 整份拒绝（上传协议 §7 静态段不可变）") {
            Check.assertEquals(
                "出现不允许的字段 'requires_mask'（只允许改动态段）",
                rejectReason("""{"protocol_version":1,"plan_id":"p","static_hash":"s","requires_mask":3}"""),
                "拒绝理由",
            )
        }

        test("策略线格式：override 里出现静态段字段 → 整份拒绝（只允许改动态段四个旋钮）") {
            Check.assertEquals(
                "override 里出现不允许的字段 'requires_mask'（只允许改动态段）",
                rejectReason("""{"protocol_version":1,"plan_id":"p","static_hash":"s","overrides":[{"sdk_id":1,"requires_mask":3}]}"""),
                "拒绝理由",
            )
        }

        test("策略线格式：缺少 / 不支持的 protocol_version → 整份拒绝") {
            Check.assertEquals(
                "缺少 protocol_version",
                rejectReason("""{"plan_id":"p","static_hash":"s"}"""),
                "拒绝理由",
            )
            Check.assertEquals(
                "protocol_version 不支持: 2 != 1",
                rejectReason("""{"protocol_version":2,"plan_id":"p","static_hash":"s"}"""),
                "拒绝理由",
            )
        }

        test("策略线格式：缺少 plan_id / static_hash → 整份拒绝") {
            Check.assertEquals(
                "缺少 plan_id",
                rejectReason("""{"protocol_version":1,"static_hash":"s"}"""),
                "拒绝理由",
            )
            Check.assertEquals(
                "缺少 static_hash",
                rejectReason("""{"protocol_version":1,"plan_id":"p"}"""),
                "拒绝理由",
            )
        }

        test("策略线格式：overrides 结构不对（不是数组 / 元素不是对象 / 缺 sdk_id）→ 整份拒绝") {
            Check.assertEquals(
                "overrides 必须是数组",
                rejectReason("""{"protocol_version":1,"plan_id":"p","static_hash":"s","overrides":{}}"""),
                "拒绝理由",
            )
            Check.assertEquals(
                "overrides 里的元素必须是对象",
                rejectReason("""{"protocol_version":1,"plan_id":"p","static_hash":"s","overrides":[1]}"""),
                "拒绝理由",
            )
            Check.assertEquals(
                "override 缺少 sdk_id",
                rejectReason("""{"protocol_version":1,"plan_id":"p","static_hash":"s","overrides":[{"trigger":1}]}"""),
                "拒绝理由",
            )
        }

        test("策略线格式：sdk_id / trigger / priority 越界 → 整份拒绝") {
            Check.assertEquals(
                "sdk_id 越界: 32",
                rejectReason("""{"protocol_version":1,"plan_id":"p","static_hash":"s","overrides":[{"sdk_id":32}]}"""),
                "拒绝理由",
            )
            Check.assertEquals(
                "sdk_id 越界: -1",
                rejectReason("""{"protocol_version":1,"plan_id":"p","static_hash":"s","overrides":[{"sdk_id":-1}]}"""),
                "拒绝理由",
            )
            Check.assertEquals(
                "trigger 非法: 9",
                rejectReason("""{"protocol_version":1,"plan_id":"p","static_hash":"s","overrides":[{"sdk_id":1,"trigger":9}]}"""),
                "拒绝理由",
            )
            Check.assertEquals(
                "priority 越界: 1000",
                rejectReason("""{"protocol_version":1,"plan_id":"p","static_hash":"s","overrides":[{"sdk_id":1,"priority":1000}]}"""),
                "拒绝理由",
            )
        }

        test("策略线格式：enabled 只允许 0/1 → 其它值整份拒绝") {
            Check.assertEquals(
                "enabled 只能是 0/1，实际 2",
                rejectReason("""{"protocol_version":1,"plan_id":"p","static_hash":"s","overrides":[{"sdk_id":1,"enabled":2}]}"""),
                "拒绝理由",
            )
            Check.assertEquals(
                "enabled 只能是 0/1",
                rejectReason("""{"protocol_version":1,"plan_id":"p","static_hash":"s","overrides":[{"sdk_id":1,"enabled":"yes"}]}"""),
                "拒绝理由",
            )
        }

        test("策略线格式：condition_timeout_ms 为负 → 整份拒绝") {
            Check.assertEquals(
                "condition_timeout_ms 不能为负: -1",
                rejectReason("""{"protocol_version":1,"plan_id":"p","static_hash":"s","overrides":[{"sdk_id":1,"condition_timeout_ms":-1}]}"""),
                "拒绝理由",
            )
        }

        test("策略线格式：kill_switch 只允许 0/1 → 其它值整份拒绝") {
            Check.assertEquals(
                "kill_switch 只能是 0/1",
                rejectReason("""{"protocol_version":1,"plan_id":"p","static_hash":"s","kill_switch":2}"""),
                "拒绝理由",
            )
            Check.assertEquals(
                "kill_switch 只能是 0/1",
                rejectReason("""{"protocol_version":1,"plan_id":"p","static_hash":"s","kill_switch":"on"}"""),
                "拒绝理由",
            )
        }

        test("策略线格式：四个动态旋钮全部保真地编解码（trigger / priority / enabled / condition_timeout_ms）") {
            val policy = RemotePolicy(
                planId = LOCAL_PLAN_ID,
                staticHash = LOCAL_STATIC_HASH,
                overrides = listOf(
                    RemoteOverride(
                        sdkId = 3,
                        trigger = RoTrigger.IDLE,
                        priority = 50,
                        enabled = false,
                        conditionTimeoutMs = 1500,
                    ),
                ),
            )

            val encoded = RemotePolicyCodec.encode(policy)

            Check.assertEquals(
                "{\"protocol_version\":1,\"plan_id\":\"$LOCAL_PLAN_ID\",\"static_hash\":\"$LOCAL_STATIC_HASH\"," +
                    "\"kill_switch\":0,\"overrides\":[{\"sdk_id\":3,\"trigger\":2,\"priority\":50," +
                    "\"enabled\":0,\"condition_timeout_ms\":1500}]}",
                encoded,
                "线格式必须与协议一致（enabled 用 0/1，字段顺序固定）",
            )
            Check.assertEquals(policy, parseOk(encoded), "编解码必须无损往返")

            val enabledTrue = RemotePolicyCodec.encode(
                RemotePolicy(LOCAL_PLAN_ID, LOCAL_STATIC_HASH, listOf(RemoteOverride(sdkId = 1, enabled = true))),
            )
            Check.assertTrue(enabledTrue.contains("\"enabled\":1"), "enabled=true 必须编码成 1：$enabledTrue")
        }

        test("策略线格式：kill_switch 编码成 0/1（不是 true/false）") {
            val encoded = RemotePolicyCodec.encode(
                RemotePolicy(LOCAL_PLAN_ID, LOCAL_STATIC_HASH, emptyList(), killSwitch = true),
            )
            Check.assertTrue(encoded.contains("\"kill_switch\":1"), "kill_switch 必须编码成 1：$encoded")
            Check.assertFalse(encoded.contains("true"), "线格式里不许出现布尔字面量：$encoded")
        }

        test("策略线格式：缺省的旋钮 = 「不改」，而不是「改成 0」") {
            val policy = parseOk("""{"protocol_version":1,"plan_id":"p","static_hash":"s","overrides":[{"sdk_id":1,"trigger":2}]}""")

            Check.assertEquals(1, policy.overrides.size, "覆盖表条数")
            val ov = policy.overrides[0]
            Check.assertEquals(1, ov.sdkId, "sdk_id")
            Check.assertEquals(RoTrigger.IDLE, ov.trigger, "trigger")
            Check.assertNull(ov.priority, "缺省的 priority = 不改")
            Check.assertNull(ov.enabled, "缺省的 enabled = 不改")
            Check.assertNull(ov.conditionTimeoutMs, "缺省的 condition_timeout_ms = 不改")
            Check.assertFalse(policy.killSwitch, "缺省的 kill_switch = false")
        }

        test("策略线格式：enabled / kill_switch 用 0/1 与布尔字面量都能解析（实现比文档宽松）") {
            // 文档写的是「enabled 用 0 / 1，不是 true / false」，但实现两种都收（更宽松，不是安全问题）。
            val zeroOne = parseOk(
                """{"protocol_version":1,"plan_id":"p","static_hash":"s","kill_switch":1,"overrides":[{"sdk_id":1,"enabled":1}]}""",
            )
            Check.assertTrue(zeroOne.killSwitch, "kill_switch=1 必须被解析成 true")
            Check.assertEquals(true, zeroOne.overrides[0].enabled, "enabled=1 必须被解析成 true")

            val booleanForm = parseOk(
                """{"protocol_version":1,"plan_id":"p","static_hash":"s","kill_switch":true,"overrides":[{"sdk_id":1,"enabled":false}]}""",
            )
            Check.assertTrue(booleanForm.killSwitch, "kill_switch=true 必须被接受")
            Check.assertEquals(false, booleanForm.overrides[0].enabled, "enabled=false 必须被接受")

            val off = parseOk(
                """{"protocol_version":1,"plan_id":"p","static_hash":"s","kill_switch":0,"overrides":[{"sdk_id":1,"enabled":0}]}""",
            )
            Check.assertFalse(off.killSwitch, "kill_switch=0 必须被解析成 false")
            Check.assertEquals(false, off.overrides[0].enabled, "enabled=0 必须被解析成 false")
        }

        test("远程覆盖：isEmpty 判定「什么都没改」") {
            Check.assertTrue(RemoteOverride(sdkId = 1).isEmpty, "没有任何字段 = 不改")
            Check.assertFalse(RemoteOverride(sdkId = 1, priority = 0).isEmpty, "priority=0 也算改过")
        }

        // ───────────────────────────────────────────── 落盘实现（此前从未被执行）

        test("崩溃状态落盘：文件不存在 → read() 返回 null（首次启动没有状态）") {
            withTempDir { dir ->
                val store = FileCrashStateStore(File(dir, "state.json"))
                Check.assertNull(store.read(), "没有状态文件时必须返回 null")
            }
        }

        test("崩溃状态落盘：写入 → 读回逐字节一致（UTF-8）") {
            withTempDir { dir ->
                val file = File(dir, "state.json")
                val store = FileCrashStateStore(file)
                val text = """{"version":1,"sdks":{"3":{"consecutive":1,"permanent":false,""" +
                    """"pending_disable":true,"fault_domain":"native","stack_digest":"abc"}}}"""

                store.write(text)

                Check.assertEquals(text, store.read(), "状态必须原样读回")
                Check.assertEquals(text, file.readText(Charsets.UTF_8), "落盘内容必须是 UTF-8 原文")
            }
        }

        test("崩溃状态落盘：父目录不存在 → 自动创建（宿主给个不存在的目录也能用）") {
            withTempDir { dir ->
                val file = File(File(dir, "a/b/c"), "state.json")
                val store = FileCrashStateStore(file)

                store.write("""{"version":1,"sdks":{}}""")

                Check.assertTrue(file.isFile, "状态文件必须被写出来")
                Check.assertTrue(file.parentFile.isDirectory, "父目录必须被自动创建")
                Check.assertEquals("""{"version":1,"sdks":{}}""", store.read(), "读回一致")
            }
        }

        test("崩溃状态落盘：原子写——不留临时文件，改名失败时退化成直接覆盖") {
            withTempDir { dir ->
                val file = File(dir, "state.json")
                file.writeText("old", Charsets.UTF_8)
                val store = FileCrashStateStore(file)

                // 占住目标文件：改名会被操作系统拒绝 → 走「直接覆盖」兜底
                FileInputStream(file).use {
                    store.write("new")
                }

                Check.assertEquals("new", store.read(), "写入必须生效（改名成功或兜底覆盖）")
                val leftovers = dir.listFiles()?.count { it.name.endsWith(".tmp") } ?: 0
                Check.assertEquals(0, leftovers, "原子写不许留下 .tmp 残留")
            }
        }

        test("策略缓存落盘：文件不存在 → read() 返回 null；写入 → 读回一致；父目录自动创建") {
            withTempDir { dir ->
                val file = File(File(dir, "cache/policy"), "policy.json")
                val cache = FileRemotePolicyCache(file)

                Check.assertNull(cache.read(), "没有缓存文件时必须返回 null")

                val text = validPolicyText()
                cache.write(text)

                Check.assertTrue(file.isFile, "缓存文件必须被写出来")
                Check.assertTrue(file.parentFile.isDirectory, "父目录必须被自动创建")
                Check.assertEquals(text, cache.read(), "缓存必须原样读回")
            }
        }

        test("策略缓存落盘：必须走**原子替换**，不许原地截断写") {
            // ⚠️ **为什么是源码级断言，而不是行为断言**：
            //   「原子替换」与「原地重写」在**行为**上几乎无法区分——
            //   ① Windows 上 `renameTo` 到一个被占用的文件会失败 → 兜底路径又是原地覆盖；
            //   ② NTFS 的 file tunneling 让「改名替换」保留原文件的创建时间；
            //   ③ `BasicFileAttributes.fileKey()` 在 Windows 上**恒为 `null`**（实测）。
            //   三条路都堵死 → 只能断言**源码里用的是哪种写法**。
            //
            //   断言点两条：
            //   · `write()` 里必须出现**原子替换**（`renameTo` / `Files.move` / `Files.copy`）；
            //   · 裸的 `file.writeText(...)`（原地截断写）只允许出现在**原子替换之后**的兜底分支。
            //
            //   **回归价值**：把源码改回一行 `file.writeText(text, Charsets.UTF_8)`
            //   → 「必须走原子替换」这一条必须红。
            //   （**变异没红先怀疑变异太弱** —— 这条断言是按「删掉原子替换」写的。）
            val source = File(
                SourceScan.mainSourceRoot(),
                "com/ro/core/govern/RemotePolicyClient.kt",
            )
            Check.assertTrue(source.isFile, "必须能找到 RemotePolicyClient.kt：${source.path}")

            val code = stripComments(source.readText(Charsets.UTF_8))
            val body = code
                .substringAfter("class FileRemotePolicyCache")
                .substringAfter("override fun write")
                .substringBefore("\n    }")

            val atomicAt = listOf("renameTo", "Files.move", "Files.copy")
                .map { body.indexOf(it) }
                .filter { it >= 0 }
                .minOrNull()
            Check.assertTrue(
                atomicAt != null,
                "write() 必须走原子替换（renameTo / Files.move / Files.copy）——" +
                    "原地截断写会在进程被杀时留下半截缓存 → kill_switch 丢失",
            )
            val inPlaceAt = body.indexOf("file.writeText")
            Check.assertTrue(
                inPlaceAt < 0 || inPlaceAt > atomicAt!!,
                "原地截断写（file.writeText）只允许出现在原子替换**之后**的兜底分支里",
            )
        }

        test("策略缓存落盘：缓存内容原样进退（缓存的是「最后一次通过校验的策略」原文）") {
            withTempDir { dir ->
                val file = File(dir, "policy.json")
                val cache = FileRemotePolicyCache(file)
                val text = validPolicyText(overrides = emptyList())

                cache.write(text)

                Check.assertEquals(text, file.readText(Charsets.UTF_8), "落盘内容必须与原文逐字节一致")
                Check.assertEquals(text, cache.read(), "读回一致")
            }
        }

        // ────────────────────────────────────────────────────── 崩溃熔断状态机

        test("熔断：永久熔断后再崩一次 → 只记账（Recorded），不重复告警（避免告警风暴）") {
            val store = InMemoryCrashStateStore()
            val alerts = ArrayList<RoAlert>()
            val breaker = CrashCircuitBreaker(store, alertSink = RoAlertSink { alerts.add(it) })
            breaker.onLaunch()
            breaker.recordCrash(RoCrashSignals.nativeCrash(0, "s1"))
            breaker.recordCrash(RoCrashSignals.nativeCrash(0, "s2"))
            val third = breaker.recordCrash(RoCrashSignals.nativeCrash(0, "s3"))
            Check.assertTrue(third is CrashVerdict.PermanentlyTripped, "第 3 次应当永久熔断，实际：$third")

            val alertsBefore = alerts.size
            val fourth = breaker.recordCrash(RoCrashSignals.nativeCrash(0, "s4"))

            Check.assertTrue(fourth is CrashVerdict.Recorded, "已经永久熔断后只记账，实际：$fourth")
            Check.assertEquals(4, fourth.consecutiveFailures, "连续崩溃次数继续累加")
            Check.assertTrue(fourth.permanent, "已经永久熔断")
            Check.assertEquals(alertsBefore, alerts.size, "已经永久熔断后不许重复告警（避免告警风暴）")
        }

        test("熔断：初始化成功 → 连续计数清零，「下次启动禁用」标记也一并清掉") {
            val store = InMemoryCrashStateStore()
            val breaker = CrashCircuitBreaker(store)
            breaker.onLaunch()
            breaker.recordCrash(RoCrashSignals.nativeCrash(2, "stack"))
            Check.assertEquals(1, breaker.consecutiveFailures(2), "崩溃后计数应当是 1")

            breaker.onSuccess(2)

            Check.assertEquals(0, breaker.consecutiveFailures(2), "初始化成功后连续计数必须清零")
            breaker.onSuccess(2) // 再来一次：状态已经干净，不该有任何副作用
            Check.assertEquals(0, breaker.consecutiveFailures(2), "重复 onSuccess 不该改坏状态")
            val nextLaunch = CrashCircuitBreaker(store)
            val state = nextLaunch.onLaunch()
            Check.assertFalse(state.disabledSdkIds.contains(2), "能正常初始化的 SDK 不该再被禁用")
            Check.assertFalse(nextLaunch.isPermanentlyDisabled(2), "也不该被永久熔断")
        }

        test("熔断：onSuccess 对没记录过的 SDK 不做任何事（不写盘）") {
            val store = InMemoryCrashStateStore()
            val breaker = CrashCircuitBreaker(store)
            breaker.onLaunch()
            val writesBefore = store.writeCount

            breaker.onSuccess(7)

            Check.assertEquals(writesBefore, store.writeCount, "没有记账就不该写盘")
            Check.assertEquals(0, breaker.consecutiveFailures(7), "未知 SDK 的连续失败次数是 0")
        }

        test("熔断：客户手动复位 → 永久熔断解除，禁用记录一并清掉（唯一解法）") {
            val store = InMemoryCrashStateStore()
            val breaker = CrashCircuitBreaker(store)
            breaker.onLaunch()
            breaker.recordCrash(RoCrashSignals.nativeCrash(4, "s"))
            breaker.recordCrash(RoCrashSignals.nativeCrash(4, "s"))
            breaker.recordCrash(RoCrashSignals.nativeCrash(4, "s"))
            Check.assertTrue(breaker.isPermanentlyDisabled(4), "连续 3 次应当永久熔断")

            breaker.reset(4)

            Check.assertFalse(breaker.isPermanentlyDisabled(4), "手动复位必须解除永久熔断")
            Check.assertEquals(0, breaker.consecutiveFailures(4), "复位后连续计数归零")
            Check.assertFalse(breaker.isDisabled(4), "复位后本次启动也不再禁用")
            val nextLaunch = CrashCircuitBreaker(store)
            val state = nextLaunch.onLaunch()
            Check.assertFalse(state.disabledSdkIds.contains(4), "复位后下次启动不得再禁用")
            Check.assertFalse(state.permanentlyDisabledSdkIds.contains(4), "复位后不得再永久禁用")
        }

        test("熔断：未禁用的 SDK 的原因码是 NONE（0）") {
            val breaker = CrashCircuitBreaker(InMemoryCrashStateStore())
            breaker.onLaunch()

            Check.assertFalse(breaker.isDisabled(9), "没被禁用的 SDK 不该被拦下")
            Check.assertEquals(RoReason.NONE, breaker.reasonOf(9), "没被禁用的 SDK 原因码是 none")
            Check.assertFalse(breaker.isPermanentlyDisabled(9), "未知 SDK 不该被判为永久熔断")
        }

        test("熔断：没调 onLaunch 直接 recordCrash 也要记账（宿主漏调 onLaunch 不能丢状态）") {
            val breaker = CrashCircuitBreaker(InMemoryCrashStateStore())

            val verdict = breaker.recordCrash(RoCrashSignals.javaException(1, "boom"))

            Check.assertTrue(verdict is CrashVerdict.CircuitOpened, "应当照样打开熔断，实际：$verdict")
            Check.assertEquals(1, breaker.consecutiveFailures(1), "照样记账")
        }

        test("熔断：状态文件损坏（不是 JSON）→ 当作空状态，绝不猜测") {
            val breaker = CrashCircuitBreaker(InMemoryCrashStateStore("这不是 JSON"))

            val state = breaker.onLaunch()

            Check.assertEquals(0, state.disabledSdkIds.size, "坏状态必须当作空状态")
            Check.assertEquals(0, breaker.consecutiveFailures(1), "坏状态不许凭空造出记账")
        }

        test("熔断：状态文件版本未知 → 当作空状态（绝不猜测）") {
            val store = InMemoryCrashStateStore("""{"version":99,"sdks":{"1":{"consecutive":3,"permanent":true}}}""")

            val state = CrashCircuitBreaker(store).onLaunch()

            Check.assertEquals(0, state.disabledSdkIds.size, "未知版本必须当作空状态")
            Check.assertEquals(0, state.permanentlyDisabledSdkIds.size, "未知版本不许造成误禁用")

            // 连版本号都没有 → 同样当作空状态（绝不猜）。
            val noVersion = InMemoryCrashStateStore("""{"sdks":{"1":{"consecutive":3,"permanent":true}}}""")
            Check.assertEquals(
                0,
                CrashCircuitBreaker(noVersion).onLaunch().disabledSdkIds.size,
                "没有版本号必须当作空状态",
            )
        }

        test("熔断：状态文件里 sdks 不是对象 / key 不是数字 / value 不是对象 → 整条忽略") {
            val notObject = InMemoryCrashStateStore("""{"version":1,"sdks":"不是对象"}""")
            Check.assertEquals(
                0,
                CrashCircuitBreaker(notObject).onLaunch().disabledSdkIds.size,
                "sdks 不是对象 → 空状态",
            )

            val brokenEntries = InMemoryCrashStateStore("""{"version":1,"sdks":{"abc":{"consecutive":1},"5":"不是对象"}}""")
            val breaker = CrashCircuitBreaker(brokenEntries)
            breaker.onLaunch()
            Check.assertEquals(0, breaker.consecutiveFailures(5), "坏条目必须被忽略")
        }

        test("熔断：状态文件里字段缺失 → 用默认值，不许凭空永久熔断") {
            val store = InMemoryCrashStateStore("""{"version":1,"sdks":{"3":{"consecutive":2}}}""")

            val breaker = CrashCircuitBreaker(store)
            breaker.onLaunch()

            Check.assertEquals(2, breaker.consecutiveFailures(3), "连续次数要读回来")
            Check.assertFalse(breaker.isPermanentlyDisabled(3), "缺省 permanent 必须是 false")
            Check.assertFalse(breaker.isDisabled(3), "没有 pending_disable 就不该禁用")

            // 整个 sdk 条目都是空的 → 全部字段取默认值。
            val emptyEntry = InMemoryCrashStateStore("""{"version":1,"sdks":{"4":{}}}""")
            val breaker2 = CrashCircuitBreaker(emptyEntry)
            breaker2.onLaunch()
            Check.assertEquals(0, breaker2.consecutiveFailures(4), "缺省 consecutive 必须是 0")
            Check.assertFalse(breaker2.isPermanentlyDisabled(4), "缺省 permanent 必须是 false")
            Check.assertFalse(breaker2.isDisabled(4), "缺省 pending_disable 必须是 false")
        }

        test("熔断：落盘状态里没有 fault_domain / stack_digest 时，这两个键必须整个不存在") {
            val store = InMemoryCrashStateStore("""{"version":1,"sdks":{"3":{"consecutive":2}}}""")

            CrashCircuitBreaker(store).onLaunch() // 读进来再写回去

            val persisted = Check.assertNotNull(store.read(), "状态必须落盘")
            Check.assertTrue(persisted.contains("\"consecutive\":2"), "连续次数要落盘：$persisted")
            Check.assertFalse(persisted.contains("fault_domain"), "没有故障域时键必须不存在：$persisted")
            Check.assertFalse(persisted.contains("stack_digest"), "没有堆栈摘要时键必须不存在：$persisted")
        }

        test("熔断：崩溃后的落盘状态字段正确（consecutive / permanent / pending_disable）") {
            val store = InMemoryCrashStateStore()
            val breaker = CrashCircuitBreaker(store)
            breaker.onLaunch()

            breaker.recordCrash(RoCrashSignals.nativeCrash(5, "raw-stack"))

            val persisted = Check.assertNotNull(store.read(), "状态必须落盘")
            Check.assertTrue(persisted.contains("\"consecutive\":1"), "连续次数要落盘：$persisted")
            Check.assertTrue(persisted.contains("\"permanent\":false"), "永久标记要落盘：$persisted")
            Check.assertTrue(persisted.contains("\"pending_disable\":true"), "下次启动禁用的标记要落盘：$persisted")
            Check.assertTrue(persisted.contains("\"fault_domain\":\"native\""), "故障域要落盘：$persisted")
            Check.assertFalse(persisted.contains("raw-stack"), "原始堆栈绝不落盘（遥测规范 §7.2）")
        }

        test("熔断：永久熔断这一路也必须上报 ro.sdk.circuit.open（遥测规范 §6.1）") {
            val clock = FakeClock()
            val transport = RecordingTransport()
            val telemetry = TelemetryClient(session = SessionContext("govern-cov", clock), transport = transport)
            val breaker = CrashCircuitBreaker(InMemoryCrashStateStore(), telemetry = telemetry)
            breaker.onLaunch()

            repeat(3) { breaker.recordCrash(RoCrashSignals.nativeCrash(0, "s$it")) }
            telemetry.flush(force = true)

            val events = transport.sent.filter { it.type.eventType == "ro.sdk.circuit.open" }
            Check.assertEquals(3, events.size, "每次崩溃都要上报一次熔断打开")
            val last = events.last().payload
            Check.assertEquals(3, last.consecutiveFailures, "第三次上报的连续失败次数是 3")
            Check.assertEquals(RoFaultDomain.NATIVE, last.faultDomain, "故障域是 native")
        }

        test("判定结果：permanent 的默认值与取值（刚打开=false / 永久熔断=true）") {
            val opened = CrashVerdict.CircuitOpened(1, 1)
            Check.assertFalse(opened.permanent, "刚打开的熔断还不算永久熔断")
            Check.assertEquals(1, opened.sdkId, "sdk_id")
            Check.assertEquals(1, opened.consecutiveFailures, "连续失败次数")

            val tripped = CrashVerdict.PermanentlyTripped(2, 3)
            Check.assertTrue(tripped.permanent, "永久熔断的 permanent 必须是 true")
            Check.assertEquals(3, tripped.consecutiveFailures, "连续失败次数")

            // Recorded 的 permanent 默认 false（只是记账，不算熔断）。
            val recorded = CrashVerdict.Recorded(3, 4)
            Check.assertFalse(recorded.permanent, "Recorded 的 permanent 默认是 false")
            Check.assertEquals(3, recorded.sdkId, "sdk_id")
            Check.assertEquals(4, recorded.consecutiveFailures, "连续失败次数")
        }

        test("启动状态：toString 要能看清「这次禁用了谁 / 谁是永久的」") {
            val store = InMemoryCrashStateStore()
            val breaker = CrashCircuitBreaker(store)
            breaker.onLaunch()
            breaker.recordCrash(RoCrashSignals.nativeCrash(6, "s"))

            val state = breaker.onLaunch()

            Check.assertEquals("LaunchState(disabled=[6], permanent=[])", state.toString(), "启动状态的可读输出")
        }

        // ────────────────────────────────────────────────────────── 禁用登记表

        test("禁用登记表：disable 的默认原因是 disabled(6)，enable 之后放行") {
            val registry = SdkDisableRegistry(intArrayOf(0, 1, 2))

            registry.disable(1)

            Check.assertTrue(registry.isDisabled(1), "被禁用的 SDK 必须被拦下")
            Check.assertEquals(RoReason.DISABLED, registry.reasonOf(1), "默认原因码是 disabled(6)")

            registry.enable(1)

            Check.assertFalse(registry.isDisabled(1), "enable 之后必须放行")
            Check.assertEquals(RoReason.NONE, registry.reasonOf(1), "放行后原因码回到 none(0)")
        }

        test("禁用登记表：全局急停 → 任何 SDK 都被拦下，clear 之后恢复") {
            val registry = SdkDisableRegistry(intArrayOf(0, 1))

            registry.setKillSwitch(true)

            Check.assertTrue(registry.killSwitch, "急停状态要能查到")
            Check.assertTrue(registry.isDisabled(0), "急停时任何 SDK 都不初始化")
            Check.assertTrue(registry.isDisabled(1), "急停时任何 SDK 都不初始化")
            Check.assertEquals(RoReason.DISABLED, registry.reasonOf(0), "急停时原因码也是 disabled(6)")

            registry.clear()

            Check.assertFalse(registry.killSwitch, "clear 必须关掉急停")
            Check.assertFalse(registry.isDisabled(0), "clear 之后必须全部放行")
            Check.assertEquals(0, registry.snapshot().size, "clear 之后禁用表必须为空")
        }

        test("禁用登记表：snapshot 是快照（改它不影响内部）+ planSdkIds 给出计划里的全部 SDK") {
            val registry = SdkDisableRegistry(intArrayOf(3, 5, 7))
            registry.disable(5)

            val snapshot = registry.snapshot()

            Check.assertEquals(1, snapshot.size, "禁用表里只有 SDK 5")
            Check.assertEquals(RoReason.DISABLED, snapshot[5], "禁用原因")
            // snapshot 必须是一份**副本**：改它不能影响内部状态
            @Suppress("UNCHECKED_CAST")
            val mutable = snapshot as MutableMap<Int, Int>
            mutable[9] = 1
            Check.assertFalse(registry.isDisabled(9), "snapshot 必须是副本，改它不能影响内部")
            Check.assertEquals(listOf(3, 5, 7), registry.planSdkIds(), "计划里的全部 SDK")
        }

        // ────────────────────────────────────────────────────────── 崩溃信号

        test("崩溃信号工厂：三个故障域各自正确，且没给堆栈时 rawStack 为 null") {
            val native = RoCrashSignals.nativeCrash(1)
            Check.assertEquals(RoFaultDomain.NATIVE, native.faultDomain, "native 故障域")
            Check.assertEquals(1, native.sdkId, "sdk_id")
            Check.assertNull(native.rawStack, "没有堆栈时 rawStack 必须是 null（不能是空串）")

            Check.assertEquals(RoFaultDomain.JAVA, RoCrashSignals.javaException(2).faultDomain, "java 故障域")

            val objc = RoCrashSignals.objcException(3)
            Check.assertEquals(RoFaultDomain.OBJC, objc.faultDomain, "objc 故障域")
            Check.assertNull(objc.rawStack, "没给堆栈时 rawStack 必须是 null")

            val withStack = RoCrashSignals.objcException(4, "objc stack")
            Check.assertEquals("objc stack", withStack.rawStack, "原始堆栈只在进程内")

            // 直接构造：默认参数也必须生效（宿主可能自己 new 一个信号）。
            val manual = SimpleCrashSignal(sdkId = 5, faultDomain = RoFaultDomain.JAVA)
            Check.assertNull(manual.rawStack, "默认构造时 rawStack 必须是 null")
            Check.assertEquals(RoFaultDomain.JAVA, manual.faultDomain, "故障域")
        }

        // ─────────────────────────────── 策略应用器 / 覆盖表（轮询流程的下游）

        test("策略应用：策略更新后精确回收（上一份禁用的、这一份没禁用的 → 重新启用）") {
            val gate = SdkDisableRegistry()
            val applier = RemotePolicyApplier(gate)
            applier.apply(
                RemotePolicy(
                    planId = LOCAL_PLAN_ID,
                    staticHash = LOCAL_STATIC_HASH,
                    overrides = listOf(
                        RemoteOverride(sdkId = 1, enabled = false),
                        RemoteOverride(sdkId = 2, enabled = false),
                    ),
                ),
            )
            Check.assertTrue(gate.isDisabled(1), "SDK 1 应当被禁用")
            Check.assertTrue(gate.isDisabled(2), "SDK 2 应当被禁用")

            applier.apply(
                RemotePolicy(
                    planId = LOCAL_PLAN_ID,
                    staticHash = LOCAL_STATIC_HASH,
                    overrides = listOf(RemoteOverride(sdkId = 1, enabled = false)),
                ),
            )

            Check.assertTrue(gate.isDisabled(1), "仍然被禁用的 SDK 1 保持禁用")
            Check.assertFalse(gate.isDisabled(2), "这一份策略没禁用的 SDK 2 必须被精确回收")
            Check.assertEquals(1, applier.currentOverrides().size, "当前覆盖表条数")
            Check.assertNotNull(applier.currentPolicy(), "当前生效的策略")
        }

        test("策略覆盖 → 计划：没有覆盖的条目原样保留（只改被点名的 SDK）") {
            val plan = RoPlan(
                entries = arrayOf(
                    RoSdkEntry(sdkId = 0, trigger = RoTrigger.FIRST_FRAME, priority = 10),
                    RoSdkEntry(sdkId = 1, trigger = RoTrigger.IDLE, priority = 20),
                ),
            )

            val overlaid = RemotePlanOverlay.apply(plan, listOf(RemoteOverride(sdkId = 1, priority = 99)))

            Check.assertEquals(RoTrigger.FIRST_FRAME, overlaid.entries[0].trigger, "没被覆盖的条目原样保留")
            Check.assertEquals(10, overlaid.entries[0].priority, "没被覆盖的条目原样保留")
            Check.assertEquals(99, overlaid.entries[1].priority, "被覆盖的条目生效")
            Check.assertEquals(10, plan.entries[0].priority, "原计划不许被改")

            // 没有覆盖表时原样返回（不许重建计划）。
            Check.assertEquals(plan, RemotePlanOverlay.apply(plan, emptyList()), "没有覆盖就原样返回")

            // enabled = true 的覆盖必须落成 1。
            val enabled = RemotePlanOverlay.apply(plan, listOf(RemoteOverride(sdkId = 0, enabled = true)))
            Check.assertEquals(1, enabled.entries[0].enabled, "enabled=true 的覆盖必须生效")
        }

        test("策略应用：overlay 用当前覆盖表生成新计划（宿主重装计划时调用）") {
            val applier = RemotePolicyApplier(SdkDisableRegistry())
            applier.apply(
                RemotePolicy(
                    planId = LOCAL_PLAN_ID,
                    staticHash = LOCAL_STATIC_HASH,
                    overrides = listOf(RemoteOverride(sdkId = 1, trigger = RoTrigger.IDLE, priority = 99)),
                ),
            )
            val plan = RoPlan(
                entries = arrayOf(RoSdkEntry(sdkId = 1, trigger = RoTrigger.FIRST_FRAME, priority = 10)),
            )

            val overlaid = applier.overlay(plan)

            Check.assertEquals(RoTrigger.IDLE, overlaid.entries[0].trigger, "覆盖表必须落到新计划上")
            Check.assertEquals(99, overlaid.entries[0].priority, "覆盖表必须落到新计划上")
            Check.assertEquals(RoTrigger.FIRST_FRAME, plan.entries[0].trigger, "原计划不许被改")
        }
    }
}

// ---------------------------------------------------------------------- 辅助

private const val LOCAL_PLAN_ID = "0f9a1b2c3d4e5f60718293a4b5c6d7e8"
private const val LOCAL_STATIC_HASH =
    "9ab1c2d3e4f5061728394a5b6c7d8e9f00112233445566778899aabbccddeeff"

/** 建一个远程策略客户端（默认：本地计划 id / hash 一致、60s 轮询、不告警）。 */
private fun newClient(
    fetcher: RemotePolicyFetcher,
    cache: RemotePolicyCache = InMemoryRemotePolicyCache(),
    gate: SdkDisableRegistry = SdkDisableRegistry(),
    applier: RemotePolicyApplier = RemotePolicyApplier(gate),
    alertSink: RoAlertSink? = null,
    planId: String = LOCAL_PLAN_ID,
    staticHash: String = LOCAL_STATIC_HASH,
    intervalMs: Long = RemotePolicyClient.DEFAULT_INTERVAL_MS,
): RemotePolicyClient = RemotePolicyClient(
    fetcher = fetcher,
    cache = cache,
    applier = applier,
    localPlanId = planId,
    localStaticHash = staticHash,
    alertSink = alertSink,
    intervalMs = intervalMs,
)

/** 造一份合法策略的线格式文本（默认禁用 SDK 1）。 */
private fun validPolicyText(
    planId: String = LOCAL_PLAN_ID,
    staticHash: String = LOCAL_STATIC_HASH,
    overrides: List<RemoteOverride> = listOf(RemoteOverride(sdkId = 1, enabled = false)),
    killSwitch: Boolean = false,
): String = RemotePolicyCodec.encode(
    RemotePolicy(
        planId = planId,
        staticHash = staticHash,
        overrides = overrides,
        killSwitch = killSwitch,
    ),
)

/** 断言一份策略文本被 **整份拒绝**，返回拒绝理由。 */
private fun rejectReason(text: String): String {
    val result = RemotePolicyCodec.parse(text)
    val rejected = Check.assertNotNull(
        result as? RemotePolicyCodec.ParseResult.Rejected,
        "策略必须被 **整份拒绝**（半份策略比没有策略更危险），实际解析结果：$result",
    )
    return rejected.reason
}

/** 断言一份策略文本被接受，返回解析出的策略。 */
private fun parseOk(text: String): RemotePolicy {
    val result = RemotePolicyCodec.parse(text)
    val ok = Check.assertNotNull(
        result as? RemotePolicyCodec.ParseResult.Ok,
        "策略必须被接受，实际解析结果：$result",
    )
    return ok.policy
}

/** 在系统临时目录下建一个目录跑用例，结束后删掉（绝不落在仓库里）。 */
private fun withTempDir(body: (File) -> Unit) {
    val dir = Files.createTempDirectory("ro-govern-cov-").toFile()
    try {
        body(dir)
    } finally {
        dir.deleteRecursively()
    }
}

/**
 * 去掉行注释与块注释——**源码级断言只看代码**，不看注释里提到的 token。
 *
 * ⚠️ **为什么必须有它**：源码注释里经常要**点名**被禁止的写法
 * （比如「直接 `file.writeText(...)` 会先截断目标文件」），
 * 不剥注释的话，注释里的 token 会被当成代码 → 断言**假绿**。
 */
private fun stripComments(text: String): String {
    val out = StringBuilder()
    var i = 0
    var inBlock = false
    while (i < text.length) {
        val c = text[i]
        val next = if (i + 1 < text.length) text[i + 1] else ' '
        when {
            inBlock -> {
                if (c == '*' && next == '/') {
                    inBlock = false
                    i += 2
                } else {
                    i++
                }
            }
            c == '/' && next == '*' -> {
                inBlock = true
                i += 2
            }
            c == '/' && next == '/' -> {
                while (i < text.length && text[i] != '\n') i++
            }
            else -> {
                out.append(c)
                i++
            }
        }
    }
    return out.toString()
}
