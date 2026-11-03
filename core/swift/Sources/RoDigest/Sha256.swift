/// 纯 Swift 的 SHA-256（**零第三方依赖**）。
///
/// 为什么自己实现：`plan.bin` 的静态段必须用 sha256 校验（`spec/plan-layout.md` §2.1 规则 2），
/// 而本仓要求 **SwiftPM 离线可解析**——不能依赖 CryptoKit（仅 Apple 平台），
/// 也不能依赖 swift-crypto（第三方）。
///
/// 参考：FIPS 180-4。测试向量见 `Tests/RoDigestTests/Sha256Tests.swift`
///（`""` / `"abc"` / 跨块长度的标准向量）。
///
/// ## 为什么单独成一个 target
///
/// SHA-256 有 **三个**使用方：`RoCoreHost`（plan.bin 静态段校验）、
/// `RoGovern`（崩溃堆栈摘要）、`RoTelemetryKit`（`event_id`，遥测规范 §5.1）。
///
/// 它**不能**放进 `RoCoreKit`：`RoCoreKit` 的机械约束是 **零 I/O / 零线程 / 零时钟 / 零分配**
/// （`Tests/RoCoreTests/CorePurityScanTests.swift` 逐符号扫描），
/// 而 SHA-256 必然要分配数组。放进 `RoCoreHost` 也不行：
/// `RoCoreHost` 依赖 `RoTelemetryKit`，而 `RoTelemetryKit` 需要 SHA-256 —— 那样会成环。
///
/// 所以它住在自己的 `RoDigest` target 里：三个使用方都依赖它，
/// **全仓仍然只有这一份 SHA-256 实现**。
/// 口径不一致比重复代码更危险 —— 同一件事只写一次。
public enum Sha256 {

    private static let k: [UInt32] = [
        0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
        0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
        0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
        0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
        0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
        0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
        0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
        0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
    ]

    /// 计算 sha256，返回 32 字节。
    public static func hash(_ message: [UInt8]) -> [UInt8] {
        var h: [UInt32] = [
            0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a,
            0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19,
        ]

        // 填充：0x80 + 若干 0x00，使长度 ≡ 56 (mod 64)，再追加 64 位大端比特长度。
        var padded = message
        let bitLength = UInt64(message.count) &* 8
        padded.append(0x80)
        while padded.count % 64 != 56 {
            padded.append(0x00)
        }
        for shift in stride(from: 56, through: 0, by: -8) {
            padded.append(UInt8(truncatingIfNeeded: bitLength >> UInt64(shift)))
        }

        var w = [UInt32](repeating: 0, count: 64)
        var offset = 0
        while offset < padded.count {
            for i in 0..<16 {
                let j = offset + i * 4
                w[i] = (UInt32(padded[j]) << 24)
                    | (UInt32(padded[j + 1]) << 16)
                    | (UInt32(padded[j + 2]) << 8)
                    | UInt32(padded[j + 3])
            }
            for i in 16..<64 {
                let s0 = rotr(w[i - 15], 7) ^ rotr(w[i - 15], 18) ^ (w[i - 15] >> 3)
                let s1 = rotr(w[i - 2], 17) ^ rotr(w[i - 2], 19) ^ (w[i - 2] >> 10)
                w[i] = w[i - 16] &+ s0 &+ w[i - 7] &+ s1
            }

            var a = h[0]
            var b = h[1]
            var c = h[2]
            var d = h[3]
            var e = h[4]
            var f = h[5]
            var g = h[6]
            var hh = h[7]

            for i in 0..<64 {
                let s1 = rotr(e, 6) ^ rotr(e, 11) ^ rotr(e, 25)
                let ch = (e & f) ^ (~e & g)
                let temp1 = hh &+ s1 &+ ch &+ k[i] &+ w[i]
                let s0 = rotr(a, 2) ^ rotr(a, 13) ^ rotr(a, 22)
                let maj = (a & b) ^ (a & c) ^ (b & c)
                let temp2 = s0 &+ maj

                hh = g
                g = f
                f = e
                e = d &+ temp1
                d = c
                c = b
                b = a
                a = temp1 &+ temp2
            }

            h[0] = h[0] &+ a
            h[1] = h[1] &+ b
            h[2] = h[2] &+ c
            h[3] = h[3] &+ d
            h[4] = h[4] &+ e
            h[5] = h[5] &+ f
            h[6] = h[6] &+ g
            h[7] = h[7] &+ hh

            offset += 64
        }

        var digest = [UInt8]()
        digest.reserveCapacity(32)
        for value in h {
            digest.append(UInt8(truncatingIfNeeded: value >> 24))
            digest.append(UInt8(truncatingIfNeeded: value >> 16))
            digest.append(UInt8(truncatingIfNeeded: value >> 8))
            digest.append(UInt8(truncatingIfNeeded: value))
        }
        return digest
    }

    /// 计算 sha256，返回小写十六进制字符串（64 字符）。
    public static func hexDigest(_ message: [UInt8]) -> String {
        let digits: [Character] = Array("0123456789abcdef")
        var chars = [Character]()
        chars.reserveCapacity(64)
        for byte in hash(message) {
            chars.append(digits[Int(byte >> 4)])
            chars.append(digits[Int(byte & 0x0F)])
        }
        return String(chars)
    }

    /// 右循环移位。`amount` 恒为 1...31，**不会**触发 Swift 的移位越界 trap。
    @inline(__always)
    private static func rotr(_ value: UInt32, _ amount: UInt32) -> UInt32 {
        (value >> amount) | (value << (32 - amount))
    }
}
