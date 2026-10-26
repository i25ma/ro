plugins {
    kotlin("jvm")
}

description = "RO 适配器 · AppLovin MAX · iOS 契约锚点（adapter_id=3 / sdk_id=1）"

base {
    archivesName.set("ro-adapter-max-ios")
}

dependencies {
    api(project(":adapter-api"))
    compileOnly(project(":stubs"))
    testImplementation(project(":stubs"))
    testImplementation(project(":testkit"))
}

tasks.named<JavaExec>("roTest") {
    mainClass.set("com.ro.adapter.max.ios.MaxIosAdapterTest")
}
