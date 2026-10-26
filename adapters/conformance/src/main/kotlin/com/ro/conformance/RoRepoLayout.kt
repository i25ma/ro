package com.ro.conformance

import java.io.File

/**
 * 仓库布局定位。
 *
 * conformance 需要读 `ro/spec/sdk-enum.json` 等规范文件（C1 的真源），
 * 并扫描 `ro/adapters/adapters/` 下的适配器模块（C4/C5/C6）。
 * 这里从若干候选起点向上找「含有 `spec/sdk-enum.json` 的目录」，那个目录就是 `ro/` 根。
 */
data class RoRepoLayout(
    /** `ro/` 根目录。 */
    val repoRoot: File,
) {
    /** `ro/spec/` */
    val specDir: File get() = File(repoRoot, "spec")

    /** `ro/adapters/` */
    val adaptersDir: File get() = File(repoRoot, "adapters")

    /** `ro/adapters/adapters/`（真实适配器模块所在目录） */
    val adapterModulesDir: File get() = File(adaptersDir, "adapters")

    /** `ro/adapters/adapter-api/src/main/kotlin` */
    val adapterApiSourcesDir: File get() = File(adaptersDir, "adapter-api/src/main/kotlin")

    val sdkEnumFile: File get() = File(specDir, "sdk-enum.json")
    val adapterEnumFile: File get() = File(specDir, "adapter-enum.json")

    companion object {

        /**
         * 从 [startDir] 向上寻找 `ro/` 根。
         *
         * 查找顺序：
         *  1. 系统属性 `ro.repo.root`（CI 可显式指定）；
         *  2. 从 `startDir`（默认 = 当前工作目录）逐级向上；
         *  3. 再从「用户目录 / 当前目录」两个常见位置兜底。
         */
        fun locate(startDir: File = File(System.getProperty("user.dir"))): RoRepoLayout {
            System.getProperty("ro.repo.root")?.let { explicit ->
                val candidate = File(explicit)
                if (candidate.isRepoRoot()) return RoRepoLayout(candidate)
            }

            var current: File? = startDir.absoluteFile
            while (current != null) {
                if (current.isRepoRoot()) return RoRepoLayout(current)
                current = current.parentFile
            }

            // 兜底：常见位置
            val fallbacks = listOf(
                File("."),
                File(System.getProperty("user.dir")),
                File(".."),
            )
            for (fallback in fallbacks) {
                var dir: File? = fallback.absoluteFile
                while (dir != null) {
                    if (dir.isRepoRoot()) return RoRepoLayout(dir)
                    dir = dir.parentFile
                }
            }
            throw IllegalStateException(
                "找不到 ro/ 根目录（应包含 spec/sdk-enum.json）。" +
                    "请在 ro/ 下运行，或用 -Dro.repo.root=<path> 指定。",
            )
        }

        private fun File.isRepoRoot(): Boolean = File(this, "spec/sdk-enum.json").isFile
    }
}
