// =============================================================================
// RO Core —— 端到端 golden 向量断言（TypeScript 第三份实现）
//
// ## 这条测试锁住什么
//
// 前面的 `core.test.ts` 是 **语义单测**：它证明「TS 端自己的理解是自洽的」。
// 这条证明的是另一件事 —— **TS 端与 Kotlin / Swift 端落在同一组值上**：
//
//   1. 跑 **真实** 的 `golden/core/vectors.json`（不是内联的小样本）；
//   2. 每条用例的实际动作序列必须与向量里的 `expect` **逐字段相同**；
//   3. 规范化输出的**格式**必须与 runner 契约一致
//      （行尾不留空格、分隔符 ` | `、行尾 LF、末尾保留换行、无 BOM）。
//
// ## 为什么必须直接读仓里的向量文件
//
// 向量是 **冻结的跨端契约**。如果这条测试用的是一份内联副本，
// 那它锁住的是「内联副本与仓里的向量是否一致」——
// 而**向量本身被改坏**时（少一条用例、expect 被改），测试照样绿。
// → 必须直接读 `golden/core/vectors.json` 这一个真源。
//
// 跨端「逐字节相同」的另一半（Kotlin / Swift 输出与 TS 输出逐字节相同）
// 由 `scripts/check-golden.sh` 的三端比对负责 —— 本条只管 TS 自己对不对。
// =============================================================================

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

import { formatLine, run } from "../src/golden-runner.ts";
import { parseVectors } from "../src/vectors.ts";
import { onEvent } from "../src/core.ts";
import type { RoAction } from "../src/abi.ts";

/** 仓库根（`core/typescript/test/` → 上三级）。 */
const REPO_ROOT = join(dirname(fileURLToPath(import.meta.url)), "..", "..", "..");

/** 冻结向量的唯一真源。 */
const VECTORS_PATH = join(REPO_ROOT, "golden", "core", "vectors.json");

const vectorsText = readFileSync(VECTORS_PATH, "utf8");
const vectors = parseVectors(vectorsText);

/** 全部用例数（每个 vector 的每个 case 各算一条）。 */
const TOTAL_CASES = vectors.reduce((sum, v) => sum + v.cases.length, 0);

test("向量文件本身非空（空集合必须判红，否则下面的断言全是空转）", () => {
  assert.ok(vectors.length > 0, "golden 向量文件解析出 0 个向量");
  assert.ok(TOTAL_CASES > 0, "golden 向量文件解析出 0 条用例");
});

test("跑真实冻结向量：每条用例的实际动作 == 向量里的 expect", () => {
  const result = run(vectors);
  assert.equal(
    result.mismatchCount,
    0,
    `有 ${result.mismatchCount} 条用例与 expect 不一致：\n${result.firstMismatch ?? ""}`,
  );
  assert.equal(result.firstMismatch, null);
});

test("规范化输出：每个 case 恰好一行，行数 == 用例数", () => {
  const result = run(vectors);
  const lines = result.output.split("\n");
  // 末尾保留换行 → split 会多出一个空串。
  assert.equal(lines.length, TOTAL_CASES + 1);
  assert.equal(lines[lines.length - 1], "");
  assert.ok(
    lines.slice(0, TOTAL_CASES).every((line) => line.length > 0),
    "存在空行（用例名缺失）",
  );
});

test("规范化输出：行尾不留空格、含 CR、行尾 LF、末尾保留换行", () => {
  const result = run(vectors);
  const body = result.output.slice(0, result.output.length - 1);
  const lines = body.split("\n");

  for (const line of lines) {
    assert.ok(!line.endsWith(" "), `行尾有空格：${JSON.stringify(line)}`);
    assert.ok(!line.includes("\r"), `行内含 CR：${JSON.stringify(line)}`);
  }
  assert.ok(result.output.endsWith("\n"), "文件末尾没有换行");
  assert.ok(!result.output.startsWith("\uFEFF"), "输出带 BOM");
});

test("规范化输出：每行形如 <vector_id>/<case_name>: a,s,r | a,s,r", () => {
  const result = run(vectors);
  const body = result.output.slice(0, result.output.length - 1);
  const lines = body.split("\n");

  let index = 0;
  for (const vector of vectors) {
    for (const goldenCase of vector.cases) {
      const line = lines[index];
      index += 1;

      // ⚠️ **不能按「第一个冒号」切**：用例名本身可能含冒号
      // （例如 `... login pending (the user may log in later):`）。
      // → 用**已知的期望前缀**去比对，歧义直接消失。
      const prefix = `${vector.id}/${goldenCase.name}:`;
      assert.ok(
        line.startsWith(prefix),
        `第 ${index} 行的前缀不对：期望以 ${JSON.stringify(prefix)} 开头，实际 ${JSON.stringify(line)}`,
      );

      const rest = line.slice(prefix.length);
      if (rest.length === 0) continue;
      // 有动作时冒号后是**一个**空格（不是零个、也不是两个）。
      assert.ok(rest.startsWith(" "), `冒号后缺分隔空格：${JSON.stringify(line)}`);
      for (const triple of rest.slice(1).split(" | ")) {
        assert.match(triple, /^\d+,\d+,\d+$/, `动作三元组格式不对：${JSON.stringify(triple)}`);
      }
    }
  }
  assert.equal(index, lines.length);
});

test("无动作时行尾不留空格（规则文字，不是契约示例的排版）", () => {
  assert.equal(formatLine("v001", "no action", []), "v001/no action:");
});

test("有动作时分隔符是 ' | '（空格 + 竖线 + 空格）", () => {
  assert.equal(
    formatLine("v001", "two", [
      { action: 1, sdkId: 0, reason: 8 },
      { action: 2, sdkId: 1, reason: 1 },
    ]),
    "v001/two: 1,0,8 | 2,1,1",
  );
});

test("闩锁口径：默认按向量的 triggered_mask 原样使用（不代劳置位）", () => {
  // ⚠️ **冲突条数不写死** —— 它是「置位口径改变了结果」的用例数，
  //    一条**派生量**：向量一改它就变（上一轮扩容时它就变了）。
  //
  //    → 这里**独立实算**：对每条用例跑两次 Core（原样掩码 vs OR 上
  //      `bit(event)` 之后的掩码），两次结果不同 = 该用例会被置位口径改变。
  //      再与 runner 报告的条数**逐条对账**。
  //
  //    口径与 `run(vectors, true)` 完全一致（Kotlin / Swift 端同口径）。
  const conflicts: string[] = [];
  for (const vector of vectors) {
    for (const goldenCase of vector.cases) {
      const plain: RoAction[] = [];
      onEvent(vector.plan, goldenCase.event, goldenCase.nowMs, goldenCase.state, plain);

      const latchedState = {
        ...goldenCase.state,
        triggeredMask: goldenCase.state.triggeredMask | (1 << goldenCase.event),
      };
      const latched: RoAction[] = [];
      onEvent(vector.plan, goldenCase.event, goldenCase.nowMs, latchedState, latched);

      const same =
        plain.length === latched.length &&
        plain.every(
          (action, index) =>
            action.action === latched[index].action &&
            action.sdkId === latched[index].sdkId &&
            action.reason === latched[index].reason,
        );
      if (!same) {
        conflicts.push(`${vector.id}/${goldenCase.name}`);
      }
    }
  }

  // 空集合必须判红：一条都不冲突 = 这条用例根本没区分两种口径。
  assert.ok(
    conflicts.length > 0,
    "置位口径与原口径的冲突面为空 —— 这条用例没有区分力",
  );

  const withLatch = run(vectors, true);
  const withoutLatch = run(vectors, false);
  assert.equal(withoutLatch.mismatchCount, 0);
  assert.equal(
    withLatch.mismatchCount,
    conflicts.length,
    `runner 报告的冲突条数必须与独立实算的一致；实算出的冲突用例：${conflicts.join(", ")}`,
  );

  // 冲突**只可能**来自「掩码里原本没有这一位」的用例 ——
  // 原本就有的话，OR 上去不会有任何变化，绝不可能冲突。
  for (const vector of vectors) {
    for (const goldenCase of vector.cases) {
      const alreadySet = (goldenCase.state.triggeredMask & (1 << goldenCase.event)) !== 0;
      if (alreadySet) {
        const key = `${vector.id}/${goldenCase.name}`;
        assert.ok(
          !conflicts.includes(key),
          `${key} 的 triggered_mask 里本来就有 bit(event)，不可能被置位口径改变`,
        );
      }
    }
  }
});
