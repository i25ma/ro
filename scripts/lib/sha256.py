#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""sha256 计算与比对（跨平台确定性检查用）。

为什么不用 sha256sum / shasum：Windows runner 与 macOS 的命令名不同
（sha256sum / shasum -a 256），且 Git Bash 的行为也不完全一致；
统一用 Python 标准库保证三平台结果一致。

用法
----
  sha256.py <file>...            逐个打印 "<hash>  <file>"
  sha256.py --compare <file>...  比对所有文件的 sha256；不一致则退出码 1

退出码：0 = 一致（或仅打印）；1 = 不一致；2 = 用法/IO 错误。
"""

from __future__ import annotations

import argparse
import hashlib
import os
import sys

# 统一以 UTF-8 输出（Windows 默认走本地代码页，中文会乱码）。
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except AttributeError:  # pragma: no cover - Python < 3.7
    pass


def sha256_of(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="RO sha256 计算 / 比对")
    parser.add_argument("--compare", action="store_true", help="比对所有输入文件")
    parser.add_argument("paths", nargs="+")
    args = parser.parse_args(argv)

    results = []
    for path in args.paths:
        if not os.path.isfile(path):
            sys.stderr.write("文件不存在: %s\n" % path)
            return 2
        results.append((path, sha256_of(path)))

    for path, digest in results:
        print("%s  %s" % (digest, path))

    if args.compare and len(results) > 1:
        distinct = {d for _, d in results}
        if len(distinct) != 1:
            sys.stderr.write("确定性检查失败：%d 个产物的 sha256 不一致\n" % len(distinct))
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
