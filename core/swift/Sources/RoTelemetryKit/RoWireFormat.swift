import Foundation

/// 遥测的 **线格式** 编码（`spec/telemetry-spec.md` §6.5）。
///
/// 一条事件 = **一个平铺的 JSON 对象**：顶层就是字段本体，
/// **没有** `payload` / `fields` 之类的嵌套信封。
///
/// 顶层键 = 传输层字段（`event_id` / `spec_version` / `event_type`）
/// \+ 该事件实际携带的规范字段（§3 的 33 字段闭集）。
///
/// > **为什么编码要与传输分开**：编码是**纯函数**，可以逐键断言；
/// > 传输是**副作用**（发 HTTP），断言不了。
/// > 两者混在一起时，「形状对不对」就只能靠肉眼。
public enum RoWireFormat {

    /// 传输层字段（与 33 字段闭集 **不相交**）。
    public static let transportFields = ["event_id", "spec_version", "event_type"]

    /// 把一条记录编码成线格式的事件对象（顶层平铺）。
    public static func eventObject(_ envelope: RoTelemetryEnvelope) -> [String: Any] {
        var event: [String: Any] = [:]
        // 先铺负载（`session_id` / `seq` / `t_mono` / `t_wall` 也在 `fields` 里）。
        for (key, value) in envelope.record.fields {
            switch value {
            case .string(let s): event[key] = s
            case .uint(let u): event[key] = u
            case .bool(let b): event[key] = b
            }
        }
        // 再放传输层字段。它们与 33 字段闭集**不相交**，因此不会互相覆盖。
        event["event_id"] = envelope.eventId
        event["spec_version"] = RoTelemetrySpec.version
        event["event_type"] = envelope.record.eventType
        return event
    }

    /// 把一批记录编码成请求体的元素数组（**裸数组**，见 §6.5.3）。
    public static func requestBody(_ batch: [RoTelemetryEnvelope]) -> [[String: Any]] {
        batch.map { eventObject($0) }
    }
}
