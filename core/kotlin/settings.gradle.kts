/*
 * RO 端上 Core（Kotlin）—— 独立构建，不依赖仓库里的其它模块。
 *
 * 结构：
 *   根工程（名字 = ro-core）  全部源码：core/kotlin/src/{main,test}/kotlin/...
 *   :ro-core                  **别名子工程**：不含源码，只把 build/test 委托给根工程
 *
 * 为什么要有别名子工程：
 *   CI（.github/workflows/ci.yml）的 Kotlin 门禁命令写死为
 *       ./gradlew --no-daemon :ro-core:build :ro-core:test
 *   而 Gradle 的 `:ro-core:xxx` 必须指向一个 **真实存在的子工程**
 *   （根工程即使改名成 ro-core，`:ro-core:build` 也会报 "project 'ro-core' not found"，
 *    已实测 Gradle 8.14.3）。所以这里建一个同名子工程做委托，两条命令即可命中真实产物。
 */

pluginManagement {
    repositories {
        gradlePluginPortal()
        mavenCentral()
    }
}

dependencyResolutionManagement {
    repositories {
        mavenCentral()
    }
}

rootProject.name = "ro-core"

include(":ro-core")

// ---------------------------------------------------------------------------
// 适配器 SPI 的唯一真源在 `ro/adapters/adapter-api`（`com.ro.adapters:adapter-api`）。
//
// 为什么用 composite build 而不是把源码复制一份 / 用 srcDir 内嵌：
//   - 复制 → 运行时 jar 与 adapter jar 各带一份 `com.ro.adapter.RoAdapter`，
//     同 classpath 上出现同包同名类 → JVM 抛 NoSuchMethodError / ClassFormatError，
//     且报错点离原因极远；
//   - srcDir 内嵌 → 效果一样糟：SPI 被再打进运行时 jar，重复问题原封不动。
//
// 所以运行时必须**依赖那个 artifact**，让 `com.ro.adapter` 包全仓只有一份定义。
// 依赖方向是单向的：adapters 不依赖 core，因此没有 composite 环。
// ---------------------------------------------------------------------------
includeBuild("../../adapters") {
    dependencySubstitution {
        substitute(module("com.ro.adapters:adapter-api")).using(project(":adapter-api"))
    }
}
