plugins {
    kotlin("jvm")
}

description = "RO 适配器 · AppLovin MAX · Android（adapter_id=2 / sdk_id=1）"

base {
    archivesName.set("ro-adapter-max-android")
}

dependencies {
    api(project(":adapter-api"))
    compileOnly(project(":stubs"))
    testImplementation(project(":stubs"))
    testImplementation(project(":testkit"))
}

tasks.named<JavaExec>("roTest") {
    mainClass.set("com.ro.adapter.max.android.MaxAndroidAdapterTest")
}
