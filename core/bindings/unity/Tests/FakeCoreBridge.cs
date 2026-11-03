// =============================================================================
// RO Unity 绑定 —— 测试替身
//
// 这些替身让 **宿主执行层** 的逻辑（闩锁、掩码、门闩回升、派发）
// 可以在 **没有原生 Core** 的情况下被单测。
//
// ⚠️ 替身 **不** 复刻 Core 的调度算法——它只是「按预设吐出动作」。
//    这样测试断言的是 **宿主职责**，不是 Core 行为（Core 行为由 golden vectors 覆盖）。
// =============================================================================

using System.Collections.Generic;
using RoUnity.Core;

namespace RoUnity.Tests
{
    /// <summary>
    /// `IRoCoreBridge` 的测试替身。
    /// </summary>
    internal sealed class FakeCoreBridge : IRoCoreBridge
    {
        /// <summary>
        /// 下一次 `Evaluate` 要产出的动作。
        /// </summary>
        /// <remarks>
        /// ⚠️ **一次性**：<see cref="Evaluate"/> 消费掉它之后会清空它。
        ///
        /// 这不是随手定的——真实 Core 是 **幂等** 的（`core-abi.md` §5.1 第 b / b2 步：
        /// 已执行 / 已跳过的 SDK 不再产出任何动作）。若替身每次求值都**重放**同一串动作，
        /// 就与 Core 的语义相反，会把「宿主到底有没有清空掩码」这类断言**测成假的**：
        /// 宿主明明清空了，重新求值时 Core 却又吐了一次 skip → 掩码又被置回 → 断言永远红。
        ///
        /// （2026-10-30 第一次真跑 Unity 时，`ConsentGranted_ClearsSkippedMask`
        /// 就是被这一点测红的——不是实现的锅，是替身与它自己的文档矛盾。）
        /// </remarks>
        internal List<RoAction> NextActions = new List<RoAction>();

        /// <summary>条目表。</summary>
        internal List<RoPlanEntry> Entries = new List<RoPlanEntry>();

        /// <summary>是否接受这份计划。</summary>
        internal bool AcceptPlan = true;

        /// <summary>被调用 `Evaluate` 的次数。</summary>
        internal int EvaluateCallCount;

        /// <summary>最近一次 `Evaluate` 的入参快照。</summary>
        internal int LastEventId;
        internal int LastConsentState;
        internal int LastLoginState;
        internal ulong LastExecutedMask;
        internal ulong LastSkippedMask;
        internal int LastTriggeredMask;

        /// <summary>会话是否已被销毁。</summary>
        internal bool SessionDestroyed;

        /// <inheritdoc />
        public bool IsAvailable
        {
            get { return true; }
        }

        /// <inheritdoc />
        public bool TryCreateSession(byte[] planBytes, out long session, out string error)
        {
            if (!AcceptPlan)
            {
                session = 0L;
                error = "fake: rejected";
                return false;
            }

            session = 1L;
            error = null;
            return true;
        }

        /// <inheritdoc />
        public void DestroySession(long session)
        {
            SessionDestroyed = true;
        }

        /// <inheritdoc />
        public int Evaluate(
            long session,
            int eventId,
            long nowMs,
            int consentState,
            int loginState,
            ulong executedMask,
            ulong skippedMask,
            int triggeredMask,
            int[] outActions)
        {
            EvaluateCallCount++;
            LastEventId = eventId;
            LastConsentState = consentState;
            LastLoginState = loginState;
            LastExecutedMask = executedMask;
            LastSkippedMask = skippedMask;
            LastTriggeredMask = triggeredMask;

            int count = NextActions.Count;
            if (count > RoAbi.MaxEntries)
            {
                count = RoAbi.MaxEntries;
            }

            for (int i = 0; i < count; i++)
            {
                outActions[i * 3 + 0] = NextActions[i].Action;
                outActions[i * 3 + 1] = NextActions[i].SdkId;
                outActions[i * 3 + 2] = NextActions[i].Reason;
            }

            // 一次性消费（见字段说明）：真实 Core 不会在后续求值里重复产出同一动作。
            NextActions.Clear();

            return count;
        }

        /// <inheritdoc />
        public int GetEntryCount(long session)
        {
            return Entries.Count;
        }

        /// <inheritdoc />
        public int GetEntries(long session, int[] outEntries)
        {
            int count = Entries.Count;
            for (int i = 0; i < count; i++)
            {
                int baseIndex = i * RoAbi.EntryRecordInts;
                outEntries[baseIndex + 0] = Entries[i].SdkId;
                outEntries[baseIndex + 1] = Entries[i].AdapterId;
                outEntries[baseIndex + 2] = Entries[i].Trigger;
                outEntries[baseIndex + 3] = Entries[i].RequiresMask;
                outEntries[baseIndex + 4] = Entries[i].OnMainThread;
                outEntries[baseIndex + 5] = Entries[i].TimeoutMs;
            }

            return count;
        }

        /// <inheritdoc />
        public string GetPlanId(long session)
        {
            return "0123456789abcdef0123456789abcdef";
        }

        /// <inheritdoc />
        public int GetConsentMode(long session)
        {
            return RoAbi.ConsentModeAtt;
        }

        /// <inheritdoc />
        public int GetConsentTimeoutMs(long session)
        {
            return 800;
        }

        /// <inheritdoc />
        public int GetInitBudgetMs(long session)
        {
            return 350;
        }
    }

    /// <summary>
    /// `IRoAdapterFactory` 的测试替身（零反射）。
    /// </summary>
    internal sealed class FakeAdapterFactory : IRoAdapterFactory
    {
        /// <summary>已注册的适配器。</summary>
        internal readonly List<IRoAdapter> Adapters = new List<IRoAdapter>();

        /// <inheritdoc />
        public IRoAdapter Create(int sdkId, int adapterId)
        {
            for (int i = 0; i < Adapters.Count; i++)
            {
                if (Adapters[i].SdkId == sdkId)
                {
                    return Adapters[i];
                }
            }

            return null;
        }
    }

    /// <summary>
    /// `IRoAdapter` 的测试替身。
    /// </summary>
    internal sealed class FakeAdapter : IRoAdapter
    {
        /// <summary>被 init 了几次。</summary>
        internal int InitCount;

        /// <summary>init 时收到的超时预算。</summary>
        internal int LastTimeoutMs;

        /// <summary>主线程标记（用独立字段，避免与接口属性同名）。</summary>
        internal bool RequiresMainThreadFlag;

        /// <summary>init 要抛的异常（可空）。</summary>
        internal System.Exception ThrowOnInit;

        /// <inheritdoc />
        public int SdkId { get; set; }

        /// <inheritdoc />
        public int AdapterId { get; set; }

        /// <inheritdoc />
        public bool RequiresMainThread
        {
            get { return RequiresMainThreadFlag; }
        }

        /// <inheritdoc />
        public void Init(int timeoutMs)
        {
            InitCount++;
            LastTimeoutMs = timeoutMs;
            if (ThrowOnInit != null)
            {
                throw ThrowOnInit;
            }
        }
    }

    /// <summary>
    /// `IRoMainThreadDispatcher` 的测试替身：**同步执行**（测试里最直观）。
    /// </summary>
    internal sealed class ImmediateDispatcher : IRoMainThreadDispatcher
    {
        /// <summary>投递了几次。</summary>
        internal int PostCount;

        /// <inheritdoc />
        public bool IsMainThread
        {
            get { return true; }
        }

        /// <inheritdoc />
        public void Post(System.Action action)
        {
            PostCount++;
            if (action != null)
            {
                action();
            }
        }
    }

    /// <summary>
    /// `IRoClock` 的测试替身（可手动推进）。
    /// </summary>
    internal sealed class FakeClock : IRoClock
    {
        /// <summary>当前时刻（毫秒）。</summary>
        internal long NowMs;

        /// <inheritdoc />
        public long MonotonicMs
        {
            get { return NowMs; }
        }

        /// <summary>推进时钟。</summary>
        internal void Advance(long deltaMs)
        {
            NowMs += deltaMs;
        }
    }

    /// <summary>
    /// `IRoLogger` 的测试替身（把日志收进列表，便于断言）。
    /// </summary>
    internal sealed class CollectingLogger : IRoLogger
    {
        /// <summary>收到的全部日志行。</summary>
        internal readonly List<string> Lines = new List<string>();

        /// <inheritdoc />
        public void Info(string message)
        {
            Lines.Add("I " + message);
        }

        /// <inheritdoc />
        public void Warn(string message)
        {
            Lines.Add("W " + message);
        }

        /// <inheritdoc />
        public void Error(string message)
        {
            Lines.Add("E " + message);
        }
    }

    /// <summary>
    /// 构造一份 **头部合法** 的 `plan.bin`（只够过 `RoPlanHeader` 的检查）。
    /// </summary>
    internal static class FakePlan
    {
        /// <summary>静态段头长度（字节）。</summary>
        internal const int StaticHeaderSize = 40;

        /// <summary>
        /// 造一份头部合法的字节。
        /// </summary>
        /// <param name="entryCount">条目数（写进静态段头）。</param>
        internal static byte[] Build(int entryCount)
        {
            int staticLen = StaticHeaderSize + 44 * entryCount;
            byte[] bytes = new byte[RoAbi.PlanHeaderSize + staticLen];

            // magic "ROPL"
            bytes[0] = 0x52;
            bytes[1] = 0x4F;
            bytes[2] = 0x50;
            bytes[3] = 0x4C;

            // format_version = 1
            WriteU16(bytes, 4, RoAbi.PlanFormatVersion);

            // core_abi_version = 3
            WriteU16(bytes, 6, RoAbi.CoreAbiVersion);

            // static_offset = 96
            WriteU32(bytes, 12, RoAbi.PlanHeaderSize);

            // static_len
            WriteU32(bytes, 16, staticLen);

            // dynamic_offset = 96 + static_len
            WriteU32(bytes, 20, RoAbi.PlanHeaderSize + staticLen);

            // dynamic_len = 0
            WriteU32(bytes, 24, 0);

            return bytes;
        }

        /// <summary>写小端 u16。</summary>
        internal static void WriteU16(byte[] bytes, int offset, int value)
        {
            bytes[offset] = (byte)(value & 0xFF);
            bytes[offset + 1] = (byte)((value >> 8) & 0xFF);
        }

        /// <summary>写小端 u32。</summary>
        internal static void WriteU32(byte[] bytes, int offset, int value)
        {
            bytes[offset] = (byte)(value & 0xFF);
            bytes[offset + 1] = (byte)((value >> 8) & 0xFF);
            bytes[offset + 2] = (byte)((value >> 16) & 0xFF);
            bytes[offset + 3] = (byte)((value >> 24) & 0xFF);
        }
    }
}
