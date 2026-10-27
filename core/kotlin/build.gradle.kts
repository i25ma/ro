import org.gradle.api.tasks.SourceSetContainer
import org.jetbrains.kotlin.gradle.dsl.JvmTarget
import org.jetbrains.kotlin.gradle.tasks.KotlinCompile

plugins {
    // Kotlin 2.2.10：本机 Gradle 缓存里已有该版本插件，离线可解析。
    kotlin("jvm") version "2.2.10"
}

group = "com.ro.core"
version = "0.1.0"

repositories {
    mavenCentral()
}

dependencies {
    // 适配器 SPI（`com.ro.adapter.*`）的**唯一真源**在 `ro/adapters/adapter-api`。
    // 这里是**依赖**那个 artifact，不是复制源码——理由见 settings.gradle.kts 的说明。
    // `com.ro.adapter` 包全仓只允许存在一份定义。
    implementation("com.ro.adapters:adapter-api:0.1.0")
}

// ⚠️ 必须先把 SourceSetContainer 取出来存成局部变量：
//    Task 自身也实现了 ExtensionAware，若在 tasks.register 的配置块里写
//    extensions.getByType<SourceSetContainer>()，解析到的是 **任务自己的** extensions。
val sourceSets = extensions.getByType<SourceSetContainer>()

java {
    sourceCompatibility = JavaVersion.VERSION_17
    targetCompatibility = JavaVersion.VERSION_17
}

tasks.withType<KotlinCompile>().configureEach {
    compilerOptions {
        jvmTarget.set(JvmTarget.JVM_17)
    }
}

tasks.withType<JavaCompile>().configureEach {
    options.encoding = "UTF-8"
}

// ---------------------------------------------------------------------------
// 测试约定（零第三方依赖）
//
// 为什么不用 kotlin("test")：kotlin-test / JUnit 都需要从远端解析，
// 而本仓要求「离线可构建」（本机 Gradle 缓存里只有 kotlin-stdlib，没有 kotlin-test /
// junit-platform-engine）。因此统一用 **纯 main() 运行器**：
//   - 测试代码写在标准 test source set（src/test/kotlin）
//   - 标准 test 任务不执行（没有 JUnit 引擎），但 **依赖** roTest
//   - roTest 用 JavaExec 跑 main()，断言失败 → 退出码非 0 → Gradle 构建失败
// 于是 `gradle test` / `gradle build` / `gradle check` 都会真正跑测试。
// ---------------------------------------------------------------------------
tasks.named<Test>("test") {
    // 本机没有 JUnit 引擎（离线解析不了 kotlin-test / junit-platform-engine），
    // 所以标准 Test 任务 **不执行**：把它的扫描目录与 classpath 清空，
    // 让它变成 NO-SOURCE（而不是「扫到一堆类却跑不起来」）。
    // 真正的测试由 roTest 跑（见下），两者通过 dependsOn 串起来。
    testClassesDirs = files()
    classpath = files()
    dependsOn("roTest")
    description = "标准 Test 任务（无 JUnit 引擎，实际测试由 roTest 执行）"
}

tasks.register<JavaExec>("roTest") {
    group = "verification"
    description = "运行基于 main() 的零依赖测试套件（含 golden vectors 与源码自检）"
    classpath = sourceSets["test"].runtimeClasspath
    mainClass.set("com.ro.testkit.RoTestMainKt")
    // 把源码根目录告诉测试：源码自检测试要读 .kt 源文件本身。
    systemProperty("ro.test.sourceRoot", file("src/main/kotlin").absolutePath)
    systemProperty("ro.test.moduleRoot", projectDir.absolutePath)
}

tasks.register<JavaExec>("goldenRun") {
    group = "verification"
    description = "golden runner：读入 vectors.json，跑自己的 Core，输出规范化结果"
    classpath = sourceSets["main"].runtimeClasspath
    mainClass.set("com.ro.golden.GoldenRunnerKt")
}

tasks.register<JavaExec>("eventIdRun") {
    group = "verification"
    description = "event_id runner：读入冻结向量，跑自己的 EventId，输出规范化结果（遥测规范 §5.1）"
    classpath = sourceSets["main"].runtimeClasspath
    mainClass.set("com.ro.golden.EventIdRunnerKt")
}

tasks.named("check") {
    dependsOn("roTest")
}
