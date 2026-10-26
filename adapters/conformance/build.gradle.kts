plugins {
    kotlin("jvm")
}

description = "RO 适配器一致性套件（C1–C7）+ 静态源码扫描器"

dependencies {
    implementation(project(":adapter-api"))
    implementation(project(":adapters:registry"))
    // stub 只在编译期与测试期可见（扫描器要能识别 stub 符号，但不进产物）。
    compileOnly(project(":stubs"))
    testImplementation(project(":stubs"))
    testImplementation(project(":testkit"))
}

tasks.named<JavaExec>("roTest") {
    mainClass.set("com.ro.conformance.ConformanceAllTest")
    // 工作目录固定在 `ro/` 根，便于定位 spec/sdk-enum.json 等规范文件。
    workingDir = rootProject.projectDir.parentFile
}
