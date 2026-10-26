#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""私有仓引用扫描 —— 开源边界断言 ③ / ④ 的核心实现。

用途
----
扫描一棵源码树，找出对**闭源私有仓**的任何引用：
  * 仓库名本身（连字符 / 下划线 / 驼峰 / 大写 等各种书写形式）；
  * URL 形式（协议前缀后面跟着含私有仓名的地址）；
  * 路径 / schema 形式（私有仓名后面跟着 "/" 或 ".json" 之类）；
  * 标识符形式（下划线 / 驼峰写法，例如被当成 crate 名或模块名使用）。

判定分两级
----------
  refs    （默认）
          代码 / 配置文件里出现私有仓名（连字符、下划线、驼峰写法） → **硬失败**；
          代码 / 配置文件里出现 UPPER_SNAKE 写法 → 仅告警
                  （它是「服务端地址 / 令牌从环境变量来」这一公开约定的正常形态，
                    例如 spec/upload-protocol.md 里定义的那批环境变量名）；
          Markdown 散文里的任何提及 → 仅告警（散文不构成依赖）；
          **任何文件里的 URL 形式 → 硬失败**（URL 即真实地址，绝不该出现在开源仓）。
  strict  任何文件里的任何出现都算硬失败（含散文纯提及、含 UPPER_SNAKE 写法）。

**为什么散文只告警**：本仓的 README / CONTRIBUTING / docs/adr 里会正面陈述
「本仓永不引用闭源仓」这条纪律本身，散文提及不构成依赖。
需要完全严格时用 `--mode strict`（CI 中通过 RO_SCAN_MODE 环境变量切换）。

约束：仅使用 Python 3 标准库。

用法
----
  cloudscan.py scan --root <dir> --name <私有仓名> [--mode refs|strict]

输出
----
  HIT\t<相对路径>\t<行号>\t<类型>\t<片段>       硬失败
  ADVISORY\t<相对路径>\t<行号>\t<片段>          仅告警
退出码：0 = 无硬失败；1 = 有硬失败；2 = 用法/IO 错误。
"""

from __future__ import annotations

import argparse
import os
import re
import sys

# 统一以 UTF-8 输出（Windows 默认走本地代码页，中文会乱码）。
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except AttributeError:  # pragma: no cover - Python < 3.7
    pass

DEFAULT_EXCLUDE_DIRS = (
    ".git",
    "target",
    "build",
    "node_modules",
    ".gradle",
    ".build",
    "DerivedData",
    "dist",
    "tmp",
    ".idea",
    ".vscode",
    "__pycache__",
    ".venv",
    "venv",
)

DEFAULT_EXCLUDE_PATHS = ()

# URL 协议前缀：命中即判定为「URL 形式」。
URL_SCHEME_RE = re.compile(
    r"(?:https?|wss?|ftp|git|ssh|npm|maven|mavencentral)\+?://", re.I
)

# Markdown 散文扩展名：这些文件里的提及只告警。
PROSE_EXTS = (".md", ".markdown", ".mdx", ".txt")


def build_variants(name: str):
    """由仓库名派生各种书写形式，返回 [(写法, 类别)]。

    类别：
      name  —— 仓库名本身（连字符 / 全大写连字符）
      ident —— 标识符写法（下划线 / 驼峰），像 crate 名或模块名
      env   —— UPPER_SNAKE 写法，是「从环境变量读配置」这一公开约定的正常形态
    """
    parts = name.split("-")
    snake = "_".join(parts)
    camel = parts[0] + "".join(p.capitalize() for p in parts[1:])
    return [
        (name, "name"),
        (name.upper(), "name"),
        (snake, "ident"),
        (camel, "ident"),
        (snake.upper(), "env"),
    ]


def classify(line: str, start: int, matched: str, kind: str) -> str:
    """判定一次命中的性质：url / path / name / ident / env。"""
    prefix = line[:start]
    after = line[start + len(matched):]

    if URL_SCHEME_RE.search(prefix):
        return "url"
    if after.startswith("/") or after.startswith("."):
        return "path"
    if re.match(r"\.[A-Za-z0-9]{1,6}\b", after):
        return "path"
    return kind


def is_hard(kind: str, mode: str, is_prose: bool) -> bool:
    """按 位置 / 形态 判定一次命中是否为硬失败。"""
    if kind == "url":
        return True          # URL 即真实地址，任何位置都不允许
    if mode == "strict":
        return True
    if is_prose:
        return False         # 散文提及不构成依赖
    return kind in ("name", "ident", "path")


def scan_text(text: str, variants, mode: str, rel: str, is_prose: bool, out) -> int:
    """扫描一段文本，命中写入 out，返回硬失败数量。"""
    hard = 0
    lines = text.splitlines()
    for lineno, line in enumerate(lines, 1):
        for v, kind in variants:
            idx = line.find(v)
            while idx != -1:
                hit_kind = classify(line, idx, v, kind)
                snippet = line.strip()[:160]
                if is_hard(hit_kind, mode, is_prose):
                    out.append("HIT\t%s\t%d\t%s\t%s" % (rel, lineno, hit_kind, snippet))
                    hard += 1
                else:
                    out.append("ADVISORY\t%s\t%d\t%s\t%s" % (rel, lineno, hit_kind, snippet))
                idx = line.find(v, idx + 1)
    return hard


def scan_binary(data: bytes, variants, rel: str, out) -> int:
    """二进制里出现私有仓名 → 硬失败（编译产物里嵌了私有仓名同样是越界）。"""
    hard = 0
    for v, kind in variants:
        if v.encode("utf-8") in data:
            out.append("HIT\t%s\t-\tbinary-%s\t%s" % (rel, kind, v))
            hard += 1
    return hard


def split_dirs(value):
    """把逗号分隔的目录名列表拆成集合。

    注意：`set("a,b")` 会得到字符集合而不是元素集合 —— 必须先 split。
    """
    if isinstance(value, (list, tuple, set)):
        items = list(value)
    else:
        items = str(value).split(",")
    return {i.strip() for i in items if i.strip()}


def walk_files(root: str, exclude_dirs, exclude_paths):
    exclude_dirs = split_dirs(exclude_dirs)
    root = os.path.abspath(root)
    if os.path.isfile(root):
        # 单文件模式：直接扫描这一个文件（例如已发布的产物二进制）。
        yield root, os.path.basename(root)
        return
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in exclude_dirs)
        for name in sorted(filenames):
            full = os.path.join(dirpath, name)
            rel = os.path.relpath(full, root).replace(os.sep, "/")
            skip = False
            for ex in exclude_paths:
                ex_norm = ex.replace("\\", "/").strip("/")
                if rel == ex_norm or rel.startswith(ex_norm + "/"):
                    skip = True
                    break
            if skip:
                continue
            yield full, rel


def cmd_scan(args) -> int:
    variants = build_variants(args.name)
    out = []
    hard = 0
    for full, rel in walk_files(args.root, args.exclude_dir, args.exclude_path):
        if not os.path.isfile(full):
            continue
        try:
            with open(full, "rb") as fh:
                data = fh.read()
        except OSError as exc:
            sys.stderr.write("读取失败 %s: %s\n" % (rel, exc))
            continue
        if b"\x00" in data[:8192]:
            hard += scan_binary(data, variants, rel, out)
            continue
        text = data.decode("utf-8", "replace")
        is_prose = rel.lower().endswith(PROSE_EXTS)
        hard += scan_text(text, variants, args.mode, rel, is_prose, out)
    for line in out:
        print(line)
    print(
        "SCAN\troot=%s\tmode=%s\tvariants=%d\thard=%d\tadvisory=%d"
        % (args.root, args.mode, len(variants), hard, len(out) - hard)
    )
    return 1 if hard else 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="RO 私有仓引用扫描")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_scan = sub.add_parser("scan")
    p_scan.add_argument("--root", required=True)
    p_scan.add_argument("--name", required=True, help="私有仓名（由调用方用片段拼接传入）")
    p_scan.add_argument("--mode", choices=("refs", "strict"), default="refs")
    p_scan.add_argument("--exclude-dir", default=",".join(DEFAULT_EXCLUDE_DIRS))
    p_scan.add_argument("--exclude-path", default=",".join(DEFAULT_EXCLUDE_PATHS))
    p_scan.set_defaults(func=cmd_scan)
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except OSError as exc:
        sys.stderr.write("IO 错误: %s\n" % exc)
        return 2


if __name__ == "__main__":
    sys.exit(main())
