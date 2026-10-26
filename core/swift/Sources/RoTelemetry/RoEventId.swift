/// 确定性幂等键（`spec/telemetry-spec.md` §5 的 **L2 协议层**）。
///
/// ```
/// event_id = hash(session_id ∥ sdk_id ∥ event_type ∥ seq)
/// ```
///
/// > ⚠️ **禁止随机 UUID**：重试会生成新 ID，去重就失效了（spec §5）。
/// > 同一个事件无论重试多少次，`event_id` 必须 **完全相同**。
///
/// 算法：**FNV-1a 64 位**，输入是四个 **长度前缀化** 的分量。
/// 长度前缀是必须的——否则 `"ab" + "c"` 与 `"a" + "bc"` 会撞成同一个哈希。
///
/// > 规范只要求「确定性 + 可重放」，没有指定具体算法；FNV-1a 选它是因为
/// > 它无依赖、无状态、跨端易复算，且与 Kotlin 端可以逐字节对齐。
public enum RoEventId {

    /// 「本事件不属于任何 SDK」的哨兵值（真实 `sdk_id` ∈ [0,31]，不会撞）。
    public static let noSdkId: UInt32 = 0xFFFF_FFFF

    private static let fnvOffsetBasis: UInt64 = 0xcbf2_9ce4_8422_2325
    private static let fnvPrime: UInt64 = 0x0000_0100_0000_01b3
    private static let hexDigits: [Character] = Array("0123456789abcdef")

    /// 计算 `event_id`（16 位小写十六进制）。
    public static func make(
        sessionId: String,
        sdkId: UInt32,
        eventType: RoTelemetryEventType,
        seq: UInt32
    ) -> String {
        var hash = fnvOffsetBasis

        let sessionBytes = Array(sessionId.utf8)
        feed(&hash, bytes: sessionBytes)
        feed(&hash, value: UInt32(sessionBytes.count))
        feed(&hash, value: sdkId)
        let typeBytes = Array(eventType.rawValue.utf8)
        feed(&hash, bytes: typeBytes)
        feed(&hash, value: UInt32(typeBytes.count))
        feed(&hash, value: seq)

        return hex(hash)
    }

    // MARK: - 内部

    private static func feed(_ hash: inout UInt64, bytes: [UInt8]) {
        for byte in bytes {
            hash ^= UInt64(byte)
            hash = hash &* fnvPrime
        }
    }

    private static func feed(_ hash: inout UInt64, value: UInt32) {
        var v = value
        for _ in 0..<4 {
            hash ^= UInt64(v & 0xFF)
            hash = hash &* fnvPrime
            v >>= 8
        }
    }

    private static func hex(_ value: UInt64) -> String {
        var chars = [Character](repeating: "0", count: 16)
        var v = value
        var index = 15
        while index >= 0 {
            let nibble = Int(v & 0xF)
            chars[index] = hexDigits[nibble]
            v >>= 4
            index -= 1
        }
        return String(chars)
    }
}
