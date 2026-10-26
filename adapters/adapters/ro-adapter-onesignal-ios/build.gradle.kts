plugins {
    kotlin("jvm")
}

description = "RO 适配器 · OneSignal · iOS 契约锚点（adapter_id=5 / sdk_id=2）"

base {
    archivesName.set("ro-adapter-onesignal-ios")
}

dependencies {
    api(project(":adapter-api"))
    compileOnly(project(":stubs"))
    testImplementation(project(":stubs"))
    testImplementation(project(":testkit"))
}

tasks.named<JavaExec>("roTest") {
    mainClass.set("com.ro.adapter.onesignal.ios.OneSignalIosAdapterTest")
}
