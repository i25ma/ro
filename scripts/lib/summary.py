#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 TSV 行渲染成对齐的表格（考虑 CJK 全角字符占两列）。

为什么需要：CI 输出里中英文混排，用 `printf %-20s` 对齐会错位
（全角字符占两列但只算一个字符）。本工具按**显示宽度**计算列宽。

用法
----
  从 stdin 读入 TSV（制表符分隔），第一行视为表头：
      printf 'a\\tb\\n1\\t2\\n' | summary.py
退出码：0 成功；2 IO 错误。
"""

from __future__ import annotations

import sys
import unicodedata

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except AttributeError:  # pragma: no cover
    pass


def display_width(text: str) -> int:
    """按终端显示宽度计算字符串长度（全角字符算 2）。"""
    return sum(2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1 for ch in text)


def pad(text: str, width: int) -> str:
    return text + " " * max(0, width - display_width(text))


def main() -> int:
    rows = []
    for line in sys.stdin:
        line = line.rstrip("\n").rstrip("\r")
        if not line:
            continue
        rows.append(line.split("\t"))
    if not rows:
        return 0

    cols = max(len(r) for r in rows)
    widths = [max(display_width(r[i]) if i < len(r) else 0 for r in rows) for i in range(cols)]

    header, body = rows[0], rows[1:]
    print("  ".join(pad(header[i] if i < len(header) else "", widths[i]) for i in range(cols)).rstrip())
    print("-" * (sum(widths) + 2 * (cols - 1)))
    for r in body:
        print("  ".join(pad(r[i] if i < len(r) else "", widths[i]) for i in range(cols)).rstrip())
    return 0


if __name__ == "__main__":
    sys.exit(main())
