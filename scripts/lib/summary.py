#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 TSV 行渲染成对齐的表格（考虑 CJK 全角字符占两列）。

为什么需要：CI 输出里中英文混排，用 `printf %-20s` 对齐会错位
（全角字符占两列但只算一个字符）。本工具按**显示宽度**计算列宽。

⚠️ **输入必须是容错解码的** ——
   汇总表里的「说明」列直接摘自各门禁脚本的输出行（`run-all.sh` 的
   `run_one`），而那些行里可能混着 **GBK 字节**
   （Windows 控制台代码页下的中文错误信息，例如 Gradle 的失败摘要）。
   按 UTF-8 **严格**解码 → `UnicodeDecodeError` → **汇总表整个崩掉** →
   门禁变红时**看不到真正的失败清单**。
   → 报错离原因很远，是最坏的形态：**红的原因被另一个红盖住了**。
   → 所以这里逐行容错解码：UTF-8 → GBK → 替换字符。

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


def decode_line(raw: bytes) -> str:
    """把一行**字节**解成文本：UTF-8 → GBK → 替换字符。

    ⚠️ 顺序不能反：UTF-8 优先 —— GBK 解码器会把很多合法的 UTF-8 序列
    （比如「表」的两个字节）当成别的汉字，**静默解出乱码**。
    """
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        pass
    try:
        return raw.decode("gbk")
    except (UnicodeDecodeError, LookupError):
        pass
    # 连 GBK 都不是（比如二进制垃圾）→ 替换字符，**绝不抛异常**。
    return raw.decode("utf-8", errors="replace")


def iter_lines(stream):
    """逐行读入原始字节（绕开文本层的 locale 解码）。

    ⚠️ 必须走 `stream.buffer`：`for line in sys.stdin` 用的是 **locale 编码**
    且是**严格**解码 → 遇到 GBK 字节直接 `UnicodeDecodeError`。
    """
    buffer = getattr(stream, "buffer", None)
    if buffer is None:  # pragma: no cover - 已经是二进制流
        for line in stream:
            yield line
        return
    for raw in buffer:
        yield decode_line(raw)


def display_width(text: str) -> int:
    """按终端显示宽度计算字符串长度（全角字符算 2）。"""
    return sum(2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1 for ch in text)


def pad(text: str, width: int) -> str:
    return text + " " * max(0, width - display_width(text))


def main() -> int:
    rows = []
    for line in iter_lines(sys.stdin):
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
