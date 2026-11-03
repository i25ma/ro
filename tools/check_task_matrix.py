#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Phase 1 任务矩阵的**结构自检**（`docs/plan/phase-1-task-matrix.md`）。

为什么需要它
------------
任务矩阵是 Phase 1 的**唯一台账**：47 个任务的状态、产物路径、未闭环子项都在里面。
但它同时也是一份**手写的 Markdown 表格**——手写的东西会漂，而且漂了没人会发现：

  · 「**分布**：已实现 12 · … · 受阻 16」这一行是**汇总**，与下面 47 行的状态
    **各写各的** → 两边对不上时，表格看起来还是那么齐整。
  · GFM 表格**一行 = 一个物理行**。某一行的单元格里如果塞了硬换行（作者为了
    让长单元格可读），**续行不以 `|` 开头 → cmark-gfm 当场关掉整张表** →
    后半张表在 GitHub 上渲染成裸文本。
    （真踩过：T3.1 那一行的状态格里有 4 个硬换行 → **M3 那张表从 T3.1 处断开**，
    T3.2~T3.9 八行任务在 GitHub 上不再是表格。）
  · 单元格里出现**未转义的 `|`**（比如代码块里的 shell 管道 `| tr -d '\\r'`）
    → GFM 按它切列 → 那一行多出两列，状态列被挤到第二列。

这三类都是**「看起来没问题、实际上错了」**的缺陷 → 只能靠机械断言挡住。

它判什么
--------
  1. **47 行**不多不少；ID 唯一；`T0.x`~`T5.x` 的条数与表头声明一致。
  2. **每一行按未转义的竖线切出恰好 8 段**（6 列 + 首尾）→ 挡住未转义的竖线。
  3. **每一行的状态格恰好命中 5 个状态关键词之一** → 挡住「状态写歪了」。
  4. **「分布」行的 5 个数字 == 逐行数出来的 5 个数字**，且合计 == 行数。
  5. **全文件没有「表格行 + 续行」** → 挡住表格断裂。
  5b. **全文件没有「空行劈开表格」** → 挡住「后半截表格脱离表格」。
      （⚠️ 这条曾经是 **盲区**：2026-11-04 实踩 —— 门禁表最后 4 行之前
      有一个空行 → 那 4 行渲染成裸文本，而门禁 **当时是绿的**。
      根因：只查「表格行 + 续行」，**没查「空行」**。）
  6. 字节卫生：无 BOM / 无 CRLF / 无 U+FFFD（这一层 `check-byte-hygiene.sh` 也查，
     但**两份真源各自独立**才互为备份）。

输出契约
--------
  退出码 0 = 通过；1 = 失败。
"""

from __future__ import annotations

import argparse
import io
import re
import sys

# 状态关键词（长的先匹配，否则「已实现」会先命中「已实现·待 CI 验证」）
STATUSES = [
    "已实现·待 CI 验证",
    "部分实现",
    "已实现",
    "未开始",
    "受阻（需真机或客户）",
]

# 「分布」行里的短标签 → 正则（「已实现」必须能匹配到「已实现 12」而不是「已实现·待 CI 验证 4」）
DIST_PATTERNS = {
    "已实现": r"已实现\s*(\d+)",
    "已实现·待 CI 验证": r"已实现·待 CI 验证\s*(\d+)",
    "部分实现": r"部分实现\s*(\d+)",
    "未开始": r"未开始\s*(\d+)",
    "受阻（需真机或客户）": r"受阻\s*(\d+)",
}

MILESTONES = ["M0", "M1", "M2", "M3", "M4", "M5"]

# 「任务总数」行里声明的条数：T0.x 11 · T1.x 10 · T2.x 6 · T3.x 9 · T4.x 5 · T5.x 6
TOTAL_RE = re.compile(r"T(\d)\.x\s*(\d+)")
TASK_ROW_RE = re.compile(r"^\|\s*(T\d+\.\d+)\s*\|")
# **合法的表格行**：至多 3 个空格缩进 + `|`。
# ⚠️ 4 个空格起手就是**缩进代码块**（GFM 的块级结构）→ 同样会**切断整张表**。
#    只判「不以 | 开头」会漏掉这一种（真踩过：续行写成 "    | **已实现** |"）。
TABLE_ROW_RE = re.compile(r"^ {0,3}\|")
HEADING_M0 = "## M0"
HEADING_END = "## 逐条验收中仍未闭环的子项"
DIST_LINE_PREFIX = "**分布**"


def split_cells(line: str) -> list[str]:
    """按**未转义**的竖线切列 —— GFM 只按未转义的 `|` 切列。"""
    return re.split(r"(?<!\\)\|", line)


def find_scope(lines: list[str]) -> tuple[int, int]:
    """主任务表的行区间（M0 标题 → 「逐条验收中仍未闭环的子项」标题）。"""
    start = end = None
    for i, line in enumerate(lines):
        if start is None and line.startswith(HEADING_M0):
            start = i
        if start is not None and line.startswith(HEADING_END):
            end = i
            break
    if start is None or end is None:
        raise ValueError("找不到主任务表区间（`%s` → `%s`）" % (HEADING_M0, HEADING_END))
    return start, end


def find_broken_rows(lines: list[str]) -> list[tuple[int, int]]:
    """找出「表格行后面跟着**非表格行**的续行」—— 这会**切断整张表**。

    合法的表格行 = **至多 3 个空格缩进**后紧跟 `|`。
    · 不是 `|` 开头 → 表格到此结束（GFM 规范示例 199 明确如此）；
    · **4 个空格**起手 → 那是**缩进代码块**（块级结构）→ 同样结束表格。

    返回 [(表格行行号, 续行结束行号)]（行号从 1 开始）。
    """
    groups = []
    i = 0
    while i < len(lines):
        if TASK_ROW_RE.match(lines[i]):
            j = i + 1
            while j < len(lines):
                nxt = lines[j]
                if nxt.strip() == "" or TABLE_ROW_RE.match(nxt):
                    break
                j += 1
            if j > i + 1:
                groups.append((i + 1, j))
                i = j
                continue
        i += 1
    return groups


def find_split_tables(lines: list[str]) -> list[int]:
    """找出「被 **空行** 劈开的表格」—— 返回那个空行的行号（1 起）。

    GFM 的表格 **不能** 被空行中断：
    一个空行之后如果又是 `|` 开头的行，那后半截 **不是** 前半截那张表的延续。
    它要么变成一张 **没有分隔行** 的新表（→ 渲染成裸文本），
    要么被吞掉 —— 两种都是「看起来没问题、实际上错了」。

    ⚠️ **这条曾经是盲区**（2026-11-04 实踩）：
    本文件「门禁表」的最后 4 行之前有一个空行 → 那 4 行脱离了表格、
    在 GitHub 上渲染成裸文本，而门禁 **当时是绿的** ——
    因为它只查「表格行 + **续行**」，**没查「空行劈开」**。
    """
    hits = []
    for i in range(1, len(lines) - 1):
        if lines[i].strip() != "":
            continue
        prev = None
        for j in range(i - 1, -1, -1):
            if lines[j].strip() != "":
                prev = lines[j]
                break
        nxt = None
        for j in range(i + 1, len(lines)):
            if lines[j].strip() != "":
                nxt = lines[j]
                break
        if prev is None or nxt is None:
            continue
        if TABLE_ROW_RE.match(prev) and TABLE_ROW_RE.match(nxt):
            hits.append(i + 1)
    return hits


def check(path: str) -> list[str]:
    """返回问题列表；空列表 = 通过。"""
    problems: list[str] = []

    with io.open(path, "rb") as fh:
        raw = fh.read()
    if raw.startswith(b"\xef\xbb\xbf"):
        problems.append("文件带 BOM")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        return problems + ["文件不是合法 UTF-8：%s" % exc]
    if "\r\n" in text:
        problems.append("文件含 CRLF 行尾")
    if "\ufffd" in text:
        problems.append("文件含 U+FFFD（编码已损坏）")

    lines = text.split("\n")

    # ---- 5. 全文件不得有「表格行 + 续行」 ---------------------------------
    broken = find_broken_rows(lines)
    for first, last in broken:
        problems.append("第 %d 行是表格行，但它后面第 %d~%d 行**不是合法的表格行**"
                        "（合法行 = 至多 3 个空格缩进后紧跟 `|`）→ "
                        "**GFM 会在这里关掉整张表**（后半张表渲染成裸文本）"
                        % (first, first + 1, last))

    # ---- 5b. 全文件不得有「空行劈开表格」 --------------------------------
    for lineno in find_split_tables(lines):
        problems.append("第 %d 行是**空行**，而它前后都是表格行"
                        "（上一行是表格行、下一行也是表格行）→ "
                        "**GFM 的表格不能被空行中断** → 后半截**脱离**表格，"
                        "渲染成裸文本（或变成一张没有分隔行的新表）"
                        % lineno)

    # ---- 任务表区间 --------------------------------------------------------
    try:
        start, end = find_scope(lines)
    except ValueError as exc:
        problems.append(str(exc))
        return problems
    scope = lines[start:end]

    rows = []
    for lineno, line in enumerate(scope, start + 1):
        m = TASK_ROW_RE.match(line)
        if not m:
            continue
        rows.append((lineno, m.group(1), line))

    # ---- 1. 行数 / ID ------------------------------------------------------
    if len(rows) != 47:
        problems.append("主任务表有 %d 行，期望 47 行" % len(rows))
    ids = [tid for _l, tid, _t in rows]
    seen = set()
    dupes = sorted({i for i in ids if i in seen or seen.add(i)})
    if dupes:
        problems.append("重复的任务 ID：%s" % ", ".join(dupes))

    # 表头声明的条数（T0.x 11 · T1.x 10 · …）
    total_line = next((l for l in lines if l.startswith("- **任务总数**")), None)
    declared = {}
    if total_line is None:
        problems.append("找不到「任务总数」行")
    else:
        declared = {("T" + m.group(1)): int(m.group(2))
                    for m in TOTAL_RE.finditer(total_line)}
    by_prefix: dict[str, int] = {}
    for _l, tid, _t in rows:
        by_prefix[tid.split(".")[0]] = by_prefix.get(tid.split(".")[0], 0) + 1
    for p in sorted(set(list(declared.keys()) + list(by_prefix.keys()))):
        want = declared.get(p)
        got = by_prefix.get(p, 0)
        if want is None:
            problems.append("表头的「任务总数」行没有声明 %s.x 的条数" % p)
        elif want != got:
            problems.append("%s.x：表头声明 %d 行，实际 %d 行" % (p, want, got))

    # ---- 2 / 3. 每行的列数与状态 ------------------------------------------
    counts = {s: 0 for s in STATUSES}
    for lineno, tid, line in rows:
        cells = split_cells(line)
        if len(cells) != 8:
            problems.append("第 %d 行（%s）按未转义竖线切出 %d 段，期望 8 段"
                            "（6 列 + 首尾）→ 单元格里可能有**未转义的 `|`**"
                            "（GFM 会按它切列，状态列被挤走）"
                            % (lineno, tid, len(cells)))
            continue
        status_cell = cells[-2]
        hit = None
        for s in STATUSES:
            if s in status_cell:
                hit = s
                break
        if hit is None:
            problems.append("第 %d 行（%s）的状态格里认不出状态关键词：%s"
                            % (lineno, tid, status_cell.strip()[:60]))
            continue
        counts[hit] += 1

        milestone = cells[3].strip()
        if milestone not in MILESTONES:
            problems.append("第 %d 行（%s）的里程碑是 %r，期望 M0~M5 之一"
                            % (lineno, tid, milestone))

    # ---- 4. 分布行 == 逐行数出来的 ----------------------------------------
    dist_line = next((l for l in lines if l.startswith(DIST_LINE_PREFIX)), None)
    if dist_line is None:
        problems.append("找不到「分布」行")
    else:
        for s, pat in DIST_PATTERNS.items():
            m = re.search(pat, dist_line)
            claimed = int(m.group(1)) if m else -1
            if claimed != counts.get(s, 0):
                problems.append("「分布」行的「%s」写的是 %d，逐行数出来是 %d"
                                % (s, claimed, counts.get(s, 0)))
        total_claimed = sum(int(re.search(p, dist_line).group(1))
                            for p in DIST_PATTERNS.values()
                            if re.search(p, dist_line))
        if total_claimed != len(rows):
            problems.append("「分布」行合计 %d ≠ 主任务表 %d 行" % (total_claimed, len(rows)))

    return problems


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="Phase 1 任务矩阵结构自检")
    ap.add_argument("--matrix", required=True, help="任务矩阵文件路径")
    args = ap.parse_args(argv)

    problems = check(args.matrix)
    if problems:
        for p in problems:
            print("[FAIL] %s" % p, file=sys.stderr)
        print("[FAIL] 任务矩阵结构自检未通过 —— 台账不可信（%d 项问题）" % len(problems),
              file=sys.stderr)
        return 1
    print("[PASS] 任务矩阵结构自检通过（47 行 / 分布行逐行一致 / 无表格断裂 / 无空行劈表 / 无未转义竖线）")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
