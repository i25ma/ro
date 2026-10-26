import Foundation

/// 最小 JSON 解析器（**零第三方依赖**）。
///
/// > 为什么自己写：SwiftPM 必须 **零外部依赖**、离线可解析；
/// > 而 `vectors.json` 的结构是完全已知的（`golden/core/README.md`），
/// > 不需要通用 JSON 库的全部能力。
///
/// 数字保留 **原始字面量**（字符串），这样 `uint64` 的掩码可以 **精确** 解析，
/// 不会经过 `Double` 而丢精度。
public enum RoJSONValue {
    case null
    case bool(Bool)
    /// 数字的原始字面量（用 `UInt64(...)` / `Int64(...)` 精确取值）。
    case number(String)
    case string(String)
    case array([RoJSONValue])
    case object([String: RoJSONValue])
}

extension RoJSONValue {

    /// 对象成员（不是对象时返回 `nil`）。
    public subscript(key: String) -> RoJSONValue? {
        if case .object(let dictionary) = self {
            return dictionary[key]
        }
        return nil
    }

    /// 数组元素（不是数组时返回 `nil`）。
    public var arrayValue: [RoJSONValue]? {
        if case .array(let items) = self { return items }
        return nil
    }

    /// 字符串值。
    public var stringValue: String? {
        if case .string(let text) = self { return text }
        return nil
    }

    /// 无符号整数（**精确**解析，不经过 Double）。
    public var uintValue: UInt64? {
        if case .number(let literal) = self { return UInt64(literal) }
        return nil
    }

    /// 有符号整数（**精确**解析）。
    public var intValue: Int64? {
        if case .number(let literal) = self { return Int64(literal) }
        return nil
    }

    /// 布尔值。
    public var boolValue: Bool? {
        if case .bool(let value) = self { return value }
        return nil
    }
}

/// JSON 解析错误。
public struct RoJSONError: Error, CustomStringConvertible {
    public let message: String
    public let offset: Int

    public init(message: String, offset: Int) {
        self.message = message
        self.offset = offset
    }

    public var description: String { "\(message)（偏移 \(offset)）" }
}

/// 递归下降 JSON 解析器。
public struct RoJSONParser {

    private let bytes: [UInt8]
    private var index: Int = 0

    private init(bytes: [UInt8]) {
        self.bytes = bytes
    }

    /// 解析一个 JSON 值。
    public static func parse(_ text: String) throws -> RoJSONValue {
        var parser = RoJSONParser(bytes: Array(text.utf8))
        parser.skipWhitespace()
        let value = try parser.parseValue()
        parser.skipWhitespace()
        guard parser.index == parser.bytes.count else {
            throw RoJSONError(message: "JSON 结尾有多余内容", offset: parser.index)
        }
        return value
    }

    /// 解析一个 JSON 数组（向量文件就是一个数组）。
    public static func parseArray(_ text: String) throws -> [RoJSONValue] {
        let value = try parse(text)
        guard let items = value.arrayValue else {
            throw RoJSONError(message: "期望 JSON 数组", offset: 0)
        }
        return items
    }

    // MARK: - 内部

    private mutating func skipWhitespace() {
        while index < bytes.count {
            let byte = bytes[index]
            if byte == 0x20 || byte == 0x09 || byte == 0x0A || byte == 0x0D {
                index += 1
            } else {
                break
            }
        }
    }

    private mutating func parseValue() throws -> RoJSONValue {
        guard index < bytes.count else {
            throw RoJSONError(message: "JSON 意外结束", offset: index)
        }
        switch bytes[index] {
        case UInt8(ascii: "{"): return try parseObject()
        case UInt8(ascii: "["): return try parseArray()
        case UInt8(ascii: "\""): return .string(try parseString())
        case UInt8(ascii: "t"):
            try expect("true")
            return .bool(true)
        case UInt8(ascii: "f"):
            try expect("false")
            return .bool(false)
        case UInt8(ascii: "n"):
            try expect("null")
            return .null
        default:
            return .number(try parseNumber())
        }
    }

    private mutating func parseObject() throws -> RoJSONValue {
        try expect("{")
        var result: [String: RoJSONValue] = [:]
        skipWhitespace()
        if peek() == UInt8(ascii: "}") {
            index += 1
            return .object(result)
        }
        while true {
            skipWhitespace()
            let key = try parseString()
            skipWhitespace()
            try expect(":")
            skipWhitespace()
            let value = try parseValue()
            result[key] = value
            skipWhitespace()
            let byte = peek()
            if byte == UInt8(ascii: ",") {
                index += 1
                continue
            }
            if byte == UInt8(ascii: "}") {
                index += 1
                return .object(result)
            }
            throw RoJSONError(message: "对象里期望 ',' 或 '}'", offset: index)
        }
    }

    private mutating func parseArray() throws -> RoJSONValue {
        try expect("[")
        var items: [RoJSONValue] = []
        skipWhitespace()
        if peek() == UInt8(ascii: "]") {
            index += 1
            return .array(items)
        }
        while true {
            skipWhitespace()
            items.append(try parseValue())
            skipWhitespace()
            let byte = peek()
            if byte == UInt8(ascii: ",") {
                index += 1
                continue
            }
            if byte == UInt8(ascii: "]") {
                index += 1
                return .array(items)
            }
            throw RoJSONError(message: "数组里期望 ',' 或 ']'", offset: index)
        }
    }

    private mutating func parseString() throws -> String {
        try expect("\"")
        var out: [UInt8] = []
        while true {
            guard index < bytes.count else {
                throw RoJSONError(message: "字符串没有闭合", offset: index)
            }
            let byte = bytes[index]
            if byte == UInt8(ascii: "\"") {
                index += 1
                break
            }
            if byte == UInt8(ascii: "\\") {
                index += 1
                guard index < bytes.count else {
                    throw RoJSONError(message: "转义序列没有结束", offset: index)
                }
                let escape = bytes[index]
                index += 1
                switch escape {
                case UInt8(ascii: "\""): out.append(0x22)
                case UInt8(ascii: "\\"): out.append(0x5C)
                case UInt8(ascii: "/"): out.append(0x2F)
                case UInt8(ascii: "b"): out.append(0x08)
                case UInt8(ascii: "f"): out.append(0x0C)
                case UInt8(ascii: "n"): out.append(0x0A)
                case UInt8(ascii: "r"): out.append(0x0D)
                case UInt8(ascii: "t"): out.append(0x09)
                case UInt8(ascii: "u"):
                    let unit = try parseHex4()
                    if unit >= 0xD800 && unit <= 0xDBFF {
                        // 高位代理 → 必须跟一个低位代理
                        guard index + 1 < bytes.count,
                              bytes[index] == UInt8(ascii: "\\"),
                              bytes[index + 1] == UInt8(ascii: "u") else {
                            throw RoJSONError(message: "高位代理后面没有低位代理", offset: index)
                        }
                        index += 2
                        let low = try parseHex4()
                        guard low >= 0xDC00 && low <= 0xDFFF else {
                            throw RoJSONError(message: "非法的低位代理", offset: index)
                        }
                        let codePoint = 0x10000 + ((UInt32(unit) - 0xD800) << 10) + (UInt32(low) - 0xDC00)
                        appendUTF8(codePoint, to: &out)
                    } else if unit >= 0xDC00 && unit <= 0xDFFF {
                        throw RoJSONError(message: "孤立的低位代理", offset: index)
                    } else {
                        appendUTF8(UInt32(unit), to: &out)
                    }
                default:
                    throw RoJSONError(message: "未知的转义字符", offset: index - 1)
                }
            } else {
                out.append(byte)
                index += 1
            }
        }
        // 非法 UTF-8 序列会被替换成 U+FFFD，而不是抛错——**永不崩溃**。
        return String(decoding: out, as: UTF8.self)
    }

    private mutating func parseHex4() throws -> UInt32 {
        guard index + 4 <= bytes.count else {
            throw RoJSONError(message: "\\u 转义不完整", offset: index)
        }
        var value: UInt32 = 0
        for _ in 0..<4 {
            let byte = bytes[index]
            let digit: UInt32
            switch byte {
            case UInt8(ascii: "0")...UInt8(ascii: "9"):
                digit = UInt32(byte - UInt8(ascii: "0"))
            case UInt8(ascii: "a")...UInt8(ascii: "f"):
                digit = UInt32(byte - UInt8(ascii: "a")) + 10
            case UInt8(ascii: "A")...UInt8(ascii: "F"):
                digit = UInt32(byte - UInt8(ascii: "A")) + 10
            default:
                throw RoJSONError(message: "非法的十六进制数字", offset: index)
            }
            value = (value << 4) | digit
            index += 1
        }
        return value
    }

    private mutating func appendUTF8(_ codePoint: UInt32, to out: inout [UInt8]) {
        if codePoint < 0x80 {
            out.append(UInt8(codePoint))
        } else if codePoint < 0x800 {
            out.append(UInt8(0xC0 | (codePoint >> 6)))
            out.append(UInt8(0x80 | (codePoint & 0x3F)))
        } else if codePoint < 0x10000 {
            out.append(UInt8(0xE0 | (codePoint >> 12)))
            out.append(UInt8(0x80 | ((codePoint >> 6) & 0x3F)))
            out.append(UInt8(0x80 | (codePoint & 0x3F)))
        } else {
            out.append(UInt8(0xF0 | (codePoint >> 18)))
            out.append(UInt8(0x80 | ((codePoint >> 12) & 0x3F)))
            out.append(UInt8(0x80 | ((codePoint >> 6) & 0x3F)))
            out.append(UInt8(0x80 | (codePoint & 0x3F)))
        }
    }

    private mutating func parseNumber() throws -> String {
        let start = index
        if peek() == UInt8(ascii: "-") { index += 1 }
        while index < bytes.count {
            let byte = bytes[index]
            let isDigit = byte >= UInt8(ascii: "0") && byte <= UInt8(ascii: "9")
            let isNumberish = isDigit
                || byte == UInt8(ascii: ".")
                || byte == UInt8(ascii: "e")
                || byte == UInt8(ascii: "E")
                || byte == UInt8(ascii: "+")
                || byte == UInt8(ascii: "-")
            if !isNumberish { break }
            index += 1
        }
        guard index > start else {
            throw RoJSONError(message: "期望一个数字", offset: start)
        }
        let literal = String(decoding: bytes[start..<index], as: UTF8.self)
        guard Double(literal) != nil else {
            throw RoJSONError(message: "非法的数字字面量", offset: start)
        }
        return literal
    }

    private func peek() -> UInt8 {
        index < bytes.count ? bytes[index] : 0
    }

    private mutating func expect(_ literal: String) throws {
        let expected = Array(literal.utf8)
        guard index + expected.count <= bytes.count else {
            throw RoJSONError(message: "期望 \(literal)", offset: index)
        }
        for (offset, byte) in expected.enumerated() where bytes[index + offset] != byte {
            throw RoJSONError(message: "期望 \(literal)", offset: index)
        }
        index += expected.count
    }
}
