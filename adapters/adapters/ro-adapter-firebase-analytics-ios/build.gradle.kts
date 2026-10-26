plugins {
    kotlin("jvm")
}

description = "RO 适配器 · Firebase Analytics · iOS 契约锚点（adapter_id=7 / sdk_id=3）"

base {
    archivesName.set("ro-adapter-firebase-analytics-ios")
}

dependencies {
    api(project(":adapter-api"))
    compileOnly(project(":stubs"))
    testImplementation(project(":stubs"))
    testImplementation(project(":testkit"))
}

tasks.named<JavaExec>("roTest") {
    mainClass.set("com.ro.adapter.firebase.ios.FirebaseAnalyticsIosAdapterTest")
}
