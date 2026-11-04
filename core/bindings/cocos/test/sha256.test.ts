// =============================================================================
// RO Cocos 绑定 —— SHA-256 的单测（纯 TS 实现 vs Node 的 `node:crypto`）
//
// ## 这条测试锁住什么
//
// `@ro/cocos` 的 SHA-256 是 **自己实现的**（H5 场景没有 `node:crypto`，
// `crypto.subtle` 又是异步 + 只在安全上下文存在）。
// 「自己实现」的风险只有一个：**算错**。
//
// → 所以这条测试的强度来自 **对拍**：把本实现与 Node 的 `node:crypto`
//   在 **几百组** 长度与内容各异的输入上逐字节比较。
//   只要有一处算错（补位、长度编码、轮常量、大端/小端），
//   对拍就会红。
//
// ## 对拍的输入从哪来
//
// **固定种子的伪随机**（xorshift32）—— 不能用 `Math.random()`：
// 测试失败时必须能 **原样复现**，否则「偶发红」没法查。
// 固定种子 + 固定算法 = 每次跑都是同一批字节。
//
// ## 为什么还要单独测「已知向量」
//
// 对拍能证明「本实现 == Node 的实现」，但证不了「Node 的实现 == SHA-256」。
// 已知向量（`""` / `"abc"` / 100 万个 `"a"`）是 **规范里写死的**，
// 它们把「Node 的实现」这条链子也钉住了 —— 两者合起来才是完整的证据链。
//
// ## ⚠️ `node:crypto` 只允许出现在本文件里
//
// `src/sha256.ts` **必须**保持纯 TS（H5 没有 Node）——
// 下面最后一条用例直接把这条约束写成断言。
// =============================================================================

import { test } from "node:test";
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

import { sha256Hex } from "../src/sha256.ts";

/** 仓库内 `src/sha256.ts` 的路径（用于「不许 import node:crypto」这条门禁）。 */
const SOURCE_PATH = join(
  dirname(fileURLToPath(import.meta.url)),
  "..",
  "src",
  "sha256.ts",
);

/**
 * 固定种子的伪随机字节源（xorshift32）。
 *
 * ⚠️ **不能用 `Math.random()`** —— 失败必须可复现。
 */
function makeRandom(seed: number): () => number {
  let state = seed >>> 0;
  return () => {
    state ^= (state << 13) >>> 0;
    state >>>= 0;
    state ^= state >>> 17;
    state ^= (state << 5) >>> 0;
    state >>>= 0;
    return state;
  };
}

/** 生成 `length` 个伪随机字节。 */
function pseudoRandomBytes(length: number, seed: number): Uint8Array {
  const next = makeRandom(seed);
  const bytes = new Uint8Array(length);
  for (let i = 0; i < length; i += 1) {
    bytes[i] = next() & 0xff;
  }
  return bytes;
}

/** Node 的参考实现。 */
function reference(bytes: Uint8Array): string {
  return createHash("sha256").update(bytes).digest("hex");
}

/**
 * 去掉注释，只留代码。
 *
 * 用来做「源码级门禁」：注释里可以解释「为什么不能用 `node:crypto`」，
 * 但 **代码里不能真的用它**。
 */
function stripComments(source: string): string {
  return source
    .replace(/\/\*[\s\S]*?\*\//g, "")
    // `[^:]` 前瞻：避免把 `https://` 里的 `//` 当成行注释。
    .replace(/(^|[^:])\/\/.*$/gm, "$1");
}

// ---- 已知向量 ---------------------------------------------------------------

test("已知向量：空串", () => {
  assert.equal(
    sha256Hex(new Uint8Array(0)),
    "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
  );
});

test("已知向量：abc", () => {
  assert.equal(
    sha256Hex(new TextEncoder().encode("abc")),
    "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
  );
});

test("已知向量：abcd", () => {
  assert.equal(
    sha256Hex(new TextEncoder().encode("abcd")),
    "88d4266fd4e6338d13b845fcf289579d209c897823b9217da3e161936f031589",
  );
});

test("已知向量：100 万个 'a'（跨多个块 + 长度编码的高位）", () => {
  const bytes = new Uint8Array(1000000).fill(0x61);
  assert.equal(
    sha256Hex(bytes),
    "cdc76e5c9914fb9281a1c7e284d73e67f1809a48a497200e046d39ccc7112cd0",
  );
});

test("输出格式：恒为 64 个小写十六进制字符", () => {
  for (const length of [0, 1, 31, 32, 55, 56, 63, 64, 65, 1000]) {
    const hex = sha256Hex(pseudoRandomBytes(length, length + 1));
    assert.match(hex, /^[0-9a-f]{64}$/, `长度 ${length} 的输出格式不对`);
  }
});

// ---- 与 Node 对拍 -----------------------------------------------------------

test("对拍：长度 0..200 逐个比对（覆盖全部补位分支）", () => {
  // 这段长度里藏着 SHA-256 补位的所有边界：
  //   len % 64 == 55/56/63 → 尾部要补 2 块；其余 → 补 1 块；
  //   len % 64 == 0       → 整块结尾，尾部正好 1 块。
  for (let length = 0; length <= 200; length += 1) {
    const bytes = pseudoRandomBytes(length, 0x5eed_0000 + length);
    assert.equal(
      sha256Hex(bytes),
      reference(bytes),
      `长度 ${length} 的摘要与 node:crypto 不一致`,
    );
  }
});

test("对拍：固定种子的伪随机字节串逐个比对", () => {
  const next = makeRandom(0x9e37_79b9);
  for (let round = 0; round < 200; round += 1) {
    const length = next() % 512;
    const bytes = new Uint8Array(length);
    for (let i = 0; i < length; i += 1) {
      bytes[i] = next() & 0xff;
    }
    assert.equal(
      sha256Hex(bytes),
      reference(bytes),
      `第 ${round} 轮（长度 ${length}）的摘要与 node:crypto 不一致`,
    );
  }
});

test("对拍：整块与半块混合的输入", () => {
  // 手工排布的长度：跨越 64 字节块边界，确保「整块 + 残余」的拼接没错位。
  for (const length of [64, 65, 127, 128, 129, 191, 192, 193, 255, 256, 257]) {
    const bytes = pseudoRandomBytes(length, 0xc0ffee + length);
    assert.equal(sha256Hex(bytes), reference(bytes), `长度 ${length} 不一致`);
  }
});

test("对拍：切片视图（subarray）与同内容的独立拷贝等价", () => {
  // `DataView` / `subarray` 对 **切片** 的处理最容易出错 ——
  // 如果实现里用了 `bytes.buffer` 而漏了 `byteOffset`，这里就会红。
  const backing = pseudoRandomBytes(300, 0x1234_5678);
  const slice = backing.subarray(100, 250);
  assert.equal(sha256Hex(slice), reference(slice));
  // 切片（偏移 100）与拷贝（偏移 0）内容相同 → 摘要必须相同。
  assert.equal(sha256Hex(slice), sha256Hex(slice.slice()));
});

// ---- 契约 -------------------------------------------------------------------

test("契约：不得修改传入的字节（只读）", () => {
  const bytes = pseudoRandomBytes(200, 0xabcd);
  const before = Array.from(bytes);
  sha256Hex(bytes);
  assert.deepEqual(Array.from(bytes), before, "实现修改了入参");
});

test("契约：src/sha256.ts 里不许出现 node:crypto（H5 场景没有它）", () => {
  // ⚠️ 扫的是 **去掉注释后的代码** —— 文件头的注释里可以（也应该）解释
  //    「为什么不能用 node:crypto」，但 **代码里不能真的用它**。
  const source = stripComments(readFileSync(SOURCE_PATH, "utf8"));
  assert.ok(
    !source.includes("node:crypto"),
    "src/sha256.ts 里出现了 node:crypto —— H5 场景没有这个模块",
  );
  assert.ok(
    !source.includes("crypto.subtle"),
    "src/sha256.ts 里出现了 crypto.subtle —— 它是异步的，且明文 HTTP 下不存在",
  );
});
