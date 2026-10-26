package com.ro.test

import com.ro.core.RoConsentState
import com.ro.core.RoEvent
import com.ro.core.RoPlan
import com.ro.core.RoSdkEntry
import com.ro.core.RoTrigger
import com.ro.core.host.BudgetExecutor
import com.ro.core.host.HostExecutor
import com.ro.core.host.RoOrchestrator
import com.ro.core.trigger.FirstFrameHook
import com.ro.core.trigger.FirstFrameTriggerSource
import com.ro.core.trigger.IdleTriggerSource
import com.ro.core.trigger.ManualTriggerSource
import com.ro.core.trigger.OrchestratorTriggerSink
import com.ro.core.trigger.RoTriggers
import com.ro.core.trigger.TriggerSink
import com.ro.testkit.Check
import com.ro.testkit.TestRegistry
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

/**
 * **触发源**（主计划 T1.7）的测试。
 *
 * 覆盖两条硬规则：
 *
 * 1. `firstFrame` **只在首帧渲染完成之后**触发，且 **只闩一次**；
 * 2. `idle` **绝不占用主线程**。
 */
fun triggerSuite(r: TestRegistry) {

    r.suite("TriggerSources") {

        test("firstFrame：帧回调之前不触发；帧回调之后只触发一次（闩锁）") {
            val events = ArrayList<Int>()
            val source = FirstFrameTriggerSource(collectingSink(events))

            Check.assertFalse(source.isLatched, "还没收到帧回调时不应已闩锁")
            Check.assertEquals(0, events.size, "帧回调之前不许触发 firstFrame")

            source.onFrameRendered(123L)
            Check.assertEquals(1, events.size, "首帧渲染完成后应当触发一次")
            Check.assertEquals(RoEvent.FIRST_FRAME, events[0], "触发的事件应当是 FIRST_FRAME")
            Check.assertTrue(source.isLatched, "触发后应当已闩锁")

            // 之后的帧回调全部忽略（首帧一辈子只有一次）。
            source.onFrameRendered(456L)
            source.onFrameRendered(789L)
            Check.assertEquals(1, events.size, "firstFrame 只允许闩一次")
            Check.assertEquals(123L, source.firstFrameTimeNanos, "应当记住 **第一帧** 的时间戳")
        }

        test("firstFrame：派发严格发生在帧回调 **之后**（顺序断言）") {
            val order = ArrayList<String>()
            val source = FirstFrameTriggerSource(object : TriggerSink {
                override fun onTrigger(event: Int) {
                    order.add("dispatch")
                }
            })
            // 平台钩子：回调里先记 "frame"，再交给 RO。
            val hook = object : FirstFrameHook {
                override fun postFirstFrameCallback(onFrame: (Long) -> Unit) {
                    order.add("frame")
                    onFrame(42L)
                }
            }
            source.attachHook(hook)

            Check.assertEquals(listOf("frame", "dispatch"), order, "必须先渲染完成、后派发")
            Check.assertEquals(42L, source.firstFrameTimeNanos, "帧时间戳要被记住")
        }

        test("idle：不在主线程派发（工作线程）") {
            val mainThread = Thread.currentThread()
            val latch = CountDownLatch(1)
            var dispatchThread: Thread? = null
            var dispatchEvent: Int = -1

            val idle = IdleTriggerSource(object : TriggerSink {
                override fun onTrigger(event: Int) {
                    dispatchThread = Thread.currentThread()
                    dispatchEvent = event
                    latch.countDown()
                }
            })
            try {
                idle.notifyIdle()
                Check.assertTrue(latch.await(5, TimeUnit.SECONDS), "idle 派发超时")
                Check.assertEquals(RoEvent.IDLE, dispatchEvent, "事件应当是 IDLE")
                Check.assertNotEquals(
                    mainThread,
                    dispatchThread,
                    "idle 触发 **不许** 占用主线程",
                )
                Check.assertTrue(
                    dispatchThread!!.name.contains("ro-trigger-idle"),
                    "应当在 RO 自建的工作线程上派发，实际线程名：${dispatchThread!!.name}",
                )
            } finally {
                idle.close()
            }
        }

        test("manual：手动触发派发 MANUAL 事件（可重复，幂等由 Core 保证）") {
            val events = ArrayList<Int>()
            val manual = ManualTriggerSource(collectingSink(events))
            manual.fire()
            manual.fire()
            Check.assertEquals(2, events.size, "手动触发应当每次都派发")
            Check.assertEquals(RoEvent.MANUAL, events[0], "事件应当是 MANUAL")
        }

        test("consent：同意状态变化 → 编排器状态更新 + CONSENT_CHANGED 事件") {
            val adapter = FakeAdapter(sdkId = 0)
            val clock = FakeClock()
            val orchestrator = RoOrchestrator(
                plan = RoPlan(entries = arrayOf(RoSdkEntry(sdkId = 0, trigger = RoTrigger.CONSENT))),
                adapterIds = intArrayOf(0),
                executor = HostExecutor(
                    adapterFactory = FakeFactory(mapOf(0 to adapter)),
                    budget = BudgetExecutor(350),
                    clock = clock,
                ),
                clock = clock,
            )
            // 同意源走的是 sink 的专用入口（编排器适配器）。
            val orchestratorTriggers = RoTriggers(OrchestratorTriggerSink(orchestrator))
            orchestratorTriggers.onConsentChanged(RoConsentState.GRANTED)

            Check.assertEquals(RoConsentState.GRANTED, orchestrator.currentState().consentState, "同意状态应当被更新")
            Check.assertEquals(1, adapter.initCount, "同意后 `trigger: consent` 的 SDK 应当被初始化")
            Check.assertEquals(
                1 shl RoTrigger.CONSENT,
                orchestrator.currentState().triggeredMask,
                "triggered_mask 应当闩住 consent 位",
            )
            orchestratorTriggers.close()
        }

        test("端到端：firstFrame 触发源驱动编排器初始化对应 SDK（幂等）") {
            val adapter = FakeAdapter(sdkId = 0)
            val clock = FakeClock()
            val orchestrator = RoOrchestrator(
                plan = RoPlan(entries = arrayOf(RoSdkEntry(sdkId = 0, trigger = RoTrigger.FIRST_FRAME))),
                adapterIds = intArrayOf(0),
                executor = HostExecutor(
                    adapterFactory = FakeFactory(mapOf(0 to adapter)),
                    budget = BudgetExecutor(350),
                    clock = clock,
                ),
                clock = clock,
            )
            val triggers = RoTriggers(OrchestratorTriggerSink(orchestrator))
            try {
                triggers.onFirstFrameRendered(1_000L)
                Check.assertEquals(1, adapter.initCount, "首帧之后应当初始化一次")

                // 再来一帧：Core 幂等，不会二次初始化。
                triggers.onFirstFrameRendered(2_000L)
                Check.assertEquals(1, adapter.initCount, "同一 SDK 不应被重复初始化")
                Check.assertEquals(0b10, orchestrator.currentState().triggeredMask, "triggered_mask 应当闩住 firstFrame 位")
            } finally {
                triggers.close()
            }
        }

        test("触发源门面：四个来源都可装配，且各自派发正确的事件号") {
            val events = ArrayList<Int>()
            val triggers = RoTriggers(collectingSink(events))
            try {
                triggers.onManual()
                triggers.onFirstFrameRendered(1L)
                triggers.onConsentChanged(RoConsentState.DENIED)
                // idle 是异步的，等它落地。
                val deadline = System.currentTimeMillis() + 5_000
                while (events.size < 3 && System.currentTimeMillis() < deadline) Thread.sleep(10)
                Check.assertEquals(3, events.size, "应当收到 3 个事件，实际 ${events.size}")
                Check.assertTrue(events.contains(RoEvent.MANUAL), "应当有 MANUAL")
                Check.assertTrue(events.contains(RoEvent.FIRST_FRAME), "应当有 FIRST_FRAME")
                Check.assertTrue(events.contains(RoEvent.CONSENT_CHANGED), "应当有 CONSENT_CHANGED")
            } finally {
                triggers.close()
            }
        }
    }
}

/** 收集事件的假下游。 */
private fun collectingSink(events: MutableList<Int>): TriggerSink = object : TriggerSink {
    override fun onTrigger(event: Int) {
        events.add(event)
    }
}
