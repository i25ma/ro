package com.ro.core.govern

import java.io.File

/**
 * **崩溃熔断状态的持久化**（宿主注入文件实现）。
 *
 * 熔断状态 **必须跨会话**：只有在「上次启动崩了」这件事被记住，
 * 「下次启动禁用该 SDK」才成立（主计划 T4.4）。
 *
 * 本接口把「存哪儿」交给宿主：
 * Android 存 `context.filesDir`，iOS 存 `Library/Caches`，
 * 测试用内存实现。
 */
interface CrashStateStore {

    /** 读取状态文本；没有状态时返回 `null`。 */
    fun read(): String?

    /** 写入状态文本。 */
    fun write(text: String)
}

/**
 * **内存实现**（测试 / 不落盘场景）。
 *
 * @property initial 初始状态文本。
 */
class InMemoryCrashStateStore(initial: String? = null) : CrashStateStore {

    private var text: String? = initial

    /** 累计写入次数（测试用来断言「状态确实落盘了」）。 */
    var writeCount: Int = 0
        private set

    override fun read(): String? = text

    override fun write(text: String) {
        this.text = text
        writeCount++
    }
}

/**
 * **文件实现**（真机）。
 *
 * 写入 **原子**（先写临时文件再改名），避免进程在写一半被杀时留下半个文件。
 *
 * @property file 状态文件（宿主给绝对路径）。
 */
class FileCrashStateStore(private val file: File) : CrashStateStore {

    override fun read(): String? {
        if (!file.isFile) return null
        return runCatching { file.readText(Charsets.UTF_8) }.getOrNull()
    }

    override fun write(text: String) {
        val parent = file.parentFile
        if (parent != null && !parent.isDirectory) parent.mkdirs()
        val tmp = File(file.parentFile, file.name + ".tmp")
        tmp.writeText(text, Charsets.UTF_8)
        if (!tmp.renameTo(file)) {
            // 改名失败（跨设备 / 权限）→ 退化成直接覆盖。
            file.writeText(text, Charsets.UTF_8)
            tmp.delete()
        }
    }
}
