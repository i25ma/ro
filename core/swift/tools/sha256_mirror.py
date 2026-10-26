#!/usr/bin/env python3
"""`Sources/RoCoreHost/Sha256.swift` 的 **Python 镜像**（验证用，不是发布产物）。

同 `core_mirror.py` 的理由：本机没有 Swift 工具链，SHA-256 无法本地执行，
因此用 Python 复刻同一套算法，再和标准库 `hashlib` 对拍。

用法::

    python tools/sha256_mirror.py
"""

import hashlib
import os
import sys

K = [
    0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
    0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
    0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
    0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
    0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
    0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
    0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
    0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
]

MASK = 0xFFFFFFFF


def rotr(value, amount):
    """Sha256.rotr —— 右循环移位，amount 恒为 1...31。"""
    return ((value >> amount) | (value << (32 - amount))) & MASK


def sha256(message):
    """Sha256.hash —— 与 Sources/RoCoreHost/Sha256.swift 同构。"""
    h = [
        0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a,
        0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19,
    ]

    padded = list(message)
    bit_length = (len(message) * 8) & 0xFFFFFFFFFFFFFFFF
    padded.append(0x80)
    while len(padded) % 64 != 56:
        padded.append(0x00)
    for shift in range(56, -1, -8):
        padded.append((bit_length >> shift) & 0xFF)

    w = [0] * 64
    offset = 0
    while offset < len(padded):
        for i in range(16):
            j = offset + i * 4
            w[i] = (
                (padded[j] << 24)
                | (padded[j + 1] << 16)
                | (padded[j + 2] << 8)
                | padded[j + 3]
            ) & MASK
        for i in range(16, 64):
            s0 = rotr(w[i - 15], 7) ^ rotr(w[i - 15], 18) ^ (w[i - 15] >> 3)
            s1 = rotr(w[i - 2], 17) ^ rotr(w[i - 2], 19) ^ (w[i - 2] >> 10)
            w[i] = (w[i - 16] + s0 + w[i - 7] + s1) & MASK

        a, b, c, d, e, f, g, hh = h

        for i in range(64):
            s1 = rotr(e, 6) ^ rotr(e, 11) ^ rotr(e, 25)
            ch = (e & f) ^ ((~e & MASK) & g)
            temp1 = (hh + s1 + ch + K[i] + w[i]) & MASK
            s0 = rotr(a, 2) ^ rotr(a, 13) ^ rotr(a, 22)
            maj = (a & b) ^ (a & c) ^ (b & c)
            temp2 = (s0 + maj) & MASK

            hh = g
            g = f
            f = e
            e = (d + temp1) & MASK
            d = c
            c = b
            b = a
            a = (temp1 + temp2) & MASK

        h = [
            (h[0] + a) & MASK, (h[1] + b) & MASK, (h[2] + c) & MASK, (h[3] + d) & MASK,
            (h[4] + e) & MASK, (h[5] + f) & MASK, (h[6] + g) & MASK, (h[7] + hh) & MASK,
        ]

        offset += 64

    digest = bytearray()
    for value in h:
        digest.append((value >> 24) & 0xFF)
        digest.append((value >> 16) & 0xFF)
        digest.append((value >> 8) & 0xFF)
        digest.append(value & 0xFF)
    return bytes(digest)


def main():
    cases = [
        b"",
        b"abc",
        b"abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq",
        b"a" * 1000,
        b"ROPL static segment",
        bytes(range(256)),
    ]
    failures = 0
    for case in cases:
        mine = sha256(case).hex()
        reference = hashlib.sha256(case).hexdigest()
        status = "OK " if mine == reference else "FAIL"
        if mine != reference:
            failures += 1
        sys.stdout.write("%s len=%-5d %s\n" % (status, len(case), mine))
        if mine != reference:
            sys.stdout.write("     expected %s\n" % reference)

    # 标准测试向量（与 Sha256Tests.swift 里的断言一致）
    vectors = [
        (b"", "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"),
        (b"abc", "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"),
    ]
    for data, expected in vectors:
        actual = sha256(data).hex()
        if actual != expected:
            failures += 1
            sys.stdout.write("FAIL 标准向量 len=%d: %s != %s\n" % (len(data), actual, expected))

    if failures:
        sys.stdout.write("%d 个用例失败\n" % failures)
        return 1
    sys.stdout.write("sha256 镜像与 hashlib 完全一致（%d 个用例）\n" % (len(cases) + len(vectors)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
