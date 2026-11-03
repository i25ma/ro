import XCTest
import RoContent
import RoTelemetryKit

/// 记录拉取次数的假来源。
final class CountingContentSource {

    private let result: RoContentEntry?
    private let lock = NSLock()
    private var storedFetchCount = 0
    private var storedLastRequest: RoContentRequest?

    /// 被拉取的次数。
    var fetchCount: Int {
        lock.lock()
        defer { lock.unlock() }
        return storedFetchCount
    }

    /// 最后一次请求。
    var lastRequest: RoContentRequest? {
        lock.lock()
        defer { lock.unlock() }
        return storedLastRequest
    }

    init(result: RoContentEntry?) {
        self.result = result
    }

    /// 作为一个内容来源（线程安全地记账）。
    func makeSource() -> RoContentSource {
        return { [weak self] request in
            guard let self = self else { return nil }
            self.lock.lock()
            self.storedFetchCount += 1
            self.storedLastRequest = request
            self.lock.unlock()
            return self.result
        }
    }
}

/// **运行期内容通道**（主计划 T5.4 的客户端一半）的测试。
///
/// v1 只有三件事：内容拉取 + 本地缓存 + 渲染回调。
final class ContentTests: XCTestCase {

    // MARK: - 缓存命中

    /// 缓存命中且未过期 → **不发网络请求**，直接渲染。
    func testCacheHitAvoidsTheNetworkAndRendersDirectly() {
        let clock = ManualRoClock()
        let source = CountingContentSource(result: RoContentEntry(key: "k1", payload: "fresh", expiresAtMs: 1_000))
        let cache = InMemoryRoContentCache()
        var rendered: [RoContentEntry] = []
        let channel = RoContentChannel(
            source: source.makeSource(),
            cache: cache,
            renderer: { rendered.append($0) },
            clock: clock
        )

        cache.write(RoContentEntry(key: "k1", payload: "cached", expiresAtMs: 10_000))
        let entry = channel.request(key: "k1")

        XCTAssertEqual(source.fetchCount, 0, "缓存命中时不该发网络请求")
        XCTAssertEqual(entry?.payload, "cached", "应当用缓存内容")
        XCTAssertEqual(rendered.count, 1, "渲染回调应当被调用一次")
        XCTAssertEqual(rendered[0].payload, "cached", "渲染的应当是缓存内容")
    }

    // MARK: - 缓存未命中

    /// 缓存未命中 → 拉取 → 落缓存 → 渲染回调拿到内容。
    func testCacheMissFetchesCachesAndRenders() {
        let clock = ManualRoClock()
        let source = CountingContentSource(result: RoContentEntry(key: "k1", payload: "fresh", expiresAtMs: 10_000))
        let cache = InMemoryRoContentCache()
        var rendered: [RoContentEntry] = []
        let channel = RoContentChannel(
            source: source.makeSource(),
            cache: cache,
            renderer: { rendered.append($0) },
            clock: clock
        )

        let entry = channel.request(key: "k1", locale: "zh-CN")

        XCTAssertEqual(source.fetchCount, 1, "应当拉取一次")
        XCTAssertEqual(source.lastRequest?.locale, "zh-CN", "locale 应当传给来源")
        XCTAssertEqual(entry?.payload, "fresh", "应当拿到新内容")
        XCTAssertEqual(cache.size, 1, "内容应当落缓存")
        XCTAssertEqual(cache.read(key: "k1")?.payload, "fresh", "缓存里的应当是新内容")
        XCTAssertEqual(rendered.count, 1, "渲染回调应当被调用一次")
        XCTAssertEqual(rendered[0].payload, "fresh", "渲染的应当是新内容")
    }

    // MARK: - 离线兜底

    /// 缓存已过期 + 拉取失败 → 回退到过期缓存（离线兜底）。
    func testExpiredCacheFallsBackWhenTheSourceFails() {
        let clock = ManualRoClock()
        let source = CountingContentSource(result: nil)
        let cache = InMemoryRoContentCache()
        var rendered: [RoContentEntry] = []
        let channel = RoContentChannel(
            source: source.makeSource(),
            cache: cache,
            renderer: { rendered.append($0) },
            clock: clock
        )

        cache.write(RoContentEntry(key: "k1", payload: "stale", expiresAtMs: 100))
        clock.advance(ms: 200) // 过期
        let entry = channel.request(key: "k1")

        XCTAssertEqual(source.fetchCount, 1, "过期缓存应当触发一次拉取")
        XCTAssertEqual(entry?.payload, "stale", "拉不到时应当回退到过期缓存")
        XCTAssertEqual(rendered.count, 1, "仍然要渲染（宁可旧一点，也不要没有）")
    }

    /// 既没有缓存、又拉不到 → 返回 nil，不崩溃。
    func testNoCacheAndNoSourceReturnsNil() {
        let clock = ManualRoClock()
        let source = CountingContentSource(result: nil)
        var rendered: [RoContentEntry] = []
        let channel = RoContentChannel(
            source: source.makeSource(),
            cache: InMemoryRoContentCache(),
            renderer: { rendered.append($0) },
            clock: clock
        )

        let entry = channel.request(key: "missing")
        XCTAssertNil(entry, "没有内容时应当返回 nil")
        XCTAssertEqual(rendered.count, 0, "没有内容就不该渲染")
    }

    /// 来源抛异常 → 被隔离（不许把游戏带崩），回退到缓存。
    func testSourceFailureIsIsolatedAndFallsBackToCache() {
        let clock = ManualRoClock()
        let cache = InMemoryRoContentCache()
        cache.write(RoContentEntry(key: "k1", payload: "cached", expiresAtMs: 1))
        var rendered: [RoContentEntry] = []
        let channel = RoContentChannel(
            source: { (_: RoContentRequest) -> RoContentEntry? in throw RoContentTestError.platformDown },
            cache: cache,
            renderer: { rendered.append($0) },
            clock: clock
        )

        let entry = channel.request(key: "k1")
        XCTAssertEqual(entry?.payload, "cached", "来源炸了也要有内容兜底")
        XCTAssertEqual(rendered.count, 1, "仍然要渲染")
    }

    // MARK: - 过期判定

    /// 过期判定：`expiresAtMs` 为空 = 永不过期。
    func testExpirySemantics() {
        let forever = RoContentEntry(key: "k", payload: "p")
        XCTAssertFalse(forever.isExpired(nowMs: 1_000_000), "没有过期时间 = 永不过期")

        let expiring = RoContentEntry(key: "k", payload: "p", expiresAtMs: 100)
        XCTAssertFalse(expiring.isExpired(nowMs: 99))
        XCTAssertTrue(expiring.isExpired(nowMs: 100), "到点即过期")
        XCTAssertTrue(expiring.isExpired(nowMs: 101))
    }
}

/// 内容平台挂掉时抛出的错误（测试用）。
enum RoContentTestError: Error {
    case platformDown
}
