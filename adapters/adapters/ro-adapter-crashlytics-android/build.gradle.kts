plugins {
    kotlin("jvm")
}

description = "RO 适配器 · Firebase Crashlytics · Android（adapter_id=8 / sdk_id=4）"

base {
    archivesName.set("ro-adapter-crashlytics-android")
}

dependencies {
    api(project(":adapter-api"))
    compileOnly(project(":stubs"))
    testImplementation(project(":stubs"))
    testImplementation(project(":testkit"))
}

tasks.named<JavaExec>("roTest") {
    mainClass.set("com.ro.adapter.crashlytics.android.CrashlyticsAndroidAdapterTest")
}
