package com.ro.test

import com.ro.core.RoAction
import com.ro.core.RoCore
import com.ro.core.RoState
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

        test("全部 golden 用例逐条复现（顺序 + 三元组完全一致；条数由向量文件本身决定）") {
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
            // ⚠️ **这里不写死条数**。
            //    写死的计数会随向量扩容而漂 —— 本仓已经吃过这个亏：
            //    扩容之后 `assertEquals(64, caseCount)` 直接把测试变红，
            //    而「64」这个数字**从来不是这条测试要断言的东西**。
            //
            //    条数这件事分两处管：
            //      · **下限**（要求）→ 只写在生成器一处
            //        （`tools/gen_core_vectors.py` 的 `MIN_CASES`），
            //        CI 的 `scripts/check-golden.sh` ⓪ 层跑它；
            //      · **当前值**（事实）→ `golden/core/README.md` 的真源块，
            //        由文档漂移探测器逐个核对。
            //    这条测试只管「**每一条都复现**」—— 那才是它该断言的。
            Check.assertTrue(caseCount > 0, "向量文件里一条用例都没有（空集合必须判红）")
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
            val flagged = raw.mapNotNull { element ->
                val obj = element as? Map<String, Any?> ?: return@mapNotNull null
                if (obj["deliberately_illegal"] == true) obj["id"] as? String else null
            }.toSet()
            // ⚠️ **不写死「几个」** —— 故意非法的向量会随边界用例一起增加。
            //    这里断言的是「非空」；真正的内容由下面那条
            //    「标记 ⟺ Core 拒绝」的不变量钉住。
            Check.assertTrue(
                flagged.isNotEmpty(),
                "向量文件里一个故意非法的向量都没有（空集合必须判红）",
            )

            val vectors = GoldenVectors.load(SourceScan.goldenVectorsFile())
            val result = GoldenRunner.run(vectors)
            Check.assertEquals(0, result.mismatchCount, "忽略标记后必须全部复现")
            for (id in flagged) {
                Check.assertTrue(
                    result.output.contains("$id/"),
                    "runner 必须照常输出故意非法的向量 $id 的用例行",
                )
            }

            // ⚠️ **标记 ⟺ Core 拒绝**（双向不变量）。
            //    只查一个方向是不够的：
            //      · 「标了就必须被拒」→ 已有用例覆盖（上面那条按结构筛的）；
            //      · 「没标就必须被接受」→ **本条**覆盖 ——
            //        否则一个**漏标**的非法向量会静默通过
            //        （`check-spec-consistency.sh` 会豁免它的结构规则）。
            for (vector in vectors) {
                val out = ArrayList<RoAction>()
                val accepted = RoCore.onEvent(vector.plan, 1, 0L, RoState(), out)
                if (vector.id in flagged) {
                    Check.assertFalse(accepted, "${vector.id} 标了 deliberately_illegal，Core 必须拒绝它")
                } else {
                    Check.assertTrue(accepted, "${vector.id} 没标 deliberately_illegal，Core 必须接受它")
                }
            }
        }

        test("runner 的输出逐行符合契约格式（字段顺序 / 分隔符 / 行尾）") {
            val vectors = GoldenVectors.load(SourceScan.goldenVectorsFile())
            val result = GoldenRunner.run(vectors)
            Check.assertEquals(0, result.mismatchCount, "runner 报告了不一致：${result.firstMismatch}")
            val lines = result.output.split("\n")
            // 最后一行是空的（文件末尾保留换行符）
            Check.assertEquals("", lines.last(), "输出必须以换行符结尾")
            val body = lines.dropLast(1)
            // 行数必须等于**文件里的用例数**（现算，不是写死的数）——
            // 这条断言真正拦的是「runner 漏跑了用例」。
            val caseCount = vectors.sumOf { it.cases.size }
            Check.assertTrue(caseCount > 0, "向量文件里一条用例都没有（空集合必须判红）")
            Check.assertEquals(caseCount, body.size, "输出行数应当等于用例数")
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

        test("闩锁口径：默认原样使用 triggered_mask；置位口径的冲突面必须与「独立实算」逐条一致") {
            val vectors = GoldenVectors.load(SourceScan.goldenVectorsFile())
            val defaultRun = GoldenRunner.run(vectors, latchEvent = false)
            Check.assertEquals(0, defaultRun.mismatchCount, "默认口径必须复现全部用例")

            // ⚠️ **冲突条数不写死**。
            //    它是「置位口径改变了结果」的用例数 —— 一条**派生量**：
            //    向量一改它就变（上一轮扩容时它从 2 变成了别的数，
            //    而写死 `2` 的断言当场把测试变红 —— 但那是**断言写错了**，不是行为坏了）。
            //
            //    → 这里**独立算一遍**（对每条用例跑两次 Core：原样掩码 vs
            //      OR 上 `bit(event)` 之后的掩码），再与 runner 报告的条数对账。
            //    口径与 `GoldenRunner` 的 `--latch-event` 完全一致。
            val conflicts = ArrayList<String>()
            for (vector in vectors) {
                for (goldenCase in vector.cases) {
                    val plain = ArrayList<RoAction>()
                    RoCore.onEvent(vector.plan, goldenCase.event, goldenCase.nowMs, goldenCase.state, plain)
                    val latched = ArrayList<RoAction>()
                    val latchedState = goldenCase.state.copy(
                        triggeredMask = goldenCase.state.triggeredMask or (1 shl goldenCase.event),
                    )
                    RoCore.onEvent(vector.plan, goldenCase.event, goldenCase.nowMs, latchedState, latched)
                    if (plain.toList() != latched.toList()) {
                        conflicts.add("${vector.id}/${goldenCase.name}")
                    }
                }
            }
            // 空集合必须判红：一条都不冲突 = 这条用例根本没区分两种口径。
            Check.assertTrue(
                conflicts.isNotEmpty(),
                "置位口径与原口径的冲突面为空 —— 这条用例没有区分力",
            )

            val latchedRun = GoldenRunner.run(vectors, latchEvent = true)
            Check.assertEquals(
                conflicts.size,
                latchedRun.mismatchCount,
                "runner 报告的冲突条数必须与独立实算的一致；" +
                    "实算出的冲突用例：${conflicts.joinToString(", ")}",
            )

            // 冲突**只可能**来自「掩码里原本没有这一位」的用例 ——
            // 原本就有的话，OR 上去不会有任何变化，绝不可能冲突。
            // 这条不变量把「冲突」和它的**成因**绑在一起，
            // 防止一个只会数条数的实现蒙混过关。
            for (vector in vectors) {
                for (goldenCase in vector.cases) {
                    val alreadySet = (goldenCase.state.triggeredMask and (1 shl goldenCase.event)) != 0
                    if (alreadySet) {
                        val key = "${vector.id}/${goldenCase.name}"
                        Check.assertTrue(
                            key !in conflicts,
                            "$key 的 triggered_mask 里本来就有 bit(event)，不可能被置位口径改变",
                        )
                    }
                }
            }
        }
    }
}
