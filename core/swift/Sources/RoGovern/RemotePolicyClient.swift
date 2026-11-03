import Dispatch
import Foundation
import RoTelemetryKit

/// **策略来源**（宿主实现 HTTP / 长连接）。
///
/// 返回 `nil` = 「拿不到」（离线 / 服务端没新版本）——
/// 这两种情况在端上 **没有区别**：都回退到本地缓存。
///
/// > 闭包可以 **抛错**：抛错一律按「离线」处理（与 Kotlin 端 `catch (t: Throwable)`
/// > 的行为一致）。
public typealias RemotePolicyFetcher = () throws -> String?

/// **策略缓存**（持久化「最后一次已知可用策略」）。
///
/// 离线时端上靠它继续工作——这就是「远程降级与开关」的 **本地兜底**。
public protocol RemotePolicyCache: AnyObject {

    /// 读缓存；没有缓存时返回 `nil`。
    func read() -> String?

    /// 写缓存（只写 **通过校验** 的策略）。
    func write(_ text: String)
}

/// **内存缓存**（测试 / 不落盘场景）。
public final class InMemoryRemotePolicyCache: RemotePolicyCache {

    private var text: String?

    public init(initial: String? = nil) {
        self.text = initial
    }

    public func read() -> String? {
        text
    }

    public func write(_ text: String) {
        self.text = text
    }
}

/// **文件缓存**（真机：写到 app 私有目录）。
public final class FileRemotePolicyCache: RemotePolicyCache {

    /// 缓存文件。
    public let url: URL

    public init(url: URL) {
        self.url = url
    }

    public func read() -> String? {
        guard FileManager.default.fileExists(atPath: url.path) else { return nil }
        guard let data = try? Data(contentsOf: url) else { return nil }
        return String(data: data, encoding: .utf8)
    }

    public func write(_ text: String) {
        let directory = url.deletingLastPathComponent()
        if !directory.path.isEmpty {
            try? FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        }
        guard let data = text.data(using: .utf8) else { return }
        try? data.write(to: url, options: .atomic)
    }
}

/// **轮询结果**。
public enum PollOutcome {

    /// 应用了一份新策略。
    case applied(RemotePolicy)

    /// 离线 → 回退到本地缓存的策略。
    case fallback(RemotePolicy, reason: String)

    /// 策略被拒（静态段护栏 / 校验失败）→ **保留上一份缓存策略**。
    case rejected(reason: String)

    /// 没有任何策略（首次启动且离线）→ 沿用编译期计划。
    case none
}

/// **远程降级与开关** 的 **设备端客户端**（主计划 T4.5）。
///
/// ## 硬规则
///
/// 1. **只允许改动态段**（`trigger` / `priority` / `enabled` / `condition_timeout_ms`）。
///    任何试图改静态段的策略 **整份拒绝并告警**（`spec/plan-layout.md` §4.3）。
/// 2. **≤60s 生效**：轮询间隔默认 60s，且 **上限就是 60s**（见 `pollIntervalMs`）。
/// 3. **离线回退本地缓存**：拿不到策略时用最后一次 **通过校验** 的缓存策略；
///    连缓存都没有 → 沿用编译期计划（fail-safe）。
///
/// ## 真机还需要什么
///
/// - HTTP 客户端（宿主实现 `RemotePolicyFetcher`）；
/// - 鉴权（token 由宿主注入，**RO 不碰凭据**）；
/// - 后台轮询的保活（iOS 建议用 `BGAppRefreshTask`，而不是常驻线程）。
///
/// - Parameters:
///   - fetcher: 策略来源（宿主注入）。
///   - cache: 策略缓存（宿主注入）。
///   - applier: 应用器。
///   - localPlanId: 本地编译计划的 `plan_id`。
///   - localStaticHash: 本地编译计划静态段的 sha256。
///   - alertSink: 告警出口。
///   - telemetry: 遥测客户端（可为空 = 不上报）。
///   - intervalMs: 轮询间隔（毫秒）；会被夹到 `[1_000, 60_000]`。
public final class RemotePolicyClient {

    /// 默认轮询间隔：60 秒（满足「≤60s 生效」）。
    public static let defaultIntervalMs: UInt64 = 60_000

    /// 轮询间隔上限：60 秒。
    public static let maxIntervalMs: UInt64 = 60_000

    /// 轮询间隔下限：1 秒（再密也没有意义）。
    public static let minIntervalMs: UInt64 = 1_000

    /// 实际生效的轮询间隔（毫秒）——**永远 ≤ 60s**。
    public let pollIntervalMs: UInt64

    private let fetcher: RemotePolicyFetcher
    private let cache: RemotePolicyCache
    private let applier: RemotePolicyApplier
    private let localPlanId: String
    private let localStaticHash: String
    private let alertSink: RoAlertSink?

    /// 遥测客户端（可为空 = 不上报）。
    ///
    /// > 与 Kotlin 端一致：**当前版本不产生遥测事件**——
    /// > 策略相关的上报走 **告警回调**（遥测事件目录是闭集，见 `RoAlertKind`）。
    ///
    /// > ⚠️ 这里**不要**写 `@Suppress("unused")` —— 那是 **Kotlin** 的注解，
    /// > Swift 不认识它（`unknown attribute 'Suppress'` → **编译直接失败**）。
    /// > 留着它只是因为「Kotlin 端有同名注解」，属于**跨语言照抄**留下的坑。
    private let telemetry: RoTelemetry?

    private let lock = NSLock()
    private var timer: DispatchSourceTimer?
    private let pollQueue = DispatchQueue(label: "com.ro.policy.poll")

    public init(
        fetcher: @escaping RemotePolicyFetcher,
        cache: RemotePolicyCache,
        applier: RemotePolicyApplier,
        localPlanId: String,
        localStaticHash: String,
        alertSink: RoAlertSink? = nil,
        telemetry: RoTelemetry? = nil,
        intervalMs: UInt64 = RemotePolicyClient.defaultIntervalMs
    ) {
        self.fetcher = fetcher
        self.cache = cache
        self.applier = applier
        self.localPlanId = localPlanId
        self.localStaticHash = localStaticHash
        self.alertSink = alertSink
        self.telemetry = telemetry
        self.pollIntervalMs = min(
            max(intervalMs, RemotePolicyClient.minIntervalMs),
            RemotePolicyClient.maxIntervalMs
        )
    }

    /// 拉一次并应用。
    ///
    /// 可 **同步** 调用（测试友好），也可由 `start()` 的定时器调用。
    public func pollOnce() -> PollOutcome {
        var fetched: String?
        do {
            fetched = try fetcher()
        } catch {
            fetched = nil // 拉取失败 = 离线
        }

        guard let text = fetched else {
            // ① 离线 → 本地缓存兜底。
            guard let cached = cache.read() else {
                alertSink?(
                    RoAlert(
                        kind: .remotePolicyOffline,
                        message: "离线且没有本地缓存策略，沿用编译期计划"
                    )
                )
                return .none
            }

            let cachedPolicy: RemotePolicy
            switch RemotePolicyCodec.parse(cached) {
            case .ok(let policy):
                cachedPolicy = policy
            case .rejected(let reason):
                alertSink?(
                    RoAlert(
                        kind: .remotePolicyRejected,
                        message: "本地缓存策略也校验不过：\(reason)"
                    )
                )
                return .none
            }

            if let guardMessage = guardAgainstLocalPlan(cachedPolicy) {
                alertSink?(
                    RoAlert(
                        kind: .remotePolicyRejected,
                        message: "本地缓存策略与本地计划不匹配：\(guardMessage)"
                    )
                )
                return .none
            }

            applier.apply(cachedPolicy)
            alertSink?(
                RoAlert(
                    kind: .remotePolicyOffline,
                    message: "离线，已回退到本地缓存策略",
                    detail: "overrides=\(cachedPolicy.overrides.count)"
                )
            )
            return .fallback(cachedPolicy, reason: "离线，回退到本地缓存策略")
        }

        // ② 在线：先校验（静态段护栏），再应用。
        let policy: RemotePolicy
        switch RemotePolicyCodec.parse(text) {
        case .ok(let parsed):
            policy = parsed
        case .rejected(let reason):
            alertSink?(
                RoAlert(
                    kind: .remotePolicyRejected,
                    message: "远程策略被拒：\(reason)"
                )
            )
            return .rejected(reason: reason)
        }

        if let guardMessage = guardAgainstLocalPlan(policy) {
            alertSink?(
                RoAlert(
                    kind: .remotePolicyRejected,
                    message: "远程策略被拒：\(guardMessage)"
                )
            )
            return .rejected(reason: guardMessage)
        }

        applier.apply(policy)
        cache.write(text)
        alertSink?(
            RoAlert(
                kind: .remotePolicyApplied,
                message: "远程策略已生效",
                detail: "overrides=\(policy.overrides.count), kill_switch=\(policy.killSwitch)"
            )
        )
        return .applied(policy)
    }

    /// 启动轮询（立即拉一次，然后按 `pollIntervalMs` 周期拉）。
    public func start() {
        lock.lock()
        if timer != nil {
            lock.unlock()
            return
        }
        let source = DispatchSource.makeTimerSource(queue: pollQueue)
        source.schedule(deadline: .now(), repeating: .milliseconds(Int(pollIntervalMs)))
        source.setEventHandler { [weak self] in
            // 轮询线程 **绝不允许死掉**：否则策略永远不再更新。
            // `pollOnce()` 内部已经把所有失败都兜住了（不会抛错）。
            self?.pollOnce()
        }
        timer = source
        lock.unlock()
        source.resume()
    }

    /// 停止轮询。
    public func stop() {
        lock.lock()
        let source = timer
        timer = nil
        lock.unlock()
        source?.cancel()
    }

    // MARK: - 内部

    /// **静态段护栏**：策略必须属于本地这份计划。
    ///
    /// - `plan_id` 不一致 → 这份策略是给别的计划的；
    /// - `static_hash` 不一致 → 静态段不一样（本地换过版本 / 策略配错了）。
    ///
    /// 两种情况都 **整份拒绝**（不部分应用）。
    private func guardAgainstLocalPlan(_ policy: RemotePolicy) -> String? {
        if policy.planId != localPlanId {
            return "plan_id 不匹配（策略属于另一份计划）"
        }
        if policy.staticHash != localStaticHash {
            return "static_hash 不匹配（静态段不一致）"
        }
        return nil
    }
}
