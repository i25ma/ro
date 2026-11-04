package com.ro.test

import com.ro.core.host.PlanLoader
import com.ro.golden.PlanRunner
import com.ro.golden.PlanVectors
import com.ro.json.MiniJson
import com.ro.testkit.Check
import com.ro.testkit.SourceScan
import com.ro.testkit.TestRegistry
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.PrintStream
import java.nio.file.Files

/**
 * **`plan.bin` 冻结向量的逐条复现**（Kotlin 端）。
 *
 * ## 这是什么
 *
 * `golden/plan/vectors.json` 是 `tools/gen_plan_vectors.py`（Python 参考**编码器**）
 * 生成的 —— 字节与**期望的逻辑计划**一起冻住。
 *
 * 而 Kotlin 端是一份**独立的解码器**（`com.ro.core.host.PlanLoader`）。
 * → 本套件断言：Kotlin 解码器**逐条还原**那份期望。
 *
 * ## 为什么这一条特别重要
 *
 * 本仓反复踩到的形状是：**每份实现各自自洽、各自测试全绿，却从不产生相同的值**。
 * Kotlin 端如果只用「Kotlin 构造器 → Kotlin 解码器」自测
 * （`PlanBinaryBuilder` 就是那样），它证明的只是「Kotlin 跟自己一致」——
 * 而 Kotlin 编码侧的布局理解与 Python 编码器**不一致**时，它照样全绿。
 *
 * → 本套件把 **Python 编码出来的字节**喂给 **Kotlin 解码器**，
 *   这是唯一能抓住「两侧对 `plan.bin` 的理解不一致」的那条路。
 *
 * ## ⚠️ 比较逻辑的**第二份**实现
 *
 * `tools/check_cocos_binding.py` 里还有一份 Python 比较逻辑，
 * `core/bindings/cocos/test/vectors.test.ts` 里还有一份 TypeScript 比较逻辑。
 * 三份**独立**实现 → 一份写错、另一份恰好也写错，才会一起放过一个缺陷。
 */
fun planRunnerVectorSuite(r: TestRegistry) {

    /** 向量文件里一条向量的**期望**。 */
    class Expect(
        val kind: String,
        val plan: Map<String, Any?>?,
        val adapterIds: List<Any?>?,
        val planId: String?,
        val staticHash: String?,
        val reasonContains: String?,
    )

    /** 逻辑计划的**五个**头部字段（与 `expect.plan` 同形）。 */
    val planFields = listOf(
        "entry_count",
        "consent_mode",
        "consent_timeout_ms",
        "on_timeout_deny",
        "init_budget_ms",
    )

    /** 一条 entry 的**十二个**字段（与 `expect.plan.entries[]` 同形）。 */
    val entryFields = listOf(
        "sdk_id",
        "adapter_id",
        "priority",
        "trigger",
        "requires_consent",
        "requires_login",
        "on_main_thread",
        "timeout_ms",
        "condition_timeout_ms",
        "on_condition_timeout",
        "deps_mask",
        "enabled",
    )

    /** 读出向量文件里每条向量的 `expect`。 */
    fun readExpectations(file: File): Map<String, Expect> {
        val doc = MiniJson.parseObject(file.readText(Charsets.UTF_8))
        val vectors = doc["vectors"] as? List<*> ?: emptyList<Any?>()
        val out = LinkedHashMap<String, Expect>()
        for (item in vectors) {
            @Suppress("UNCHECKED_CAST")
            val vector = item as? Map<String, Any?> ?: continue
            val id = vector["id"] as? String ?: continue
            val expect = vector["expect"] as? Map<String, Any?> ?: continue
            out[id] = Expect(
                kind = expect["kind"] as? String ?: "",
                plan = expect["plan"] as? Map<String, Any?>,
                adapterIds = expect["adapter_ids"] as? List<*>,
                planId = expect["plan_id"] as? String,
                staticHash = expect["static_hash"] as? String,
                reasonContains = expect["reason_contains"] as? String,
            )
        }
        return out
    }

    /**
     * ⚠️ MiniJson 把整数一律解析成 [Long] → 与 Kotlin 的 [Int] 字段比对时
     *    **必须先转成 Int**（否则 `1L != 1` → 永远对不上）。
     */
    fun asInt(value: Any?): Int? = when (value) {
        is Long -> value.toInt()
        is Int -> value
        is Double -> value.toInt()
        else -> null
    }

    /** 把 Kotlin 端规范化出来的「加载成功」结果与期望逐字段比一遍。 */
    fun diffLoaded(id: String, expect: Expect, canonical: Map<String, Any?>): List<String> {
        val problems = ArrayList<String>()
        val plan = canonical["plan"] as? Map<*, *>
        if (plan == null) return listOf("$id：规范化的结果里没有 plan")
        val expectedPlan = expect.plan
        if (expectedPlan == null) return listOf("$id：向量文件里没有 expect.plan")
        for (key in planFields) {
            val want = asInt(expectedPlan[key])
            val got = asInt(plan[key])
            if (want != got) problems.add("$id：plan.$key 期望 $want，实际 $got")
        }
        val expectedEntries = (expectedPlan["entries"] as? List<*>).orEmpty()
        val actualEntries = (plan["entries"] as? List<*>).orEmpty()
        if (expectedEntries.size != actualEntries.size) {
            problems.add(
                "$id：plan.entries 条数 期望 ${expectedEntries.size}，实际 ${actualEntries.size}",
            )
            return problems
        }
        for (i in expectedEntries.indices) {
            @Suppress("UNCHECKED_CAST")
            val e = expectedEntries[i] as? Map<String, Any?> ?: continue
            @Suppress("UNCHECKED_CAST")
            val a = actualEntries[i] as? Map<String, Any?> ?: continue
            for (key in entryFields) {
                val want = asInt(e[key])
                val got = asInt(a[key])
                if (want != got) {
                    problems.add("$id：plan.entries[$i].$key 期望 $want，实际 $got")
                }
            }
        }
        val wantAdapter = (expect.adapterIds ?: emptyList<Any?>()).map { asInt(it) }
        val gotAdapter = (canonical["adapter_ids"] as? List<*>).orEmpty().map { asInt(it) }
        if (wantAdapter != gotAdapter) {
            problems.add("$id：adapter_ids 期望 $wantAdapter，实际 $gotAdapter")
        }
        if (expect.planId != canonical["plan_id"]) {
            problems.add("$id：plan_id 期望 ${expect.planId}，实际 ${canonical["plan_id"]}")
        }
        if (expect.staticHash != canonical["static_hash"]) {
            problems.add(
                "$id：static_hash 期望 ${expect.staticHash}，实际 ${canonical["static_hash"]}",
            )
        }
        return problems
    }

    r.suite("PlanRunnerVectors") {

        test("plan 冻结向量：文件本身不是空的") {
            val vectors = PlanVectors.load(SourceScan.planVectorsFile())
            Check.assertTrue(vectors.isNotEmpty(), "一条向量都没有 —— 空集合必须判红")
        }

        test("plan 冻结向量：Kotlin 解码器逐条复现 Python 参考编码器的期望") {
            val file = SourceScan.planVectorsFile()
            val vectors = PlanVectors.load(file)
            val expectations = readExpectations(file)
            val failures = ArrayList<String>()

            for (vector in vectors) {
                val expect = expectations[vector.id]
                if (expect == null) {
                    failures.add("${vector.id}：向量文件里没有这条的 expect")
                    continue
                }
                val bytes = PlanVectors.decodePlanB64(vector.planB64)
                val result = PlanLoader.load(bytes)

                if (expect.kind == "loaded") {
                    if (result !is PlanLoader.PlanLoadResult.Loaded) {
                        failures.add(
                            "${vector.id}：期望加载成功，实际被整份拒绝" +
                                "（理由：${(result as PlanLoader.PlanLoadResult.Rejected).reason}）",
                        )
                        continue
                    }
                    failures.addAll(diffLoaded(vector.id, expect, PlanRunner.canonicalLoaded(result)))
                    continue
                }

                if (result !is PlanLoader.PlanLoadResult.Rejected) {
                    failures.add("${vector.id}：期望整份拒绝，实际照常加载")
                    continue
                }
                val keyword = expect.reasonContains ?: ""
                Check.assertTrue(
                    keyword.isNotEmpty(),
                    "${vector.id}：拒绝类向量必须给出 reason_contains",
                )
                if (!result.reason.contains(keyword)) {
                    failures.add(
                        "${vector.id}：拒绝理由不含关键词「$keyword」——实际理由：${result.reason}",
                    )
                }
            }

            Check.assertEquals(
                emptyList<String>(),
                failures,
                "Kotlin 端复现冻结向量失败 ${failures.size} 处",
            )
        }

        test("plan 冻结向量：两种 kind 都必须至少有一条") {
            val expectations = readExpectations(SourceScan.planVectorsFile())
            val kinds = expectations.values.map { it.kind }.toSet()
            Check.assertTrue(kinds.contains("loaded"), "没有「加载成功」的向量 —— 这一族根本没被覆盖")
            Check.assertTrue(kinds.contains("rejected"), "没有「整份拒绝」的向量 —— 拒绝路径根本没被覆盖")
        }

        test("plan runner：拒绝理由**原样透传**（不加工、不映射）") {
            val file = SourceScan.planVectorsFile()
            val vectors = PlanVectors.load(file)
            val expectations = readExpectations(file)
            var checked = 0
            for (vector in vectors) {
                val expect = expectations[vector.id] ?: continue
                if (expect.kind != "rejected") continue
                val result = PlanLoader.load(PlanVectors.decodePlanB64(vector.planB64))
                Check.assertTrue(
                    result is PlanLoader.PlanLoadResult.Rejected,
                    "${vector.id}：必须是整份拒绝",
                )
                val canonical = PlanRunner.canonicalRejected(
                    (result as PlanLoader.PlanLoadResult.Rejected).reason,
                )
                Check.assertEquals(
                    result.reason,
                    canonical["reason"],
                    "${vector.id}：result.reason 必须与 PlanLoader 给的那句一字不差",
                )
                checked++
            }
            // ⚠️ 条数**从向量文件算出来**，不写死 —— 写死的计数必然漂移。
            val expectedRejected = readExpectations(SourceScan.planVectorsFile())
                .values.count { it.kind == "rejected" }
            Check.assertTrue(
                checked >= expectedRejected,
                "拒绝类向量至少要有 $expectedRejected 条（按向量文件算出来的），实际 $checked 条",
            )
        }

        test("plan runner：端到端产出 JSON Lines（UTF-8 无 BOM / LF 行尾 / 末尾有换行）") {
            withTempDir { dir ->
                val out = File(dir, "plan-report.jsonl")
                val rc = PlanRunner.runMain(
                    arrayOf("--vectors", SourceScan.planVectorsFile().path, "--out", out.path),
                )
                Check.assertEquals(0, rc, "合法输入必须退出码 0")
                Check.assertTrue(out.isFile, "必须把结果写进 --out")

                val bytes = out.readBytes()
                Check.assertFalse(hasUtf8Bom(bytes), "输出不许带 UTF-8 BOM")
                val text = String(bytes, Charsets.UTF_8)
                Check.assertTrue(text.endsWith("\n"), "文件末尾必须保留最后一个换行符")
                Check.assertFalse(text.contains("\r"), "行尾必须是 LF")

                val lines = text.split("\n").filter { it.isNotEmpty() }
                val vectors = PlanVectors.load(SourceScan.planVectorsFile())
                Check.assertEquals(vectors.size, lines.size, "必须每条向量产出一行")

                val ids = lines.map { MiniJson.parseObject(it)["id"] as? String }
                Check.assertEquals(
                    vectors.map { it.id },
                    ids,
                    "每行的 id 必须与向量文件一致且同序",
                )
            }
        }

        test("plan runner：stdout 必须为空（结果写 --out，错误写 stderr）") {
            withTempDir { dir ->
                val out = File(dir, "plan-report.jsonl")
                val buffer = ByteArrayOutputStream()
                val original = System.out
                try {
                    System.setOut(PrintStream(buffer, true, "UTF-8"))
                    PlanRunner.runMain(
                        arrayOf("--vectors", SourceScan.planVectorsFile().path, "--out", out.path),
                    )
                } finally {
                    System.setOut(original)
                }
                Check.assertEquals(
                    "",
                    buffer.toString("UTF-8"),
                    "runner 不许往 stdout 写任何东西（契约 §3.2）",
                )
                Check.assertTrue(out.isFile, "结果必须写进 --out")
            }
        }

        test("plan runner：不读 expect（比较逻辑独立于端上实现）") {
            // 契约 §5：比较逻辑放在**独立于端**的一侧 → runner 只依赖 id 与 plan_b64。
            // → 把 expect 改成乱七八糟的，runner 照样必须产出结果。
            withTempDir { dir ->
                val vectorsFile = File(dir, "vectors.json")
                val out = File(dir, "plan-report.jsonl")
                val original = SourceScan.planVectorsFile().readText(Charsets.UTF_8)
                val broken = original.replace(
                    "\"expect\": {",
                    "\"expect\": {\"kind\": \"乱七八糟\",",
                )
                vectorsFile.writeBytes(broken.toByteArray(Charsets.UTF_8))
                val rc = PlanRunner.runMain(
                    arrayOf("--vectors", vectorsFile.path, "--out", out.path),
                )
                Check.assertEquals(0, rc, "expect 坏了不影响 runner（它根本不读 expect）")
                Check.assertTrue(out.isFile, "仍然必须产出结果")
                val lines = out.readText(Charsets.UTF_8).split("\n").filter { it.isNotEmpty() }
                // ⚠️ 条数**从向量文件算出来**，不写死 —— 写死的计数必然漂移。
                val expectedLines = PlanVectors.load(SourceScan.planVectorsFile()).size
                Check.assertEquals(expectedLines, lines.size, "仍然必须每条向量一行")
            }
        }

        test("plan runner：用法错（缺 --vectors / --out）→ 退出码 2") {
            Check.assertEquals(
                2,
                PlanRunner.runMain(arrayOf()),
                "一个参数都不给必须退出码 2",
            )
            Check.assertEquals(
                2,
                PlanRunner.runMain(arrayOf("--vectors", "x.json")),
                "缺 --out 必须退出码 2",
            )
            Check.assertEquals(
                2,
                PlanRunner.runMain(arrayOf("--out", "x.jsonl")),
                "缺 --vectors 必须退出码 2",
            )
        }

        test("plan runner：向量文件读不到 → 退出码 1（且不产出输出文件）") {
            withTempDir { dir ->
                val out = File(dir, "plan-report.jsonl")
                val rc = PlanRunner.runMain(
                    arrayOf("--vectors", File(dir, "没有这个文件.json").path, "--out", out.path),
                )
                Check.assertEquals(1, rc, "读不到向量文件必须退出码 1")
                Check.assertFalse(out.exists(), "输入坏了不许产出输出文件")
            }
        }

        test("plan runner：向量文件不是合法 JSON → 退出码 1") {
            withTempDir { dir ->
                val vectorsFile = File(dir, "vectors.json")
                val out = File(dir, "plan-report.jsonl")
                vectorsFile.writeBytes("{ 这不是 JSON".toByteArray(Charsets.UTF_8))
                Check.assertEquals(
                    1,
                    PlanRunner.runMain(arrayOf("--vectors", vectorsFile.path, "--out", out.path)),
                    "向量文件坏了必须退出码 1",
                )
                Check.assertFalse(out.exists(), "输入坏了不许产出输出文件")
            }
        }

        test("plan runner：vectors 数组为空 → 退出码 1（空集合必须判红）") {
            withTempDir { dir ->
                val vectorsFile = File(dir, "vectors.json")
                val out = File(dir, "plan-report.jsonl")
                vectorsFile.writeBytes("{\"version\":1,\"vectors\":[]}".toByteArray(Charsets.UTF_8))
                Check.assertEquals(
                    1,
                    PlanRunner.runMain(arrayOf("--vectors", vectorsFile.path, "--out", out.path)),
                    "空集合必须退出码 1",
                )
            }
        }

        test("plan runner：某条向量缺 id / plan_b64 → 退出码 1") {
            withTempDir { dir ->
                val out = File(dir, "plan-report.jsonl")
                val noId = File(dir, "no-id.json")
                noId.writeBytes("{\"vectors\":[{\"plan_b64\":\"AA==\"}]}".toByteArray(Charsets.UTF_8))
                Check.assertEquals(
                    1,
                    PlanRunner.runMain(arrayOf("--vectors", noId.path, "--out", out.path)),
                    "缺 id 必须退出码 1",
                )
                val noB64 = File(dir, "no-b64.json")
                noB64.writeBytes("{\"vectors\":[{\"id\":\"x\"}]}".toByteArray(Charsets.UTF_8))
                Check.assertEquals(
                    1,
                    PlanRunner.runMain(arrayOf("--vectors", noB64.path, "--out", out.path)),
                    "缺 plan_b64 必须退出码 1",
                )
            }
        }

        test("plan runner：plan_b64 不是合法 base64 → 退出码 1（不许当成「一条拒绝」）") {
            withTempDir { dir ->
                val vectorsFile = File(dir, "bad-b64.json")
                val out = File(dir, "plan-report.jsonl")
                vectorsFile.writeBytes(
                    "{\"vectors\":[{\"id\":\"x\",\"plan_b64\":\"这不是 base64!!\"}]}"
                        .toByteArray(Charsets.UTF_8),
                )
                Check.assertEquals(
                    1,
                    PlanRunner.runMain(arrayOf("--vectors", vectorsFile.path, "--out", out.path)),
                    "坏 base64 必须退出码 1",
                )
                Check.assertFalse(out.exists(), "输入坏了不许产出输出文件")
            }
        }

        test("plan runner：顶层不是对象 / 没有 vectors 数组 → 退出码 1") {
            withTempDir { dir ->
                val out = File(dir, "plan-report.jsonl")
                val arrayTop = File(dir, "array-top.json")
                arrayTop.writeBytes("[{\"id\":\"x\",\"plan_b64\":\"AA==\"}]".toByteArray(Charsets.UTF_8))
                Check.assertEquals(
                    1,
                    PlanRunner.runMain(arrayOf("--vectors", arrayTop.path, "--out", out.path)),
                    "顶层是数组必须退出码 1（向量文件的顶层是对象）",
                )
                val noArray = File(dir, "no-array.json")
                noArray.writeBytes("{\"version\":1}".toByteArray(Charsets.UTF_8))
                Check.assertEquals(
                    1,
                    PlanRunner.runMain(arrayOf("--vectors", noArray.path, "--out", out.path)),
                    "没有 vectors 数组必须退出码 1",
                )
            }
        }

        test("plan runner：某条向量不是 JSON 对象 → 退出码 1") {
            withTempDir { dir ->
                val vectorsFile = File(dir, "bad-item.json")
                val out = File(dir, "plan-report.jsonl")
                vectorsFile.writeBytes(
                    "{\"vectors\":[42]}".toByteArray(Charsets.UTF_8),
                )
                Check.assertEquals(
                    1,
                    PlanRunner.runMain(arrayOf("--vectors", vectorsFile.path, "--out", out.path)),
                    "向量项不是对象必须退出码 1",
                )
            }
        }

        test("plan runner：main() 入口（成功路径）必须写出 --out 文件") {
            // ⚠️ 成功路径可以安全地在单测 JVM 里调 `main` ——
            //    它只在**失败**时才 `exitProcess`（那会结束整个测试进程）。
            withTempDir { dir ->
                val out = File(dir, "plan-report.jsonl")
                val facade = Class.forName("com.ro.golden.PlanRunnerKt")
                val main = facade.getDeclaredMethod("main", Array<String>::class.java)
                main.invoke(
                    null,
                    arrayOf("--vectors", SourceScan.planVectorsFile().path, "--out", out.path),
                )
                Check.assertTrue(out.isFile, "main() 必须把结果写进 --out")
                val lines = out.readText(Charsets.UTF_8).split("\n").filter { it.isNotEmpty() }
                // ⚠️ 条数**从向量文件算出来**，不写死 —— 写死的计数必然漂移。
                val expectedLines = PlanVectors.load(SourceScan.planVectorsFile()).size
                Check.assertEquals(expectedLines, lines.size, "必须每条向量一行")
            }
        }
    }
}

/** 在系统临时目录里建一个目录，跑完 [body] 后删掉。 */
private fun withTempDir(body: (File) -> Unit) {
    val dir = Files.createTempDirectory("ro-plan-runner-").toFile()
    try {
        body(dir)
    } finally {
        dir.deleteRecursively()
    }
}

/** 字节序列是否带 UTF-8 BOM。 */
private fun hasUtf8Bom(bytes: ByteArray): Boolean =
    bytes.size >= 3 &&
        bytes[0] == 0xEF.toByte() &&
        bytes[1] == 0xBB.toByte() &&
        bytes[2] == 0xBF.toByte()
