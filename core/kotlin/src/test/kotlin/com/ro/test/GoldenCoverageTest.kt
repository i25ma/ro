package com.ro.test

import com.ro.core.RoAction
import com.ro.golden.EventIdRunner
import com.ro.golden.GoldenRunner
import com.ro.golden.GoldenVectors
import com.ro.json.MiniJson
import com.ro.testkit.Check
import com.ro.testkit.SourceScan
import com.ro.testkit.TestFailure
import com.ro.testkit.TestRegistry
import java.io.File
import java.lang.reflect.InvocationTargetException
import java.nio.file.Files
import java.nio.file.Path

/**
 * **`com.ro.golden` + `com.ro.json` 的覆盖率补齐套件**。
 *
 * ## 为什么这两个包此前是 0%
 *
 * · `com.ro.golden` 里的 `EventIdRunner` / `GoldenRunner` 是 **CLI 入口**，
 *   正常路径只由 CI 的 `check-event-id.sh` / `check-golden.sh` 以 **进程** 方式跑，
 *   **单测的 JVM 里一条都没执行过**（JaCoCo 显示 0%）；
 * · `com.ro.json.MiniJson` 是自带的最小 JSON 解析器，平时只喂 **合法** JSON，
 *   它的 **错误分支**（截断、坏转义、意外字符、越界数字）几乎从未被触发过。
 *
 * ## 这一组用例在钉什么
 *
 * 1. **CLI 的磁盘产物**：runner 写出的 `--out` 文件必须与冻结向量的
 *    `id | expected` 列 **逐字节一致**（`scripts/check-*.sh` 就是 `cmp` 它）——
 *    编码 UTF-8 **无 BOM**、行尾 **LF**、末尾保留换行符；
 * 2. **runner 的失败语义**：列数不对 / 数字不合法 / 文件为空，都必须
 *    **明确报错并指出行号**，绝不静默跳过；
 * 3. **解析器的错误分支**：每一个坏输入都必须抛出 **可辨认的异常**，
 *    而不是返回半个结果；
 * 4. **类型转换的兜底**：`GoldenVectors` 里的数值字段遇到 `Double` /
 *    非数字时必须落到 **确定的值**（不是崩溃）。
 *
 * ## 为什么不直接调 `main`
 *
 * `main` 里所有错误路径都是 `exitProcess(...)` —— 在单测 JVM 里调用会
 * **直接结束整个测试进程**。所以：
 *
 * · **成功路径**用反射调用 `main`（facade 类 `EventIdRunnerKt` / `GoldenRunnerKt`），
 *   断言它写出的文件内容 —— 这正是 CI 依赖的行为；
 * · **参数解析的错误路径**用反射调用 **私有的** `requireArg`，
 *   断言它抛 `IllegalArgumentException`（`main` 会把它转成 `exitProcess(2)`，
 *   在 JVM 里没法观测）。
 *
 * 反射只是测试手段，**没有改动任何生产代码的可见性**。
 */
fun goldenCoverageSuite(r: TestRegistry) {

    // =====================================================================
    // com.ro.json.MiniJson —— 解析器的错误分支
    // =====================================================================
    r.suite("GoldenCoverage/MiniJson") {

        test("解析：null 字面量必须解析成 null，而不是报错") {
            Check.assertNull(MiniJson.parse("null"), "JSON 的 null 字面量必须解析成 null")
            Check.assertEquals("null", MiniJson.write(null), "null 必须序列化成 null")
            val e = expectThrow<MiniJson.JsonException> { MiniJson.parseObject("null") }
            Check.assertEquals(
                "期望一个 JSON 对象，实际是 null",
                e.message,
                "parseObject 收到 null 时必须说明「实际是 null」",
            )
        }

        test("解析：非法字符必须报错，并给出字符和位置") {
            val e = expectThrow<MiniJson.JsonException> { MiniJson.parse("}") }
            Check.assertEquals(
                "无法解析的字符 '}'，位置 0",
                e.message,
                "非法字符的错误信息必须同时包含字符和位置",
            )
        }

        test("解析：空对象必须解析成空 Map（不是报错、也不是 null）") {
            val v = MiniJson.parse("{}")
            Check.assertTrue(v is Map<*, *>, "空对象必须解析成 Map，实际是 ${v?.javaClass?.simpleName}")
            Check.assertEquals(0, (v as Map<*, *>).size, "空对象必须没有任何键")
            val nested = MiniJson.parse("{\"a\":{}}")
            Check.assertTrue(
                nested is Map<*, *> && nested["a"] is Map<*, *>,
                "嵌套的空对象也必须解析成 Map",
            )
        }

        test("解析：对象里出现意外字符必须报错，并指出位置") {
            val e = expectThrow<MiniJson.JsonException> { MiniJson.parse("{\"a\":1 x}") }
            Check.assertEquals(
                "对象里出现意外字符 'x'，位置 7",
                e.message,
                "对象里的意外字符必须报出字符和 0 基下标",
            )
        }

        test("解析：数组里出现意外字符必须报错，并指出位置") {
            val e = expectThrow<MiniJson.JsonException> { MiniJson.parse("[1 x]") }
            Check.assertEquals(
                "数组里出现意外字符 'x'，位置 3",
                e.message,
                "数组里的意外字符必须报出字符和 0 基下标",
            )
        }

        test("解析：字符串里的引号/反斜杠/斜杠转义必须逐个还原") {
            val v = MiniJson.parse("{\"k\":\"\\\"\\\\\\/\"}")
            Check.assertEquals("\"\\/", (v as Map<*, *>)["k"], "三个转义必须分别还原成 '\"'、'\\'、'/'")
        }

        test("解析：字符串里的退格/换页/换行/回车/制表转义必须逐个还原") {
            val v = MiniJson.parse("{\"k\":\"\\b\\f\\n\\r\\t\"}")
            Check.assertEquals(
                "\b\u000C\n\r\t",
                (v as Map<*, *>)["k"],
                "五个控制字符转义必须还原成对应的 ASCII 码",
            )
        }

        test("解析：\\uXXXX 必须按码点还原成字符") {
            val v = MiniJson.parse("{\"k\":\"\\u4E2D\\u6587\"}")
            Check.assertEquals("中文", (v as Map<*, *>)["k"], "\\u 转义必须按 UTF-16 码点还原")
        }

        test("解析：\\u 转义被截断时必须报错") {
            val e = expectThrow<MiniJson.JsonException> { MiniJson.parse("{\"k\":\"\\u12\"") }
            Check.assertEquals("\\u 转义不完整", e.message, "不完整的 \\u 必须报出「转义不完整」")
        }

        test("解析：未知转义符必须报错，并报出字符和位置") {
            val e = expectThrow<MiniJson.JsonException> { MiniJson.parse("{\"k\":\"\\x\"}") }
            Check.assertEquals(
                "未知转义 '\\x'，位置 7",
                e.message,
                "未知转义必须报出字符和 0 基下标",
            )
        }

        test("解析：字符串在转义符处被截断时必须报错") {
            val e = expectThrow<MiniJson.JsonException> { MiniJson.parse("\"abc\\") }
            Check.assertEquals("转义符后面没有内容", e.message, "截断的转义必须报出「转义符后面没有内容」")
        }

        test("解析：小数/指数必须解析成 Double") {
            Check.assertEquals(1.5, MiniJson.parse("1.5"), "1.5 必须解析成 Double")
            Check.assertEquals(1000.0, MiniJson.parse("1e3"), "1e3 必须解析成 Double")
            Check.assertEquals(0.025, MiniJson.parse("2.5e-2"), "2.5e-2 必须解析成 Double")
        }

        test("解析：非法数字必须报错，并把原文带上") {
            val e = expectThrow<MiniJson.JsonException> { MiniJson.parse("1.2.3") }
            Check.assertEquals("非法数字 '1.2.3'", e.message, "非法的浮点写法必须报出原文")
        }

        test("解析：超出 Long 的整数必须报错，并把原文带上") {
            val e = expectThrow<MiniJson.JsonException> { MiniJson.parse("99999999999999999999") }
            Check.assertEquals(
                "非法整数 '99999999999999999999'",
                e.message,
                "超出 Long 的整数必须报错而不是静默截断",
            )
        }

        test("解析：\\u 后面不是合法十六进制时必须报错（当前抛的是 NumberFormatException）") {
            // ⚠️ 这里钉的是 **当前真实行为**：其它所有坏输入都抛 `MiniJson.JsonException`，
            // 只有「\\u 后不是十六进制」这一条会漏出 `NumberFormatException`。
            // 已作为缺陷记入交付报告（异常类型不统一），**没有**为此改动生产代码。
            val e = expectThrow<NumberFormatException> { MiniJson.parse("{\"k\":\"\\uZZZZ\"}") }
            Check.assertTrue(
                e.message!!.contains("ZZZZ"),
                "异常信息里必须带上出错的十六进制片段，实际：${e.message}",
            )
        }
    }

    // =====================================================================
    // com.ro.json.MiniJson —— 序列化
    // =====================================================================
    r.suite("GoldenCoverage/MiniJsonWrite") {

        test("序列化：整数值的 Double 必须写成整数字面量（不能是 2.0）") {
            Check.assertEquals("2", MiniJson.write(2.0), "2.0 必须写成 2")
            Check.assertEquals("-3", MiniJson.write(-3.0), "-3.0 必须写成 -3")
        }

        test("序列化：非整数值的 Double 必须原样写出") {
            Check.assertEquals("2.5", MiniJson.write(2.5), "2.5 必须原样写出")
            Check.assertEquals("0.1", MiniJson.write(0.1), "0.1 必须原样写出")
        }

        test("序列化：无穷大当前会写出 Infinity（不是合法 JSON —— 已记入交付报告）") {
            // ⚠️ 这是当前实现的真实行为：`Infinity` / `NaN` 都不是合法 JSON 字面量。
            // 已作为缺陷记入交付报告，**没有**为此改动生产代码。
            Check.assertEquals(
                "Infinity",
                MiniJson.write(Double.POSITIVE_INFINITY),
                "当前实现把无穷大写成 Infinity（非法 JSON，已记入报告）",
            )
        }

        test("序列化：数组必须写成 JSON 数组") {
            Check.assertEquals("[1,2]", MiniJson.write(arrayOf(1, 2)), "Int 数组必须写成 [1,2]")
            Check.assertEquals("[]", MiniJson.write(emptyArray<Int>()), "空数组必须写成 []")
        }

        test("序列化：字符串里的引号/反斜杠/换行/回车/制表必须转义") {
            Check.assertEquals("\"a\\\"b\"", MiniJson.write("a\"b"), "引号必须转义")
            Check.assertEquals("\"a\\\\b\"", MiniJson.write("a\\b"), "反斜杠必须转义")
            Check.assertEquals("\"a\\nb\"", MiniJson.write("a\nb"), "换行必须转义")
            Check.assertEquals("\"a\\rb\"", MiniJson.write("a\rb"), "回车必须转义")
            Check.assertEquals("\"a\\tb\"", MiniJson.write("a\tb"), "制表必须转义")
        }

        test("序列化：字符串里的退格/换页必须转义") {
            Check.assertEquals("\"\\b\"", MiniJson.write("\b"), "退格必须转义成 \\b")
            Check.assertEquals("\"\\f\"", MiniJson.write("\u000C"), "换页必须转义成 \\f")
        }

        test("序列化：其它控制字符必须转义成 \\uXXXX（小写十六进制、补齐 4 位）") {
            Check.assertEquals(
                "\"\\u0001\"",
                MiniJson.write("\u0001"),
                "U+0001 必须转义成 \\u0001",
            )
            Check.assertEquals(
                "\"\\u001f\"",
                MiniJson.write("\u001F"),
                "U+001F 必须转义成 \\u001f（小写十六进制）",
            )
            Check.assertEquals(
                "\"a\\u0001b\"",
                MiniJson.write("a\u0001b"),
                "字符串中间的控制字符同样必须转义",
            )
        }

        test("序列化：escape() 必须返回不含外层引号的内容") {
            Check.assertEquals(
                "a\\\"b\\nc",
                MiniJson.escape("a\"b\nc"),
                "escape 必须去掉外层引号、但保留转义",
            )
            Check.assertEquals("", MiniJson.escape(""), "空串必须转义成空串")
        }

        test("序列化：对象必须保持插入顺序") {
            val m = LinkedHashMap<String, Any?>()
            m["z"] = 1
            m["a"] = 2
            m["m"] = null
            Check.assertEquals(
                "{\"z\":1,\"a\":2,\"m\":null}",
                MiniJson.write(m),
                "对象序列化必须保持插入顺序（遥测字段顺序要稳定）",
            )
        }

        test("序列化：writeTo 必须追加到已有的 StringBuilder") {
            val sb = StringBuilder("prefix:")
            MiniJson.writeTo(sb, mapOf("a" to 1))
            Check.assertEquals(
                "prefix:{\"a\":1}",
                sb.toString(),
                "writeTo 必须追加，不能清空已有内容",
            )
        }
    }

    // =====================================================================
    // com.ro.golden.GoldenVectors
    // =====================================================================
    r.suite("GoldenCoverage/GoldenVectors") {

        test("GoldenVectors：数值字段遇到 Double / 非数字时必须落到确定的值") {
            // 这条用例钉的是「类型兜底」：
            //   - sdk_id 是 Double  → 取整数部分；
            //   - priority 是字符串 → 落到缺省值 0（而不是崩溃）；
            //   - now_ms 是 Double  → 取整数部分；
            //   - executed_mask 是字符串 → 落到缺省值 0。
            val vectors = GoldenVectors.loadText(TYPE_FALLBACK_VECTORS_JSON)
            Check.assertEquals(1, vectors.size, "应当只解析出 1 个向量")
            val v = vectors[0]
            Check.assertEquals("t001_types", v.id, "id 必须原样读出")
            Check.assertEquals("类型兜底", v.description, "description 必须原样读出")
            Check.assertEquals(1, v.plan.entries.size, "entries 必须只解析出 1 条")
            Check.assertEquals(1, v.plan.entries[0].sdkId, "Double 的 sdk_id 必须取整数部分")
            Check.assertEquals(0, v.plan.entries[0].priority, "非数字的 priority 必须落到缺省值 0")
            Check.assertEquals(1, v.plan.entryCount, "entry_count 必须原样读出")
            Check.assertEquals(1, v.plan.onTimeoutDeny, "on_timeout_deny 必须原样读出")
            Check.assertEquals(1, v.cases[0].event, "event 必须原样读出")
            Check.assertEquals(1L, v.cases[0].nowMs, "Double 的 now_ms 必须取整数部分")
            Check.assertEquals(0L, v.cases[0].state.executedMask, "非数字的 executed_mask 必须落到缺省值 0")
            Check.assertEquals(1, v.cases[0].state.consentState, "consent_state 必须原样读出")
            Check.assertEquals(2, v.cases[0].state.triggeredMask, "triggered_mask 必须原样读出")
            Check.assertEquals(emptyList<RoAction>(), v.cases[0].expect, "空的 expect 必须解析成空动作集")
        }

        test("GoldenVectors：缺省的字段必须落到缺省值（trigger=FIRST_FRAME / enabled=1）") {
            val vectors = GoldenVectors.loadText(MINIMAL_VECTORS_JSON)
            Check.assertEquals(1, vectors.size, "应当只解析出 1 个向量")
            val v = vectors[0]
            Check.assertEquals("", v.description, "缺省的 description 必须落到空串")
            Check.assertEquals(1, v.plan.entries[0].trigger, "缺省的 trigger 必须落到 FIRST_FRAME(1)")
            Check.assertEquals(1, v.plan.entries[0].enabled, "缺省的 enabled 必须落到 1")
            Check.assertEquals(0, v.plan.entries[0].priority, "缺省的 priority 必须落到 0")
            Check.assertEquals(0, v.plan.entryCount, "缺省的 entry_count 必须落到 0")
            Check.assertEquals(1, v.plan.onTimeoutDeny, "缺省的 on_timeout_deny 必须落到 1")
        }

        test("GoldenVectors：数组元素不是对象时必须报错，而不是 NPE") {
            val e = expectThrow<IllegalArgumentException> { GoldenVectors.loadText("[1, 2]") }
            Check.assertTrue(
                e.message!!.contains("期望 JSON 对象"),
                "错误信息必须说明「期望 JSON 对象」，实际：${e.message}",
            )
        }

        test("GoldenVectors：load(file) 与 loadText(text) 必须读出同一份内容") {
            val file = SourceScan.goldenVectorsFile()
            val fromFile = GoldenVectors.load(file)
            val fromText = GoldenVectors.loadText(file.readText(Charsets.UTF_8))
            Check.assertEquals(fromFile.size, fromText.size, "两条读法解析出的向量条数必须一致")
            Check.assertEquals(
                fromFile.map { it.id },
                fromText.map { it.id },
                "两条读法解析出的向量编号顺序必须一致",
            )
        }
    }

    // =====================================================================
    // com.ro.golden.EventIdRunner
    // =====================================================================
    r.suite("GoldenCoverage/EventIdRunner") {

        test("EventIdRunner.load：必须把冻结向量的每一行原样读出来") {
            val vectors = EventIdRunner.load(SourceScan.eventIdVectorsFile())
            Check.assertEquals(17, vectors.size, "event_id 冻结向量应当有 17 条用例")
            val first = vectors[0]
            Check.assertEquals("v01", first.id, "第 1 条的 id 必须是 v01")
            Check.assertEquals("s-1", first.sessionId, "第 1 条的 session_id 必须是 s-1")
            Check.assertEquals(0, first.sdkId, "第 1 条的 sdk_id 必须是 0")
            Check.assertEquals("ro.sdk.init.end", first.eventType, "第 1 条的 event_type 必须是 ro.sdk.init.end")
            Check.assertEquals(0L, first.seq, "第 1 条的 seq 必须是 0")
            Check.assertEquals(
                "75daf1f26cc086a7b9a298d16f7204d1",
                first.expected,
                "第 1 条的 expected 必须是冻结值",
            )
            val last = vectors[16]
            Check.assertEquals("v17", last.id, "最后一条的 id 必须是 v17")
            Check.assertEquals("", last.sessionId, "v17 的 session_id 是空串")
        }

        test("EventIdRunner.load：空行与注释行必须被跳过") {
            withTempDir { dir ->
                val file = writeTempFile(
                    dir,
                    "vectors.txt",
                    """
                    # 这是注释
                       # 这是缩进过的注释

                    v01 | s-1 | 0 | ro.sdk.init.end | 0 | 75daf1f26cc086a7b9a298d16f7204d1
                    """.trimIndent() + "\n",
                )
                val vectors = EventIdRunner.load(file)
                Check.assertEquals(1, vectors.size, "注释行与空行都不算用例")
                Check.assertEquals("v01", vectors[0].id, "唯一的数据行必须被读出")
            }
        }

        test("EventIdRunner.load：列数不对必须报错，并指出是第几行") {
            withTempDir { dir ->
                val file = writeTempFile(
                    dir,
                    "bad_columns.txt",
                    "# 注释\nv01 | s-1 | 0 | ro.sdk.init.end | 0\n",
                )
                val e = expectThrow<IllegalStateException> { EventIdRunner.load(file) }
                Check.assertTrue(
                    e.message!!.startsWith("冻结向量第 2 行不是 6 列（实得 5）"),
                    "错误信息必须指出行号和实得列数，实际：${e.message}",
                )
            }
        }

        test("EventIdRunner.load：sdk_id 不是整数必须报错") {
            withTempDir { dir ->
                val file = writeTempFile(
                    dir,
                    "bad_sdk.txt",
                    "v01 | s-1 | x | ro.sdk.init.end | 0 | 75daf1f26cc086a7b9a298d16f7204d1\n",
                )
                val e = expectThrow<IllegalStateException> { EventIdRunner.load(file) }
                Check.assertEquals(
                    "冻结向量第 1 行的 sdk_id 不是整数：x",
                    e.message,
                    "非法的 sdk_id 必须报出行号和原值",
                )
            }
        }

        test("EventIdRunner.load：seq 不是整数必须报错") {
            withTempDir { dir ->
                val file = writeTempFile(
                    dir,
                    "bad_seq.txt",
                    "v01 | s-1 | 0 | ro.sdk.init.end | x | 75daf1f26cc086a7b9a298d16f7204d1\n",
                )
                val e = expectThrow<IllegalStateException> { EventIdRunner.load(file) }
                Check.assertEquals(
                    "冻结向量第 1 行的 seq 不是整数：x",
                    e.message,
                    "非法的 seq 必须报出行号和原值",
                )
            }
        }

        test("EventIdRunner.load：文件里一条用例都没有必须报错") {
            withTempDir { dir ->
                val file = writeTempFile(dir, "empty.txt", "# 只有注释\n\n")
                val e = expectThrow<IllegalStateException> { EventIdRunner.load(file) }
                Check.assertTrue(
                    e.message!!.startsWith("冻结向量文件里没有任何用例："),
                    "空向量文件必须明确报错，实际：${e.message}",
                )
                Check.assertTrue(
                    e.message!!.contains("empty.txt"),
                    "错误信息里必须带上文件路径，实际：${e.message}",
                )
            }
        }

        test("EventIdRunner.run：全部一致时不得报不一致，输出格式必须是 '<id> | <event_id>'") {
            val vectors = EventIdRunner.load(SourceScan.eventIdVectorsFile())
            val result = EventIdRunner.run(vectors)
            Check.assertEquals(0, result.mismatchCount, "冻结向量必须全部一致：${result.firstMismatch}")
            Check.assertNull(result.firstMismatch, "全部一致时不得有 firstMismatch")
            val lines = result.output.split("\n")
            Check.assertEquals("", lines.last(), "输出必须以换行符结尾")
            Check.assertEquals(17, lines.size - 1, "输出行数必须等于向量条数")
            Check.assertEquals(
                "v01 | 75daf1f26cc086a7b9a298d16f7204d1",
                lines[0],
                "输出行格式必须是 '<id> | <event_id>'",
            )
        }

        test("EventIdRunner.run：不一致时必须报出差异，输出里写的是实际算出的值") {
            val good = EventIdRunner.Vector(
                id = "vX",
                sessionId = "s-1",
                sdkId = 0,
                eventType = "ro.sdk.init.end",
                seq = 0L,
                expected = "75daf1f26cc086a7b9a298d16f7204d1",
            )
            val bad = good.copy(id = "vY", expected = "00000000000000000000000000000000")
            val result = EventIdRunner.run(listOf(good, bad))
            Check.assertEquals(1, result.mismatchCount, "必须恰好统计出 1 条不一致")
            Check.assertEquals(
                "向量 vY 不一致：期望 00000000000000000000000000000000，实际 75daf1f26cc086a7b9a298d16f7204d1",
                result.firstMismatch,
                "firstMismatch 必须同时给出期望值和实际值",
            )
            Check.assertTrue(
                result.output.contains("vY | 75daf1f26cc086a7b9a298d16f7204d1"),
                "输出必须写实际算出来的 event_id，而不是冻结值",
            )
        }

        test("EventIdRunner.run：多条不一致时计数要对，但只报第一条") {
            val base = EventIdRunner.Vector("vX", "s-1", 0, "ro.sdk.init.end", 0L, "75daf1f26cc086a7b9a298d16f7204d1")
            val badA = base.copy(id = "vA", expected = "0".repeat(32))
            val badB = base.copy(id = "vB", expected = "1".repeat(32))
            val result = EventIdRunner.run(listOf(badA, badB))
            Check.assertEquals(2, result.mismatchCount, "两条不一致都必须被计数")
            Check.assertTrue(
                result.firstMismatch!!.startsWith("向量 vA 不一致："),
                "firstMismatch 必须是 **第一条** 不一致，实际：${result.firstMismatch}",
            )
        }

        test("EventIdRunner.Vector / RunnerResult 必须是值语义的数据类") {
            val v = EventIdRunner.Vector("vX", "s-1", 0, "ro.sdk.init.end", 0L, "abc")
            Check.assertEquals("vX", v.component1(), "component1 必须是 id")
            Check.assertEquals("s-1", v.component2(), "component2 必须是 sessionId")
            Check.assertEquals(0, v.component3(), "component3 必须是 sdkId")
            Check.assertEquals("ro.sdk.init.end", v.component4(), "component4 必须是 eventType")
            Check.assertEquals(0L, v.component5(), "component5 必须是 seq")
            Check.assertEquals("abc", v.component6(), "component6 必须是 expected")
            Check.assertEquals(v, v.copy(), "字段相同的两个 Vector 必须相等")
            Check.assertEquals(v.hashCode(), v.copy().hashCode(), "字段相同的两个 Vector 必须同 hashCode")
            Check.assertNotEquals(v, v.copy(id = "vY"), "id 不同的两个 Vector 必须不相等")
            Check.assertTrue(v.toString().contains("vX"), "toString 必须带上 id")

            val r = EventIdRunner.RunnerResult("out", 2, "msg")
            Check.assertEquals("out", r.component1(), "component1 必须是 output")
            Check.assertEquals(2, r.component2(), "component2 必须是 mismatchCount")
            Check.assertEquals("msg", r.component3(), "component3 必须是 firstMismatch")
            Check.assertEquals(r, r.copy(), "字段相同的两个 RunnerResult 必须相等")
            Check.assertEquals(r.hashCode(), r.copy().hashCode(), "字段相同的两个 RunnerResult 必须同 hashCode")
            Check.assertNotEquals(r, r.copy(mismatchCount = 3), "mismatchCount 不同的两个 RunnerResult 必须不相等")
        }

        test("EventIdRunner 的参数解析：缺少参数名时必须明确报错") {
            val e = expectThrow<IllegalArgumentException> {
                invokePrivateStatic(
                    "com.ro.golden.EventIdRunnerKt",
                    "requireArg",
                    arrayOf(Array<String>::class.java, String::class.java),
                    arrayOf<Any?>(arrayOf("--out", "x"), "--vectors"),
                )
            }
            Check.assertEquals("缺少参数 --vectors", e.message, "缺少参数名必须报出参数名")
        }

        test("EventIdRunner 的参数解析：参数名后面没有值时必须明确报错") {
            val e = expectThrow<IllegalArgumentException> {
                invokePrivateStatic(
                    "com.ro.golden.EventIdRunnerKt",
                    "requireArg",
                    arrayOf(Array<String>::class.java, String::class.java),
                    arrayOf<Any?>(arrayOf("--vectors"), "--vectors"),
                )
            }
            Check.assertEquals("缺少参数 --vectors", e.message, "参数名后面没有值必须报出参数名")
        }

        test("EventIdRunner 的 CLI：写出的文件必须与冻结向量的 'id | expected' 逐字节一致") {
            withTempDir { dir ->
                val out = dir.resolve("nested").resolve("event_id_out.txt").toFile()
                invokeRunnerMain(
                    "com.ro.golden.EventIdRunnerKt",
                    arrayOf("--vectors", SourceScan.eventIdVectorsFile().path, "--out", out.path),
                )
                Check.assertTrue(out.isFile, "CLI 必须创建输出文件")
                Check.assertTrue(out.parentFile.isDirectory, "CLI 必须创建不存在的输出目录")
                val bytes = out.readBytes()
                Check.assertFalse(hasUtf8Bom(bytes), "输出文件不得带 UTF-8 BOM")
                val expected = EventIdRunner.load(SourceScan.eventIdVectorsFile())
                    .joinToString("") { "${it.id} | ${it.expected}\n" }
                Check.assertEquals(
                    expected,
                    String(bytes, Charsets.UTF_8),
                    "CLI 输出必须与冻结向量的 'id | expected' 列逐字节一致（scripts/check-event-id.sh 靠 cmp 它）",
                )
                Check.assertEquals(0x0A.toByte(), bytes.last(), "输出文件必须以 LF 结尾")
                Check.assertFalse(
                    String(bytes, Charsets.UTF_8).contains("\r"),
                    "输出文件不得含 CR（行尾必须是 LF）",
                )
            }
        }
    }

    // =====================================================================
    // com.ro.golden.GoldenRunner
    // =====================================================================
    r.suite("GoldenCoverage/GoldenRunner") {

        test("GoldenRunner.formatLine：无动作时冒号后为空且不留尾随空格") {
            Check.assertEquals(
                "v001/x:",
                GoldenRunner.formatLine("v001", "x", emptyList()),
                "无动作时冒号后必须为空、**不能**留一个尾随空格",
            )
        }

        test("GoldenRunner.formatLine：一个/两个动作时必须写成 '<动作>,<sdk_id>,<原因>' 三元组") {
            Check.assertEquals(
                "v001/x: 1,3,9",
                GoldenRunner.formatLine("v001", "x", listOf(RoAction(1, 3, 9))),
                "单动作的格式必须是 '动作,sdk_id,原因'",
            )
            Check.assertEquals(
                "v001/x: 1,3,9 | 2,4,1",
                GoldenRunner.formatLine("v001", "x", listOf(RoAction(1, 3, 9), RoAction(2, 4, 1))),
                "多动作之间必须用 ' | ' 分隔",
            )
        }

        test("GoldenRunner.run：--latch-event 口径下必须真的产生不一致（条数由 CoreGoldenVector 那条实算对账）") {
            val vectors = GoldenVectors.load(SourceScan.goldenVectorsFile())
            val latched = GoldenRunner.run(vectors, latchEvent = true)
            // ⚠️ **不写死条数** —— 它是一条派生量（向量一改就变）。
            //    「冲突面恰好等于独立实算的结果」由 `CoreGoldenVectorTest` 断言；
            //    这条只负责覆盖 `run(latchEvent = true)` 这条分支与
            //    `firstMismatch` 的**格式**。
            //    但「> 0」必须断言 —— 否则这条用例可能**空转**。
            Check.assertTrue(
                latched.mismatchCount > 0,
                "开启 --latch-event 后 mismatch 反而为 0 —— 说明它根本没区分两种口径",
            )
            Check.assertTrue(
                latched.firstMismatch!!.startsWith("golden mismatch: "),
                "firstMismatch 必须以 'golden mismatch: ' 开头，实际：${latched.firstMismatch}",
            )
            Check.assertTrue(
                latched.firstMismatch!!.contains("expected: "),
                "firstMismatch 必须给出期望值",
            )
            Check.assertTrue(
                latched.firstMismatch!!.contains("actual  : "),
                "firstMismatch 必须给出实际值",
            )
        }

        test("GoldenRunner 的参数解析：缺少参数名时必须明确报错") {
            val e = expectThrow<IllegalArgumentException> {
                invokePrivateStatic(
                    "com.ro.golden.GoldenRunnerKt",
                    "requireArg",
                    arrayOf(Array<String>::class.java, String::class.java),
                    arrayOf<Any?>(arrayOf("--out", "x"), "--vectors"),
                )
            }
            Check.assertEquals("缺少参数 --vectors", e.message, "缺少参数名必须报出参数名")
        }

        test("GoldenRunner 的参数解析：参数名后面没有值时必须明确报错") {
            val e = expectThrow<IllegalArgumentException> {
                invokePrivateStatic(
                    "com.ro.golden.GoldenRunnerKt",
                    "requireArg",
                    arrayOf(Array<String>::class.java, String::class.java),
                    arrayOf<Any?>(arrayOf("--out"), "--out"),
                )
            }
            Check.assertEquals("缺少参数 --out", e.message, "参数名后面没有值必须报出参数名")
        }

        test("GoldenRunner 的 CLI：写出的文件必须与每条用例的 expect 逐字节一致") {
            withTempDir { dir ->
                val out = dir.resolve("deep").resolve("dir").resolve("golden_out.txt").toFile()
                invokeRunnerMain(
                    "com.ro.golden.GoldenRunnerKt",
                    arrayOf("--vectors", SourceScan.goldenVectorsFile().path, "--out", out.path),
                )
                Check.assertTrue(out.isFile, "CLI 必须创建输出文件")
                Check.assertTrue(out.parentFile.isDirectory, "CLI 必须创建不存在的输出目录")
                val vectors = GoldenVectors.load(SourceScan.goldenVectorsFile())
                val expected = buildString {
                    for (v in vectors) {
                        for (c in v.cases) {
                            append(GoldenRunner.formatLine(v.id, c.name, c.expect)).append('\n')
                        }
                    }
                }
                val bytes = out.readBytes()
                Check.assertFalse(hasUtf8Bom(bytes), "输出文件不得带 UTF-8 BOM")
                Check.assertEquals(
                    expected,
                    String(bytes, Charsets.UTF_8),
                    "CLI 输出必须与每条用例的 expect 逐字节一致（scripts/check-golden.sh 靠 cmp 它）",
                )
                Check.assertEquals(0x0A.toByte(), bytes.last(), "输出文件必须以 LF 结尾")
                Check.assertFalse(
                    String(bytes, Charsets.UTF_8).contains("\r"),
                    "输出文件不得含 CR（行尾必须是 LF）",
                )
            }
        }
    }
}

// ---------------------------------------------------------------------------
// 私有辅助（**只在本文件内可见**，不与其它人的测试文件冲突）
// ---------------------------------------------------------------------------

/**
 * 断言 [body] 抛出指定类型的异常，并把它交回给调用方继续断言消息。
 *
 * 刻意区分「抛了别的异常」和「根本没抛」——这两种失败原因必须分开报。
 */
private inline fun <reified T : Throwable> expectThrow(body: () -> Unit): T {
    try {
        body()
    } catch (t: Throwable) {
        if (t is T) return t
        throw TestFailure(
            "期望抛出 ${T::class.simpleName}，实际是 ${t::class.simpleName}: ${t.message}",
        )
    }
    throw TestFailure("期望抛出 ${T::class.simpleName}，但调用正常返回了（没有抛异常）")
}

/** 在系统临时目录里建一个目录，跑完 [body] 后删掉。 */
private fun withTempDir(body: (Path) -> Unit) {
    val dir = Files.createTempDirectory("ro-golden-coverage")
    try {
        body(dir)
    } finally {
        dir.toFile().deleteRecursively()
    }
}

/** 在临时目录里写一个文本文件（UTF-8、LF 行尾）。 */
private fun writeTempFile(dir: Path, name: String, content: String): File {
    val file = dir.resolve(name).toFile()
    file.writeBytes(content.toByteArray(Charsets.UTF_8))
    return file
}

/** 字节序列是否带 UTF-8 BOM。 */
private fun hasUtf8Bom(bytes: ByteArray): Boolean =
    bytes.size >= 3 &&
        bytes[0] == 0xEF.toByte() &&
        bytes[1] == 0xBB.toByte() &&
        bytes[2] == 0xBF.toByte()

/**
 * 调用一个 **静态** 方法（可能是私有的），并把被调用方的异常原样抛出来。
 *
 * 反射只是测试手段：生产代码的可见性 **没有** 被改动。
 */
private fun invokePrivateStatic(
    facadeClassName: String,
    methodName: String,
    parameterTypes: Array<Class<*>>,
    args: Array<Any?>,
): Any? {
    val cls = Class.forName(facadeClassName)
    val method = cls.getDeclaredMethod(methodName, *parameterTypes)
    method.isAccessible = true
    return try {
        method.invoke(null, *args)
    } catch (e: InvocationTargetException) {
        throw e.cause ?: e
    }
}

/**
 * 调用 runner 的 CLI 入口 `main`。
 *
 * ⚠️ **只能走成功路径**：`main` 的错误分支全是 `exitProcess(...)`，
 * 在单测 JVM 里会把整个测试进程结束掉。
 */
private fun invokeRunnerMain(facadeClassName: String, args: Array<String>) {
    invokePrivateStatic(
        facadeClassName,
        "main",
        arrayOf(Array<String>::class.java),
        arrayOf<Any?>(args),
    )
}

/**
 * `GoldenVectors.loadText` 的输入：**字段类型与期望类型不一致**的向量。
 *
 * 钉的是「类型兜底」：Double 取整数部分、非数字落到缺省值，而不是崩溃。
 */
private val TYPE_FALLBACK_VECTORS_JSON = """
[
  {
    "id": "t001_types",
    "description": "类型兜底",
    "plan": {
      "entries": [
        {
          "sdk_id": 1.0,
          "priority": "x",
          "trigger": 1,
          "requires_consent": 0,
          "requires_login": 0,
          "on_main_thread": 0,
          "timeout_ms": 0,
          "condition_timeout_ms": 0,
          "on_condition_timeout": 0,
          "deps_mask": 0,
          "enabled": 1
        }
      ],
      "entry_count": 1,
      "consent_mode": 0,
      "consent_timeout_ms": 0,
      "on_timeout_deny": 1,
      "init_budget_ms": 0
    },
    "cases": [
      {
        "name": "c1",
        "state": {
          "consent_state": 1,
          "login_state": 1,
          "executed_mask": "nope",
          "skipped_mask": 0,
          "triggered_mask": 2
        },
        "event": 1,
        "now_ms": 1.5,
        "expect": []
      }
    ]
  }
]
""".trimIndent()

/** `GoldenVectors.loadText` 的输入：**只有最少的字段**，其余全部走缺省值。 */
private val MINIMAL_VECTORS_JSON = """
[
  {
    "id": "t002_minimal",
    "plan": { "entries": [ { "sdk_id": 0 } ] },
    "cases": [
      { "name": "c1", "state": {}, "event": 1, "now_ms": 0, "expect": [] }
    ]
  }
]
""".trimIndent()
