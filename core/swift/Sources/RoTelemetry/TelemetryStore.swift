import Foundation

/// outbox 里的一条待发送记录（`spec/telemetry-spec.md` §6.2）。
///
/// 记录携带 **原始的** `session_id` 与 `seq`——跨启动补报时必须原样带回，
/// 否则服务端的「seq 空洞」检测会把这次会话判成不完整（spec §4.3）。
public struct RoTelemetryRecord: Codable, Equatable, Sendable {

    /// 确定性幂等键（`RoEventId.make`）。
    public let eventId: String

    /// 事件所属会话。
    public let sessionId: String

    /// 会话内的全局序号。
    public let seq: UInt32

    /// 事件类型（`ro.<domain>.<name>`）。
    public let eventType: String

    /// 传输分级（0=P0 1=P1 2=P2）。
    public let tier: Int

    /// 事件字段（**键一定在 31 字段闭集内**）。
    public let fields: [String: RoTelemetryValue]

    public init(
        eventId: String,
        sessionId: String,
        seq: UInt32,
        eventType: String,
        tier: Int,
        fields: [String: RoTelemetryValue]
    ) {
        self.eventId = eventId
        self.sessionId = sessionId
        self.seq = seq
        self.eventType = eventType
        self.tier = tier
        self.fields = fields
    }
}

/// 字段值的持久化编码（带类型标签，保证 `bool` 不会被还原成字符串）。
extension RoTelemetryValue: Codable {

    private enum CodingKeys: String, CodingKey {
        case type
        case value
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        let type = try container.decode(String.self, forKey: .type)
        switch type {
        case "s":
            self = .string(try container.decode(String.self, forKey: .value))
        case "u":
            self = .uint(try container.decode(UInt64.self, forKey: .value))
        case "b":
            self = .bool(try container.decode(Bool.self, forKey: .value))
        default:
            throw DecodingError.dataCorruptedError(
                forKey: .type,
                in: container,
                debugDescription: "未知的遥测字段值类型: \(type)"
            )
        }
    }

    public func encode(to encoder: Encoder) throws {
        var container = encoder.container(keyedBy: CodingKeys.self)
        switch self {
        case .string(let value):
            try container.encode("s", forKey: .type)
            try container.encode(value, forKey: .value)
        case .uint(let value):
            try container.encode("u", forKey: .type)
            try container.encode(value, forKey: .value)
        case .bool(let value):
            try container.encode("b", forKey: .type)
            try container.encode(value, forKey: .value)
        }
    }
}

/// 持久化 outbox 的存储后端（`spec/telemetry-spec.md` §6.2）。
///
/// 协议本身只描述「追加 / 读全部 / 按 ack 删除」三件事，
/// 具体是文件还是内存由实现决定（测试用内存实现）。
public protocol RoTelemetryStore: AnyObject {

    /// 追加一条记录（**落盘**）。**同一个 `eventId` 重复追加是幂等的**——
    /// 重试 10 次也只会留下一条（spec §5.1：一条记录在发送确认前不得被覆盖）。
    func append(_ record: RoTelemetryRecord) throws

    /// 读出全部未确认的记录（**按写入顺序**）。
    func all() throws -> [RoTelemetryRecord]

    /// 删除已确认的记录（收到 ack 才清）。
    func remove(eventIds: [String]) throws

    /// 当前占用的字节数（用于环形缓冲的容量判断）。
    func totalBytes() throws -> Int
}

/// 文件版 outbox：**先落盘 → 满足条件才发 → 收到确认才清**。
///
/// 每次变更都整份重写（内容很小：环形缓冲建议 4KB），换取实现简单与字节可复现。
public final class FileRoTelemetryStore: RoTelemetryStore {

    /// 记录文件路径。
    public let url: URL

    private var records: [RoTelemetryRecord]
    private let encoder: JSONEncoder
    private let decoder: JSONDecoder

    /// - Parameter url: 记录文件路径；父目录会被创建。
    public init(url: URL) throws {
        self.url = url
        self.records = []
        self.encoder = JSONEncoder()
        self.encoder.outputFormatting = [.sortedKeys]
        self.decoder = JSONDecoder()
        try load()
    }

    public func append(_ record: RoTelemetryRecord) throws {
        // 幂等去重：同一个 event_id 只留一条。
        if records.contains(where: { $0.eventId == record.eventId }) { return }
        records.append(record)
        try persist()
    }

    public func all() throws -> [RoTelemetryRecord] {
        records
    }

    public func remove(eventIds: [String]) throws {
        guard !eventIds.isEmpty else { return }
        let doomed = Set(eventIds)
        records.removeAll { doomed.contains($0.eventId) }
        try persist()
    }

    public func totalBytes() throws -> Int {
        try encoder.encode(records).count
    }

    private func load() throws {
        guard FileManager.default.fileExists(atPath: url.path) else { return }
        let data = try Data(contentsOf: url)
        guard !data.isEmpty else { return }
        records = try decoder.decode([RoTelemetryRecord].self, from: data)
    }

    private func persist() throws {
        let directory = url.deletingLastPathComponent()
        if !directory.path.isEmpty {
            try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        }
        let data = try encoder.encode(records)
        try data.write(to: url, options: .atomic)
    }
}

/// 内存版 outbox（测试专用）：语义与文件版完全一致，只是不落盘。
public final class InMemoryRoTelemetryStore: RoTelemetryStore {

    private var records: [RoTelemetryRecord]

    public init(records: [RoTelemetryRecord] = []) {
        self.records = records
    }

    public func append(_ record: RoTelemetryRecord) throws {
        if records.contains(where: { $0.eventId == record.eventId }) { return }
        records.append(record)
    }

    public func all() throws -> [RoTelemetryRecord] {
        records
    }

    public func remove(eventIds: [String]) throws {
        guard !eventIds.isEmpty else { return }
        let doomed = Set(eventIds)
        records.removeAll { doomed.contains($0.eventId) }
    }

    public func totalBytes() throws -> Int {
        var total = 0
        for record in records {
            total += record.eventId.utf8.count
            total += record.sessionId.utf8.count
            total += record.eventType.utf8.count
            total += 16
            for (key, value) in record.fields {
                total += key.utf8.count
                switch value {
                case .string(let s): total += s.utf8.count
                case .uint(let u): total += 8
                case .bool: total += 1
                }
            }
        }
        return total
    }
}
