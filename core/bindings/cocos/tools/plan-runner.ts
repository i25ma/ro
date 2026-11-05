// =============================================================================
// Plan runner —— `plan.bin` 解码器与 CI 之间的唯一接口
// （`scripts/PLAN-RUNNER-CONTRACT.md`）。
//
// ## 为什么它在 `tools/` 而不是 `src/`
//
// `src/` 是**要被游戏加载**的代码 —— 那里的每一条 import 都必须是**浏览器安全**的
// （「H5 场景零原生桥」）。
// 而本 runner 要读写文件、用 `process.argv` → 它是**开发期工具**，不是运行期代码。
// → 放 `tools/`，`src/` 就保持 100% 浏览器安全，
//   而门禁可以**无例外地**扫 `src/`（有例外就等于没有）。
//
// ## 契约
//
// 1. 读入 `--vectors` 指定的 JSON；
// 2. 对每条向量：用**自己的** `loadPlan()` 解码；
// 3. 按契约格式写入 `--out`（**每条向量一行 JSON**）；
// 4. 退出码 0。
//
// **stdout 不输出任何东西** —— 规范化结果写进 `--out`；错误信息写 stderr。
//
// ## ⚠️ 这里**不做**比较
//
// runner 只负责「**我解出来是什么**」——
// 比较由 `tools/check_cocos_binding.py` 拿 `--out` 与向量文件里的 `expect` 对账。
//
// 为什么不让 runner 自己比：
//   · 那样「比较逻辑」和「解码逻辑」住在同一处 → 一处写错 = 一起绿；
//   · 而且 `expect` 的比对是**跨语言**的事（JSON 是 snake_case，TS 是 camelCase）——
//     放在 Python 侧做，**比较逻辑只有一份**，且那份是**独立于 TS 的实现**。
//
// ## ⚠️ 输入坏了必须**当场炸**
//
//   · 向量文件读不到 / 不是 JSON / `vectors` 数组为空 → **退出码 1**；
//   · 某条向量的 `plan_b64` 不是合法 base64 → **退出码 1**。
//
// 不能把坏输入变成「一条拒绝」——
// 因为期望值可能**恰好**也是「拒绝」→ 缺陷被静默放过。
// → 「输入本身坏了」与「解码器判它非法」必须**分得开**。
// =============================================================================

import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname } from "node:path";

import { decodeVector } from "../src/plan-vectors.ts";
import type { PlanVector } from "../src/plan-vectors.ts";

/** 向量文件的形状。 */
interface PlanVectorDocument {
  version?: number;
  note?: string;
  vectors?: PlanVector[];
}

/** 从命令行参数里取 `--name` 的值。 */
function argValue(name: string): string | undefined {
  const argv = process.argv.slice(2);
  const index = argv.indexOf(name);
  if (index < 0) return undefined;
  return argv[index + 1];
}

/** 主流程。 */
function main(): number {
  const vectorsPath = argValue("--vectors");
  const outPath = argValue("--out");
  if (vectorsPath === undefined || outPath === undefined) {
    process.stderr.write(
      "usage: node tools/plan-runner.ts --vectors <path> --out <path>\n",
    );
    return 1;
  }

  let document: PlanVectorDocument;
  try {
    const raw = readFileSync(vectorsPath, "utf-8");
    document = JSON.parse(raw) as PlanVectorDocument;
  } catch (error) {
    process.stderr.write(
      `PLAN-RUNNER: 读不到 / 解析不了向量文件 ${vectorsPath}: ${
        error instanceof Error ? error.message : String(error)
      }\n`,
    );
    return 1;
  }

  const vectors = document.vectors;
  if (!Array.isArray(vectors) || vectors.length === 0) {
    process.stderr.write(
      "PLAN-RUNNER: 向量文件里一条向量都没有（空集合必须判红 —— " +
        "「扫了 0 条」和「全部通过」在结果上长得一模一样）\n",
    );
    return 1;
  }

  const lines: string[] = [];
  for (const vector of vectors) {
    if (typeof vector?.id !== "string" || typeof vector?.plan_b64 !== "string") {
      process.stderr.write(
        `PLAN-RUNNER: 向量 ${String(vector?.id)} 结构不合法（缺 id / plan_b64）\n`,
      );
      return 1;
    }
    let result;
    try {
      result = decodeVector(vector);
    } catch (error) {
      // ⚠️ **解码失败必须当场炸** —— 见文件顶部「输入坏了必须当场炸」。
      process.stderr.write(
        `PLAN-RUNNER: 向量 ${vector.id} 的 plan_b64 解不开: ${
          error instanceof Error ? error.message : String(error)
        }\n`,
      );
      return 1;
    }
    lines.push(JSON.stringify({ id: vector.id, result }));
  }

  mkdirSync(dirname(outPath), { recursive: true });
  writeFileSync(outPath, lines.join("\n") + "\n", "utf-8");
  return 0;
}

// ⚠️ **这里不许用 `process.exit()`** ——
//
// Windows 上 Node 在**退出期**会踩 libuv 断言：
//   `Assertion failed: !(handle->flags & UV_HANDLE_CLOSING), file src\win\async.c`
// 那是**上游 Node 缺陷**（nodejs/node#56645，Node ≤24.19 / 26.0–26.6 受影响，
// 24.20.0 与 26.7.0 修好）—— 触发条件正是「进程退出时还有 handle 在飞」，
// 而 `process.exit()` **强杀运行时**正好会撞上。
//
// 后果不是「跑不出来」，而是**假红**：活已经干完（输出文件已写好），
// 却在退出时 abort，退出码 `0xC0000409` 被 Git Bash 显示成 **127**
// → 门禁报「执行失败（退出码 127）」，而真相是「Node 自己崩了」。
// 2026-11-05 本机全量门禁就撞到过一次（`scripts/check-golden.sh` 那一步）。
//
// 上游给的绕法就是现在这一行：**用 `process.exitCode` 让 Node 自己排空事件循环**
// → 退出码完全相同，且不撞那个断言。
// （本仓的守卫：`tools/check_typescript.py entry` —— 仓里任何 `.ts` 都不许强退。）
process.exitCode = main();
