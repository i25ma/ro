package com.ro.core.content

import com.ro.core.telemetry.RoClock

/**
 * **内容请求**。
 *
 * @property key 内容键（宿主约定，例如 `"season_banner_01"`）。
 * @property locale 语言（可为空 = 用宿主默认）。
 */
data class RoContentRequest(
    val key: String,
    val locale: String? = null,
)

/**
 * **一条内容**（缓存与渲染的载体）。
 *
 * @property key 内容键。
 * @property payload 内容正文（**由内容平台定义**，RO 不解释它）。
 * @property version 版本号（可为空）。
 * @property fetchedAtMs 拉取时刻（单调毫秒）。
 * @property expiresAtMs 过期时刻（单调毫秒）；`null` = 永不过期。
 */
data class RoContentEntry(
    val key: String,
    val payload: String,
    val version: String? = null,
    val fetchedAtMs: Long = 0L,
    val expiresAtMs: Long? = null,
) {

    /** 是否已过期。 */
    fun isExpired(nowMs: Long): Boolean = expiresAtMs != null && nowMs >= expiresAtMs
}

/**
 * **内容来源**（宿主实现 HTTP / CDN / 自建内容平台）。
 *
 * 返回 `null` = 拿不到（离线 / 内容不存在）。
 */
fun interface RoContentSource {

    /** 拉一条内容。 */
    fun fetch(request: RoContentRequest): RoContentEntry?
}

/**
 * **本地缓存**（宿主注入持久化实现）。
 */
interface RoContentCache {

    /** 读一条缓存；没有返回 `null`。 */
    fun read(key: String): RoContentEntry?

    /** 写一条缓存。 */
    fun write(entry: RoContentEntry)
}

/**
 * **渲染回调**（把内容交给游戏的 UI 层）。
 *
 * RO **不解释**内容，也不决定什么时候显示——那是游戏的事。
 */
fun interface RoContentRenderer {

    /** 收到一条内容。 */
    fun onContent(entry: RoContentEntry)
}

/** 内存缓存（测试 / 不落盘场景）。 */
class InMemoryRoContentCache : RoContentCache {

    private val entries = LinkedHashMap<String, RoContentEntry>()

    override fun read(key: String): RoContentEntry? = entries[key]

    override fun write(entry: RoContentEntry) {
        entries[entry.key] = entry
    }

    /** 缓存条目数（测试用来断言「确实落缓存了」）。 */
    val size: Int get() = entries.size
}

/**
 * **运行期内容通道**（主计划 T5.4 的 **客户端一半**）。
 *
 * ## v1 的边界（**只有接口**）
 *
 * v1 只提供三件事：
 *
 * 1. **内容拉取**（[RoContentSource]）；
 * 2. **本地缓存**（[RoContentCache]）；
 * 3. **渲染回调**（[RoContentRenderer]）。
 *
 * **不包含**：内容平台本身、实验平台、投放 / 分层 / 定向。
 * （实验变体走遥测的 `variant_provider`，见 `spec/telemetry-spec.md` §8.2，
 * 与内容通道是两条线。）
 *
 * ## 取内容的顺序
 *
 * ```
 * 缓存命中且未过期 ──► 直接渲染（不发网络请求）
 *        │
 *        └─ 未命中 / 已过期 ──► 拉取
 *                                  ├─ 成功 ──► 落缓存 ──► 渲染
 *                                  └─ 失败 ──► 回退到过期缓存（离线兜底）──► 渲染
 *                                              └─ 连缓存都没有 ──► 返回 null
 * ```
 *
 * @property source 内容来源。
 * @property cache 本地缓存。
 * @property renderer 渲染回调。
 * @property clock 双时钟（过期判断用）。
 */
class RoContentChannel(
    private val source: RoContentSource,
    private val cache: RoContentCache,
    private val renderer: RoContentRenderer,
    private val clock: RoClock,
) {

    /**
     * 取一条内容并交给渲染回调。
     *
     * @return 实际生效的内容（`null` = 既没拉到、也没有缓存）。
     */
    fun request(key: String, locale: String? = null): RoContentEntry? {
        val cached = cache.read(key)
        val now = clock.monoMs()

        // ① 缓存命中且未过期 → 不发网络请求。
        if (cached != null && !cached.isExpired(now)) {
            renderer.onContent(cached)
            return cached
        }

        // ② 拉取。
        val fetched = try {
            source.fetch(RoContentRequest(key, locale))
        } catch (t: Throwable) {
            null // 内容平台挂了 **不许** 把游戏带崩
        }

        if (fetched != null) {
            cache.write(fetched)
            renderer.onContent(fetched)
            return fetched
        }

        // ③ 离线兜底：用过期缓存（**宁可旧一点，也不要没有**）。
        if (cached != null) {
            renderer.onContent(cached)
            return cached
        }
        return null
    }
}
