#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""极简 JSON 查询工具（性能闸门脚本的 JSON 读取依赖）。

为什么不用 jq：Windows runner 不保证有 jq；本仓 CI 要求三平台都能跑，
因此统一用 Python 3 标准库解析 JSON（`json` 模块）。

用法
----
  jsonmin.py get <file> <path> [<path>...] [--default <值>]
      按点号路径取值。路径支持数组下标：`metrics.cold_start_p95_ms.delta_ms`、
      `metrics.list[0].value`。给出多个候选路径时，取**第一个存在**的。
      找不到且未给 --default → 退出码 1（stdout 为空）。
  jsonmin.py keys <file> [<path>]
      列出某个对象节点的子键名（一行一个）。

输出
----
  标量按裸值输出（数字不带引号，便于 shell 做数值比较）；
  字符串原样输出（不带引号）；对象/数组输出紧凑 JSON。

退出码：0 成功；1 未找到；2 用法/IO 错误。
"""

from __future__ import annotations

import argparse
import json
import re
import sys

# 统一以 UTF-8 输出（Windows 默认走本地代码页，中文会乱码）。
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except AttributeError:  # pragma: no cover - Python < 3.7
    pass

SEGMENT_RE = re.compile(r"([^.\[\]]+)|\[(\d+)\]")


def split_path(path: str):
    """把 `a.b[0].c` 拆成 ['a','b',0,'c']。"""
    out = []
    for m in SEGMENT_RE.finditer(path):
        key, idx = m.group(1), m.group(2)
        if key is not None:
            out.append(key)
        else:
            out.append(int(idx))
    return out


def lookup(node, segments):
    cur = node
    for seg in segments:
        if isinstance(seg, int):
            if not isinstance(cur, list) or seg >= len(cur):
                return None, False
            cur = cur[seg]
        else:
            if not isinstance(cur, dict) or seg not in cur:
                return None, False
            cur = cur[seg]
    return cur, True


def render(value) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def cmd_get(args) -> int:
    try:
        with open(args.file, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as exc:
        sys.stderr.write("JSON 读取失败 %s: %s\n" % (args.file, exc))
        return 2
    for path in args.paths:
        value, ok = lookup(data, split_path(path))
        if ok:
            print(render(value))
            return 0
    if args.default is not None:
        print(args.default)
        return 0
    sys.stderr.write("未找到路径: %s\n" % ", ".join(args.paths))
    return 1


def cmd_keys(args) -> int:
    try:
        with open(args.file, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as exc:
        sys.stderr.write("JSON 读取失败 %s: %s\n" % (args.file, exc))
        return 2
    node = data
    if args.path:
        node, ok = lookup(data, split_path(args.path))
        if not ok:
            sys.stderr.write("未找到路径: %s\n" % args.path)
            return 1
    if isinstance(node, dict):
        for k in node.keys():
            print(k)
        return 0
    if isinstance(node, list):
        for i, _ in enumerate(node):
            print(i)
        return 0
    print(render(node))
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="RO 极简 JSON 查询")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("get")
    p.add_argument("file")
    p.add_argument("paths", nargs="+")
    p.add_argument("--default", default=None)
    p.set_defaults(func=cmd_get)

    p = sub.add_parser("keys")
    p.add_argument("file")
    p.add_argument("path", nargs="?", default="")
    p.set_defaults(func=cmd_keys)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
