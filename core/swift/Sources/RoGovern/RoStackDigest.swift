import Foundation
import RoCoreHost
import RoDigest

/// **堆栈摘要**（sha256 → 十六进制，截断到 64 个字符）。
///
/// 对应遥测字段 `stack_digest`（`string(64)`，**仅摘要，不含原始堆栈**）。
///
/// 没有堆栈时返回 `nil`——**空串会污染服务端的语义**
/// （与「没值的可选字段完全不存在」是同一条规矩）。
public enum RoStackDigest {

    /// 摘要的最大长度（与遥测字段 `stack_digest` 的 `string(64)` 对齐）。
    public static let maxLength = 64

    /// 计算摘要；`rawStack` 为空时返回 `nil`。
    ///
    /// > SHA-256 复用 `RoDigest` 的 **纯 Swift** 实现（`RoDigest/Sha256.swift`）——
    /// > 本仓要求 **零第三方依赖**，不能用 CryptoKit / swift-crypto。
    public static func of(_ rawStack: String?) -> String? {
        guard let rawStack = rawStack, !rawStack.isEmpty else { return nil }
        let digest = Sha256.hexDigest(Array(rawStack.utf8))
        guard digest.count > maxLength else { return digest }
        return String(digest.prefix(maxLength))
    }
}
