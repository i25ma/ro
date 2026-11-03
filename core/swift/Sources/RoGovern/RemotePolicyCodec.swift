import Foundation
import RoCoreKit
import RoGoldenSupport

/// **远程策略的线格式**（设备端协议 v1）。
///
/// ```json
/// {
///   "protocol_version": 1,
///   "plan_id": "6f2c…",           // 本地 plan_id（必须一致）
///   "static_hash": "9ab1…",       // 本地静态段 sha256（必须一致）
///   "kill_switch": false,
///   "overrides": [
///     { "sdk_id": 3, "trigger": 2, "priority": 50, "enabled": 0, "condition_timeout_ms": 1500 }
///   ]
/// }
/// ```
///
/// - `null` / 缺省 = 该字段 **不改**；
/// - `enabled` 用 `0` / `1`（与动态段一致），不是 `true` / `false`。
///
/// > 服务端在私有仓；本仓 **只实现设备端客户端**。
/// > 协议本身是公开的：任何人都可以按这份格式实现自己的服务端
/// > （与 `spec/upload-protocol.md` 的立场一致）。
public enum RemotePolicyCodec {

    /// 协议版本。
    public static let protocolVersion = 1

    /// Core 的 trigger 取值集合（`RoTrigger.COUNT` 的 Swift 对应）。
    ///
    /// > ⚠️ `RoCore` 是 **冻结 ABI**，不能加 `allCases`；
    /// > 因此这里显式列出四个 trigger 的取值（见 `Sources/RoCoreKit/RoEnums.swift`）。
    private static let knownTriggers: [UInt32] = [
        RoTrigger.consent.rawValue,
        RoTrigger.firstFrame.rawValue,
        RoTrigger.idle.rawValue,
        RoTrigger.manual.rawValue,
    ]

    /// `sdk_id` 的取值上限（`RoCore.maxSdkId`）。
    private static let maxSdkId: Int = 31

    /// 允许出现的顶层键（**白名单**）。出现其它键 → 整份拒绝。
    private static let allowedTopKeys: Set<String> = [
        "protocol_version",
        "plan_id",
        "static_hash",
        "kill_switch",
        "overrides",
    ]

    /// 允许出现的 override 键（**白名单**）。
    private static let allowedOverrideKeys: Set<String> = [
        "sdk_id",
        "trigger",
        "priority",
        "enabled",
        "condition_timeout_ms",
    ]

    /// 解析结果。
    public enum ParseResult {

        /// 解析成功。
        case ok(RemotePolicy)

        /// 解析 / 校验失败（**整份拒绝**）。
        case rejected(reason: String)
    }

    /// 解析一份策略文本。
    ///
    /// **任何一处对不上 → 整份拒绝**（不部分加载）：
    /// 半份策略比没有策略更危险——它会让一部分 SDK 被改、另一部分没被改，
    /// 而客户完全看不出发生了什么。
    public static func parse(_ text: String) -> ParseResult {
        let root: RoJSONValue
        do {
            root = try RoJSONParser.parse(text)
        } catch {
            return .rejected(reason: "策略不是合法 JSON: \(error)")
        }
        guard case .object(let top) = root else {
            return .rejected(reason: "策略必须是 JSON 对象")
        }

        // ① 顶层键白名单：**静态段护栏的第一道闸**。
        for key in top.keys where !allowedTopKeys.contains(key) {
            return .rejected(reason: "出现不允许的字段 '\(key)'（只允许改动态段）")
        }

        // ② 协议版本。
        guard let version = top["protocol_version"]?.intValue else {
            return .rejected(reason: "缺少 protocol_version")
        }
        if version != Int64(protocolVersion) {
            return .rejected(reason: "protocol_version 不支持: \(version) != \(protocolVersion)")
        }

        guard let planId = top["plan_id"]?.stringValue else {
            return .rejected(reason: "缺少 plan_id")
        }
        guard let staticHash = top["static_hash"]?.stringValue else {
            return .rejected(reason: "缺少 static_hash")
        }

        // ③ 覆盖表。
        var overrides: [RemoteOverride] = []
        if let rawOverrides = top["overrides"] {
            guard case .array(let items) = rawOverrides else {
                return .rejected(reason: "overrides 必须是数组")
            }
            for item in items {
                guard case .object(let m) = item else {
                    return .rejected(reason: "overrides 里的元素必须是对象")
                }
                for key in m.keys where !allowedOverrideKeys.contains(key) {
                    return .rejected(reason: "override 里出现不允许的字段 '\(key)'（只允许改动态段）")
                }
                guard let sdkIdValue = m["sdk_id"]?.intValue else {
                    return .rejected(reason: "override 缺少 sdk_id")
                }
                if sdkIdValue < 0 || sdkIdValue > Int64(maxSdkId) {
                    return .rejected(reason: "sdk_id 越界: \(sdkIdValue)")
                }
                let sdkId = Int(sdkIdValue)

                var trigger: UInt32? = nil
                if let raw = m["trigger"]?.intValue {
                    if raw < 0 || !knownTriggers.contains(UInt32(raw)) {
                        return .rejected(reason: "trigger 非法: \(raw)")
                    }
                    trigger = UInt32(raw)
                }

                var priority: UInt32? = nil
                if let raw = m["priority"]?.intValue {
                    if raw < 0 || raw > 999 {
                        return .rejected(reason: "priority 越界: \(raw)")
                    }
                    priority = UInt32(raw)
                }

                var enabled: Bool? = nil
                if let raw = m["enabled"] {
                    switch raw {
                    case .bool(let flag):
                        enabled = flag
                    case .number(let literal):
                        guard let value = Int(literal) else {
                            return .rejected(reason: "enabled 只能是 0/1")
                        }
                        if value == 0 {
                            enabled = false
                        } else if value == 1 {
                            enabled = true
                        } else {
                            return .rejected(reason: "enabled 只能是 0/1，实际 \(value)")
                        }
                    default:
                        return .rejected(reason: "enabled 只能是 0/1")
                    }
                }

                var conditionTimeoutMs: UInt32? = nil
                if let raw = m["condition_timeout_ms"]?.intValue {
                    if raw < 0 {
                        return .rejected(reason: "condition_timeout_ms 不能为负: \(raw)")
                    }
                    conditionTimeoutMs = UInt32(raw)
                }

                overrides.append(
                    RemoteOverride(
                        sdkId: sdkId,
                        trigger: trigger,
                        priority: priority,
                        enabled: enabled,
                        conditionTimeoutMs: conditionTimeoutMs
                    )
                )
            }
        }

        var killSwitch = false
        if let raw = top["kill_switch"] {
            switch raw {
            case .bool(let flag):
                killSwitch = flag
            case .number(let literal):
                guard let value = Int(literal) else {
                    return .rejected(reason: "kill_switch 只能是 0/1")
                }
                if value == 0 {
                    killSwitch = false
                } else if value == 1 {
                    killSwitch = true
                } else {
                    return .rejected(reason: "kill_switch 只能是 0/1")
                }
            default:
                return .rejected(reason: "kill_switch 只能是 0/1")
            }
        }

        return .ok(
            RemotePolicy(
                planId: planId,
                staticHash: staticHash,
                overrides: overrides,
                killSwitch: killSwitch
            )
        )
    }

    /// 序列化成线格式（服务端与设备端共用同一份实现，避免两边口径漂移）。
    public static func encode(_ policy: RemotePolicy) -> String {
        var overrideMembers: [String] = []
        for ov in policy.overrides {
            var members: [String] = []
            members.append("\"sdk_id\":\(ov.sdkId)")
            if let trigger = ov.trigger {
                members.append("\"trigger\":\(trigger)")
            }
            if let priority = ov.priority {
                members.append("\"priority\":\(priority)")
            }
            if let enabled = ov.enabled {
                members.append("\"enabled\":\(enabled ? 1 : 0)")
            }
            if let conditionTimeoutMs = ov.conditionTimeoutMs {
                members.append("\"condition_timeout_ms\":\(conditionTimeoutMs)")
            }
            overrideMembers.append(RoMiniJsonWriter.object(members))
        }

        let root = RoMiniJsonWriter.object([
            "\"protocol_version\":\(protocolVersion)",
            "\"plan_id\":\"\(RoMiniJsonWriter.escape(policy.planId))\"",
            "\"static_hash\":\"\(RoMiniJsonWriter.escape(policy.staticHash))\"",
            "\"kill_switch\":\(policy.killSwitch ? 1 : 0)",
            "\"overrides\":\(RoMiniJsonWriter.array(overrideMembers))",
        ])
        return root
    }
}
