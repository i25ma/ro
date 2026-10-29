import Foundation
import XCTest
import RoTelemetry

/// **线格式冻结向量的断言**（`spec/telemetry-spec.md` §6.5）。
///
/// ## 为什么必须有这一组断言
///
/// 规范此前只描述「报什么」，**从未规定「怎么排版」**。于是两端各写各的：
/// iOS 发 `{"events":[{"event_id",…,"fields":{…}}]}`，
/// Android 发 `{"event_type",…,"severity":…,"payload":{…}}` ——
/// **互不相同**，而且**都不是服务端要的那种**（服务端要**平铺**）。
/// 结果：**服务端一条都收不了** —— 嵌套键不在可接受键集合里被丢弃，
/// 顶层的 `session_id` / `t_mono` / `t_wall` 又不在，按必填校验整批拒收。
///
/// 之所以长期没人发现：§3 的字段字典对账只查**字段名集合**，
/// 从不查**键在哪一层**。**集合闭合 ≠ 形状闭合。**
///
/// 这一组断言就是那根缺失的钉子：Kotlin 端、iOS 端、服务端
/// **各自读同一份冻结向量**（`golden/telemetry/wire_format_vectors.txt`）。
///
/// 向量文件由 `scripts/lib/wire_format.py` 从规范 §6.5 生成并核对。
final class WireFormatVectorTests: XCTestCase {

    /// 线格式冻结向量文件的位置（由 `#filePath` 定位，**不依赖工作目录**）。
    private var vectorsFile: URL {
        URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()   // RoTelemetryTests
            .deletingLastPathComponent()   // Tests
            .deletingLastPathComponent()   // swift
            .deletingLastPathComponent()   // core
            .appendingPathComponent("golden")
            .appendingPathComponent("telemetry")
            .appendingPathComponent("wire_format_vectors.txt")
    }

    /// 一条向量。
    private struct Vector {
        let id: String
        let eventType: String
        let payload: [String: Any]
        let expected: [String: Any]
    }

    /// 读线格式冻结向量文件（**JSONL**：每行一个 JSON 对象）。
    ///
    /// ⚠️ **未知形态不放过**：行不是合法 JSON / 缺字段，一律 `XCTFail` 并说明是哪一行 ——
    /// 绝不静默跳过。一个会静默放过新写法的解析器，和没有解析器一样危险。
    private func loadVectors() throws -> [Vector] {
        let url = vectorsFile
        guard FileManager.default.fileExists(atPath: url.path) else {
            XCTFail("找不到线格式冻结向量文件：\(url.path)")
            return []
        }
        let text = try String(contentsOf: url, encoding: .utf8)
        var vectors: [Vector] = []
        for (index, raw) in text.split(separator: "\n", omittingEmptySubsequences: false).enumerated() {
            let line = raw.trimmingCharacters(in: .whitespaces)
            if line.isEmpty || line.hasPrefix("#") { continue }
            guard let data = line.data(using: .utf8),
                  let root = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else {
                XCTFail("线格式冻结向量第 \(index + 1) 行不是合法 JSON 对象：\(line)")
                continue
            }
            guard let id = root["id"] as? String else {
                XCTFail("线格式冻结向量第 \(index + 1) 行缺 id")
                continue
            }
            guard let input = root["input"] as? [String: Any],
                  let eventType = input["event_type"] as? String,
                  let payload = input["payload"] as? [String: Any] else {
                XCTFail("线格式冻结向量第 \(index + 1) 行的 input 不完整")
                continue
            }
            guard let expected = root["expected"] as? [String: Any] else {
                XCTFail("线格式冻结向量第 \(index + 1) 行缺 expected")
                continue
            }
            vectors.append(Vector(id: id, eventType: eventType, payload: payload, expected: expected))
        }
        return vectors
    }

    /// 从线格式名的负载构造 `RoTelemetryPayload`。
    private func makePayload(_ fields: [String: Any]) -> RoTelemetryPayload {
        var payload = RoTelemetryPayload()
        for (key, value) in fields {
            guard let field = RoTelemetryField(rawValue: key) else { continue }
            if let s = value as? String {
                payload.set(field, .string(s))
            } else if let b = value as? Bool {
                payload.set(field, .bool(b))
            } else if let n = value as? NSNumber {
                payload.set(field, .uint(n.uint64Value))
            }
        }
        return payload
    }

    /// 构造一条记录（`event_id` 按 §5.1 的算法算，`seq` 从负载里取）。
    private func makeEnvelope(_ vector: Vector) throws -> RoTelemetryEnvelope {
        guard let type = RoTelemetryEventType(rawValue: vector.eventType) else {
            throw NSError(domain: "WireFormatVectorTests", code: 1, userInfo: [
                NSLocalizedDescriptionKey: "向量 \(vector.id) 的事件类型不在封闭目录里：\(vector.eventType)"
            ])
        }
        let sessionId = vector.payload["session_id"] as? String ?? ""
        let seq = (vector.payload["seq"] as? NSNumber)?.uint32Value ?? 0
        let sdkId = (vector.payload["sdk_id"] as? NSNumber)?.uint32Value ?? RoEventId.noSdkId
        let eventId = RoEventId.make(
            sessionId: sessionId,
            sdkId: sdkId,
            eventType: type,
            seq: seq
        )
        let record = RoTelemetryRecord(
            eventId: eventId,
            sessionId: sessionId,
            seq: seq,
            eventType: type.rawValue,
            tier: type.tier.rawValue,
            fields: makePayload(vector.payload).fields
        )
        return RoTelemetryEnvelope(eventId: eventId, record: record)
    }

    /// 冻结向量的每一条都与本实现一致（规范 §6.5）。
    func testEveryVectorMatches() throws {
        let vectors = try loadVectors()
        XCTAssertFalse(vectors.isEmpty, "线格式冻结向量文件里没有任何用例")
        for vector in vectors {
            let envelope = try makeEnvelope(vector)
            let actual = RoWireFormat.eventObject(envelope)

            // ① 键集合必须完全相同。
            let missing = Set(vector.expected.keys).subtracting(actual.keys)
            let extra = Set(actual.keys).subtracting(vector.expected.keys)
            XCTAssertTrue(
                missing.isEmpty,
                "向量 \(vector.id) 的编码少了键：\(missing.sorted().joined(separator: ", "))"
            )
            XCTAssertTrue(
                extra.isEmpty,
                "向量 \(vector.id) 的编码多了键：\(extra.sorted().joined(separator: ", "))"
            )
            // ② 每个键的值必须相同。
            for key in vector.expected.keys.sorted() {
                assertValueEqual(
                    vector.expected[key],
                    actual[key],
                    "向量 \(vector.id) 的键 \(key)"
                )
            }
        }
    }

    /// 线格式是平铺的：顶层不得出现嵌套信封键，值也不得是嵌套结构。
    func testTopLevelIsFlat() throws {
        let vectors = try loadVectors()
        for vector in vectors {
            let envelope = try makeEnvelope(vector)
            let actual = RoWireFormat.eventObject(envelope)
            for nested in ["payload", "fields", "data", "body"] {
                XCTAssertNil(
                    actual[nested],
                    "向量 \(vector.id) 的顶层出现了嵌套信封键 \(nested)（服务端读不到里面的字段）"
                )
            }
            for (key, value) in actual {
                XCTAssertFalse(
                    value is [String: Any] || value is [Any],
                    "向量 \(vector.id) 的键 \(key) 的值是嵌套结构（线格式只允许标量）"
                )
            }
        }
    }

    /// 每条事件都带 `spec_version`，且它等于规范版本号。
    func testEveryEventCarriesSpecVersion() throws {
        let vectors = try loadVectors()
        for vector in vectors {
            let envelope = try makeEnvelope(vector)
            let actual = RoWireFormat.eventObject(envelope)
            XCTAssertEqual(
                vector.expected["spec_version"] as? String,
                actual["spec_version"] as? String,
                "向量 \(vector.id) 的 spec_version 与冻结值不一致"
            )
            XCTAssertEqual(
                RoTelemetrySpec.version,
                actual["spec_version"] as? String,
                "向量 \(vector.id) 的 spec_version 与端上常量不一致"
            )
        }
    }

    /// 比对两个值（字符串按字符串比，其余按数值比）。
    private func assertValueEqual(_ expected: Any?, _ actual: Any?, _ label: String) {
        if let e = expected as? String, let a = actual as? String {
            XCTAssertEqual(e, a, label)
            return
        }
        if let e = expected as? NSNumber, let a = actual as? NSNumber {
            XCTAssertEqual(e.doubleValue, a.doubleValue, label)
            return
        }
        XCTAssertEqual(
            String(describing: expected),
            String(describing: actual),
            label
        )
    }
}
