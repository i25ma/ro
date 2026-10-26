package com.ro.test

import com.ro.core.RoAction
import com.ro.core.RoCore
import com.ro.golden.GoldenRunner
import com.ro.golden.GoldenVectors
import com.ro.json.MiniJson
import com.ro.testkit.Check
import com.ro.testkit.SourceScan
import com.ro.testkit.TestRegistry

/**
 * **Golden vectors 测试** —— 行为契约的回归门禁。
 *
 * 这组用例与 `goldenRun` runner 跑的是 **同一份** `golden/core/vectors.json`，
 * 因此 CI 上任何行为漂移都会让 `gradle test` 变红（而不只是让跨端 diff 变红）。
 */
fun coreGoldenVectorSuite(r: TestRegistry) {
    r.suite("CoreGoldenVectors") {

        test("全部 64 条 golden 用例逐条复现（顺序 + 三元组完全一致）") {
            val vectors = GoldenVectors.load(SourceScan.goldenVectorsFile())
            var caseCount = 0
            val failures = ArrayList<String>()
            val actual = ArrayList<RoAction>()
            for (vector in vectors) {
                for (goldenCase in vector.cases) {
                    caseCount++
                    actual.clear()
                    RoCore.onEvent(vector.plan, goldenCase.event, goldenCase.nowMs, goldenCase.state, actual)
                    if (actual.toList() != goldenCase.expect) {
                        failures.add(
                            "${vector.id}/${goldenCase.name}\n" +
                                "         期望: ${goldenCase.expect}\n" +
                                "         实际: $actual",
                        )
                    }
                }
            }
            Check.assertEquals(64, caseCount, "golden 用例总数不对")
            Check.assertEquals(
                emptyList<String>(),
                failures,
                "有 ${failures.size} 条 golden 用例与 expect 不一致：\n" + failures.joinToString("\n"),
            )
        }

        test("故意非法的向量：Core 拒绝整份计划（返回 false + 空动作集）") {
            val vectors = GoldenVectors.load(SourceScan.goldenVectorsFile())
            val illegal = vectors.filter { vector ->
                vector.plan.entryCount > RoCore.MAX_ENTRIES || vector.plan.entries.size > RoCore.MAX_ENTRIES
            }
            Check.assertTrue(
                illegal.isNotEmpty(),
                "向量文件里应当至少有两个故意非法的向量（entry_count 越界 / 条目数越界）",
            )
            val actual = ArrayList<RoAction>()
            for (vector in illegal) {
                for (goldenCase in vector.cases) {
                    actual.clear()
                    val ok = RoCore.onEvent(vector.plan, goldenCase.event, goldenCase.nowMs, goldenCase.state, actual)
                    Check.assertFalse(ok, "${vector.id} 应当被 Core 判为非法输入")
                    Check.assertEquals(emptyList<RoAction>(), actual.toList(), "${vector.id} 应当产出空动作集")
                    Check.assertEquals(
                        emptyList<RoAction>(),
                        goldenCase.expect,
                        "${vector.id} 的 expect 应当是空动作集",
                    )
                }
            }
        }

        test("entry_count 取自向量本身（不是 entries.size）") {
            val vectors = GoldenVectors.load(SourceScan.goldenVectorsFile())
            val v017 = vectors.first { it.id == "v017_illegal_entry_count" }
            Check.assertEquals(99, v017.plan.entryCount, "v017 的 entry_count 必须原样保留为 99")
            Check.assertEquals(1, v017.plan.entries.size, "v017 的 entries 应当只有 1 条")
            val v018 = vectors.first { it.id == "v018_too_many_entries" }
            Check.assertEquals(33, v018.plan.entries.size, "v018 的 entries 应当有 33 条")
            Check.assertTrue(v018.plan.entryCount > RoCore.MAX_ENTRIES, "v018 的 entry_count 应当越界")
        }

        test("deliberately_illegal 标记只是元数据：runner 必须忽略它并照常执行用例") {
            val raw = MiniJson.parseArray(SourceScan.goldenVectorsFile().readText())
            @Suppress("UNCHECKED_CAST")
            val illegal = raw.filter { element ->
                (element as? Map<String, Any?>)?.get("deliberately_illegal") == true
            }
            Check.assertEquals(2, illegal.size, "向量文件里应当有 2 个故意非法的向量")

            val vectors = GoldenVectors.load(SourceScan.goldenVectorsFile())
            val result = GoldenRunner.run(vectors)
            Check.assertEquals(0, result.mismatchCount, "忽略标记后必须全部复现")
            Check.assertTrue(
                result.output.contains("v017_illegal_entry_count/"),
                "runner 必须照常输出非法向量的用例行",
            )
            Check.assertTrue(
                result.output.contains("v018_too_many_entries/"),
                "runner 必须照常输出非法向量的用例行",
            )
        }

        test("runner 的输出逐行符合契约格式（字段顺序 / 分隔符 / 行尾）") {
            val vectors = GoldenVectors.load(SourceScan.goldenVectorsFile())
            val result = GoldenRunner.run(vectors)
            Check.assertEquals(0, result.mismatchCount, "runner 报告了不一致：${result.firstMismatch}")
            val lines = result.output.split("\n")
            // 最后一行是空的（文件末尾保留换行符）
            Check.assertEquals("", lines.last(), "输出必须以换行符结尾")
            val body = lines.dropLast(1)
            Check.assertEquals(64, body.size, "输出行数应当等于用例数")
            var index = 0
            for (vector in vectors) {
                for (goldenCase in vector.cases) {
                    val line = body[index++]
                    val prefix = "${vector.id}/${goldenCase.name}:"
                    Check.assertTrue(line.startsWith(prefix), "行必须以 '$prefix' 开头：$line")
                    val payload = line.substring(prefix.length)
                    if (payload.isEmpty()) {
                        // 无动作：冒号后为空、行尾不留空格
                        Check.assertFalse(line.endsWith(": "), "无动作的行 **不能** 有尾随空格：$line")
                        continue
                    }
                    Check.assertTrue(payload.startsWith(" "), "有动作时冒号后必须有一个空格：$line")
                    val triples = payload.substring(1).split(" | ")
                    Check.assertTrue(triples.isNotEmpty(), "有动作的行不能为空：$line")
                    for (triple in triples) {
                        val parts = triple.split(",")
                        Check.assertEquals(3, parts.size, "动作三元组必须是 3 个字段：$triple")
                        for (part in parts) {
                            Check.assertTrue(
                                part.isNotEmpty() && part.all { it.isDigit() },
                                "动作字段必须是非负整数：$triple",
                            )
                        }
                    }
                }
            }
        }

        test("runner 的输出与期望的 expect 逐行一致") {
            val vectors = GoldenVectors.load(SourceScan.goldenVectorsFile())
            val result = GoldenRunner.run(vectors)
            val expected = StringBuilder()
            for (vector in vectors) {
                for (goldenCase in vector.cases) {
                    expected.append(GoldenRunner.formatLine(vector.id, goldenCase.name, goldenCase.expect)).append('\n')
                }
            }
            Check.assertEquals(expected.toString(), result.output, "runner 输出与 expect 不一致")
        }

        test("runner 默认按向量的 triggered_mask 原样执行（契约 §3 步骤 2 的偏差已显式化）") {
            val vectors = GoldenVectors.load(SourceScan.goldenVectorsFile())
            val defaultRun = GoldenRunner.run(vectors, latchEvent = false)
            Check.assertEquals(0, defaultRun.mismatchCount, "默认口径必须复现全部用例")

            // 打开开关后，那 2 条「trigger 还没到」的用例会与 expect 不符 —— 这正是
            // 「runner 不代劳置位」的理由（见 GoldenRunner 的 KDoc）。
            val latchedRun = GoldenRunner.run(vectors, latchEvent = true)
            Check.assertEquals(2, latchedRun.mismatchCount, "开启 --latch-event 应当恰好影响 2 条用例")
        }
    }
}
