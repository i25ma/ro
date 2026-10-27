import Foundation
import XCTest
import RoTelemetry

/// **`event_id` 冻结向量的断言**（`spec/telemetry-spec.md` §5.1）。
///
/// ## 为什么必须有这一组断言
///
/// v1.1 的规范只规定了输入 **顺序**，没规定 **字节编码**，于是三份实现各写各的：
/// iOS 端 FNV-1a 64、Android 端 `0x00` 分隔符 + SHA-256、服务端兜底第三种顺序。
/// 三份实现**各自自洽**、各自测试全绿，**却从不产生相同的 `event_id`**。
///
/// 原因很简单：**原来的测试只断言「确定性」和「互异性」** ——
/// 「同样的输入给同样的输出」「不同的输入给不同的输出」，
/// **从来没断言过「两端对同一组输入给出同一个值」**。
/// 各自自洽的测试，证不了跨端一致。
///
/// 这一组断言就是那根缺失的钉子：Kotlin 端、iOS 端、服务端兜底
/// **各自读同一份冻结向量**。任何一端改了算法，它这一侧立刻红。
///
/// 向量文件：`golden/telemetry/event_id_vectors.txt`
/// （由 `scripts/lib/event_id.py` 从规范 §5.1 生成并核对）。
final class EventIdVectorTests: XCTestCase {

    /// 冻结向量文件的位置（由 `#filePath` 定位，**不依赖工作目录**）。
    private var vectorsFile: URL {
        URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()   // RoTelemetryTests
            .deletingLastPathComponent()   // Tests
            .deletingLastPathComponent()   // swift
            .deletingLastPathComponent()   // core
            .appendingPathComponent("golden")
            .appendingPathComponent("telemetry")
            .appendingPathComponent("event_id_vectors.txt")
    }

    /// 一条向量。
    private struct Vector {
        let id: String
        let sessionId: String
        let sdkId: UInt32
        let eventType: RoTelemetryEventType
        let seq: UInt32
        let expected: String
    }

    /// 读冻结向量文件。
    ///
    /// ⚠️ **未知形态不放过**：列数不对 / 数字不合法 / `expected` 不是 32 位小写十六进制，
    /// 一律 `XCTFail` 并说明是哪一行 —— 绝不静默跳过。
    /// 一个会静默放过新写法的解析器，和没有解析器一样危险。
    private func loadVectors() throws -> [Vector] {
        let url = vectorsFile
        guard FileManager.default.fileExists(atPath: url.path) else {
            XCTFail("找不到冻结向量文件：\(url.path)")
            return []
        }
        let text = try String(contentsOf: url, encoding: .utf8)
        var vectors: [Vector] = []
        for (index, raw) in text.split(separator: "\n", omittingEmptySubsequences: false).enumerated() {
            let line = raw.trimmingCharacters(in: .whitespaces)
            if line.isEmpty || line.hasPrefix("#") { continue }
            // ⚠️ `omittingEmptySubsequences: false` 是必须的：
            //    空 `session_id`（向量 v17）会让默认的 split **丢掉那一列**。
            let cells = line.split(separator: "|", omittingEmptySubsequences: false)
                .map { $0.trimmingCharacters(in: .whitespaces) }
            guard cells.count == 6 else {
                XCTFail("冻结向量第 \(index + 1) 行不是 6 列（实得 \(cells.count)）：\(line)")
                continue
            }
            // 向量里的 `sdk_id` 列：`-1` = 「无 SDK」，其余是 0...31。
            // Swift 侧用等价的位模式 0xFFFF_FFFF 承载「无 SDK」。
            let sdkRaw = cells[2]
            let sdkId: UInt32
            if sdkRaw == "-1" {
                sdkId = RoEventId.noSdkId
            } else if let parsed = UInt32(sdkRaw) {
                sdkId = parsed
            } else {
                XCTFail("冻结向量第 \(index + 1) 行的 sdk_id 非法：\(sdkRaw)")
                continue
            }
            guard let seq = UInt32(cells[4]) else {
                XCTFail("冻结向量第 \(index + 1) 行的 seq 不是无符号整数：\(cells[4])")
                continue
            }
            guard let type = RoTelemetryEventType(rawValue: cells[3]) else {
                XCTFail("冻结向量第 \(index + 1) 行的 event_type 不在封闭目录里：\(cells[3])")
                continue
            }
            let expected = cells[5]
            guard expected.count == 32,
                  expected.allSatisfy({ $0.isHexDigit && ($0.isLowercase || $0.isNumber) }) else {
                XCTFail("冻结向量第 \(index + 1) 行的 expected 不是 32 个小写十六进制字符：\(expected)")
                continue
            }
            vectors.append(
                Vector(
                    id: cells[0],
                    sessionId: cells[1],
                    sdkId: sdkId,
                    eventType: type,
                    seq: seq,
                    expected: expected
                )
            )
        }
        return vectors
    }

    /// 冻结向量的每一行都与本实现一致（规范 §5.1）。
    func testEveryVectorMatches() throws {
        let vectors = try loadVectors()
        XCTAssertFalse(vectors.isEmpty, "冻结向量文件里没有任何用例")
        for vector in vectors {
            let actual = RoEventId.make(
                sessionId: vector.sessionId,
                sdkId: vector.sdkId,
                eventType: vector.eventType,
                seq: vector.seq
            )
            XCTAssertEqual(
                actual,
                vector.expected,
                "向量 \(vector.id) 的 event_id 不一致"
                    + "（session=\(vector.sessionId) sdk=\(vector.sdkId) type=\(vector.eventType.rawValue) seq=\(vector.seq)）"
            )
        }
    }

    /// 规范编码是自定界的：拼接歧义不会造成碰撞。
    func testEncodingIsSelfDelimiting() {
        // 分隔符式编码在 "ab"+"c" 与 "a"+"bc" 上会撞；长度前缀式编码不会。
        let a = RoEventId.make(sessionId: "ab", sdkId: 0, eventType: .sdkInitEnd, seq: 0)
        let b = RoEventId.make(sessionId: "a", sdkId: 0, eventType: .sdkInitEnd, seq: 0)
        XCTAssertNotEqual(a, b, "不同 session_id 必须得到不同的 event_id")
    }

    /// 「无 SDK」的哨兵值必须与 `i32be(-1)` 是同一组字节。
    func testNoSdkIdIsMinusOneInTwoComplement() {
        XCTAssertEqual(RoEventId.noSdkId, 0xFFFF_FFFF)
        XCTAssertEqual(Int32(bitPattern: RoEventId.noSdkId), -1)
    }

    /// 确定性：同样的输入永远得到同样的输出（重试必须复用同一个 `event_id`）。
    func testIsDeterministic() {
        let first = RoEventId.make(sessionId: "s", sdkId: 1, eventType: .sdkInitBegin, seq: 7)
        let second = RoEventId.make(sessionId: "s", sdkId: 1, eventType: .sdkInitBegin, seq: 7)
        XCTAssertEqual(first, second)
        XCTAssertNotEqual(
            first,
            RoEventId.make(sessionId: "s", sdkId: 2, eventType: .sdkInitBegin, seq: 7)
        )
        XCTAssertNotEqual(
            first,
            RoEventId.make(sessionId: "s", sdkId: 1, eventType: .sdkInitEnd, seq: 7)
        )
        XCTAssertNotEqual(
            first,
            RoEventId.make(sessionId: "s", sdkId: 1, eventType: .sdkInitBegin, seq: 8)
        )
    }
}
