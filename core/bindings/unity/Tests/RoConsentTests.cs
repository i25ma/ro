// =============================================================================
// RO Unity 绑定 —— 撤回同意 / 同意超时的宿主层单测
//
// ## 覆盖的合同
// ------------
//   · `spec/gate-semantics.md` §2.3  业务态 ↔ Core 三值的映射
//   · `spec/gate-semantics.md` §5.4  撤回：Core 置 denied(2) + 遥测记 `revoked`
//                                  + **停用已初始化的 SDK**（G-8）
//   · `spec/gate-semantics.md` §5.5  同意超时（G-13）：只报一条 `ro.consent.state`
//   · 不变量 G-7  `ro.consent.state` 的 `state` 记 `revoked`；
//              skip 事件的 `consent_state` 记 `revoked`
//
// ## 为什么这些用例 **必须** 在 C# 侧也有
// ------------------------------
// 此前 Unity 的 C# 宿主 **既没有撤回入口、也没有同意超时计时器** ——
// 而 Kotlin / Swift 两端都早已有（各有宿主单测）。
// → 两端行为不一致时 **没有任何机制会发现**（Unity 是第三条腿，没人比）。
// =============================================================================

using System.Collections.Generic;
using NUnit.Framework;
using RoUnity.Core;

namespace RoUnity.Tests
{
    /// <summary>撤回同意 + 同意超时的宿主层单测。</summary>
    [TestFixture]
    public sealed class RoConsentTests
    {
        // ---------------------------------------------------------------- 业务态

        [Test]
        public void HostConsentState_RevokedMapsToDeniedCoreValue()
        {
            // Core 侧 revoked ≡ denied(2)（§2.3）——但 **遥测** 必须能区分。
            Assert.AreEqual(RoAbi.ConsentStateDenied, RoHostConsentStates.CoreValue(RoHostConsentState.Revoked));
            Assert.AreEqual(RoAbi.ConsentStateDenied, RoHostConsentStates.CoreValue(RoHostConsentState.Denied));
        }

        [Test]
        public void HostConsentState_TelemetryNamesAreTheFourBusinessStates()
        {
            Assert.AreEqual("granted", RoHostConsentStates.TelemetryName(RoHostConsentState.Granted));
            Assert.AreEqual("denied", RoHostConsentStates.TelemetryName(RoHostConsentState.Denied));
            Assert.AreEqual("revoked", RoHostConsentStates.TelemetryName(RoHostConsentState.Revoked));
            Assert.AreEqual("unknown", RoHostConsentStates.TelemetryName(RoHostConsentState.Unknown));
        }

        [Test]
        public void HostConsentState_FromCoreValueCannotDetectRevoked()
        {
            // Core 的三值 **测不出** revoked —— 那正是宿主必须 **显式** 调
            // OnConsentRevoked 的原因（§2.3 的备注）。
            Assert.AreEqual(RoHostConsentState.Denied, RoHostConsentStates.FromCoreValue(RoAbi.ConsentStateDenied));
            Assert.AreEqual(RoHostConsentState.Granted, RoHostConsentStates.FromCoreValue(RoAbi.ConsentStateGranted));
            Assert.AreEqual(RoHostConsentState.Unknown, RoHostConsentStates.FromCoreValue(RoAbi.ConsentStateUnknown));
        }

        // ---------------------------------------------------------------- 撤回

        [Test]
        public void Revoked_CoreValueIsDeniedButTelemetrySaysRevoked()
        {
            FakeCoreBridge bridge = new FakeCoreBridge();
            FakeAdapterFactory factory = new FakeAdapterFactory();
            FakeTelemetryForwarder forwarder = new FakeTelemetryForwarder();
            RoOrchestrator ro = NewOrchestrator(bridge, factory, forwarder);

            ro.OnConsentRevoked();

            // Core 侧：denied(2)（§2.3）。
            Assert.AreEqual(RoAbi.ConsentStateDenied, ro.Snapshot().ConsentState);

            // 遥测侧：**revoked**（G-7）——这一条是整轮改动的核心断言。
            Assert.AreEqual(1, forwarder.ConsentStates.Count);
            Assert.AreEqual("revoked", forwarder.ConsentStates[0].BusinessState);
            Assert.AreEqual(RoAbi.ConsentStateDenied, forwarder.ConsentStates[0].ConsentState);
        }

        [Test]
        public void Revoked_NotifiesInitializedAdapters()
        {
            FakeCoreBridge bridge = new FakeCoreBridge();
            FakeAdapterFactory factory = new FakeAdapterFactory();
            FakeAdapter adapter = new FakeAdapter();
            adapter.SdkId = 0;
            factory.Adapters.Add(adapter);

            FakeTelemetryForwarder forwarder = new FakeTelemetryForwarder();
            RoOrchestrator ro = NewOrchestrator(bridge, factory, forwarder);

            // 先让适配器 **成功初始化**（G-8 只通知「已初始化」的）。
            bridge.Entries.Add(new RoPlanEntry(0, 0, RoAbi.TriggerFirstFrame, 0, 0, 0));
            ro.Install(FakePlan.Build(1));
            bridge.NextActions.Add(new RoAction(RoAbi.ActionInitSdk, 0, 0));
            ro.OnFirstFrame();

            Assert.AreEqual(1, adapter.InitCount, "适配器应当已经初始化成功");

            ro.OnConsentRevoked();

            // G-8：撤回 → 已初始化的适配器收到 `onConsentDenied()`。
            Assert.AreEqual(1, adapter.ConsentDeniedCount, "撤回必须通知已初始化的适配器停用");
        }

        [Test]
        public void Revoked_SkipEventCarriesRevokedBusinessState()
        {
            FakeCoreBridge bridge = new FakeCoreBridge();
            FakeAdapterFactory factory = new FakeAdapterFactory();
            FakeTelemetryForwarder forwarder = new FakeTelemetryForwarder();
            RoOrchestrator ro = NewOrchestrator(bridge, factory, forwarder);

            bridge.Entries.Add(new RoPlanEntry(0, 0, RoAbi.TriggerConsent, RoAbi.RequiresConsentBit, 0, 0));
            ro.Install(FakePlan.Build(1));

            // 撤回 → Core 值 denied(2)。
            ro.OnConsentRevoked();

            // 撤回后再派发 → Core 产出 skip → skip 事件的业务态必须是 `revoked`
            // （G-7 的 **后半段**：skip 事件的 `consent_state` 记 `revoked`）。
            bridge.NextActions.Add(new RoAction(RoAbi.ActionSkipSdk, 0, RoAbi.ReasonConsentDenied));
            ro.OnManual();

            Assert.AreEqual(1, forwarder.Skipped.Count, "应当有一条 skip 事件");
            Assert.AreEqual("revoked", forwarder.Skipped[0].BusinessState);
        }

        [Test]
        public void Revoked_AdapterHookExceptionDoesNotBreakTheHost()
        {
            FakeCoreBridge bridge = new FakeCoreBridge();
            FakeAdapterFactory factory = new FakeAdapterFactory();
            FakeAdapter adapter = new FakeAdapter();
            adapter.SdkId = 0;
            adapter.ThrowOnConsentHook = new System.Exception("adapter boom");
            factory.Adapters.Add(adapter);

            FakeTelemetryForwarder forwarder = new FakeTelemetryForwarder();
            RoOrchestrator ro = NewOrchestrator(bridge, factory, forwarder);

            bridge.Entries.Add(new RoPlanEntry(0, 0, RoAbi.TriggerFirstFrame, 0, 0, 0));
            ro.Install(FakePlan.Build(1));
            bridge.NextActions.Add(new RoAction(RoAbi.ActionInitSdk, 0, 0));
            ro.OnFirstFrame();

            // 适配器在钩子里炸了 → **不许** 把游戏带崩（与 init 路径同一条底线）。
            Assert.DoesNotThrow(ro.OnConsentRevoked);

            // 但遥测仍然要报出来（顺序：先记业务态 + 上报，再通知适配器）。
            Assert.AreEqual(1, forwarder.ConsentStates.Count);
            Assert.AreEqual("revoked", forwarder.ConsentStates[0].BusinessState);
        }

        [Test]
        public void Revoked_ThenGranted_ClearsSkippedMask()
        {
            FakeCoreBridge bridge = new FakeCoreBridge();
            FakeAdapterFactory factory = new FakeAdapterFactory();
            FakeTelemetryForwarder forwarder = new FakeTelemetryForwarder();
            RoOrchestrator ro = NewOrchestrator(bridge, factory, forwarder);

            bridge.Entries.Add(new RoPlanEntry(0, 0, RoAbi.TriggerConsent, RoAbi.RequiresConsentBit, 0, 0));
            ro.Install(FakePlan.Build(1));

            // 先撤回 → Core 记 denied(2) → 该 SDK 被 skip（掩码置位）。
            ro.OnConsentRevoked();
            bridge.NextActions.Add(new RoAction(RoAbi.ActionSkipSdk, 0, RoAbi.ReasonConsentDenied));
            ro.OnManual();

            // 再同意 → 门闩回升：清空整个 skipped_mask（core-abi.md §5.2.1）。
            ro.OnConsentChanged(RoAbi.ConsentStateGranted);

            Assert.AreEqual(0UL, ro.Snapshot().SkippedMask, "同意之后必须清空 skipped_mask");
        }

        // ---------------------------------------------------------------- 同意超时

        [Test]
        public void ConsentTimeout_ReportsExactlyOneUnknownEvent()
        {
            FakeCoreBridge bridge = new FakeCoreBridge();
            bridge.ConsentTimeoutMs = 500;
            FakeAdapterFactory factory = new FakeAdapterFactory();
            FakeTelemetryForwarder forwarder = new FakeTelemetryForwarder();
            FakeClock clock = new FakeClock();
            RoOrchestrator ro = NewOrchestrator(bridge, factory, forwarder, clock);

            // 计划里有一个 **要求同意** 的 SDK → 值得等。
            bridge.Entries.Add(new RoPlanEntry(0, 0, RoAbi.TriggerConsent, RoAbi.RequiresConsentBit, 0, 0));
            ro.Install(FakePlan.Build(1));

            // 第一次派发 → 开始等（还没到超时）。
            ro.OnFirstFrame();
            Assert.AreEqual(0, forwarder.ConsentStates.Count, "还没到超时，不该报");

            // 推进时间并再派发 → 判超时 → 报 **一条**。
            clock.Advance(600);
            ro.OnIdle();

            Assert.AreEqual(1, forwarder.ConsentStates.Count, "超时必须报恰好一条");
            Assert.AreEqual("unknown", forwarder.ConsentStates[0].BusinessState);
            Assert.AreEqual("consent_unknown", forwarder.ConsentStates[0].Reason);
        }

        [Test]
        public void ConsentTimeout_RepeatedTicksReportOnlyOnce()
        {
            FakeCoreBridge bridge = new FakeCoreBridge();
            bridge.ConsentTimeoutMs = 500;
            FakeAdapterFactory factory = new FakeAdapterFactory();
            FakeTelemetryForwarder forwarder = new FakeTelemetryForwarder();
            FakeClock clock = new FakeClock();
            RoOrchestrator ro = NewOrchestrator(bridge, factory, forwarder, clock);

            bridge.Entries.Add(new RoPlanEntry(0, 0, RoAbi.TriggerConsent, RoAbi.RequiresConsentBit, 0, 0));
            ro.Install(FakePlan.Build(1));

            ro.OnFirstFrame();
            clock.Advance(600);
            ro.OnIdle();

            // 再等、再派发 → **不该** 重复报（「DONE 是终态」）。
            clock.Advance(600);
            ro.OnManual();
            ro.Tick();

            Assert.AreEqual(1, forwarder.ConsentStates.Count, "超时只报一次");
        }

        [Test]
        public void ConsentTimeout_RepeatedUnknownDoesNotResetTheStartPoint()
        {
            FakeCoreBridge bridge = new FakeCoreBridge();
            bridge.ConsentTimeoutMs = 500;
            FakeAdapterFactory factory = new FakeAdapterFactory();
            FakeTelemetryForwarder forwarder = new FakeTelemetryForwarder();
            FakeClock clock = new FakeClock();
            RoOrchestrator ro = NewOrchestrator(bridge, factory, forwarder, clock);

            bridge.Entries.Add(new RoPlanEntry(0, 0, RoAbi.TriggerConsent, RoAbi.RequiresConsentBit, 0, 0));
            ro.Install(FakePlan.Build(1));

            // 第一次派发 → 开始等（起点 = t0）。
            ro.OnFirstFrame();

            // 反复上报 `unknown`（还没表态）→ **不得** 重置起点
            // （「一直报 unknown」会让超时永远不到，§5.5.1 的加粗那句）。
            //
            // ⚠️ 每次 `OnConsentChanged(unknown)` **本身就会发一条** `ro.consent.state`
            //    （Kotlin / Swift 两端都这样：那是「同意状态变了」的事件）——
            //    所以这里要数的是 **超时那一条**（`reason=consent_unknown`）。
            for (int i = 0; i < 4; i++)
            {
                clock.Advance(100);
                ro.OnConsentChanged(RoAbi.ConsentStateUnknown);
            }

            // 累计 500ms（起点没被重置的话）→ 再推进 100ms 就该到点了。
            clock.Advance(100);
            ro.OnIdle();

            // 起点没被重置 → 超时 **正好在累计 500ms** 发生 → 恰好一条超时事件。
            //
            // ⚠️ 若起点被重置（每次 unknown 都重置），累计 500ms 时还差 400ms →
            //    这里会是 **0** 条 → 断言抓得住。
            int timeoutEvents = 0;
            for (int i = 0; i < forwarder.ConsentStates.Count; i++)
            {
                if (forwarder.ConsentStates[i].Reason == "consent_unknown")
                {
                    timeoutEvents++;
                }
            }

            Assert.AreEqual(1, timeoutEvents, "超时只报一条，且起点没被重置");
        }

        [Test]
        public void ConsentTimeout_NotReportedWhenConsentAlreadyArrived()
        {
            FakeCoreBridge bridge = new FakeCoreBridge();
            bridge.ConsentTimeoutMs = 500;
            FakeAdapterFactory factory = new FakeAdapterFactory();
            FakeTelemetryForwarder forwarder = new FakeTelemetryForwarder();
            FakeClock clock = new FakeClock();
            RoOrchestrator ro = NewOrchestrator(bridge, factory, forwarder, clock);

            bridge.Entries.Add(new RoPlanEntry(0, 0, RoAbi.TriggerConsent, RoAbi.RequiresConsentBit, 0, 0));
            ro.Install(FakePlan.Build(1));

            // 同意 **先** 到了 → 没有「等」这回事 → 不计时、不报超时。
            ro.OnConsentChanged(RoAbi.ConsentStateGranted);
            clock.Advance(600);
            ro.OnFirstFrame();
            ro.Tick();

            Assert.AreEqual(1, forwarder.ConsentStates.Count, "只有同意那一事件");
            Assert.AreEqual("granted", forwarder.ConsentStates[0].BusinessState);
        }

        [Test]
        public void ConsentTimeout_NotReportedWhenNoSdkNeedsConsent()
        {
            FakeCoreBridge bridge = new FakeCoreBridge();
            bridge.ConsentTimeoutMs = 500;
            FakeAdapterFactory factory = new FakeAdapterFactory();
            FakeTelemetryForwarder forwarder = new FakeTelemetryForwarder();
            FakeClock clock = new FakeClock();
            RoOrchestrator ro = NewOrchestrator(bridge, factory, forwarder, clock);

            // 没有 SDK 要求同意 → 不值得等。
            bridge.Entries.Add(new RoPlanEntry(0, 0, RoAbi.TriggerFirstFrame, 0, 0, 0));
            ro.Install(FakePlan.Build(1));

            ro.OnFirstFrame();
            clock.Advance(600);
            ro.Tick();

            Assert.AreEqual(0, forwarder.ConsentStates.Count, "没有 SDK 需要同意 → 不该报超时");
        }

        [Test]
        public void ConsentTimeout_DisabledWhenTimeoutIsZero()
        {
            FakeCoreBridge bridge = new FakeCoreBridge();
            bridge.ConsentTimeoutMs = 0;
            FakeAdapterFactory factory = new FakeAdapterFactory();
            FakeTelemetryForwarder forwarder = new FakeTelemetryForwarder();
            FakeClock clock = new FakeClock();
            RoOrchestrator ro = NewOrchestrator(bridge, factory, forwarder, clock);

            bridge.Entries.Add(new RoPlanEntry(0, 0, RoAbi.TriggerConsent, RoAbi.RequiresConsentBit, 0, 0));
            ro.Install(FakePlan.Build(1));

            ro.OnFirstFrame();
            clock.Advance(5000);
            ro.Tick();

            Assert.AreEqual(0, forwarder.ConsentStates.Count, "timeoutMs = 0 = 不计时");
        }

        // ---------------------------------------------------------------- 内部

        private static RoOrchestrator NewOrchestrator(
            FakeCoreBridge bridge,
            FakeAdapterFactory factory,
            FakeTelemetryForwarder forwarder,
            FakeClock clock = null)
        {
            return new RoOrchestrator(
                bridge,
                factory,
                new ImmediateDispatcher(),
                clock ?? new FakeClock(),
                new CollectingLogger(),
                null,
                forwarder);
        }
    }
}
