import org.gradle.api.tasks.SourceSetContainer
import org.jetbrains.kotlin.gradle.dsl.JvmTarget
import org.jetbrains.kotlin.gradle.tasks.KotlinCompile

plugins {
    // Kotlin 2.2.10：本机 Gradle 缓存里已有该版本插件，离线可解析。
    kotlin("jvm") version "2.2.10"
}

group = "com.ro.core"
// ⚠️ 这个版本**必须**与 `Cargo.toml` 的 `[workspace.package] version` 一致 ——
//    `scripts/build-android-artifacts.sh` 按 `ro-core-${RO_VERSION}.jar` **精确**
//    查找产物，版本对不上就是「找不到端上 Core 的 jar」。
//    → 由门禁断言 17 机械核对（别靠人记得两处一起改）。
version = "0.1.1"

repositories {
    mavenCentral()
}

dependencies {
    // 适配器 SPI（`com.ro.adapter.*`）的**唯一真源**在 `ro/adapters/adapter-api`。
    // 这里是**依赖**那个 artifact，不是复制源码——理由见 settings.gradle.kts 的说明。
    // `com.ro.adapter` 包全仓只允许存在一份定义。
    implementation("com.ro.adapters:adapter-api:0.1.1")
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

// ---------------------------------------------------------------------------
// 覆盖率（T1.2：语句覆盖率 ≥90%）
//
// ⚠️ **JaCoCo 不进仓**：它是带自己许可证的二进制，而且公开仓要求「离线可构建」。
// 需要覆盖率时用环境变量 `RO_JACOCO_AGENT`（或 `-Dro.jacoco.agent=`）指向本机的
// jacoco agent jar；**没有它 → 这一环 SKIP**（由 CI 的 kotlin coverage job 闭合）。
//
// `RO_JACOCO_CLI` 指向 CLI jar（生成报告用）。
// **没给就复用 agent 那个路径** —— 但要注意：发行版里 agent 与 CLI 是**两个独立的 jar**
// （`lib/jacocoagent.jar` / `lib/jacococli.jar`；`org.jacoco:jacoco` 只发布 `.pom` 与 `.zip`，
// 没有「agent + CLI 合一」的 jar），所以本机 / CI 都**两个都给**。
//
// ⚠️ **为什么用 `providers.*` 而不是 `System.getenv()`**：
// Gradle **daemon 的环境变量是它启动时的快照**——daemon 复用期间，
// 客户端新设的 `RO_JACOCO_AGENT` **不会**被刷新。
// 于是「worker 在没设变量的环境里起过 daemon → 后来的构建复用了它」
// 就会读到**旧值或空值**，症状是「明明设了变量却报『没有 JaCoCo』」，
// 或者更糟：**静默用错了一个 jar**。
//
// ⚠️ **三种「属性」不是一回事**（踩过）：
// · `-Dfoo=bar` → **系统属性** → `providers.systemProperty("foo")`；
//   **不是** `providers.gradleProperty()`（那个只认 `-Pfoo=bar` 与 `gradle.properties`）。
// · `-Pfoo=bar` → **项目属性** → `providers.gradleProperty("foo")`。
// · `RO_FOO=bar` → **环境变量** → `providers.environmentVariable("FOO")`。
// `providers.systemProperty` 走的是**每次构建的参数**，不受 daemon 快照影响 ——
// 所以门禁脚本用 `-D` 显式传路径。
val jacocoAgent: String? =
    providers.systemProperty("ro.jacoco.agent").orNull?.takeIf { it.isNotBlank() }
        ?: providers.gradleProperty("ro.jacoco.agent").orNull?.takeIf { it.isNotBlank() }
        ?: providers.environmentVariable("RO_JACOCO_AGENT").orNull?.takeIf { it.isNotBlank() }
        ?: System.getenv("RO_JACOCO_AGENT")?.takeIf { it.isNotBlank() }
val jacocoCli: String? =
    providers.systemProperty("ro.jacoco.cli").orNull?.takeIf { it.isNotBlank() }
        ?: providers.gradleProperty("ro.jacoco.cli").orNull?.takeIf { it.isNotBlank() }
        ?: providers.environmentVariable("RO_JACOCO_CLI").orNull?.takeIf { it.isNotBlank() }
        ?: System.getenv("RO_JACOCO_CLI")?.takeIf { it.isNotBlank() }
        ?: jacocoAgent

val coverageExec = layout.buildDirectory.file("jacoco/jacoco.exec")
val coverageXml = layout.buildDirectory.file("jacoco/jacoco.xml")
val coverageHtml = layout.buildDirectory.file("jacoco/html")

tasks.register<JavaExec>("roTest") {
    group = "verification"
    description = "运行基于 main() 的零依赖测试套件（含 golden vectors 与源码自检）"
    classpath = sourceSets["test"].runtimeClasspath
    mainClass.set("com.ro.testkit.RoTestMainKt")
    // 把源码根目录告诉测试：源码自检测试要读 .kt 源文件本身。
    systemProperty("ro.test.sourceRoot", file("src/main/kotlin").absolutePath)
    systemProperty("ro.test.moduleRoot", projectDir.absolutePath)
    // 覆盖率 agent：**只在本机装了 JaCoCo 时**挂上去。
    // 没装 → 这一环不挂，测试照常跑（覆盖率那件事交给 CI）。
    if (jacocoAgent != null) {
        val dest = coverageExec.get().asFile.absolutePath
        jvmArgs("-javaagent:${jacocoAgent}=destfile=${dest}")
        systemProperty("ro.jacoco.exec", dest)
    }
}

/**
 * 生成 JaCoCo 覆盖率报告（XML + HTML）。
 *
 * 与 [roTest] 的关系：**必须先跑 roTest**（`dependsOn`）——
 * 覆盖率数据是 agent 在**测试进程里**写出来的，没有那次运行就没有 `.exec` 文件。
 */
tasks.register<Exec>("jacocoReport") {
    group = "verification"
    description = "生成 JaCoCo 覆盖率报告（XML + HTML）；需要 RO_JACOCO_AGENT"
    dependsOn("roTest")
    val agent = jacocoAgent
    val cli = jacocoCli
    val execFile = coverageExec.get().asFile
    val xmlFile = coverageXml.get().asFile
    val htmlDir = coverageHtml.get().asFile
    val classesDir = layout.buildDirectory.dir("classes/kotlin/main").get().asFile
    val sourcesDir = file("src/main/kotlin")
    doFirst {
        if (agent == null || cli == null) {
            throw GradleException(
                "没有 JaCoCo：请用环境变量 RO_JACOCO_AGENT（与 RO_JACOCO_CLI）指向 jacoco 的 jar"
            )
        }
        if (!execFile.isFile) {
            throw GradleException("没有覆盖率数据：$execFile 不存在（roTest 是不是没挂上 agent？）")
        }
        xmlFile.parentFile.mkdirs()
        commandLine(
            "${System.getProperty("java.home")}/bin/java",
            "-jar", cli,
            "report", execFile.absolutePath,
            "--classfiles", classesDir.absolutePath,
            "--sourcefiles", sourcesDir.absolutePath,
            "--xml", xmlFile.absolutePath,
            "--html", htmlDir.absolutePath,
        )
    }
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

tasks.register<JavaExec>("planRun") {
    group = "verification"
    description = "plan runner：读入 plan 冻结向量，跑自己的 PlanLoader，输出规范化结果（JSON Lines）"
    classpath = sourceSets["main"].runtimeClasspath
    mainClass.set("com.ro.golden.PlanRunnerKt")
}

tasks.named("check") {
    dependsOn("roTest")
}

// ---------------------------------------------------------------------------
// 发布件元数据（T5.3 起的 Android 发布链用）
//
// 为什么需要它
// ------------
// 端上 AAR 的 Maven POM 必须声明 `org.jetbrains.kotlin:kotlin-stdlib` 的**准确版本**。
// 而那个版本是 **Gradle 解析出来的** —— 写死在脚本里 = 迟早漂移，
// 而漂移之后的失败形态是**静默**的：客户那边 Gradle 解析不到那个版本，
// 或者解析到一个与 AAR 里的字节不匹配的版本 → 运行时 `NoSuchMethodError`。
//
// ⚠️ **不许从 Kotlin 插件版本反推**：插件版本与 stdlib 版本**不是**一回事
//    （插件可以带自己的 stdlib 依赖图），反推 = 假设。
//    这里读的是**解析后**的 `runtimeClasspath`，也就是「真正会被带进产物的那个版本」。
//
// 输出：`build/ro-publish-metadata.properties`（`key=value` 每行一条）。
//    读它的人：`tools/build_android_artifacts.py`。
// ---------------------------------------------------------------------------
tasks.register("roPublishMetadata") {
    group = "publishing"
    description = "产出发布件元数据（版本号 + 解析出的 kotlin-stdlib 版本）"
    val outFile = layout.buildDirectory.file("ro-publish-metadata.properties")
    val projectVersion = project.version.toString()
    outputs.file(outFile)
    doLast {
        val cfg = configurations.getByName("runtimeClasspath")
        val stdlibVersion = cfg.incoming.resolutionResult.allComponents
            .mapNotNull { it.id as? org.gradle.api.artifacts.component.ModuleComponentIdentifier }
            .firstOrNull { it.group == "org.jetbrains.kotlin" && it.module == "kotlin-stdlib" }
            ?.version
        if (stdlibVersion.isNullOrBlank()) {
            throw GradleException(
                "解析不到 org.jetbrains.kotlin:kotlin-stdlib 的版本 —— " +
                "端上 POM 必须声明它（Kotlin 字节码依赖 stdlib），" +
                "拿不到版本就不能产出可发布的 AAR"
            )
        }
        val target = outFile.get().asFile
        target.parentFile.mkdirs()
        target.writeText(
            buildString {
                append("version=").append(projectVersion).append("\n")
                append("kotlinStdlibVersion=").append(stdlibVersion).append("\n")
            },
            Charsets.UTF_8,
        )
        logger.lifecycle("发布件元数据：${target.absolutePath}（stdlib=${stdlibVersion}）")
    }
}
