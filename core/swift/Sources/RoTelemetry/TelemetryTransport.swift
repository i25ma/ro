import Foundation

#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

/// 传输模式（`spec/telemetry-spec.md` §6.3）。
public enum RoTelemetryMode: String, Sendable {
    /// 批量 POST（默认）。
    case http
    /// 客户自有端点（私有化部署，数据不出境）。
    case endpoint
    /// 关闭。**SDK 功能完全不受影响**，仅失去云端数据。
    case off
}

/// 一条待发送的事件（**协议层信封**，不是 payload）。
///
/// > `event_id` **不在** 33 字段字典里（spec §3）——它是协议层的幂等键，
/// > 随信封一起传输，**不进 payload**。
public struct RoTelemetryEnvelope: Sendable, Equatable {

    /// 确定性幂等键（服务端按它唯一索引幂等落库）。
    public let eventId: String

    /// 事件记录。
    public let record: RoTelemetryRecord

    public init(eventId: String, record: RoTelemetryRecord) {
        self.eventId = eventId
        self.record = record
    }
}

/// 可插拔的传输层（`spec/telemetry-spec.md` §6.3）。
public protocol RoTelemetryTransport: AnyObject {

    /// 传输模式。
    var mode: RoTelemetryMode { get }

    /// 发送一批事件。
    ///
    /// - Parameter completion: 收到 **确认** 时回调 `true`；
    ///   只有确认了，outbox 才允许清除对应记录（spec §6.2）。
    func send(_ batch: [RoTelemetryEnvelope], completion: @escaping (Bool) -> Void)
}

/// **关闭**模式的传输：什么都不做。
///
/// > `off` 模式下 Facade 根本不会走到这里（连记录都不会落盘），
/// > 这个实现只是保证「即便被直接调用也不会产生任何副作用」。
public final class OffTelemetryTransport: RoTelemetryTransport {

    public let mode: RoTelemetryMode = .off

    public init() {}

    public func send(_ batch: [RoTelemetryEnvelope], completion: @escaping (Bool) -> Void) {
        completion(true)
    }
}

/// 回调式传输：把「怎么发」交给宿主（游戏或壳层）。
///
/// 客户要接自己的网络栈、或想在测试里断言发了什么，都用这个。
public final class CallbackTelemetryTransport: RoTelemetryTransport {

    public let mode: RoTelemetryMode

    /// 发送回调。返回 `true` 表示 **已被服务端确认**。
    private let sender: ([RoTelemetryEnvelope]) -> Bool

    /// 收到的批次（测试断言用）。
    public private(set) var sentBatches: [[RoTelemetryEnvelope]] = []

    public init(mode: RoTelemetryMode = .http, sender: @escaping ([RoTelemetryEnvelope]) -> Bool) {
        self.mode = mode
        self.sender = sender
    }

    public func send(_ batch: [RoTelemetryEnvelope], completion: @escaping (Bool) -> Void) {
        sentBatches.append(batch)
        completion(sender(batch))
    }
}

/// 基于 `URLSession` 的批量 POST 传输。
///
/// > **gzip 的说明**：spec §6.3.1 规定 **gzip 可选、默认不压缩**。
/// > 本端**不压缩**——这**不是**偏离规范，而是**正好落在默认口径上**：
/// > gzip 需要压缩算法，而本仓要求 **零第三方依赖**。
/// > 需要压缩的客户实现自己的 `RoTelemetryTransport` 即可（协议是可插拔的），
/// > 但须**自行确认端点支持解压**（规范 §6.3.1）。
public final class URLSessionTelemetryTransport: RoTelemetryTransport {

    public let mode: RoTelemetryMode

    /// 收集端点。
    public let endpoint: URL

    private let session: URLSession
    private let timeoutSeconds: Double

    public init(
        endpoint: URL,
        mode: RoTelemetryMode = .http,
        timeoutSeconds: Double = 10,
        session: URLSession = .shared
    ) {
        self.endpoint = endpoint
        self.mode = mode
        self.timeoutSeconds = timeoutSeconds
        self.session = session
    }

    public func send(_ batch: [RoTelemetryEnvelope], completion: @escaping (Bool) -> Void) {
        guard !batch.isEmpty else {
            completion(true)
            return
        }

        var request = URLRequest(url: endpoint)
        request.httpMethod = "POST"
        request.timeoutInterval = timeoutSeconds
        request.setValue("application/json; charset=utf-8", forHTTPHeaderField: "Content-Type")

        // 线格式（`spec/telemetry-spec.md` §6.5）：每条事件是 **一个平铺的 JSON 对象** ——
        // **顶层就是字段本体**，没有 `fields` / `payload` 之类的嵌套信封。
        //
        // 编码本身在 `RoWireFormat`（纯函数，可逐键断言）；这里只负责把它发出去。
        let body: [String: Any] = [
            "events": RoWireFormat.requestBody(batch)
        ]

        guard let data = try? JSONSerialization.data(withJSONObject: body, options: [.sortedKeys]) else {
            completion(false)
            return
        }
        request.httpBody = data

        let task = session.dataTask(with: request) { _, response, error in
            if error != nil {
                completion(false)
                return
            }
            if let http = response as? HTTPURLResponse {
                completion((200..<300).contains(http.statusCode))
                return
            }
            completion(true)
        }
        task.resume()
    }
}
