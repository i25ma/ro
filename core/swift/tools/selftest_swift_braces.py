#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""`check_swift_braces.py` 的自检（注入用例 → 必须判对）。

为什么需要它
------------
`check_swift_braces.py` 是**没有 Swift 编译器时唯一的结构性兜底**。
一个误报（把配平的文件报成「括号不配平」）会让这道门禁**长期红着**——
而长期红着的门禁会被无视，等于没有门禁。

本自检把**旧算法原样嵌进来**当对照，直接证明：
「旧实现确实会把这段**配平**的 Swift 误判成不配平，而新实现不会」。
这样自检不依赖 git 历史，也不依赖「谁改坏了」。

用法
----
    python tools/selftest_swift_braces.py [--verbose]

退出码：0 = 全部通过；1 = 有用例失败。
"""

from __future__ import annotations

import argparse
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import check_swift_braces as target  # noqa: E402


# ---------------------------------------------------------------------------
# 旧实现（原样搬过来，只作对照，**不再用于检查**）
# ---------------------------------------------------------------------------

_SYSTEM_OLD = re.compile(r'"(?:[^"\\]|\\.)*"|"""(?:.|\n)*?"""')


def strip_noise_old(text):
    """**旧实现**：先剥块注释 → 再剥行注释 → 最后剥字符串字面量。

    顺序错了：字符串里的 ``//`` 会被当成行注释。
    """
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    text = re.sub(r"//[^\n]*", "", text)
    text = _SYSTEM_OLD.sub('""', text)
    return text


def balance_error(stripped):
    """对**已剥噪**的文本做配平检查，返回错误描述或 None。"""
    stack = []
    pairs = {")": "(", "]": "[", "}": "{"}
    line = 1
    for ch in stripped:
        if ch == "\n":
            line += 1
        elif ch in "([{":
            stack.append((ch, line))
        elif ch in ")]}":
            if not stack:
                return "line %d: unexpected %r" % (line, ch)
            opener, oline = stack.pop()
            if opener != pairs[ch]:
                return "line %d: %r closes %r opened at line %d" % (line, ch, opener, oline)
    if stack:
        opener, oline = stack[-1]
        return "line %d: %r never closed" % (oline, opener)
    return None


def old_check(text):
    return balance_error(strip_noise_old(text))


def new_check(text):
    return balance_error(target.strip_noise(text))


# ---------------------------------------------------------------------------
# 用例
# ---------------------------------------------------------------------------

#: (用例号, 说明, 源码, 新实现期望, 旧实现期望)
#: 新实现期望 = None 表示「应当判为配平」；否则是错误描述里必须出现的片段。
CASES = [
    (
        "S1",
        "字符串里的 `//` 不是行注释（**这就是那个误报**）",
        # ⚠️ 夹具必须是**真实形状**：URL 出现在**调用的实参**里。
        #   旧实现把 `//` 之后整行删掉 → `URL(string: "https:` 的左括号**没了搭档**
        #   → 报「括号不配平」。若 URL 单独占一行（后面没有括号），
        #   旧实现其实**不会**误判——那样这个用例就证明不了任何事。
        'let u = URL(string: "https://example.com/ingest")\n'
        "func f() {\n"
        "    print(u)\n"
        "}\n",
        None,
        "not-none",
    ),
    (
        "S2",
        "真·少一个右括号 → 必须报出来",
        "func f() {\n"
        "    if true {\n"
        "        print(1)\n"
        "    }\n",
        "never closed",
        "not-none",
    ),
    (
        "S3",
        "**嵌套**块注释（Swift 允许）→ 不得当成代码",
        "/* outer /* inner */ still comment */\n"
        "func f() {\n"
        "    print(1)\n"
        "}\n",
        None,
        None,
    ),
    (
        "S4",
        "行注释里写括号 → 不算",
        "// 这行有个没关的 {\n"
        "func f() {\n"
        "    print(1)\n"
        "}\n",
        None,
        None,
    ),
    (
        "S5",
        "字符串里写括号 → 不算",
        'let s = "a { b ( c"\n'
        "func f() {\n"
        "    print(s)\n"
        "}\n",
        None,
        None,
    ),
    (
        "S6",
        "多行字符串里同时有 `//` 与括号 → 不算",
        'let s = """\n'
        "https://example.com\n"
        "a { b\n"
        '"""\n'
        "func f() {\n"
        "    print(s)\n"
        "}\n",
        None,
        None,
    ),
    (
        "S7",
        "字符串里的转义引号 → 不算",
        'let s = "he said \\"hi\\" { once"\n'
        "func f() {\n"
        "    print(s)\n"
        "}\n",
        None,
        None,
    ),
    (
        "S8",
        "括号类型不配 → 必须报出来",
        "func f() {\n"
        "    let a = [1, 2)\n"
        "}\n",
        "closes",
        "not-none",
    ),
]


def main(argv=None):
    parser = argparse.ArgumentParser(description="check_swift_braces.py 的自检")
    parser.add_argument("--verbose", action="store_true", help="打印每个用例的完整输出")
    args = parser.parse_args(argv)

    failures = 0
    for case_id, desc, source, expect_new, expect_old in CASES:
        actual_new = new_check(source)
        actual_old = old_check(source)

        # ── 新实现：必须符合预期 ────────────────────────────────────
        if expect_new is None:
            ok_new = actual_new is None
            detail_new = "判为不配平：%s" % actual_new if actual_new else "判为配平"
        else:
            ok_new = actual_new is not None and expect_new in actual_new
            detail_new = "错误描述：%s" % actual_new

        # ── 旧实现：S1 必须**曾经**误判（证明这个用例有回归价值）────
        if expect_old == "not-none":
            ok_old = actual_old is not None
            detail_old = "旧实现也判为不配平：%s" % actual_old
        else:
            ok_old = actual_old is None
            detail_old = "旧实现判为配平"

        if ok_new and ok_old:
            print("OK\t%s\t%s" % (case_id, desc))
            if args.verbose:
                print("        新：%s / 旧：%s" % (detail_new, detail_old))
        else:
            failures += 1
            if not ok_new:
                print("MISSED\t%s\t新实现不符合预期（%s）\t%s" % (case_id, detail_new, desc))
            if not ok_old:
                print("MISSED\t%s\t旧实现对照不符合预期（%s）\t%s" % (case_id, detail_old, desc))
            if args.verbose:
                print("        新：%s / 旧：%s" % (detail_new, detail_old))

    total = len(CASES)
    print("SELFTEST\tcases=%d\tpassed=%d\tfailed=%d" % (total, total - failures, failures))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
