// =============================================================================
// RO Unity 绑定 —— 空闲观察器单测
//
// 覆盖 `idle` 闩锁的两个关键性质：
//   * 一个空闲周期 **只触发一次**；
//   * 玩家重新操作后，下一次空闲 **会再次** 触发。
// =============================================================================

using NUnit.Framework;
using RoUnity.Core;

namespace RoUnity.Tests
{
    /// <summary>
    /// <see cref="RoIdleWatcher"/> 的行为测试。
    /// </summary>
    [TestFixture]
    public sealed class RoIdleWatcherTests
    {
        [Test]
        public void BeforeThreshold_DoesNotFire()
        {
            var clock = new FakeClock();
            var watcher = new RoIdleWatcher(clock, 1000);

            clock.Advance(999);

            Assert.IsFalse(watcher.TryFire());
        }

        [Test]
        public void AfterThreshold_FiresOnce()
        {
            var clock = new FakeClock();
            var watcher = new RoIdleWatcher(clock, 1000);

            clock.Advance(1000);

            Assert.IsTrue(watcher.TryFire(), "达到阈值必须触发一次");
            Assert.IsFalse(watcher.TryFire(), "同一个空闲周期不得重复触发");
            Assert.IsFalse(watcher.TryFire(), "同一个空闲周期不得重复触发");
        }

        [Test]
        public void Activity_ResetsAndAllowsFiringAgain()
        {
            var clock = new FakeClock();
            var watcher = new RoIdleWatcher(clock, 1000);

            clock.Advance(1000);
            Assert.IsTrue(watcher.TryFire());

            watcher.NotifyUserActivity();
            clock.Advance(999);
            Assert.IsFalse(watcher.TryFire(), "活动后必须重新计时");

            clock.Advance(1);
            Assert.IsTrue(watcher.TryFire(), "新的空闲周期必须能再次触发");
        }

        [Test]
        public void NonPositiveThreshold_IsRejected()
        {
            var clock = new FakeClock();
            Assert.Throws<System.ArgumentOutOfRangeException>(
                () => new RoIdleWatcher(clock, 0));
        }
    }
}
