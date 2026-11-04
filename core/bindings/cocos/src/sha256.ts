// =============================================================================
// RO Cocos 绑定 —— **纯 TypeScript 的 SHA-256**（零依赖、零原生桥）
//
// ## 为什么必须自己实现（而不是用现成的）
//
// H5 场景要求 **零原生桥**，于是三条现成路子全部不可用：
//
// | 方案 | 为什么不行 |
// |---|---|
// | Node 的 `crypto` 模块 | 浏览器里 **根本没有** 这个模块 |
// | `crypto.subtle.digest()` | **异步**（`loadPlan` 是同步 API），且**明文 HTTP 下 `crypto.subtle` 不存在**（只有安全上下文才有） |
// | 引入第三方哈希库 | 破坏「零 `dependencies`」的硬约束，且 npm 包体积不该为一个 SHA-256 膨胀 |
//
// → 只能自己实现一份 **同步、零依赖、纯 TS** 的 SHA-256。
//
// ## 为什么「自己实现」不会变成安全债
//
// SHA-256 用在 `plan.bin` 的**完整性校验**（静态段 hash 对不上 → 整份计划拒绝），
// 不是用来做口令哈希的 —— 这里没有盐、没有迭代，也没有可被拖慢的密钥空间。
// 实现本身按 FIPS 180-4 写死，测试里与 Node 的 `node:crypto` **逐字节对拍**
// （见 `test/sha256.test.ts`），所以「自己写」不等于「写错」。
//
// ## 实现要点
//
// - **消息调度是大端**（FIPS 180-4 §6.2.2），与 plan.bin 的小端无关 ——
//   两处端序不同是刻意的：plan.bin 要跟其它端对齐，SHA-256 的常量是规范写死的。
// - **不复制整条消息**：只补最后 1~2 个块（≤ 128 字节），
//   1 MB 的 plan 不会因为算 hash 多分配 1 MB。
// =============================================================================

/**
 * 64 个轮常量（SHA-256 的前 64 个素数的小数部分取前 32 位）。
 *
 * 写死而不是运行时生成：生成它需要质数表，而**运行时算质数**既慢又会引入
 * 「这份实现到底算对了吗」的怀疑 —— 直接照抄规范最省事也最可信。
 */
const K = new Uint32Array([
  0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1,
  0x923f82a4, 0xab1c5ed5, 0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3,
  0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174, 0xe49b69c1, 0xefbe4786,
  0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
  0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147,
  0x06ca6351, 0x14292967, 0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13,
  0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85, 0xa2bfe8a1, 0xa81a664b,
  0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
  0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a,
  0x5b9cca4f, 0x682e6ff3, 0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208,
  0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
]);

/** 初始状态（SHA-256 的前 8 个素数的小数部分取前 32 位）。 */
const H0 = new Uint32Array([
  0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c,
  0x1f83d9ab, 0x5be0cd19,
]);

/** 一个 64 字节的块。 */
const BLOCK_SIZE = 64;

/**
 * 32 位循环右移。
 *
 * ⚠️ JavaScript 的位运算是 **32 位有符号** 的，所以结果必须 `>>> 0` 归一 ——
 * 否则 `rotr(0x80000000, 1)` 会得到负数，后续的加法就会跟着错。
 */
function rotr(value: number, bits: number): number {
  return ((value >>> bits) | (value << (32 - bits))) >>> 0;
}

/** 把一个大端 32 位值写进字节数组。 */
function writeU32BE(target: Uint8Array, offset: number, value: number): void {
  const v = value >>> 0;
  target[offset] = (v >>> 24) & 0xff;
  target[offset + 1] = (v >>> 16) & 0xff;
  target[offset + 2] = (v >>> 8) & 0xff;
  target[offset + 3] = v & 0xff;
}

/**
 * 处理一个 64 字节的块（压缩函数，FIPS 180-4 §6.2.2）。
 *
 * @param block 消息缓冲区。
 * @param offset 块在 `block` 里的起始偏移。
 * @param h 状态数组（8 个字），**原地**更新。
 * @param w 消息调度数组（64 个字），**复用**以避免每块都分配。
 */
function compress(block: Uint8Array, offset: number, h: Uint32Array, w: Uint32Array): void {
  // 前 16 个字直接取自块内（**大端**）。
  for (let i = 0; i < 16; i += 1) {
    const j = offset + i * 4;
    w[i] =
      ((block[j] << 24) |
        (block[j + 1] << 16) |
        (block[j + 2] << 8) |
        block[j + 3]) >>>
      0;
  }
  // 后 48 个字按规范递推。
  for (let i = 16; i < 64; i += 1) {
    const x = w[i - 15];
    const y = w[i - 2];
    const s0 = (rotr(x, 7) ^ rotr(x, 18) ^ (x >>> 3)) >>> 0;
    const s1 = (rotr(y, 17) ^ rotr(y, 19) ^ (y >>> 10)) >>> 0;
    w[i] = (w[i - 16] + s0 + w[i - 7] + s1) >>> 0;
  }

  let a = h[0];
  let b = h[1];
  let c = h[2];
  let d = h[3];
  let e = h[4];
  let f = h[5];
  let g = h[6];
  let hh = h[7];

  for (let i = 0; i < 64; i += 1) {
    const s1 = (rotr(e, 6) ^ rotr(e, 11) ^ rotr(e, 25)) >>> 0;
    const ch = ((e & f) ^ (~e & g)) >>> 0;
    const temp1 = (hh + s1 + ch + K[i] + w[i]) >>> 0;
    const s0 = (rotr(a, 2) ^ rotr(a, 13) ^ rotr(a, 22)) >>> 0;
    const maj = ((a & b) ^ (a & c) ^ (b & c)) >>> 0;
    const temp2 = (s0 + maj) >>> 0;

    hh = g;
    g = f;
    f = e;
    e = (d + temp1) >>> 0;
    d = c;
    c = b;
    b = a;
    a = (temp1 + temp2) >>> 0;
  }

  h[0] = (h[0] + a) >>> 0;
  h[1] = (h[1] + b) >>> 0;
  h[2] = (h[2] + c) >>> 0;
  h[3] = (h[3] + d) >>> 0;
  h[4] = (h[4] + e) >>> 0;
  h[5] = (h[5] + f) >>> 0;
  h[6] = (h[6] + g) >>> 0;
  h[7] = (h[7] + hh) >>> 0;
}

/**
 * 返回字节串的小写十六进制 SHA-256（64 个字符）。
 *
 * ⚠️ **同步**：不能改成 `async` —— `loadPlan` 是同步 API，
 *    而 `crypto.subtle` 又只在安全上下文（HTTPS）里存在。
 *
 * @param bytes 待摘要的字节（**只读**，不会被修改）。
 * @returns 64 个小写十六进制字符。
 */
export function sha256Hex(bytes: Uint8Array): string {
  const h = new Uint32Array(H0);
  const w = new Uint32Array(64);
  const length = bytes.length;

  // ---- 整块部分 ----
  const fullBlocks = Math.floor(length / BLOCK_SIZE);
  for (let block = 0; block < fullBlocks; block += 1) {
    compress(bytes, block * BLOCK_SIZE, h, w);
  }

  // ---- 尾部（含补位与长度）----
  // 补位规则：0x80 + 若干 0x00，直到长度 ≡ 56 (mod 64)，再接 8 字节的**比特长度**。
  // 尾部不足 56 字节 → 补 1 块；否则（56..63）→ 补 2 块。
  const rest = length - fullBlocks * BLOCK_SIZE;
  const tail = new Uint8Array(rest < 56 ? BLOCK_SIZE : BLOCK_SIZE * 2);
  tail.set(bytes.subarray(fullBlocks * BLOCK_SIZE, length));
  tail[rest] = 0x80;

  // 比特长度 = 字节长度 * 8。JS 的 number 只到 2^53，所以拆成两个 32 位字写：
  //   高位 = floor(len / 2^29)（因为 2^29 字节 = 2^32 比特）
  //   低位 = (len mod 2^29) * 8
  const tailSize = tail.length;
  writeU32BE(tail, tailSize - 8, Math.floor(length / 0x20000000));
  writeU32BE(tail, tailSize - 4, (length % 0x20000000) * 8);

  compress(tail, 0, h, w);
  if (tailSize === BLOCK_SIZE * 2) {
    compress(tail, BLOCK_SIZE, h, w);
  }

  // ---- 输出（8 个字 → 64 个十六进制字符）----
  let out = "";
  for (let i = 0; i < 8; i += 1) {
    out += (h[i] >>> 0).toString(16).padStart(8, "0");
  }
  return out;
}
