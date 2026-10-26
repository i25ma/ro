plugins {
    kotlin("jvm")
}

description = "RO 适配器 · AppsFlyer · iOS 契约锚点（adapter_id=1 / sdk_id=0）"

base {
    archivesName.set("ro-adapter-appsflyer-ios")
}

dependencies {
    api(project(":adapter-api"))
    compileOnly(project(":stubs"))
    testImplementation(project(":stubs"))
    testImplementation(project(":testkit"))
}

tasks.named<JavaExec>("roTest") {
    mainClass.set("com.ro.adapter.appsflyer.ios.AppsFlyerIosAdapterTest")
}
