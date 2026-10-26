import Foundation

/// 跨会话的失败计数持久化（`spec/adapter-interface.md` §6）。
///
/// > **连续失败计数属于宿主**，且 **跨会话持久化**；
/// > 适配器只负责抛异常，**不自己计数、不自己熔断**。
public protocol HealthStateStore: AnyObject {
    /// 读回上次会话留下的失败计数。
    func load() throws -> [UInt32: Int]
    /// 保存当前的失败计数。
    func save(_ failures: [UInt32: Int]) throws
}

/// 文件版持久化（JSON）。
public final class FileHealthStateStore: HealthStateStore {

    public let url: URL

    public init(url: URL) {
        self.url = url
    }

    public func load() throws -> [UInt32: Int] {
        guard FileManager.default.fileExists(atPath: url.path) else { return [:] }
        let data = try Data(contentsOf: url)
        guard !data.isEmpty else { return [:] }
        let object = try JSONSerialization.jsonObject(with: data, options: [])
        guard let dictionary = object as? [String: Any] else { return [:] }
        var result: [UInt32: Int] = [:]
        for (key, value) in dictionary {
            if let sdkId = UInt32(key), let count = value as? Int {
                result[sdkId] = count
            }
        }
        return result
    }

    public func save(_ failures: [UInt32: Int]) throws {
        var dictionary: [String: Int] = [:]
        for (sdkId, count) in failures {
            dictionary[String(sdkId)] = count
        }
        let data = try JSONSerialization.data(withJSONObject: dictionary, options: [.sortedKeys])
        let directory = url.deletingLastPathComponent()
        if !directory.path.isEmpty {
            try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        }
        try data.write(to: url, options: .atomic)
    }
}

/// 内存版持久化（测试专用）。
public final class InMemoryHealthStateStore: HealthStateStore {

    private var failures: [UInt32: Int]

    public init(failures: [UInt32: Int] = [:]) {
        self.failures = failures
    }

    public func load() throws -> [UInt32: Int] { failures }

    public func save(_ failures: [UInt32: Int]) throws { self.failures = failures }
}

/// Health Guard：**异常隔离 + 每 SDK 熔断器**（`spec/adapter-interface.md` §6）。
///
/// > 为什么熔断在宿主而不在 Core：core-abi.md §5.4 明确 `circuit_open(5)`
/// > 属于宿主执行层——熔断状态 **在宿主持久化**，不在 plan 里；
/// > Core 是纯函数，不可能持有跨会话的熔断状态。
///
/// 语义：
///  - 连续失败次数达到阈值 → **熔断打开**；
///  - 熔断打开后，该 SDK **不再被初始化**（宿主产出 `reason = circuit_open(5)`）；
///  - 成功一次 → 失败计数清零。
public final class HealthGuard {

    /// 默认的熔断阈值（连续失败次数）。
    public static let defaultFailureThreshold = 3

    private let threshold: Int
    private let store: HealthStateStore?
    private let lock = NSLock()
    private var failures: [UInt32: Int] = [:]

    /// - Parameters:
    ///   - failureThreshold: 连续失败多少次后熔断。
    ///   - store: 跨会话持久化后端（可空 → 只在本次会话内计数）。
    public init(failureThreshold: Int = HealthGuard.defaultFailureThreshold, store: HealthStateStore? = nil) {
        self.threshold = max(1, failureThreshold)
        self.store = store
        if let store = store {
            failures = (try? store.load()) ?? [:]
        }
    }

    /// 记录一次成功（失败计数清零）。
    public func recordSuccess(sdkId: UInt32) {
        lock.lock()
        if failures[sdkId] != nil {
            failures.removeValue(forKey: sdkId)
            persist()
        }
        lock.unlock()
    }

    /// 记录一次失败。
    ///
    /// - Returns: `true` = **这次失败刚好打开了熔断**（宿主据此上报 `ro.sdk.circuit.open`）。
    public func recordFailure(sdkId: UInt32) -> Bool {
        lock.lock()
        let count = (failures[sdkId] ?? 0) + 1
        failures[sdkId] = count
        let opened = count >= threshold
        persist()
        lock.unlock()
        return opened && count == threshold
    }

    /// 该 SDK 的熔断是否打开。
    public func isCircuitOpen(sdkId: UInt32) -> Bool {
        lock.lock()
        defer { lock.unlock() }
        return (failures[sdkId] ?? 0) >= threshold
    }

    /// 该 SDK 的连续失败次数。
    public func consecutiveFailures(sdkId: UInt32) -> Int {
        lock.lock()
        defer { lock.unlock() }
        return failures[sdkId] ?? 0
    }

    /// 清掉某个 SDK 的失败计数（手动恢复）。
    public func reset(sdkId: UInt32) {
        lock.lock()
        failures.removeValue(forKey: sdkId)
        persist()
        lock.unlock()
    }

    private func persist() {
        guard let store = store else { return }
        try? store.save(failures)
    }
}
