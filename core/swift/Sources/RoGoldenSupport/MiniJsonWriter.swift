import Foundation

/// **极简 JSON 写入器**（零第三方依赖）。
///
/// ## 为什么它在这里
///
/// 解析侧在本模块（`MiniJson.swift` 的 `RoJSONParser`）→ **写入侧也放在本模块**：
/// 一个包里 **只写一份** JSON 读、一份 JSON 写。
/// （口径不一致比重复代码更危险 —— 同一件事只写一次。）
///
/// > 它原本住在 `RoGovern`（远程策略的线格式要用），2026-11-04 起 **提升**到本模块
/// > 供 `RoPlanSupport`（plan runner 的规范化输出）复用 —— 否则包里会有两份
/// > 「转义规则不一样」的 JSON 写入器。
/// > `RoGovern` 侧调用点 **一个字都没改**（类型名不变，且它本来就依赖本模块）。
///
/// ## 为什么需要「保持插入顺序」的写入器
///
/// - Swift 的 `Dictionary` **不保序**，直接序列化会让状态文件的字节 **不稳定**；
/// - Kotlin 端的 `MiniJson.write` 用 `LinkedHashMap` 保序，
///   两端写出来的文本因此 **逐字节一致**（便于跨端比对）。
///
/// ## 能力边界（刻意做小）
///
/// 只写 **对象 / 数组 / 字符串 / 整数 / 布尔**，输出是 **紧凑** 文本
/// （无空格、无换行）。
public enum RoMiniJsonWriter {

    /// 转义一个字符串（**不含**外层引号）。
    ///
    /// 转义规则与 Kotlin 端 `MiniJson.writeString` 一致：
    /// `"` / `\` / 换行 / 回车 / 制表符 / 退格 / 换页符，
    /// 以及所有 `< 0x20` 的控制字符（写成 `\uXXXX`）。
    /// 其余字符（含非 ASCII）**原样输出**（JSON 允许 UTF-8 原样）。
    public static func escape(_ value: String) -> String {
        var out = ""
        out.reserveCapacity(value.count)
        for scalar in value.unicodeScalars {
            // 按 **码位** 分派（不用字符串字面量匹配 `Unicode.Scalar`——
            // 那种写法在不同 Swift 版本上表现不一致，这里只依赖 `UInt32` 比较）。
            switch scalar.value {
            case 0x22: out += "\\\""
            case 0x5C: out += "\\\\"
            case 0x0A: out += "\\n"
            case 0x0D: out += "\\r"
            case 0x09: out += "\\t"
            case 0x08: out += "\\b"
            case 0x0C: out += "\\f"
            default:
                if scalar.value < 0x20 {
                    out += String(format: "\\u%04x", scalar.value)
                } else {
                    out.unicodeScalars.append(scalar)
                }
            }
        }
        return out
    }

    /// 写一个 JSON 字符串字面量（含外层引号）。
    public static func string(_ value: String) -> String {
        "\"" + escape(value) + "\""
    }

    /// 把若干个 **已经序列化好的** 成员拼成一个 JSON 对象。
    ///
    /// - Parameter members: 形如 `"key":value` 的片段，**保持传入顺序**。
    public static func object(_ members: [String]) -> String {
        "{" + members.joined(separator: ",") + "}"
    }

    /// 把若干个 **已经序列化好的** 元素拼成一个 JSON 数组。
    public static func array(_ items: [String]) -> String {
        "[" + items.joined(separator: ",") + "]"
    }
}
