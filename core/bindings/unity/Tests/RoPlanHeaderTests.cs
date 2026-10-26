// =============================================================================
// RO Unity 绑定 —— `plan.bin` 头部解析单测
//
// 覆盖 `plan-layout.md` §2.1 的 fail-safe 规则：**任一不匹配 → 整个计划拒绝**。
// =============================================================================

using NUnit.Framework;
using RoUnity.Core;

namespace RoUnity.Tests
{
    /// <summary>
    /// <see cref="RoPlanHeader"/> 的行为测试。
    /// </summary>
    [TestFixture]
    public sealed class RoPlanHeaderTests
    {
        [Test]
        public void ValidHeader_IsAccepted()
        {
            byte[] bytes = FakePlan.Build(1);

            RoPlanHeader header;
            string error;
            Assert.IsTrue(RoPlanHeader.TryParse(bytes, out header, out error), error);
            Assert.AreEqual(RoAbi.PlanFormatVersion, header.FormatVersion);
            Assert.AreEqual(RoAbi.CoreAbiVersion, header.CoreAbiVersion);
            Assert.AreEqual(RoAbi.PlanHeaderSize, header.StaticOffset);
            Assert.AreEqual(32, header.PlanId.Length, "plan_id 应为 32 位十六进制文本");
            Assert.AreEqual(64, header.StaticHash.Length, "static_hash 应为 64 位十六进制文本");
        }

        [Test]
        public void TooShort_IsRejected()
        {
            RoPlanHeader header;
            string error;
            Assert.IsFalse(RoPlanHeader.TryParse(new byte[10], out header, out error));
            Assert.IsNotNull(error);
        }

        [Test]
        public void Null_IsRejected()
        {
            RoPlanHeader header;
            string error;
            Assert.IsFalse(RoPlanHeader.TryParse(null, out header, out error));
            Assert.IsNotNull(error);
        }

        [Test]
        public void BadMagic_IsRejected()
        {
            byte[] bytes = FakePlan.Build(0);
            bytes[1] = 0x00;

            RoPlanHeader header;
            string error;
            Assert.IsFalse(RoPlanHeader.TryParse(bytes, out header, out error));
            StringAssert.Contains("magic", error);
        }

        [Test]
        public void BadFormatVersion_IsRejected()
        {
            byte[] bytes = FakePlan.Build(0);
            FakePlan.WriteU16(bytes, 4, 2);

            RoPlanHeader header;
            string error;
            Assert.IsFalse(RoPlanHeader.TryParse(bytes, out header, out error));
            StringAssert.Contains("format_version", error);
        }

        [Test]
        public void BadCoreAbiVersion_IsRejected()
        {
            byte[] bytes = FakePlan.Build(0);
            FakePlan.WriteU16(bytes, 6, 2);

            RoPlanHeader header;
            string error;
            Assert.IsFalse(RoPlanHeader.TryParse(bytes, out header, out error));
            StringAssert.Contains("core_abi_version", error);
        }

        [Test]
        public void BadStaticOffset_IsRejected()
        {
            byte[] bytes = FakePlan.Build(0);
            FakePlan.WriteU32(bytes, 12, 64);

            RoPlanHeader header;
            string error;
            Assert.IsFalse(RoPlanHeader.TryParse(bytes, out header, out error));
            StringAssert.Contains("static_offset", error);
        }

        [Test]
        public void BadDynamicOffset_IsRejected()
        {
            byte[] bytes = FakePlan.Build(0);
            FakePlan.WriteU32(bytes, 20, 999);

            RoPlanHeader header;
            string error;
            Assert.IsFalse(RoPlanHeader.TryParse(bytes, out header, out error));
            StringAssert.Contains("dynamic_offset", error);
        }
    }
}
