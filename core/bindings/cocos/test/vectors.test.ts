// =============================================================================
// RO Cocos 绑定 —— **冻结向量**的逐条复现测试
//
// ## 这是什么
//
// `golden/plan/vectors.json` 是 `tools/gen_plan_vectors.py`（Python 参考**编码器**）
// 生成的 —— 字节与**期望的逻辑计划**一起冻住。
//
// 而 TS 端是一份**独立的解码器**。
// → 本测试断言：TS 解码器**逐条还原**那份期望。
//
// ## 为什么这一条特别重要
//
// 本仓反复踩到的形状是：**每份实现各自自洽、各自测试全绿，却从不产生相同的值**。
// TS 端如果只用「TS 构造器 → TS 解码器」自测（`test/plan.test.ts` 就是那样），
// 它证明的只是「TS 跟自己一致」——
// 而 TS 编码侧的布局理解与 Python 编码器**不一致**时，它照样全绿。
//
// → 本测试把 **Python 编码出来的字节**喂给 **TS 解码器**，
//   这是唯一能抓住「两侧对 `plan.bin` 的理解不一致」的那条路。
//
// ## ⚠️ 比较逻辑的**第二份**实现
//
// `tools/check_cocos_binding.py` 里还有一份 Python 比较逻辑。
// 两份**独立**实现 → 一份写错、另一份恰好也写错，才会一起放过一个缺陷。
// =============================================================================

import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, resolve } from "node:path";

import { decodeVector } from "../src/plan-vectors.ts";
import type { CanonicalVector, PlanVector } from "../src/plan-vectors.ts";

const HERE = dirname(fileURLToPath(import.meta.url));
// `ro/core/bindings/cocos/test` → 上溯四级到仓根 `ro` → `golden/plan/vectors.json`
const VECTORS_PATH = resolve(
  HERE,
  "..",
  "..",
  "..",
  "..",
  "golden",
  "plan",
  "vectors.json",
);

interface PlanVectorDocument {
  version?: number;
  vectors?: PlanVector[];
}

const document = JSON.parse(
  readFileSync(VECTORS_PATH, "utf-8"),
) as PlanVectorDocument;

const vectors = document.vectors ?? [];

/** 把两份逻辑计划逐字段比一遍，返回差异描述（空 = 一致）。 */
function diffPlan(
  expected: Record<string, unknown>,
  actual: Record<string, unknown>,
): string[] {
  const problems: string[] = [];
  for (const key of [
    "entry_count",
    "consent_mode",
    "consent_timeout_ms",
    "on_timeout_deny",
    "init_budget_ms",
  ]) {
    if (expected[key] !== actual[key]) {
      problems.push(`${key}: 期望 ${String(expected[key])}，实际 ${String(actual[key])}`);
    }
  }
  const expectedEntries = (expected.entries ?? []) as Array<Record<string, unknown>>;
  const actualEntries = (actual.entries ?? []) as Array<Record<string, unknown>>;
  if (expectedEntries.length !== actualEntries.length) {
    problems.push(`entries 条数: 期望 ${expectedEntries.length}，实际 ${actualEntries.length}`);
    return problems;
  }
  for (let i = 0; i < expectedEntries.length; i += 1) {
    for (const key of [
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
    ]) {
      if (expectedEntries[i][key] !== actualEntries[i][key]) {
        problems.push(
          `entries[${i}].${key}: 期望 ${String(expectedEntries[i][key])}，` +
            `实际 ${String(actualEntries[i][key])}`,
        );
      }
    }
  }
  return problems;
}

test("冻结向量：文件本身不是空的", () => {
  assert.ok(vectors.length > 0, "一条向量都没有 —— 空集合必须判红");
});

test("冻结向量：TS 解码器逐条复现 Python 参考编码器的期望", () => {
  const failures: string[] = [];

  for (const vector of vectors) {
    let result: CanonicalVector;
    try {
      result = decodeVector(vector);
    } catch (error) {
      failures.push(
        `${vector.id}: 解码抛异常: ${error instanceof Error ? error.message : String(error)}`,
      );
      continue;
    }

    const expect = vector.expect;
    if (expect.kind !== result.kind) {
      failures.push(
        `${vector.id}: 期望 kind=${expect.kind}，实际 kind=${result.kind}` +
          (result.kind === "rejected" ? `（理由：${result.reason}）` : ""),
      );
      continue;
    }

    if (expect.kind === "rejected") {
      const keyword = expect.reason_contains ?? "";
      assert.ok(keyword.length > 0, `${vector.id}: 拒绝类向量必须给出 reason_contains`);
      if (result.kind === "rejected" && !result.reason.includes(keyword)) {
        failures.push(
          `${vector.id}: 拒绝理由不含关键词「${keyword}」——实际理由：${result.reason}`,
        );
      }
      continue;
    }

    if (result.kind !== "loaded") continue;
    const problems = diffPlan(expect.plan ?? {}, result.plan as unknown as Record<string, unknown>);
    if (problems.length > 0) {
      failures.push(`${vector.id}: 计划不一致 → ${problems.join("；")}`);
    }
    if (JSON.stringify(expect.adapter_ids) !== JSON.stringify(result.adapter_ids)) {
      failures.push(
        `${vector.id}: adapter_ids 不一致 —— 期望 ${JSON.stringify(expect.adapter_ids)}，` +
          `实际 ${JSON.stringify(result.adapter_ids)}`,
      );
    }
    if (expect.plan_id !== result.plan_id) {
      failures.push(
        `${vector.id}: plan_id 不一致 —— 期望 ${expect.plan_id}，实际 ${result.plan_id}`,
      );
    }
    if (expect.static_hash !== result.static_hash) {
      failures.push(
        `${vector.id}: static_hash 不一致 —— 期望 ${expect.static_hash}，` +
          `实际 ${result.static_hash}`,
      );
    }
  }

  assert.deepEqual(failures, [], `冻结向量复现失败 ${failures.length} 处`);
});

test("冻结向量：处理条数 == 文件里的条数（不许静默跳过）", () => {
  const processed = vectors.map((vector) => {
    try {
      decodeVector(vector);
      return true;
    } catch {
      return false;
    }
  }).filter(Boolean).length;
  assert.equal(
    processed,
    vectors.length,
    "有向量没被处理 —— 静默跳过与「全部通过」在结果上长得一模一样",
  );
});

test("冻结向量：两种 kind 都必须至少有一条", () => {
  const kinds = new Set(vectors.map((v) => v.expect.kind));
  assert.ok(kinds.has("loaded"), "没有「加载成功」的向量 —— 这一族根本没被覆盖");
  assert.ok(kinds.has("rejected"), "没有「整份拒绝」的向量 —— 拒绝路径根本没被覆盖");
});
