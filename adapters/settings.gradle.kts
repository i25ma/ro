// RO 适配器层独立构建（不依赖 ro 的其它构建）。
//
// 结构：
//   :adapter-api                      共享接口（RoAdapter / RoContext / 工厂 / 声明元数据）
//   :stubs                            第三方 SDK 的「编译期替身」，不进产物
//   :testkit                          零依赖测试工具（断言 + main() 运行器）
//   :adapters:ro-adapter-<sdk>-<plat> 真实适配器，每个 SDK×平台一个独立 artifact
//   :adapters:registry                构建期生成的注册表（零反射）
//   :conformance                      一致性套件（C1–C7）+ 静态扫描器
//   :adapter-sdk                      第三方写新适配器的模板工程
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

rootProject.name = "ro-adapters"

include(":adapter-api")
include(":stubs")
include(":testkit")
include(":conformance")
include(":adapter-sdk")

include(":adapters:registry")
include(":adapters:ro-adapter-appsflyer-android")
include(":adapters:ro-adapter-appsflyer-ios")
include(":adapters:ro-adapter-max-android")
include(":adapters:ro-adapter-max-ios")
include(":adapters:ro-adapter-onesignal-android")
include(":adapters:ro-adapter-onesignal-ios")
include(":adapters:ro-adapter-firebase-analytics-android")
include(":adapters:ro-adapter-firebase-analytics-ios")
include(":adapters:ro-adapter-crashlytics-android")
