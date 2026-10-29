import Foundation

/// **宿主会话上下文** —— 遥测规范 §2.4 的「会话上下文」。
///
/// 承载 4 个字段：`platform` / `app_version` / `cold_start` / `device_class`。
/// v1.6 起，这 4 个字段同时挂在 `ro.session.start` 与 `ro.sdk.init.*` 上
/// （规范 §2 的「可选字段」列）。
///
/// > **为什么是「一个值」而不是「四个参数」**：这 4 个字段在**两族事件**上都会出现，
/// > 而规范 §2.4.2 要求「**一次注入、全会话复用**」——
/// > 如果宿主在每次发事件时各传一份，就出现了**两个真源**，迟早漂移。
///
/// > **谁提供**：**只有宿主知道**（平台、App 版本、冷启动判定、机型分档都不是端上能推断的）。
/// > 端上**不推断**任何一个。
public struct RoHostSessionContext: Sendable {

    /// 平台：`android` / `ios` / `web` / `pc`（规范 §3 的 enum）。
    public let platform: String

    /// App 版本号（规范 §3 的 `string(32)`）。
    public let appVersion: String

    /// 本次会话是否为冷启动；`nil` = 宿主没提供 → 字段**不存在**。
    public let coldStart: Bool?

    /// 设备档位分档（**不含任何设备标识**，规范 §3 的 `string(32)`）；
    /// `nil` = 宿主没提供 → 字段**不存在**。
    public let deviceClass: String?

    /// - Parameters:
    ///   - platform: 平台。
    ///   - appVersion: App 版本号。
    ///   - coldStart: 本次会话是否为冷启动（`nil` = 不上报该字段）。
    ///   - deviceClass: 设备档位分档（`nil` = 不上报该字段）。
    public init(
        platform: String,
        appVersion: String,
        coldStart: Bool? = nil,
        deviceClass: String? = nil
    ) {
        self.platform = platform
        self.appVersion = appVersion
        self.coldStart = coldStart
        self.deviceClass = deviceClass
    }
}
