plugins {
    kotlin("jvm")
}

description = "RO 适配器 · Firebase Analytics · Android（adapter_id=6 / sdk_id=3）"

base {
    archivesName.set("ro-adapter-firebase-analytics-android")
}

dependencies {
    api(project(":adapter-api"))
    compileOnly(project(":stubs"))
    testImplementation(project(":stubs"))
    testImplementation(project(":testkit"))
}

tasks.named<JavaExec>("roTest") {
    mainClass.set("com.ro.adapter.firebase.android.FirebaseAnalyticsAndroidAdapterTest")
}
