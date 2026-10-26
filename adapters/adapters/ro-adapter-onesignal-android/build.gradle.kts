plugins {
    kotlin("jvm")
}

description = "RO 适配器 · OneSignal · Android（adapter_id=4 / sdk_id=2）"

base {
    archivesName.set("ro-adapter-onesignal-android")
}

dependencies {
    api(project(":adapter-api"))
    compileOnly(project(":stubs"))
    testImplementation(project(":stubs"))
    testImplementation(project(":testkit"))
}

tasks.named<JavaExec>("roTest") {
    mainClass.set("com.ro.adapter.onesignal.android.OneSignalAndroidAdapterTest")
}
