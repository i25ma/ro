// =============================================================================
// Golden runner —— 端上 Core 与 CI 之间的唯一接口
// （`scripts/GOLDEN-RUNNER-CONTRACT.md`）。
//
// ## 契约
//
// 1. 读入 `--vectors` 指定的 JSON；
// 2. 对每个 vector 的每个 case：按 `case.state` 构造状态 → 调自己的 Core → 收集动作；
// 3. 按契约格式写入 `--out`；
// 4. 退出码 0（有 mismatch 则退出码 1，mismatch 详情写 stderr）。
//
// **stdout 不输出任何东西**——规范化结果写进 `--out` 文件；差异信息写 stderr。
//
// ## `triggered_mask` 的口径（与契约 §3 步骤 2 的一处已知偏差）
//
// 契约 §3 步骤 2 写的是「把 `bit(case.event)` 置入 `triggered_mask`（宿主职责，Core 不做）」。
// 但 **冻结向量已经把宿主的闩锁状态烘焙进 `case.state.triggered_mask`**，
// 而且有几条用例故意用 `triggered_mask = 0` 表达「这个 trigger 还没到」。
//
// 参考实现（`ro/tools/gen_core_vectors.py`，冻结向量的生成者）**不设置这个位**，
// 且它能复现全部用例 —— 因此本 runner **默认按向量的 `triggered_mask` 原样使用**，
// 把「是否由 runner 代劳置位」交给一个显式开关 `--latch-event`（默认关闭）。
//
// > ⚠️ **跨端一致性提醒**：Kotlin 端与 Swift 端必须采用同一口径，否则
// > `scripts/check-golden.sh` 的逐字节比对会在那几条用例上失败。
//
// ## 故意非法的向量
//
// `golden/core/vectors.json` 里带 `"deliberately_illegal": true` 的向量是
// 给 `scripts/check-spec-consistency.sh` 用的 **元数据**；
// runner **忽略它**、照常执行用例——正是这些用例在验证
// 「Core 遇到非法输入返回空动作集、绝不崩溃、绝不部分加载」。
// =============================================================================

import { readFileSync, writeFileSync, mkdirSync } from "node:fs";
import { dirname } from "node:path";
import { pathToFileURL } from "node:url";

import { onEvent } from "./core.ts";
import { parseVectors } from "./vectors.ts";
import type { GoldenVector } from "./vectors.ts";
import type { RoAction } from "./abi.ts";

/**
 * 把一条用例格式化成契约要求的一行。
 *
 * | 规则 | 实现 |
 * |---|---|
 * | 字段顺序 | 固定 `action,sdk_id,reason` |
 * | 字段值 | 一律 **数值** |
 * | 分隔符 | 多个动作用 `空格 + 竖线 + 空格`（` \| `）连接 |
 * | 无动作 | 冒号后为空，**行尾不留空格** |
 */
export function formatLine(
  vectorId: string,
  caseName: string,
  actions: RoAction[],
): string {
  let line = `${vectorId}/${caseName}:`;
  if (actions.length > 0) {
    line += " ";
    for (let index = 0; index < actions.length; index += 1) {
      if (index > 0) line += " | ";
      const action = actions[index];
      line += `${action.action},${action.sdkId},${action.reason}`;
    }
  }
  return line;
}

/** 把动作序列格式化成 `a,s,r | a,s,r`（用于 mismatch 详情）。 */
export function formatTriples(actions: RoAction[]): string {
  return actions.map((a) => `${a.action},${a.sdkId},${a.reason}`).join(" | ");
}

/** 一次 golden 跑批的结果。 */
export interface GoldenRunResult {
  /** 规范化输出（**每行一个 case**，行尾 `LF`，文件末尾保留最后一个换行符）。 */
  output: string;
  /** 与 `expect` 不一致的用例数。 */
  mismatchCount: number;
  /** 第一处不一致的描述（`null` = 全部一致）。 */
  firstMismatch: string | null;
}

/**
 * 跑完全部向量。
 *
 * @param vectors 全部向量。
 * @param latchEvent `true` = 代劳宿主的闩锁动作（契约 §3 步骤 2 的字面口径）。
 *   **默认 `false`** —— 冻结向量已经把闩锁状态烘焙进 `case.state.triggered_mask`。
 */
export function run(
  vectors: GoldenVector[],
  latchEvent: boolean = false,
): GoldenRunResult {
  const lines: string[] = [];
  let mismatchCount = 0;
  let firstMismatch: string | null = null;
  const actions: RoAction[] = [];

  for (const vector of vectors) {
    for (const goldenCase of vector.cases) {
      actions.length = 0;

      const state = latchEvent
        ? {
            ...goldenCase.state,
            triggeredMask:
              goldenCase.state.triggeredMask | (1 << goldenCase.event),
          }
        : goldenCase.state;

      // 非法输入（entry_count > 32 等）→ Core 返回 false + 空动作集，**不崩溃**。
      onEvent(vector.plan, goldenCase.event, goldenCase.nowMs, state, actions);

      lines.push(formatLine(vector.id, goldenCase.name, actions));

      const expect = goldenCase.expect;
      const same =
        expect.length === actions.length &&
        expect.every(
          (action, index) =>
            action.action === actions[index].action &&
            action.sdkId === actions[index].sdkId &&
            action.reason === actions[index].reason,
        );
      if (!same) {
        mismatchCount += 1;
        if (firstMismatch === null) {
          firstMismatch =
            `golden mismatch: ${vector.id}/${goldenCase.name}\n` +
            `  expected: ${formatTriples(expect)}\n` +
            `  actual  : ${formatTriples(actions)}\n`;
        }
      }
    }
  }

  // 行尾 LF，文件末尾保留最后一个换行符。
  const output = lines.length === 0 ? "" : `${lines.join("\n")}\n`;
  return { output, mismatchCount, firstMismatch };
}

/** 取参数 `--name` 的值；取不到就返回 `null`。 */
function requireArg(args: string[], name: string): string | null {
  const index = args.indexOf(name);
  if (index < 0 || index + 1 >= args.length) return null;
  return args[index + 1];
}

/** 入口：`--vectors <path> --out <path> [--latch-event]`。 */
function main(args: string[]): number {
  const vectorsPath = requireArg(args, "--vectors");
  const outPath = requireArg(args, "--out");
  if (vectorsPath === null || outPath === null) {
    process.stderr.write(
      "用法: golden-runner --vectors <vectors.json> --out <out.txt> [--latch-event]\n",
    );
    return 2;
  }
  const latchEvent = args.includes("--latch-event");

  let vectors: GoldenVector[];
  try {
    vectors = parseVectors(readFileSync(vectorsPath, "utf8"));
  } catch (error) {
    process.stderr.write(`向量文件解析失败: ${(error as Error).message}\n`);
    return 2;
  }

  const result = run(vectors, latchEvent);

  // UTF-8 **不带 BOM**，行尾 LF，文件末尾保留最后一个换行符。
  mkdirSync(dirname(outPath), { recursive: true });
  writeFileSync(outPath, result.output, "utf8");

  if (result.mismatchCount > 0) {
    process.stderr.write(result.firstMismatch ?? "golden mismatch");
    process.stderr.write(`共有 ${result.mismatchCount} 个用例与 expect 不一致\n`);
    return 1;
  }
  return 0;
}

// 直接被 `node src/golden-runner.ts` 调用时才跑入口；
// 被别的模块 `import` 时 **不** 跑（便于单测直接调 `run()`）。
//
// ⚠️ **必须用 `pathToFileURL` 构造，不能手工拼 `file://`**：
// Windows 上 `import.meta.url` 的形式是 `file:///D:/...`（**三个**斜杠），
// 而 `file://` + `D:/...` 得到 `file://D:/...`（**两个**斜杠）——
// 两者永远不相等 → 入口不触发 → **进程以 0 退出但什么也没产出**。
// 这个形态比崩溃更危险：门禁只看退出码就会判「通过」。
// （本条是 2026-11 真跑第一个 TS runner 时抓到的真缺陷。）
const invokedDirectly =
  process.argv[1] !== undefined &&
  import.meta.url === pathToFileURL(process.argv[1]).href;

if (invokedDirectly) {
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
  //
  // 上游给的绕法就是现在这一行：**用 `process.exitCode` 让 Node 自己排空事件循环**
  // → 退出码完全相同，且不撞那个断言。
  // （本仓的守卫：`tools/check_typescript.py entry` —— 仓里任何 `.ts` 都不许强退。）
  process.exitCode = main(process.argv.slice(2));
}
