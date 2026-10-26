package com.ro.test

import com.ro.core.content.InMemoryRoContentCache
import com.ro.core.content.RoContentChannel
import com.ro.core.content.RoContentEntry
import com.ro.core.content.RoContentRequest
import com.ro.core.content.RoContentSource
import com.ro.testkit.Check
import com.ro.testkit.TestRegistry

/**
 * **运行期内容通道**（主计划 T5.4 的客户端一半）的测试。
 *
 * v1 只有三件事：内容拉取 + 本地缓存 + 渲染回调。
 */
fun contentSuite(r: TestRegistry) {

    r.suite("ContentChannel") {

        test("缓存命中且未过期 → **不发网络请求**，直接渲染") {
            val clock = FakeClock()
            val source = CountingSource(RoContentEntry("k1", "fresh", expiresAtMs = 1_000))
            val cache = InMemoryRoContentCache()
            val rendered = ArrayList<RoContentEntry>()
            val channel = RoContentChannel(source, cache, { rendered.add(it) }, clock)

            cache.write(RoContentEntry("k1", "cached", expiresAtMs = 10_000))
            val entry = channel.request("k1")

            Check.assertEquals(0, source.fetchCount, "缓存命中时不该发网络请求")
            Check.assertEquals("cached", entry?.payload, "应当用缓存内容")
            Check.assertEquals(1, rendered.size, "渲染回调应当被调用一次")
            Check.assertEquals("cached", rendered[0].payload, "渲染的应当是缓存内容")
        }

        test("缓存未命中 → 拉取 → 落缓存 → 渲染回调拿到内容") {
            val clock = FakeClock()
            val source = CountingSource(RoContentEntry("k1", "fresh", expiresAtMs = 10_000))
            val cache = InMemoryRoContentCache()
            val rendered = ArrayList<RoContentEntry>()
            val channel = RoContentChannel(source, cache, { rendered.add(it) }, clock)

            val entry = channel.request("k1", locale = "zh-CN")

            Check.assertEquals(1, source.fetchCount, "应当拉取一次")
            Check.assertEquals("zh-CN", source.lastRequest?.locale, "locale 应当传给来源")
            Check.assertEquals("fresh", entry?.payload, "应当拿到新内容")
            Check.assertEquals(1, cache.size, "内容应当落缓存")
            Check.assertEquals("fresh", cache.read("k1")?.payload, "缓存里的应当是新内容")
            Check.assertEquals(1, rendered.size, "渲染回调应当被调用一次")
            Check.assertEquals("fresh", rendered[0].payload, "渲染的应当是新内容")
        }

        test("缓存已过期 + 拉取失败 → 回退到过期缓存（离线兜底）") {
            val clock = FakeClock()
            val source = CountingSource(null)
            val cache = InMemoryRoContentCache()
            val rendered = ArrayList<RoContentEntry>()
            val channel = RoContentChannel(source, cache, { rendered.add(it) }, clock)

            cache.write(RoContentEntry("k1", "stale", expiresAtMs = 100))
            clock.advance(200) // 过期
            val entry = channel.request("k1")

            Check.assertEquals(1, source.fetchCount, "过期缓存应当触发一次拉取")
            Check.assertEquals("stale", entry?.payload, "拉不到时应当回退到过期缓存")
            Check.assertEquals(1, rendered.size, "仍然要渲染（宁可旧一点，也不要没有）")
        }

        test("既没有缓存、又拉不到 → 返回 null，不崩溃") {
            val clock = FakeClock()
            val source = CountingSource(null)
            val rendered = ArrayList<RoContentEntry>()
            val channel = RoContentChannel(source, InMemoryRoContentCache(), { rendered.add(it) }, clock)

            val entry = channel.request("missing")
            Check.assertNull(entry, "没有内容时应当返回 null")
            Check.assertEquals(0, rendered.size, "没有内容就不该渲染")
        }

        test("来源抛异常 → 被隔离（不许把游戏带崩），回退到缓存") {
            val clock = FakeClock()
            val cache = InMemoryRoContentCache()
            cache.write(RoContentEntry("k1", "cached", expiresAtMs = 1))
            val rendered = ArrayList<RoContentEntry>()
            val channel = RoContentChannel(
                { throw IllegalStateException("内容平台挂了") },
                cache,
                { rendered.add(it) },
                clock,
            )
            val entry = channel.request("k1")
            Check.assertEquals("cached", entry?.payload, "来源炸了也要有内容兜底")
            Check.assertEquals(1, rendered.size, "仍然要渲染")
        }
    }
}

/** 记录拉取次数的假来源。 */
private class CountingSource(private val result: RoContentEntry?) : RoContentSource {

    /** 被拉取的次数。 */
    var fetchCount: Int = 0
        private set

    /** 最后一次请求。 */
    var lastRequest: RoContentRequest? = null
        private set

    override fun fetch(request: RoContentRequest): RoContentEntry? {
        fetchCount++
        lastRequest = request
        return result
    }
}
