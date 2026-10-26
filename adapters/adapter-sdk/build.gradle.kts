plugins {
    kotlin("jvm")
}

description = "RO 适配器开发模板（第三方复制后改名即可）"

// ---------------------------------------------------------------------------
// artifact 命名规范：`ro-adapter-<sdk>-<platform>`
//
// TODO(适配器作者)：把下面这行改成你自己的 artifact 名，
//   例如 ro-adapter-mytracker-android / ro-adapter-mytracker-ios
//   名字必须与 spec/adapter-enum.json 里登记的 artifact 完全一致，
//   否则构建期会报 E010 ADAPTER_MISSING。
// ---------------------------------------------------------------------------
base {
    archivesName.set("ro-adapter-template-android")
}

// ---------------------------------------------------------------------------
// 第三方 SDK 依赖
//
// 模板里用 `sdkStub` 这个 **独立 source set** 放一个最小的假 SDK，
// 用来演示「主代码只依赖 SDK 的入口形状」这件事：
//
//   - `compileOnly(files(sdkStub.output))`：主代码编译时能看到 SDK 符号，
//     但 **替身不进产物**（与真实接入时用 `compileOnly(真实SDK)` 完全同构）；
//   - 真实接入时：删掉 `src/stub/`，把 compileOnly 换成
//     `compileOnly("com.vendor:mytracker:<version>")` 或 `implementation(...)`。
//
// TODO(适配器作者)：换成你 SDK 的真实坐标。
// ---------------------------------------------------------------------------
val sdkStub by sourceSets.creating

// Kotlin source set 的默认源目录是 `src/sdkStub/kotlin`，
// 这里把替身放在 `src/stub/kotlin`（名字更直白），需要显式接进来。
extensions.configure<org.jetbrains.kotlin.gradle.dsl.KotlinJvmProjectExtension>("kotlin") {
    sourceSets.getByName("sdkStub").kotlin.srcDir("src/stub/kotlin")
}

dependencies {
    api(project(":adapter-api"))
    compileOnly(files(sdkStub.output))
    testImplementation(files(sdkStub.output))
    testImplementation(project(":testkit"))
}

tasks.named<JavaExec>("roTest") {
    mainClass.set("com.ro.adapter.template.TemplateAdapterTest")
}
