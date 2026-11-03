import RoDigest

/// 确定性幂等键（`spec/telemetry-spec.md` §5.1 的 **L2 协议层**）。
///
/// ```
/// E        = u32be(len(S)) ‖ S ‖ i32be(sdk_id) ‖ u32be(len(T)) ‖ T ‖ u32be(seq)
/// event_id = lowercase_hex( SHA256(E)[0..16] )
/// ```
///
/// 其中 `S = UTF-8(session_id)`、`T = UTF-8(event_type)`。
///
/// > ⚠️ **禁止随机 UUID**：重试会生成新 ID，去重就失效了（spec §5.2）。
/// > 同一个事件无论重试多少次，`event_id` 必须 **完全相同**。
///
/// ## 为什么必须逐字节对齐（历史教训）
///
/// v1.1 的规范只规定了输入 **顺序**，**没规定字节编码**。于是三份实现各写各的：
/// 本文件当时用 **FNV-1a 64**（输出 16 个 hex），Kotlin 端用 `0x00` 分隔符 +
/// SHA-256 前 16 字节（32 个 hex），服务端兜底用第三种顺序。
/// 三份实现**各自自洽**、各自测试全绿，**却从不产生相同的 `event_id`** ——
/// 因为没有任何一条测试断言「两端对同一组输入给出同一个值」。
/// 当时本文件的注释声称「与 Kotlin 端可以逐字节对齐」，**那是错的**。
///
/// v1.2 把编码写进规范，并用**冻结向量**
/// （`golden/telemetry/event_id_vectors.txt`）把三端钉在同一组值上。
/// 本实现的向量断言在 `Tests/RoTelemetryTests/EventIdVectorTests.swift`。
///
/// ## 「无 SDK」的表示
///
/// 规范里 `sdk_id` 是**可缺省**的 `uint32`，编码时缺省写作 `i32be(-1)`
/// ——也就是四个字节 `0xFF 0xFF 0xFF 0xFF`。
/// 本 API 用 `UInt32` 承载它：[noSdkId] 的位模式 `0xFFFF_FFFF`
/// 与 `Int32(-1)` **是同一组字节**，所以两端的 `event_id` 逐字节相同。
public enum RoEventId {

    /// 「本事件不属于任何 SDK」的哨兵值（真实 `sdk_id` ∈ [0,31]，不会撞）。
    ///
    /// 位模式 `0xFFFF_FFFF` = `i32be(-1)` = 规范 §5.1 里「缺省」的字节。
    public static let noSdkId: UInt32 = 0xFFFF_FFFF

    private static let hexDigits: [Character] = Array("0123456789abcdef")

    /// 计算 `event_id`（32 个小写十六进制字符）。
    ///
    /// - Parameters:
    ///   - sessionId: 会话 ID（UTF-8 编码，长度前缀为 4 字节大端）。
    ///   - sdkId: SDK 编号；会话级事件用 [noSdkId]。
    ///   - eventType: 事件类型（取 `rawValue` 的 UTF-8 字节）。
    ///   - seq: 会话内序号（协议字段是 `uint32`）。
    public static func make(
        sessionId: String,
        sdkId: UInt32,
        eventType: RoTelemetryEventType,
        seq: UInt32
    ) -> String {
        let sessionBytes = Array(sessionId.utf8)
        let typeBytes = Array(eventType.rawValue.utf8)

        var bytes = [UInt8]()
        bytes.reserveCapacity(8 + sessionBytes.count + typeBytes.count)
        bytes += u32be(UInt32(sessionBytes.count))
        bytes += sessionBytes
        // 位模式不变：0xFFFF_FFFF 与 Int32(-1) 是同一组字节。
        bytes += i32be(Int32(bitPattern: sdkId))
        bytes += u32be(UInt32(typeBytes.count))
        bytes += typeBytes
        bytes += u32be(seq)

        let digest = Sha256.hash(bytes)
        return hex(digest[0..<16])
    }

    // MARK: - 内部

    /// 4 字节大端无符号整数。
    private static func u32be(_ value: UInt32) -> [UInt8] {
        [
            UInt8(truncatingIfNeeded: value >> 24),
            UInt8(truncatingIfNeeded: value >> 16),
            UInt8(truncatingIfNeeded: value >> 8),
            UInt8(truncatingIfNeeded: value),
        ]
    }

    /// 4 字节大端**有符号**整数（`-1` = 无 SDK）。
    private static func i32be(_ value: Int32) -> [UInt8] {
        [
            UInt8(truncatingIfNeeded: value >> 24),
            UInt8(truncatingIfNeeded: value >> 16),
            UInt8(truncatingIfNeeded: value >> 8),
            UInt8(truncatingIfNeeded: value),
        ]
    }

    /// 字节序列 → 小写十六进制字符串。
    private static func hex(_ bytes: ArraySlice<UInt8>) -> String {
        var chars = [Character]()
        chars.reserveCapacity(bytes.count * 2)
        for byte in bytes {
            chars.append(hexDigits[Int(byte >> 4)])
            chars.append(hexDigits[Int(byte & 0x0F)])
        }
        return String(chars)
    }
}
