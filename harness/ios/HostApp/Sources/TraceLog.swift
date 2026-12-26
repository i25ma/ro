import Foundation

/// 宿主 App 的**事件轨迹**（真机验收的证据来源）。
///
/// 为什么需要它：T2.1 要断言「授权弹窗前 `requires:[consent]` 的 SDK **未发生任何初始化**」，
/// T1.7 要断言「firstFrame 在首帧渲染**之后**」，T2.5 要断言「未同意时零请求」——
/// 这些都是**时序**事实，光看最终状态看不出来。所以宿主把每个关键事件连同
/// 单调时钟时间戳记下来，UI 测试再从界面上的 `ro.trace` 文本里读走。
///
/// 落盘两份：
///   · `Documents/ro-trace.json` —— 事后用 `devicectl` / `simctl` 取回完整证据；
///   · 界面上的文本 —— UI 测试在**同一次运行内**直接读（不需要 entitlements / App Group）。
enum TraceLog {

    struct Event: Codable {
        /// 进程内单调时钟（秒，`CLOCK_MONOTONIC` 口径的 `ProcessInfo.systemUptime`）。
        let t: Double
        /// 事件种类，例如 `adapter_init` / `consent` / `first_frame` / `policy_applied`。
        let kind: String
        /// 细节（JSON 友好的短文本）。
        let detail: String
        /// 是否在主线程。
        let main: Bool
    }

    private static let lock = NSLock()
    private static var events: [Event] = []
    private static let started = ProcessInfo.processInfo.systemUptime

    /// 记一条事件（线程安全）。
    static func record(_ kind: String, _ detail: String = "") {
        let event = Event(
            t: ProcessInfo.processInfo.systemUptime - started,
            kind: kind,
            detail: detail,
            main: Thread.isMainThread
        )
        lock.lock()
        events.append(event)
        lock.unlock()
        flush()
    }

    /// 当前全部事件（拷贝）。
    static func snapshot() -> [Event] {
        lock.lock()
        defer { lock.unlock() }
        return events
    }

    /// 轨迹 JSON（UI 测试读这个字符串）。
    static func json() -> String {
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys]
        guard let data = try? encoder.encode(snapshot()),
              let text = String(data: data, encoding: .utf8) else {
            return "[]"
        }
        return text
    }

    /// 给界面看的一行摘要。
    static func summary() -> String {
        let all = snapshot()
        let inits = all.filter { $0.kind == "adapter_init" }.count
        let consent = all.last { $0.kind == "consent" }?.detail ?? "unknown"
        let firstFrame = all.first { $0.kind == "first_frame" }?.detail ?? "-"
        return "events=\(all.count) adapter_init=\(inits) consent=\(consent) first_frame=\(firstFrame)"
    }

    /// 落盘到 `Documents/ro-trace.json`（失败不算错 —— 轨迹首先是给 UI 测试读的）。
    private static func flush() {
        guard let dir = FileManager.default.urls(for: .documentDirectory, in: .userDomainMask).first else { return }
        let url = dir.appendingPathComponent("ro-trace.json")
        try? json().write(to: url, atomically: true, encoding: .utf8)
    }
}
