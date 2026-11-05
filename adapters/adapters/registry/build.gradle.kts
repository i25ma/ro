plugins {
    kotlin("jvm")
}

description = "RO 适配器注册表（构建期生成风格，运行时零反射）"

base {
    archivesName.set("ro-adapter-registry")
}

dependencies {
    api(project(":adapter-api"))
    // 注册表依赖全部适配器：未使用的 SDK 依然 **不进最终包体**——
    // 因为每个适配器是独立 artifact，由宿主按需选择依赖哪几个。
    api(project(":adapters:ro-adapter-appsflyer-android"))
    api(project(":adapters:ro-adapter-appsflyer-ios"))
    api(project(":adapters:ro-adapter-max-android"))
    api(project(":adapters:ro-adapter-max-ios"))
    api(project(":adapters:ro-adapter-onesignal-android"))
    api(project(":adapters:ro-adapter-onesignal-ios"))
    api(project(":adapters:ro-adapter-firebase-analytics-android"))
    api(project(":adapters:ro-adapter-firebase-analytics-ios"))
    api(project(":adapters:ro-adapter-crashlytics-android"))
}
