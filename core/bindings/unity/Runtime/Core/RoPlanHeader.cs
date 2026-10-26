// =============================================================================
// RO Unity 绑定 —— `plan.bin` 头部解析（`plan-layout.md` §2）
//
// ## 它做什么
//
// 把 `plan.bin` 的 **96 字节头**读出来，给宿主提供：
//   * `plan_id`（进遥测 / 日志，排查「这个包用的是哪份计划」）；
//   * **快速失败**：magic / 版本 / 段偏移不对时立刻降级，不把明显坏掉的
//     字节丢给 native。
//
// ## 它 **不** 做什么（重要）
//
// ⚠️ **端上权威校验在 native 侧**（Kotlin `PlanLoader` / Swift `PlanLoader`），
//    包括静态段的 **sha256 比对** 与 entries 解码。
//    本类 **不实现 sha256**，也 **不** 解析 entries——
//    那样会变成「两份解码器」，一旦 spec 演进就会漂移。
//
//    因此本类是 **只读的诊断 + 快速失败**，**不是放行依据**：
//    本类通过 ≠ 计划合法；本类不通过 ⇒ native 一定也会拒绝（这几条都是
//    `plan-layout.md` §2.1 的硬性要求），所以在这里降级是安全的。
//
// 纯 C#，无 UnityEngine 依赖 ⇒ 可在没有 Unity 的机器上单测。
// =============================================================================

using System;

namespace RoUnity.Core
{
    /// <summary>
    /// `plan.bin` 的 96 字节头（`plan-layout.md` §2）。
    /// </summary>
    public struct RoPlanHeader
    {
        /// <summary>`plan.bin` 的固定魔数（ASCII `"ROPL"`）。</summary>
        public static readonly byte[] MagicBytes = new byte[] { 0x52, 0x4F, 0x50, 0x4C };

        /// <summary>固定魔数的 ASCII 文本。</summary>
        public const string MagicText = "ROPL";

        /// <summary>物理格式版本（当前支持 1）。</summary>
        public int FormatVersion;

        /// <summary>Core 逻辑契约版本（当前支持 3）。</summary>
        public int CoreAbiVersion;

        /// <summary>保留标志（恒为 0）。</summary>
        public int Flags;

        /// <summary>静态段偏移（恒为 96）。</summary>
        public int StaticOffset;

        /// <summary>静态段字节数。</summary>
        public int StaticLen;

        /// <summary>动态段偏移（恒为 `96 + static_len`）。</summary>
        public int DynamicOffset;

        /// <summary>动态段字节数（可为 0）。</summary>
        public int DynamicLen;

        /// <summary>`plan_id`（16 字节的十六进制文本，32 个字符）。</summary>
        public string PlanId;

        /// <summary>静态段的 sha256（32 字节的十六进制文本，64 个字符）。</summary>
        public string StaticHash;

        /// <summary>
        /// 解析头部。
        /// </summary>
        /// <param name="bytes">`plan.bin` 的完整字节。</param>
        /// <param name="header">解析结果。</param>
        /// <param name="error">失败原因（人类可读，仅用于日志）。</param>
        /// <returns>解析成功返回 <c>true</c>。</returns>
        /// <remarks>
        /// 校验口径与 `plan-layout.md` §2.1 的第 1 条一致：
        /// magic + `format_version` + `core_abi_version` 任一不匹配 ⇒ 整个计划拒绝。
        /// 另外附带两条 **结构性** 检查（`static_offset` 必须是 96；
        /// 两段必须正好把文件读完）——这两条在 native 侧同样是硬性要求。
        /// </remarks>
        public static bool TryParse(byte[] bytes, out RoPlanHeader header, out string error)
        {
            header = new RoPlanHeader();
            error = null;

            if (bytes == null)
            {
                error = "plan 字节为 null";
                return false;
            }

            if (bytes.Length < RoAbi.PlanHeaderSize)
            {
                error = "plan 太短: " + bytes.Length + " < " + RoAbi.PlanHeaderSize;
                return false;
            }

            if (!BytesEqual(bytes, 0, MagicBytes, MagicBytes.Length))
            {
                error = "magic 不匹配: 期望 " + MagicText;
                return false;
            }

            int formatVersion = ReadU16(bytes, 4);
            if (formatVersion != RoAbi.PlanFormatVersion)
            {
                error = "format_version 不支持: " + formatVersion + " != " + RoAbi.PlanFormatVersion;
                return false;
            }

            int coreAbiVersion = ReadU16(bytes, 6);
            if (coreAbiVersion != RoAbi.CoreAbiVersion)
            {
                error = "core_abi_version 不支持: " + coreAbiVersion + " != " + RoAbi.CoreAbiVersion;
                return false;
            }

            int flags = (int)ReadU32(bytes, 8);
            int staticOffset = (int)ReadU32(bytes, 12);
            int staticLen = (int)ReadU32(bytes, 16);
            int dynamicOffset = (int)ReadU32(bytes, 20);
            int dynamicLen = (int)ReadU32(bytes, 24);

            if (staticOffset != RoAbi.PlanHeaderSize)
            {
                error = "static_offset 必须是 " + RoAbi.PlanHeaderSize + "，实际 " + staticOffset;
                return false;
            }

            if (staticLen < 0 || dynamicLen < 0)
            {
                error = "段长度非法";
                return false;
            }

            long staticEnd = (long)staticOffset + staticLen;
            if (staticEnd > bytes.Length)
            {
                error = "静态段越界: " + staticEnd + " > " + bytes.Length;
                return false;
            }

            if (dynamicOffset != staticEnd)
            {
                error = "dynamic_offset 必须是 " + staticEnd + "，实际 " + dynamicOffset;
                return false;
            }

            long dynamicEnd = (long)dynamicOffset + dynamicLen;
            if (dynamicEnd > bytes.Length)
            {
                error = "动态段越界: " + dynamicEnd + " > " + bytes.Length;
                return false;
            }

            header.FormatVersion = formatVersion;
            header.CoreAbiVersion = coreAbiVersion;
            header.Flags = flags;
            header.StaticOffset = staticOffset;
            header.StaticLen = staticLen;
            header.DynamicOffset = dynamicOffset;
            header.DynamicLen = dynamicLen;
            header.PlanId = ReadHex(bytes, 28, 16);
            header.StaticHash = ReadHex(bytes, 44, 32);
            return true;
        }

        /// <summary>读一个小端 u16。</summary>
        private static int ReadU16(byte[] bytes, int offset)
        {
            return (bytes[offset] & 0xFF) | ((bytes[offset + 1] & 0xFF) << 8);
        }

        /// <summary>读一个小端 u32（返回 <c>uint</c>，避免符号位问题）。</summary>
        private static uint ReadU32(byte[] bytes, int offset)
        {
            return (uint)((bytes[offset] & 0xFF)
                | ((bytes[offset + 1] & 0xFF) << 8)
                | ((bytes[offset + 2] & 0xFF) << 16)
                | ((bytes[offset + 3] & 0xFF) << 24));
        }

        /// <summary>读一段字节的十六进制文本（小写）。</summary>
        private static string ReadHex(byte[] bytes, int offset, int length)
        {
            char[] buffer = new char[length * 2];
            for (int i = 0; i < length; i++)
            {
                int value = bytes[offset + i] & 0xFF;
                buffer[i * 2] = HexDigit(value >> 4);
                buffer[i * 2 + 1] = HexDigit(value & 0x0F);
            }

            return new string(buffer);
        }

        /// <summary>一个字节的十六进制字符（小写）。</summary>
        private static char HexDigit(int value)
        {
            return (char)(value < 10 ? ('0' + value) : ('a' + value - 10));
        }

        /// <summary>比较一段字节。</summary>
        private static bool BytesEqual(byte[] bytes, int offset, byte[] expected, int length)
        {
            if (bytes == null || expected == null)
            {
                return false;
            }

            if (offset < 0 || offset + length > bytes.Length)
            {
                return false;
            }

            for (int i = 0; i < length; i++)
            {
                if (bytes[offset + i] != expected[i])
                {
                    return false;
                }
            }

            return true;
        }
    }
}
