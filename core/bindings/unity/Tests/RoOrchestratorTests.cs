// =============================================================================
// RO Unity 绑定 —— 宿主执行层单测
//
// 这些测试覆盖的是 **宿主义务**（`core-abi.md` §5.2 / §5.2.1），
// 不是 Core 的调度算法——Core 的行为由跨端 golden vectors 覆盖。
//
// ⚠️ 本文件可以在 **没有 Unity Editor** 的机器上跑：
//    它只依赖 `RoUnity.Core`（`noEngineReferences: true`）与 NUnit。
//    Unity 里的跑法见 `Tests/README.md`。
// =============================================================================

using NUnit.Framework;
using RoUnity.Core;

namespace RoUnity.Tests
{
    /// <summary>
    /// <see cref="RoOrchestrator"/> 的行为测试。
    /// </summary>
    [TestFixture]
    public sealed class RoOrchestratorTests
    {
        private FakeCoreBridge bridge;
        private FakeAdapterFactory factory;
        private ImmediateDispatcher dispatcher;
        private FakeClock clock;
        private CollectingLogger logger;
        private RoOrchestrator orchestrator;

        [SetUp]
        public void SetUp()
        {
            bridge = new FakeCoreBridge();
            factory = new FakeAdapterFactory();
            dispatcher = new ImmediateDispatcher();
            clock = new FakeClock();
            logger = new CollectingLogger();
            orchestrator = new RoOrchestrator(bridge, factory, dispatcher, clock, logger, null);
        }

        /// <summary>装一份头部合法的计划。</summary>
        private bool InstallPlan(int entryCount)
        {
            return orchestrator.Install(FakePlan.Build(entryCount));
        }

        [Test]
        public void Install_BadHeader_Degrades_And_EventsAreNoOps()
        {
            // magic 不对 → 拒绝。
            byte[] bytes = FakePlan.Build(0);
            bytes[0] = 0x00;

            bool ok = orchestrator.Install(bytes);

            Assert.IsFalse(ok, "坏掉的头必须被拒绝");
            Assert.IsTrue(orchestrator.IsDegraded, "必须降级为「全部手动初始化」");

            orchestrator.OnFirstFrame();
            Assert.AreEqual(0, bridge.EvaluateCallCount, "降级后不应再调 Core");
        }

        [Test]
        public void Install_NativeRejects_Degrades()
        {
            bridge.AcceptPlan = false;

            bool ok = InstallPlan(0);

            Assert.IsFalse(ok);
            Assert.IsTrue(orchestrator.IsDegraded);
        }

        [Test]
        public void FirstFrame_LatchesTriggerBit_BeforeCallingCore()
        {
            InstallPlan(0);

            // ⚠️ `Install` 本身就会补一次求值（计划是异步读的，装好后必须先求值一次，
            //    见 `EventBeforeInstall_IsLatched_AndEvaluatedAfterInstall`）→
            //    这里比的是**增量**，不是绝对次数。
            //    （2026-10-30 第一次真跑 Unity 时，这条就是被写死成 1 而测红的。）
            int before = bridge.EvaluateCallCount;

            orchestrator.OnFirstFrame();

            Assert.AreEqual(before + 1, bridge.EvaluateCallCount, "首帧必须恰好触发一次求值");
            // core-abi.md §5.2：调用 Core **之前**置位。
            Assert.AreEqual(
                RoAbi.TriggerBit(RoAbi.TriggerFirstFrame),
                bridge.LastTriggeredMask & RoAbi.TriggerBit(RoAbi.TriggerFirstFrame),
                "首帧事件必须已闩锁");
        }

        [Test]
        public void EventBeforeInstall_IsLatched_AndEvaluatedAfterInstall()
        {
            // 计划是异步读的：首帧可能早于装配完成。
            orchestrator.OnFirstFrame();
            Assert.AreEqual(0, bridge.EvaluateCallCount, "没装计划时不应调 Core");

            InstallPlan(0);

            Assert.AreEqual(1, bridge.EvaluateCallCount, "装好后必须补一次求值");
            Assert.AreNotEqual(
                0,
                bridge.LastTriggeredMask & RoAbi.TriggerBit(RoAbi.TriggerFirstFrame),
                "早到的首帧必须被记住（trigger 是闩锁）");
        }

        [Test]
        public void InitAction_SetsExecutedMask_AndCallsAdapter()
        {
            var adapter = new FakeAdapter { SdkId = 3, AdapterId = 0 };
            factory.Adapters.Add(adapter);
            bridge.Entries.Add(new RoPlanEntry(3, 0, RoAbi.TriggerFirstFrame, 0, 0, 100));
            InstallPlan(1);

            bridge.NextActions.Add(new RoAction(RoAbi.ActionInitSdk, 3, RoAbi.ReasonTriggerFirstFrame));

            orchestrator.OnFirstFrame();

            Assert.IsTrue(orchestrator.Snapshot().IsExecuted(3), "executed_mask 必须置位");
            Assert.AreEqual(1, adapter.InitCount, "适配器必须被调用一次");
            Assert.AreEqual(100, adapter.LastTimeoutMs, "超时预算必须来自条目");
        }

        [Test]
        public void SkipAction_SetsSkippedMask_AndDoesNotInit()
        {
            var adapter = new FakeAdapter { SdkId = 3 };
            factory.Adapters.Add(adapter);
            bridge.Entries.Add(new RoPlanEntry(3, 0, RoAbi.TriggerFirstFrame, 0, 0, 0));
            InstallPlan(1);

            bridge.NextActions.Add(new RoAction(RoAbi.ActionSkipSdk, 3, RoAbi.ReasonConsentDenied));

            orchestrator.OnFirstFrame();

            Assert.IsTrue(orchestrator.Snapshot().IsSkipped(3), "skipped_mask 必须置位");
            Assert.AreEqual(0, adapter.InitCount, "被跳过的 SDK 不得初始化");
        }

        [Test]
        public void ConsentGranted_ClearsSkippedMask()
        {
            bridge.Entries.Add(new RoPlanEntry(3, 0, RoAbi.TriggerFirstFrame, 0, 0, 0));
            InstallPlan(1);

            // 先跳过（模拟「用户先拒绝」）。
            bridge.NextActions.Add(new RoAction(RoAbi.ActionSkipSdk, 3, RoAbi.ReasonConsentDenied));
            orchestrator.OnFirstFrame();
            Assert.IsTrue(orchestrator.Snapshot().IsSkipped(3));

            // 再同意 → 门闩回升（core-abi.md §5.2.1）：必须清空整个 skipped_mask。
            // 同时 Core 现在说「可以初始化了」。
            bridge.NextActions.Add(new RoAction(RoAbi.ActionInitSdk, 3, RoAbi.ReasonTriggerFirstFrame));
            orchestrator.OnConsentChanged(RoAbi.ConsentStateGranted);

            // ① 宿主的义务是「**调用 Core 之前**清空整个掩码」——
            //    这一条能被直接观测（`LastSkippedMask` 是传给 Core 的入参快照）。
            Assert.AreEqual(0UL, bridge.LastSkippedMask, "重新求值时 skipped_mask 必须已清空");
            // ② 清空之后重新求值 → 该 SDK 这一次真的被初始化了
            //    （否则「先拒绝 → 后同意」的 SDK 在本会话内永远不会被初始化）。
            Assert.IsTrue(orchestrator.Snapshot().IsExecuted(3), "同意后该 SDK 必须能被初始化");
            Assert.IsFalse(orchestrator.Snapshot().IsSkipped(3), "同意后 skipped_mask 不该再有残留");
            Assert.AreEqual(0UL, orchestrator.Snapshot().SkippedMask, "同意后必须清空 skipped_mask");
        }

        [Test]
        public void ConsentGranted_KeepsExecutedMask()
        {
            var adapter = new FakeAdapter { SdkId = 3 };
            factory.Adapters.Add(adapter);
            bridge.Entries.Add(new RoPlanEntry(3, 0, RoAbi.TriggerFirstFrame, 0, 0, 0));
            InstallPlan(1);

            bridge.NextActions.Add(new RoAction(RoAbi.ActionInitSdk, 3, RoAbi.ReasonTriggerFirstFrame));
            orchestrator.OnFirstFrame();
            Assert.IsTrue(orchestrator.Snapshot().IsExecuted(3));

            orchestrator.OnConsentChanged(RoAbi.ConsentStateGranted);

            Assert.IsTrue(orchestrator.Snapshot().IsExecuted(3), "executed_mask 不受门闩回升影响");
        }

        [Test]
        public void LoginChanged_IsForwardedToCore()
        {
            InstallPlan(0);

            // 同上：`Install` 已经求值过一次 → 比增量。
            int before = bridge.EvaluateCallCount;

            orchestrator.OnLoginChanged(RoAbi.LoginStateLoggedIn);

            Assert.AreEqual(before + 1, bridge.EvaluateCallCount, "登录态变化必须恰好触发一次求值");
            Assert.AreEqual(RoAbi.LoginStateLoggedIn, bridge.LastLoginState);
        }

        [Test]
        public void AdapterThrows_IsIsolated()
        {
            var adapter = new FakeAdapter
            {
                SdkId = 3,
                ThrowOnInit = new System.InvalidOperationException("boom"),
            };
            factory.Adapters.Add(adapter);
            bridge.Entries.Add(new RoPlanEntry(3, 0, RoAbi.TriggerFirstFrame, 0, 0, 0));
            InstallPlan(1);

            bridge.NextActions.Add(new RoAction(RoAbi.ActionInitSdk, 3, RoAbi.ReasonTriggerFirstFrame));

            // 关键：**不抛**。
            Assert.DoesNotThrow(() => orchestrator.OnFirstFrame());
            Assert.AreEqual(1, adapter.InitCount);
        }

        [Test]
        public void AdapterNotFound_DoesNotCrash()
        {
            bridge.Entries.Add(new RoPlanEntry(3, 0, RoAbi.TriggerFirstFrame, 0, 0, 0));
            InstallPlan(1);

            bridge.NextActions.Add(new RoAction(RoAbi.ActionInitSdk, 3, RoAbi.ReasonTriggerFirstFrame));

            Assert.DoesNotThrow(() => orchestrator.OnFirstFrame());
        }

        [Test]
        public void MainThreadAdapter_IsDispatchedToMainThread()
        {
            var adapter = new FakeAdapter { SdkId = 3, RequiresMainThreadFlag = true };
            factory.Adapters.Add(adapter);
            bridge.Entries.Add(new RoPlanEntry(3, 0, RoAbi.TriggerFirstFrame, 0, 0, 0));
            InstallPlan(1);

            bridge.NextActions.Add(new RoAction(RoAbi.ActionInitSdk, 3, RoAbi.ReasonTriggerFirstFrame));

            orchestrator.OnFirstFrame();

            Assert.AreEqual(1, dispatcher.PostCount, "主线程适配器必须经由调度器");
            Assert.AreEqual(1, adapter.InitCount);
        }

        [Test]
        public void ManualTrigger_IsForwarded()
        {
            InstallPlan(0);

            orchestrator.OnManual();

            Assert.AreEqual(RoAbi.EventManual, bridge.LastEventId);
            Assert.AreNotEqual(0, bridge.LastTriggeredMask & RoAbi.TriggerBit(RoAbi.TriggerManual));
        }

        [Test]
        public void Dispose_DestroysSession()
        {
            InstallPlan(0);

            orchestrator.Dispose();

            Assert.IsTrue(bridge.SessionDestroyed);
        }
    }
}
