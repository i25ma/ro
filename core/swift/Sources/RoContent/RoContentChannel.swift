import Foundation
import RoTelemetryKit

/// **内容请求**。
public struct RoContentRequest: Sendable, Equatable {

    /// 内容键（宿主约定，例如 `"season_banner_01"`）。
    public let key: String

    /// 语言（`nil` = 用宿主默认）。
    public let locale: String?

    public init(key: String, locale: String? = nil) {
        self.key = key
        self.locale = locale
    }
}

/// **一条内容**（缓存与渲染的载体）。
public struct RoContentEntry: Sendable, Equatable {

    /// 内容键。
    public let key: String

    /// 内容正文（**由内容平台定义**，RO 不解释它）。
    public let payload: String

    /// 版本号（可为空）。
    public let version: String?

    /// 拉取时刻（单调毫秒）。
    public let fetchedAtMs: UInt64

    /// 过期时刻（单调毫秒）；`nil` = 永不过期。
    public let expiresAtMs: UInt64?

    public init(
        key: String,
        payload: String,
        version: String? = nil,
        fetchedAtMs: UInt64 = 0,
        expiresAtMs: UInt64? = nil
    ) {
        self.key = key
        self.payload = payload
        self.version = version
        self.fetchedAtMs = fetchedAtMs
        self.expiresAtMs = expiresAtMs
    }

    /// 是否已过期。
    public func isExpired(nowMs: UInt64) -> Bool {
        guard let expiresAtMs = expiresAtMs else { return false }
        return nowMs >= expiresAtMs
    }
}

/// **内容来源**（宿主实现 HTTP / CDN / 自建内容平台）。
///
/// 返回 `nil` = 拿不到（离线 / 内容不存在）。
///
/// > 闭包可以 **抛错**：抛错一律按「拿不到」处理（内容平台挂了 **不许** 把游戏带崩）。
public typealias RoContentSource = (RoContentRequest) throws -> RoContentEntry?

/// **本地缓存**（宿主注入持久化实现）。
public protocol RoContentCache: AnyObject {

    /// 读一条缓存；没有返回 `nil`。
    func read(key: String) -> RoContentEntry?

    /// 写一条缓存。
    func write(_ entry: RoContentEntry)
}

/// **渲染回调**（把内容交给游戏的 UI 层）。
///
/// RO **不解释** 内容，也不决定什么时候显示——那是游戏的事。
public typealias RoContentRenderer = (RoContentEntry) -> Void

/// 内存缓存（测试 / 不落盘场景）。
public final class InMemoryRoContentCache: RoContentCache {

    private var entries: [String: RoContentEntry] = [:]

    public init() {}

    public func read(key: String) -> RoContentEntry? {
        entries[key]
    }

    public func write(_ entry: RoContentEntry) {
        entries[entry.key] = entry
    }

    /// 缓存条目数（测试用来断言「确实落缓存了」）。
    public var size: Int {
        entries.count
    }
}

/// **运行期内容通道**（主计划 T5.4 的 **客户端一半**）。
///
/// ## v1 的边界（**只有接口**）
///
/// v1 只提供三件事：
///
/// 1. **内容拉取**（`RoContentSource`）；
/// 2. **本地缓存**（`RoContentCache`）；
/// 3. **渲染回调**（`RoContentRenderer`）。
///
/// **不包含**：内容平台本身、实验平台、投放 / 分层 / 定向。
/// （实验变体走遥测的 `variant_provider`，见 `spec/telemetry-spec.md` §8.2，
/// 与内容通道是两条线。）
///
/// ## 取内容的顺序
///
/// ```
/// 缓存命中且未过期 ──► 直接渲染（不发网络请求）
///        │
///        └─ 未命中 / 已过期 ──► 拉取
///                                  ├─ 成功 ──► 落缓存 ──► 渲染
///                                  └─ 失败 ──► 回退到过期缓存（离线兜底）──► 渲染
///                                              └─ 连缓存都没有 ──► 返回 nil
/// ```
///
/// - Parameters:
///   - source: 内容来源。
///   - cache: 本地缓存。
///   - renderer: 渲染回调。
///   - clock: 双时钟（过期判断用）。
public final class RoContentChannel {

    private let source: RoContentSource
    private let cache: RoContentCache
    private let renderer: RoContentRenderer
    private let clock: RoClock

    public init(
        source: @escaping RoContentSource,
        cache: RoContentCache,
        renderer: @escaping RoContentRenderer,
        clock: RoClock
    ) {
        self.source = source
        self.cache = cache
        self.renderer = renderer
        self.clock = clock
    }

    /// 取一条内容并交给渲染回调。
    ///
    /// - Returns: 实际生效的内容（`nil` = 既没拉到、也没有缓存）。
    @discardableResult
    public func request(key: String, locale: String? = nil) -> RoContentEntry? {
        let cached = cache.read(key: key)
        let now = clock.monotonicMs

        // ① 缓存命中且未过期 → 不发网络请求。
        if let cached = cached, !cached.isExpired(nowMs: now) {
            renderer(cached)
            return cached
        }

        // ② 拉取。
        var fetched: RoContentEntry?
        do {
            fetched = try source(RoContentRequest(key: key, locale: locale))
        } catch {
            fetched = nil // 内容平台挂了 **不许** 把游戏带崩
        }

        if let fetched = fetched {
            cache.write(fetched)
            renderer(fetched)
            return fetched
        }

        // ③ 离线兜底：用过期缓存（**宁可旧一点，也不要没有**）。
        if let cached = cached {
            renderer(cached)
            return cached
        }
        return nil
    }
}
