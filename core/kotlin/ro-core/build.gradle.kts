/*
 * 别名子工程 `:ro-core` —— **不含任何源码**。
 *
 * 存在的唯一理由：CI 的门禁命令是 `:ro-core:build` / `:ro-core:test`，
 * 而 Gradle 要求 `:ro-core:xxx` 指向一个真实子工程（见 settings.gradle.kts 的说明）。
 * 真正的源码在根工程（core/kotlin/src/...）里，这里只做任务委托。
 */

plugins {
    java
}

tasks.named("build") {
    dependsOn(rootProject.tasks.named("build"))
}

tasks.named("check") {
    dependsOn(rootProject.tasks.named("check"))
}

tasks.named("test") {
    // 本工程没有测试源码；真正的测试跑在根工程的 roTest 上。
    dependsOn(rootProject.tasks.named("test"))
}
