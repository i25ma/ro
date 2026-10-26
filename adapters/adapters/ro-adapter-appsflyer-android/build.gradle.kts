plugins {
    kotlin("jvm")
}

description = "RO 适配器 · AppsFlyer · Android（adapter_id=0 / sdk_id=0）"

base {
    archivesName.set("ro-adapter-appsflyer-android")
}

dependencies {
    api(project(":adapter-api"))
    // 第三方 SDK **只在编译期可见**：替身不进产物，也不传递给下游工程。
    compileOnly(project(":stubs"))
    // 测试运行时替身必须在场。
    testImplementation(project(":stubs"))
    testImplementation(project(":testkit"))
}

tasks.named<JavaExec>("roTest") {
    mainClass.set("com.ro.adapter.appsflyer.android.AppsFlyerAndroidAdapterTest")
}
