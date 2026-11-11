import org.jetbrains.kotlin.gradle.dsl.JvmTarget
import org.jetbrains.kotlin.gradle.tasks.KotlinCompile
import org.gradle.api.tasks.SourceSetContainer

plugins {
    // Kotlin 2.2.10：本机 Gradle 缓存里已有该版本插件，离线可解析。
    kotlin("jvm") version "2.2.10" apply false
}

allprojects {
    group = "com.ro.adapters"
    // ⚠️ 这个版本**必须**与 `Cargo.toml` 的 `[workspace.package] version` 一致 ——
    //    适配器 SPI 的 jar（`adapter-api-${RO_VERSION}.jar`）是端上 AAR 的
    //    组装输入，构建脚本按那个名字**精确**查找。
    //    → 由门禁断言 17 机械核对。
    version = "0.1.1"
}

// ---------------------------------------------------------------------------
// JDK 版本闸门
//
// 编译目标固定为 JVM 17（kotlin jvmTarget / java release 17）。
// 如果 Gradle daemon 跑在更低的 JDK 上，产物会加载失败并报出难懂的
// 「class file version 错误」——这里提前给出可操作的报错。
// ---------------------------------------------------------------------------
if (!JavaVersion.current().isCompatibleWith(JavaVersion.VERSION_17)) {
    throw GradleException(
        """
        |RO 适配器层要求 JDK 17 或更高版本，当前 Gradle daemon 使用的是 ${JavaVersion.current()}。
        |请设置 JAVA_HOME 指向 JDK 17 后重试：
        |    Windows(cmd)      : set JAVA_HOME=D:\workspace\learn\ai\.toolchain\jdk-17.0.20.1+1
        |    Windows(PowerShell): `${'$'}env:JAVA_HOME='D:\workspace\learn\ai\.toolchain\jdk-17.0.20.1+1'
        |    POSIX             : export JAVA_HOME=/workspace/learn/ai/.toolchain/jdk-17.0.20.1+1
        |或者直接用转发脚本： ro/adapters/gradlew.cmd  (它会自动挑本机 JDK 17)
        """.trimMargin(),
    )
}

subprojects {
    plugins.withId("org.jetbrains.kotlin.jvm") {
        apply(plugin = "java-library")

        // ⚠️ 必须在这里把 SourceSetContainer **先取出来存成局部变量**：
        //    Task 自身也实现了 ExtensionAware，若在 tasks.register 的配置块里写
        //    extensions.getByType<SourceSetContainer>()，解析到的是 **任务自己的** extensions。
        val sourceSets = extensions.getByType<SourceSetContainer>()

        extensions.configure<JavaPluginExtension>("java") {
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

        // 测试进程的 stdout 必须是 UTF-8，否则中文报告在重定向到文件时会被
        // 按系统 ANSI 代码页解码成乱码。
        tasks.withType<JavaExec>().configureEach {
            jvmArgs("-Dfile.encoding=UTF-8")
        }

        // ---------------------------------------------------------------------
        // 测试约定（零第三方依赖）
        //
        // 为什么不用 kotlin("test")：kotlin-test / JUnit 都需要从远端解析，
        // 而本仓要求「离线可构建」。因此统一用 **纯 main() 运行器**：
        //   - 测试代码写在标准 test source set（src/test/kotlin）
        //   - 标准 test 任务禁用（没有 JUnit 引擎）
        //   - roTest 任务用 JavaExec 跑 main()
        // 用法：gradle :<module>:roTest
        // ---------------------------------------------------------------------
        tasks.named<Test>("test") {
            enabled = false
            description = "已禁用：RO 适配器测试由 roTest（main() 运行器）执行"
        }

        tasks.register<JavaExec>("roTest") {
            group = "verification"
            description = "运行基于 main() 的零依赖测试；mainClass 由各模块自行指定"
            classpath = sourceSets["test"].runtimeClasspath
            // 没有测试的模块（例如 adapter-api / stubs / testkit）直接跳过，
            // 而不是因为「没指定 mainClass」而失败。
            onlyIf { mainClass.getOrNull()?.isNotBlank() == true }
        }

        tasks.named("check") {
            dependsOn("roTest")
        }
    }
}

// 汇总任务：一次跑完全部适配器的测试。
tasks.register("roTestAll") {
    group = "verification"
    description = "运行全部模块的 roTest"
    // 用 provider 延迟求值：只有真正应用了 Kotlin JVM 插件的模块才有 roTest，
    // 像 `:adapters` 这种只做目录容器的中间工程没有。
    dependsOn(
        provider {
            subprojects
                .filter { it.plugins.hasPlugin("org.jetbrains.kotlin.jvm") }
                .map { "${it.path}:roTest" }
        },
    )
}
