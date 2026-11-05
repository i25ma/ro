package com.ro.conformance

import com.google.firebase.analytics.FirebaseAnalytics
import com.google.firebase.crashlytics.FirebaseCrashlytics
import com.ro.adapter.RoAdapter
import com.ro.adapter.RoAdapterException
import com.ro.adapter.RoContext
import com.ro.adapter.RoPlatform
import com.ro.adapter.appsflyer.android.AppsFlyerAndroidAdapter
import com.ro.adapter.appsflyer.ios.AppsFlyerIosAdapter
import com.ro.adapter.crashlytics.android.CrashlyticsAndroidAdapter
import com.ro.adapter.firebase.android.FirebaseAnalyticsAndroidAdapter
import com.ro.adapter.firebase.ios.FirebaseAnalyticsIosAdapter
import com.ro.adapter.max.android.MaxAndroidAdapter
import com.ro.adapter.max.ios.MaxIosAdapter
import com.ro.adapter.onesignal.android.OneSignalAndroidAdapter
import com.ro.adapter.onesignal.ios.OneSignalIosAdapter
import com.ro.adapter.registry.RoAdapterRegistry
import com.appsflyer.AppsFlyerLib as AndroidAppsFlyerLib
import com.applovin.sdk.AppLovinSdk
import com.onesignal.OneSignal as AndroidOneSignal
import com.ro.stub.ios.applovin.ALSdk
import com.ro.stub.ios.appsflyer.AppsFlyerLib as IosAppsFlyerLib
import com.ro.stub.ios.firebase.FIRAnalytics
import com.ro.stub.ios.onesignal.OneSignal as IosOneSignal
import java.io.File

/**
 * 一致性检查结果。
 *
 * @param rule    C1 / C2 / C3 / C7（自动化）或 C4 / C5 / C6（静态扫描）
 * @param subject 被检查对象（适配器名 / 模块名）
 * @param passed  是否通过
 * @param detail  说明
 */
data class CheckResult(
    val rule: String,
    val subject: String,
    val passed: Boolean,
    val detail: String,
)

/** conformance 报告。 */
data class ConformanceReport(
    val results: List<CheckResult>,
    val violations: List<Violation>,
) {
    val failed: List<CheckResult> get() = results.filter { !it.passed }
    val passedCount: Int get() = results.count { it.passed }
    val ok: Boolean get() = failed.isEmpty() && violations.isEmpty()

    fun render(): String {
        val sb = StringBuilder()
        sb.appendLine()
        sb.appendLine("================ RO 适配器 conformance 报告 ================")
        sb.appendLine()
        for (rule in listOf("C1", "C2", "C3", "C7")) {
            sb.appendLine("--- $rule ---")
            results.filter { it.rule == rule }.forEach {
                sb.appendLine("  [${if (it.passed) "PASS" else "FAIL"}] ${it.subject}：${it.detail}")
            }
            sb.appendLine()
        }
        sb.appendLine("--- C4 / C5 / C6（静态扫描） ---")
        if (violations.isEmpty()) {
            sb.appendLine("  [PASS] 未发现违规")
        } else {
            violations.forEach { sb.appendLine("  $it") }
        }
        sb.appendLine()
        sb.appendLine("--- 人工评审项（自动化无法覆盖） ---")
        sb.appendLine("  C4 语义 / C5 语义 / C6 语义 / C2 真机复核：见 conformance/MANUAL-REVIEW.md")
        sb.appendLine("  ⚠️ 自动化只覆盖 C1/C2/C3/C7。**通过 conformance 不等于不存在门闩绕过。**")
        sb.appendLine()
        sb.appendLine("汇总：通过 ${passedCount} / 失败 ${failed.size} / 扫描违例 ${violations.size}")
        sb.append("=============================================================")
        return sb.toString()
    }
}

/** 对某个替身 SDK 的控制（重置 / 制造异常）。 */
private class StubHandle(
    val reset: () -> Unit,
    val armFailure: () -> Unit,
)

/** 被测适配器。 */
private data class AdapterUnderTest(
    val module: String,
    val adapterId: Int,
    val sdkKey: String,
    val platform: RoPlatform,
    val create: () -> RoAdapter,
    val stub: StubHandle,
)

/**
 * conformance 套件（spec/adapter-interface.md §8）。
 *
 * | # | 检查 | 本仓实现方式 |
 * |---|---|---|
 * | C1 | `sdkId` 与 adapter-enum.json 一致 | **自动化**：与 `spec/` 下的枚举文件交叉校验（编号、artifact、平台、初始化锚点） |
 * | C2 | `requiresMainThread` 声明 | **自动化**：与「评审基线」表比对；真机复核仍需人工 |
 * | C3 | init 可抛异常 | **自动化**：让替身 SDK 抛异常，验证异常能穿出适配器 |
 * | C4 | init 不自行判断同意状态 | **静态扫描** + 人工评审 |
 * | C5 | init 不读系统时钟 | **静态扫描** + 人工评审 |
 * | C6 | init 内不调其它 SDK | **静态扫描** + 人工评审 |
 * | C7 | 重复 init 安全 | **自动化**：连续调用两次不崩 |
 */
class ConformanceSuite(private val layout: RoRepoLayout) {

    private val scanner = SourceScanner()
    private val results = mutableListOf<CheckResult>()
    private val violations = mutableListOf<Violation>()

    private val sdkSpecs: Map<Int, SdkSpec>
    private val adapterSpecs: Map<Int, AdapterSpec>

    init {
        val sdkJson = MiniJson.parseFile(layout.sdkEnumFile)
        sdkSpecs = sdkJson.arr("sdks").associateBy { it.int("sdk_id")!! }
            .mapValues { (_, json) ->
                SdkSpec(
                    sdkId = json.int("sdk_id")!!,
                    id = json.str("id")!!,
                    anchors = json.arr("init_anchors").associateBy { it.str("platform")!! }
                        .mapValues { (_, anchor) ->
                            Anchor(
                                symbol = anchor.str("symbol")!!,
                                method = anchor.str("method")!!,
                                signature = anchor.str("signature")!!,
                            )
                        },
                )
            }

        val adapterJson = MiniJson.parseFile(layout.adapterEnumFile)
        adapterSpecs = adapterJson.arr("adapters").associateBy { it.int("adapter_id")!! }
            .mapValues { (_, json) ->
                AdapterSpec(
                    adapterId = json.int("adapter_id")!!,
                    artifact = json.str("artifact")!!,
                    sdkId = json.int("sdk_id")!!,
                    platform = json.str("platform")!!,
                )
            }
    }

    private data class SdkSpec(val sdkId: Int, val id: String, val anchors: Map<String, Anchor>)

    private data class Anchor(val symbol: String, val method: String, val signature: String)

    private data class AdapterSpec(val adapterId: Int, val artifact: String, val sdkId: Int, val platform: String)

    /**
     * C2 的 **评审基线**。
     *
     * ⚠️ 这张表是 **人工评审的结论**，不是从代码推导出来的。
     * 自动化只能保证「声明值 == 评审基线」；基线本身是否与真机约束相符，
     * 仍需在真机上复核（见 MANUAL-REVIEW.md）。
     */
    private val reviewedMainThreadExpectation: Map<Int, Boolean> = mapOf(
        0 to false, // AppsFlyer Android —— init 不要求主线程
        1 to false, // AppsFlyer iOS    —— start 不要求主线程
        2 to false, // MAX Android      —— 主计划 T3.4：初始化移出主线程
        3 to false, // MAX iOS          —— 同上
        4 to false, // OneSignal Android —— init 立即返回，注册由 SDK 后台处理
        5 to false, // OneSignal iOS     —— 同上
        6 to false, // Firebase Android  —— getInstance 触发的是懒初始化（磁盘 I/O）
        7 to false, // Firebase iOS      —— configure 同理
        8 to false, // Crashlytics Android —— getInstance 触发懒初始化（加载 native 采集库 + 读磁盘配置）
    )

    private fun adaptersUnderTest(): List<AdapterUnderTest> = listOf(
        AdapterUnderTest(
            module = "ro-adapter-appsflyer-android",
            adapterId = 0,
            sdkKey = SdkSymbolTable.APPSFLYER,
            platform = RoPlatform.ANDROID,
            create = { AppsFlyerAndroidAdapter() },
            stub = StubHandle(
                reset = { AndroidAppsFlyerLib.reset() },
                armFailure = { AndroidAppsFlyerLib.failure = IllegalStateException(CONFORMANCE_BOOM) },
            ),
        ),
        AdapterUnderTest(
            module = "ro-adapter-appsflyer-ios",
            adapterId = 1,
            sdkKey = SdkSymbolTable.APPSFLYER,
            platform = RoPlatform.IOS,
            create = { AppsFlyerIosAdapter() },
            stub = StubHandle(
                reset = { IosAppsFlyerLib.reset() },
                armFailure = { IosAppsFlyerLib.failure = IllegalStateException(CONFORMANCE_BOOM) },
            ),
        ),
        AdapterUnderTest(
            module = "ro-adapter-max-android",
            adapterId = 2,
            sdkKey = SdkSymbolTable.MAX,
            platform = RoPlatform.ANDROID,
            create = { MaxAndroidAdapter() },
            stub = StubHandle(
                reset = { AppLovinSdk.reset() },
                armFailure = { AppLovinSdk.failure = IllegalStateException(CONFORMANCE_BOOM) },
            ),
        ),
        AdapterUnderTest(
            module = "ro-adapter-max-ios",
            adapterId = 3,
            sdkKey = SdkSymbolTable.MAX,
            platform = RoPlatform.IOS,
            create = { MaxIosAdapter() },
            stub = StubHandle(
                reset = { ALSdk.reset() },
                armFailure = { ALSdk.failure = IllegalStateException(CONFORMANCE_BOOM) },
            ),
        ),
        AdapterUnderTest(
            module = "ro-adapter-onesignal-android",
            adapterId = 4,
            sdkKey = SdkSymbolTable.ONESIGNAL,
            platform = RoPlatform.ANDROID,
            create = { OneSignalAndroidAdapter() },
            stub = StubHandle(
                reset = { AndroidOneSignal.reset() },
                armFailure = { AndroidOneSignal.failure = IllegalStateException(CONFORMANCE_BOOM) },
            ),
        ),
        AdapterUnderTest(
            module = "ro-adapter-onesignal-ios",
            adapterId = 5,
            sdkKey = SdkSymbolTable.ONESIGNAL,
            platform = RoPlatform.IOS,
            create = { OneSignalIosAdapter() },
            stub = StubHandle(
                reset = { IosOneSignal.reset() },
                armFailure = { IosOneSignal.failure = IllegalStateException(CONFORMANCE_BOOM) },
            ),
        ),
        AdapterUnderTest(
            module = "ro-adapter-firebase-analytics-android",
            adapterId = 6,
            sdkKey = SdkSymbolTable.FIREBASE_ANALYTICS,
            platform = RoPlatform.ANDROID,
            create = { FirebaseAnalyticsAndroidAdapter() },
            stub = StubHandle(
                reset = { FirebaseAnalytics.reset() },
                armFailure = { FirebaseAnalytics.failure = IllegalStateException(CONFORMANCE_BOOM) },
            ),
        ),
        AdapterUnderTest(
            module = "ro-adapter-firebase-analytics-ios",
            adapterId = 7,
            sdkKey = SdkSymbolTable.FIREBASE_ANALYTICS,
            platform = RoPlatform.IOS,
            create = { FirebaseAnalyticsIosAdapter() },
            stub = StubHandle(
                reset = { FIRAnalytics.reset() },
                armFailure = { FIRAnalytics.failure = IllegalStateException(CONFORMANCE_BOOM) },
            ),
        ),
        AdapterUnderTest(
            module = "ro-adapter-crashlytics-android",
            adapterId = 8,
            sdkKey = SdkSymbolTable.CRASHLYTICS,
            platform = RoPlatform.ANDROID,
            create = { CrashlyticsAndroidAdapter() },
            stub = StubHandle(
                reset = { FirebaseCrashlytics.reset() },
                armFailure = { FirebaseCrashlytics.failure = IllegalStateException(CONFORMANCE_BOOM) },
            ),
        ),
    )

    /**
     * 本套件 **实际覆盖** 的 adapter_id 集合。
     *
     * ⚠️ 这不是「自证」：conformance 的测试会拿它与
     *    `RoAdapterRegistry.registeredAdapterIds` **逐个比对** ——
     *    注册表里有、而这里没有的适配器（**逃逸**）会让那条断言报红。
     */
    val coveredAdapterIds: Set<Int>
        get() = adaptersUnderTest().map { it.adapterId }.toSet()

    /**
     * 被测适配器的「模块名 -> SDK key」映射。
     *
     * ⚠️ 扫描器自检（SourceScannerTest）**复用这一份**，而不是自己再写一份模块清单 ——
     *    两份清单迟早会漂，而漂掉的那一份会让「真实适配器全部通过扫描」这条断言
     *    悄悄少扫一个模块。
     */
    val scannedModules: Map<String, String>
        get() = adaptersUnderTest().associate { it.module to it.sdkKey }

    fun run(): ConformanceReport {
        val adapters = adaptersUnderTest()

        adapters.forEach { checkC1(it) }
        adapters.forEach { checkC2(it) }
        adapters.forEach { checkC3(it) }
        adapters.forEach { checkC7(it) }
        checkRegistry(adapters)
        scanRealAdapters(adapters)
        scanTemplate()
        checkConsentWhitelist()

        return ConformanceReport(results.toList(), violations.toList())
    }

    // ---------------------------------------------------------------- C1

    private fun checkC1(target: AdapterUnderTest) {
        val adapter = target.create()
        val sdkSpec = sdkSpecs[adapter.sdkId]
        val adapterSpec = adapterSpecs[target.adapterId]

        if (sdkSpec == null) {
            record("C1", target.module, false, "sdk_id=${adapter.sdkId} 在 spec/sdk-enum.json 里不存在")
            return
        }
        if (adapterSpec == null) {
            record("C1", target.module, false, "adapter_id=${target.adapterId} 在 spec/adapter-enum.json 里不存在")
            return
        }

        val problems = mutableListOf<String>()
        if (sdkSpec.id != target.sdkKey) problems += "sdkKey 不符（期望 ${sdkSpec.id}）"
        if (adapterSpec.sdkId != adapter.sdkId) problems += "adapter-enum 的 sdk_id 与适配器不符"
        if (adapterSpec.artifact != target.module) problems += "artifact 名不符（期望 ${adapterSpec.artifact}）"
        if (adapterSpec.platform != target.platform.wireName) problems += "platform 不符（期望 ${adapterSpec.platform}）"

        val declaration = adapter as? com.ro.adapter.RoAdapterDeclaration
        if (declaration == null) {
            problems += "适配器没有实现 RoAdapterDeclaration（无法自动校验初始化锚点）"
        } else {
            val anchor = sdkSpec.anchors[target.platform.wireName]
            if (anchor == null) {
                problems += "sdk-enum.json 里没有 ${target.platform.wireName} 的 init_anchors"
            } else {
                if (declaration.entryPointSymbol != anchor.symbol) {
                    problems += "初始化锚点符号不符（期望 ${anchor.symbol}）"
                }
                if (declaration.entryPointSignature != anchor.signature) {
                    problems += "初始化锚点签名不符（期望 ${anchor.signature}）"
                }
            }
        }

        record(
            "C1",
            target.module,
            problems.isEmpty(),
            if (problems.isEmpty()) {
                "sdk_id=${adapter.sdkId} / adapter_id=${adapterSpec.adapterId} / artifact=${adapterSpec.artifact} / 锚点一致"
            } else {
                problems.joinToString("；")
            },
        )
    }

    // ---------------------------------------------------------------- C2

    private fun checkC2(target: AdapterUnderTest) {
        val adapter = target.create()
        val expected = reviewedMainThreadExpectation[target.adapterId]
        if (expected == null) {
            record("C2", target.module, false, "评审基线里没有 adapter_id=${target.adapterId}")
            return
        }
        record(
            "C2",
            target.module,
            adapter.requiresMainThread == expected,
            "requiresMainThread=${adapter.requiresMainThread}（评审基线=$expected；⚠️ 基线本身仍需真机复核）",
        )
    }

    // ---------------------------------------------------------------- C3

    private fun checkC3(target: AdapterUnderTest) {
        val adapter = target.create()
        target.stub.reset()
        target.stub.armFailure()

        val thrown = try {
            adapter.init(RoContext(appContext = Any()), CONFORMANCE_TIMEOUT_MS)
            null
        } catch (t: Throwable) {
            t
        }

        if (thrown == null) {
            record("C3", target.module, false, "SDK 抛了异常，但适配器没有把异常透出来——宿主无法隔离")
            return
        }
        val hasOriginal = generateSequence(thrown) { it.cause }.any { it is IllegalStateException }
        record(
            "C3",
            target.module,
            hasOriginal,
            if (hasOriginal) {
                "异常已穿出适配器（${thrown::class.java.simpleName}，cause 链保留原始异常）"
            } else {
                "异常穿出了适配器，但 cause 链里没有 SDK 原始异常：$thrown"
            },
        )
    }

    // ---------------------------------------------------------------- C7

    private fun checkC7(target: AdapterUnderTest) {
        val adapter = target.create()
        target.stub.reset()
        val thrown = try {
            adapter.init(RoContext(appContext = Any()), CONFORMANCE_TIMEOUT_MS)
            adapter.init(RoContext(appContext = Any()), CONFORMANCE_TIMEOUT_MS)
            null
        } catch (t: Throwable) {
            t
        }
        record(
            "C7",
            target.module,
            thrown == null,
            if (thrown == null) "连续 init 两次未崩溃" else "重复 init 抛出了异常：$thrown",
        )
    }

    // ---------------------------------------------------------- 注册表

    private fun checkRegistry(adapters: List<AdapterUnderTest>) {
        adapters.forEach { target ->
            val created = RoAdapterRegistry.create(target.adapterId)
            record(
                "REG",
                target.module,
                created != null && created.sdkId == target.create().sdkId,
                if (created == null) {
                    "注册表没有 adapter_id=${target.adapterId}"
                } else {
                    "注册表返回 sdk_id=${created.sdkId}"
                },
            )
        }

        record(
            "REG",
            "未注册的 adapter_id",
            RoAdapterRegistry.create(9999) == null,
            "未注册编号返回 null（宿主上报 adapter_not_found，不崩溃）",
        )

        val mismatched = RoAdapterRegistry.create(sdkId = 3, adapterId = 0)
        record(
            "REG",
            "sdk_id 与 adapter_id 不自洽",
            mismatched == null,
            "编号不自洽时返回 null",
        )
    }

    // ------------------------------------------------- C4 / C5 / C6 扫描

    private fun scanRealAdapters(adapters: List<AdapterUnderTest>) {
        adapters.forEach { target ->
            val moduleDir = File(layout.adapterModulesDir, target.module)
            val scope = ScanScope(module = target.module, sdkKey = target.sdkKey)
            val found = scanner.scanDirectory(File(moduleDir, "src/main/kotlin"), layout.repoRoot, scope)
            violations += found
            record(
                "SCAN",
                target.module,
                found.isEmpty(),
                if (found.isEmpty()) {
                    "C4/C5/C6 静态扫描无违例"
                } else {
                    "发现 ${found.size} 处违例：${found.joinToString { "${it.rule}@${it.line}" }}"
                },
            )
        }
    }

    private fun scanTemplate() {
        val templateDir = File(layout.adaptersDir, "adapter-sdk")
        val scope = ScanScope(module = "adapter-sdk", sdkKey = SdkSymbolTable.TEMPLATE)
        val found = scanner.scanDirectory(File(templateDir, "src/main/kotlin"), layout.repoRoot, scope)
        violations += found
        record(
            "SCAN",
            "adapter-sdk（模板）",
            found.isEmpty(),
            if (found.isEmpty()) "模板同样通过 C4/C5/C6 静态扫描" else "模板发现 ${found.size} 处违例",
        )
    }

    /**
     * C4 白名单自检：白名单里的每个符号都必须在 `adapter-api` 里有声明，
     * 否则说明白名单过期了（有人删了契约，却没清理白名单）。
     */
    private fun checkConsentWhitelist() {
        val apiSource = layout.adapterApiSourcesDir
        val apiText = if (apiSource.exists()) {
            apiSource.walkTopDown()
                .filter { it.isFile && it.extension == "kt" }
                .sortedBy { it.path }
                .joinToString("\n") { it.readText(Charsets.UTF_8) }
        } else {
            ""
        }
        SourceRules.CONSENT_CONTRACT_SYMBOLS.forEach { symbol ->
            val found = Regex("""\b${Regex.escape(symbol)}\b""").containsMatchIn(apiText)
            record(
                "C4",
                "白名单条目「$symbol」",
                found,
                if (found) "在 adapter-api 里有声明，白名单有效" else "adapter-api 里已无此声明——白名单过期，请清理",
            )
        }
    }

    private fun record(rule: String, subject: String, passed: Boolean, detail: String) {
        results += CheckResult(rule, subject, passed, detail)
    }

    private companion object {
        const val CONFORMANCE_BOOM = "ro-conformance-injected-failure"
        const val CONFORMANCE_TIMEOUT_MS = 1_000
    }
}
