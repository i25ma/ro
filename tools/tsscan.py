#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""TypeScript 源码扫描的**共用工具**。

为什么单独一个模块
------------------
「怎么把 TypeScript 源码变成可扫描的文本」「怎么从一个适配器源码里读出它的
`sdk_id`」这类判定**必须只定义一次** ——
定义两次就等于造了两份真源，迟早漂，而漂的方向通常是「以为都守住了，
其实有一条没扫到」。

⚠️ **剥离注释不是可有可无的**：
注释里出现 `node:crypto` / `consent` / `Date.now` 是**合法的说明文字**，
而「源码里真的 import 了 / 调用了」才是缺陷。
不剥就会误报 —— 而**会误报的门禁比没有门禁更坏**：
被人忽略的门禁，连真漂移也一起放过。

约束：仅使用 Python 3 标准库。
"""

from __future__ import annotations

import os
import re


def strip_ts_comments(text: str) -> str:
    """剥掉 TS 的行注释与块注释（**保留字符串字面量里的内容**）。

    为什么保留字符串字面量：字符串里的 `node:crypto` 是一个**真实的**违规
    （比如 `import ... from "node:crypto"`）→ 必须被扫到。

    为什么剥注释：注释里的同名字样只是说明文字 → 不该被当成违规。
    """
    out = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "/" and i + 1 < n and text[i + 1] == "/":
            j = text.find("\n", i)
            i = n if j < 0 else j
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "*":
            j = text.find("*/", i + 2)
            i = n if j < 0 else j + 2
            continue
        if ch in "\"'`":
            quote = ch
            out.append(ch)
            i += 1
            while i < n:
                out.append(text[i])
                if text[i] == "\\" and i + 1 < n:
                    out.append(text[i + 1])
                    i += 2
                    continue
                if text[i] == quote:
                    i += 1
                    break
                i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def read_text(path: str) -> str:
    with open(path, "r", encoding="utf-8") as fh:
        return fh.read()


def ts_sources(root: str, rel_dir: str) -> list[str]:
    """某个目录下的全部 `.ts` 源码（绝对路径，排序）。

    ⚠️ **排除 `node_modules` / `build` / `dist`** ——
    那些是**派生产物**，扫它们只会制造噪声。
    """
    out: list[str] = []
    base = os.path.join(root, rel_dir)
    if not os.path.isdir(base):
        return out
    skip = {"node_modules", "build", "dist", ".git", "out"}
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = sorted(d for d in dirnames if d not in skip)
        for name in sorted(filenames):
            if name.endswith(".ts") and not name.endswith(".d.ts"):
                out.append(os.path.join(dirpath, name))
    return out


# ---------------------------------------------------------------------------
# 从源码里读出常量
# ---------------------------------------------------------------------------

_CONST_RE = re.compile(r"\bconst\s+([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(\d+)\b")
_IDENT_NUM_RE = re.compile(
    r"\b([A-Za-z_][A-Za-z0-9_]*)\s*[:=]\s*([A-Za-z_][A-Za-z0-9_]*)\b"
)
_NUM_RE = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*[:=]\s*(\d+)\b")


def resolve_int_constant(source: str, names: tuple[str, ...]) -> int | None:
    """从源码里解析出「某个名字对应的整数字面值」。

    支持两种写法（都要认，否则守卫会对**写法**而不是**语义**发火）：
      · `const SDK_ID = 9;` + `sdkId: SDK_ID`
      · `sdkId: 9`

    @param source **已剥离注释**的源码。
    @param names 允许的名字（大小写不敏感地比对）。
    @returns 解析出的整数；找不到或**有多个互相矛盾的值**时返回 `None`。
    """
    consts = {name: int(value) for name, value in _CONST_RE.findall(source)}
    wanted = {n.lower() for n in names}
    values: set[int] = set()

    # 形式一：`sdkId: 9`
    for name, value in _NUM_RE.findall(source):
        if name.lower() in wanted:
            values.add(int(value))

    # 形式二：`sdkId: SDK_ID`（`const SDK_ID = 9`）
    for name, ref in _IDENT_NUM_RE.findall(source):
        if name.lower() not in wanted:
            continue
        if ref in consts:
            values.add(consts[ref])

    if len(values) != 1:
        return None
    return values.pop()


def has_string_literal(source: str, literal: str) -> bool:
    """源码里有没有出现过这个字符串**字面量**（带引号）。

    只认带引号的形态 —— `gtag("config", …)` 里的 `"config"` ✓，
    而 `config` 这种裸标识符不算（那是变量名，不是 SDK 的入口名）。
    """
    return ('"%s"' % literal) in source or ("'%s'" % literal) in source


def has_identifier(source: str, identifier: str) -> bool:
    """源码里有没有出现过这个标识符（作为单词）。"""
    return re.search(r"\b%s\b" % re.escape(identifier), source) is not None


def has_call_argument(source: str, callee: str, literal: str) -> bool:
    """源码里有没有「调用 `callee` 时把 `literal` 传下去」。

    ## 为什么不能只判「`literal` 出现过」

    那种松散判定的形状是：**适配器里只要还有别的同名字符串字面量，
    判定就会通过** —— 而这条断言的全部意义恰恰是
    「枚举表登记的那个方法，源码里**真的被调**」。

    → 本函数只认**调用点上的实参**：
      `gtag("config", id)` ✓；`gtag("configure", id)` ✗（哪怕别处有 `"config"`）。

    ## 边界

    · 实参里**不许出现括号**（`[^()]{0,400}`）——
      嵌套调用的实参本函数看不见，那属于「读不出来」而不是「没有」，
      所以调用方（检查器）在读不出来时要**显式判红**，不许默认通过。
    · `callee` 按**标识符**匹配，因此 `scope.gtag("config", id)` 也能命中
      （`.` 之后就是词边界）。
    """
    pattern = re.compile(r"\b%s\s*\(\s*([^()]{0,400})" % re.escape(callee))
    quoted = ['"%s"' % literal, "'%s'" % literal]
    for match in pattern.finditer(source):
        args = match.group(1)
        for form in quoted:
            if form in args:
                return True
    return False


# ---------------------------------------------------------------------------
# 遮罩：注释与字符串字面量 → **等长空格**
# ---------------------------------------------------------------------------

def mask_ts(text: str) -> str:
    """把注释与字符串字面量替换成 **等长空格**（保留列位置与行号）。

    ## 为什么「等长」而不是「删掉」

    * **保留行号**：删掉会让后面所有的行号偏移 → 报错指不到真正的位置。
    * **保留列位置**：花括号计数要可信 —— 否则注释里一个 `` {`` 就能把深度数错，
      而「深度数错」会让抽取器把函数体里的局部变量当成公开成员。

    ## 为什么它住在**这个**模块

    「怎么把 TS 源码变成可扫描的文本」**必须只定义一次** ——
    定义两次就等于造了两份真源，迟早漂，而漂的方向通常是
    「以为都守住了，其实有一条没扫到」。

    ⚠️ **与 `strip_ts_comments` 的区别**（两者不是同一件事，别混用）：
    | | 字符串字面量 | 行号 |
    |---|---|---|
    | `strip_ts_comments` | **保留内容** | ✗ 跨行块注释会把行号冲掉 |
    | `mask_ts`（本函数） | **替换成空格** | ✓ 保留 |
    → 扫「import 了 `node:crypto`」用前者（要看见字符串里的内容）；
      扫「有没有**调用**某个东西」用后者（字符串里的字样只是说明文字）。
    """
    out = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        # 块注释（Swift 的块注释**可嵌套**，所以要数深度）。
        if text.startswith("/*", i):
            depth = 1
            j = i + 2
            while j < n and depth > 0:
                if text.startswith("/*", j):
                    depth += 1
                    j += 2
                elif text.startswith("*/", j):
                    depth -= 1
                    j += 2
                else:
                    j += 1
            out.append(" " * (j - i))
            i = j
            continue
        # 行注释
        if text.startswith("//", i):
            j = text.find("\n", i)
            if j < 0:
                j = n
            out.append(" " * (j - i))
            i = j
            continue
        # Kotlin 的原始字符串（"""..."""）—— 必须先于普通字符串判断。
        if text.startswith('"""', i):
            j = text.find('"""', i + 3)
            j = n if j < 0 else j + 3
            out.append(" " * (j - i))
            i = j
            continue
        # 普通字符串（双引号 / 单引号 / TS 的反引号模板串）
        if ch in ('"', "'", "`"):
            j = i + 1
            while j < n:
                if text[j] == "\\":
                    j += 2
                    continue
                if text[j] == ch:
                    j += 1
                    break
                j += 1
            out.append(" " * (j - i))
            i = j
            continue
        out.append(ch)
        i += 1
    return "".join(out)


# ---------------------------------------------------------------------------
# 「不许强退」：Node 的 Windows 退出期崩溃
# ---------------------------------------------------------------------------

#: `process.exit(` —— 只认**调用**形态。
#: `process.exitCode = …` **不匹配**（`exit` 后面必须紧跟 `(`）。
_FORCED_EXIT_RE = re.compile(r"\bprocess\s*\.\s*exit\s*\(")


def forced_exit_calls(masked: str) -> list[int]:
    """`process.exit(` 的调用点**行号**（1 起）。

    入参必须是 **已遮罩** 的源码（`mask_ts` 的输出）——
    否则注释里的一句「不要用 `process.exit()`」会被当成一次调用。

    ## 为什么禁它

    Windows 上 Node 在**退出期**会踩 libuv 断言：

        Assertion failed: !(handle->flags & UV_HANDLE_CLOSING),
        file src\\win\\async.c, line 94

    那是**上游 Node 缺陷**（nodejs/node#56645；Node ≤24.19 与 26.0–26.6 受影响，
    24.20.0 与 26.7.0 修好）。触发条件正是「进程退出时还有 handle 在飞」，
    而 `process.exit()` **强杀运行时**正好会撞上。

    后果不是「跑不出来」，而是**假红**：活已经干完（输出文件已写好），
    却在退出时 abort；退出码 `0xC0000409` 被 Git Bash 显示成 **127**
    → 门禁报「执行失败（退出码 127）」，而真相是「Node 自己崩了」。

    上游给的绕法：**改用 `process.exitCode`**，退出码完全相同，
    但让 Node 自己把事件循环排空 → 不撞那个断言。

    ⚠️ **已知边界**：遮罩会把字符串字面量的内容也抹掉 →
    `process["exit"](0)` 这种异形写法**扫不出来**（仓里没有这种写法）。
    """
    out: list[int] = []
    for number, line in enumerate(masked.split("\n"), start=1):
        if _FORCED_EXIT_RE.search(line):
            out.append(number)
    return out
