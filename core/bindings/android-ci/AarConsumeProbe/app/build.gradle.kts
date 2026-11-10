// ⚠️ **import 必须写在 `plugins {}` 之前**，而且要用 import 而不是全限定名：
//    Gradle Kotlin DSL 里 `java` 解析成的是**工程的 `java` 扩展**，
//    不是 `java` 包 → `java.util.zip.ZipFile` 会报「Unresolved reference: util」。
import java.util.zip.ZipFile
import javax.xml.parsers.DocumentBuilderFactory
import org.w3c.dom.Element

plugins {
    id("com.android.application")
}

android {
    namespace = "com.ro.probe"
    compileSdk = 35
    defaultConfig {
        applicationId = "com.ro.probe"
        minSdk = 24
        targetSdk = 35
        versionCode = 1
        versionName = "0.1.0"
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    buildTypes {
        release {
            isMinifyEnabled = true
            proguardFiles(getDefaultProguardFile("proguard-android-optimize.txt"), "proguard-rules.pro")
        }
    }
}

// ---------------------------------------------------------------------------
// kotlin-stdlib 的版本 —— **从发布件自己的 POM 里读**，不写死。
//
// 为什么不写死：写死 = Kotlin 一升级，这个探针测的就是「客户根本不会有的组合」
// （POM 声明 2.3.0、探针仍拉 2.2.10），而门禁**照样绿** ——
// 那正是「静默漂移」：没有任何一处会红。
//
// 真源 = POM，因为**客户拿到的就是这份 POM**：
// Unity 没有依赖解析，客户必须自己放一份 stdlib jar，
// 放的版本得跟 POM 声明的一致 —— 探针要测的正是这个组合。
//
// 读不到 / POM 里没有 stdlib 依赖 → **当场失败**，不许退回某个默认值
// （退回默认值 = 悄悄退回「写死」的老路）。
// ---------------------------------------------------------------------------
val stdlibVersion: String = run {
    val mavenZip = file("libs/ro-core-android-maven.zip")
    if (!mavenZip.exists()) {
        throw GradleException(
            "缺少 ${mavenZip.path} —— 探针必须按发布件自己的 POM 声明的版本放 kotlin-stdlib；" +
                "不许写死版本号"
        )
    }
    val pomXml: String = ZipFile(mavenZip).use { zf ->
        val entry = zf.entries().asSequence().firstOrNull { it.name.endsWith(".pom") }
        if (entry == null) {
            throw GradleException(
                "${mavenZip.name} 里没有 .pom 条目 —— 端上 AAR 不含 stdlib，stdlib 必须由 POM 声明"
            )
        }
        zf.getInputStream(entry).bufferedReader(Charsets.UTF_8).readText()
    }
    val doc = DocumentBuilderFactory
        .newInstance()
        .newDocumentBuilder()
        .parse(pomXml.byteInputStream())
    val deps = doc.getElementsByTagName("dependency")
    var found = ""
    for (i in 0 until deps.length) {
        val dep = deps.item(i) as Element
        fun tag(name: String): String {
            val n = dep.getElementsByTagName(name)
            return if (n.length == 0) "" else n.item(0).textContent.trim()
        }
        if (tag("groupId") == "org.jetbrains.kotlin" && tag("artifactId") == "kotlin-stdlib") {
            found = tag("version")
        }
    }
    if (found.isEmpty()) {
        throw GradleException("发布件的 POM 里没有 org.jetbrains.kotlin:kotlin-stdlib 的依赖声明")
    }
    found
}

dependencies {
    // 门禁在跑之前把产出的 AAR 与它的 Maven 布局包一起拷进 app/libs/。
    implementation(files("libs/ro-core-android.aar"))
    // 端上 AAR **不含** kotlin-stdlib（塞进去会与客户自己的重复定义），
    // 所以这里显式声明 —— 版本来自上面那份 POM，与 AAR 的 POM 声明一致。
    implementation("org.jetbrains.kotlin:kotlin-stdlib:$stdlibVersion")
}
