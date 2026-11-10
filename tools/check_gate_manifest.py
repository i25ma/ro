#!/usr/bin/env python3
# =============================================================================
# 门禁清单 ↔ 实际执行顺序 对账守卫
#
# ## 它要挡住的具体事故
# ----------------------
# 2026-11-10：台账里出现了 10 处**写死的门禁编号**（`（第 27 项）` 这种），
# 而它们**大多数是错的**：
#
#     `scripts/check-typescript.sh`（第 27 项）              ← 实际是第 9 项
#     `scripts/check-adapters-conformance.sh`（第 33 项）    ← 实际是第 35 项
#     `scripts/check-unity-platform-compile.sh`（第 34 项）  ← 实际是第 26 项
#     `scripts/check-onboarding-docs.sh`（第 35 项）         ← 实际是第 27 项
#     `scripts/check-android-artifact.sh`（第 36 项）        ← 实际是第 28 项
#
# 根因不是「写错了」，是**这类编号必然会漂**：
# 任何一次「在中间插一道门禁」，后面所有编号都 +1，
# 而文档里的编号**没有任何机制会去核对** ——
# 错的那几处，在文档里看起来和对的那几处**长得一模一样**。
#
# 同一轮还发现：`scripts/run-all.sh` **头部那份「脚本清单」已经和脚本里的
# 实际执行顺序脱节**（头部写 `perf-gate` 是第 13 项，实际是第 21 项；
# 条件执行的 `check-determinism` 在头部被排在中间）。
# 头部清单是「人怎么知道会跑什么」的唯一入口，它飘了没人知道。
#
# ## 判据
# ----
# ① `scripts/run-all.sh` 头部有一份**机器可读**的门禁清单（清单顺序 = 执行顺序）；
# ② 这份清单与脚本里的 `run_one` 调用**逐条对账**（顺序 / 数量 / 条件项）；
# ③ 清单里的每个脚本**必须真的存在**；
# ④ 清单里**不许有重复**（一道门禁登记两次 = 跑两次还是一次，读的人不知道）；
# ⑤ 仓里每个门禁脚本（`check-*.sh` / `assert-*.sh` / `perf-gate.sh`）
#    **必须登记在清单里**（写好了却没接进总线 = 一次都不会跑）；
# ⑥ **文档里不许把门禁编号写死** —— 同一行里既有门禁脚本名、又有「第 N 项」
#    → 报红（编号必须由**脚本名**推导，而不是手写）。
#
# ⑥ 是这一轮真正要挡的：文档按**脚本名**指认门禁就不会漂；
# 一旦写成「第 N 项」，编号就成了**必须手工同步**的字段 —— 而它没有任何守卫。
#
# ⚠️ ⑥ 的判据是「**同一行**里既有门禁脚本名、又有「第 N 项」」，
#    而不是「文档里不许出现「第 N 项」」——
#    因为文档里大量合法的「第 N 项」指的是**文档自己的条目**
#    （「第 6 项的阈值」），跟门禁编号毫无关系。
#
# ## 输出约定
# ---------
# **每个断言组最多一条 `[FAIL]` 行** —— 细节用缩进行输出（不带 `[FAIL]` 前缀）。
# 一条缺陷红两三条 → 判据不可用（久了就会把断言调宽到全绿）。
# =============================================================================
from __future__ import annotations

import argparse
import os
import re
import sys

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):  # pragma: no cover
        pass


# ---- 清单块的标记 ------------------------------------------------------------
#
# 为什么用**显式标记**而不是「解析那段散文」：
# 散文会被人改写（加一句话、换个缩进），解析规则就会跟着漂；
# 标记是**契约**—— 改它必须同时改这里，而这里只有一处定义。
BEGIN = "# ==== GATE-MANIFEST:BEGIN ===="
END = "# ==== GATE-MANIFEST:END ===="
COND_BEGIN = "# ==== GATE-MANIFEST-CONDITIONAL:BEGIN ===="
COND_END = "# ==== GATE-MANIFEST-CONDITIONAL:END ===="

# 清单里的一行：`#   12. check-xxx.sh   说明文字`
ENTRY_RE = re.compile(r"^#\s*(?P<num>\d+)\.\s+(?P<name>[A-Za-z0-9._+-]+\.sh)\b")

# 一次 `run_one` 调用：顶格 = 无条件执行；缩进 = 条件执行
RUN_ONE_RE = re.compile(r"^(?P<indent>[ \t]*)run_one\s+\"(?P<name>[^\"]+)\"")

# 「什么算一道门禁」——**命名约定**就是定义：
#   · `scripts/check-*.sh`   → 门禁
#   · `scripts/assert-*.sh`  → 门禁（本仓的 4 条断言也是门禁）
#   · `scripts/perf-gate.sh` → 门禁
# 其余 `scripts/*.sh`（build-*.sh / assemble-*.sh / test-*.sh / run-all.sh）
# 是**被门禁调用的工具**，不是门禁本身 —— 所以不进「必须登记」的集合。
GATE_SCRIPT_RE = re.compile(
    r"^(?:check|assert)-[A-Za-z0-9][A-Za-z0-9._-]*\.sh$|^perf-gate\.sh$"
)

# 文档里「提到一道门禁」的样子
GATE_REF_RE = re.compile(
    r"(?:check|assert)-[A-Za-z0-9][A-Za-z0-9._-]*\.sh|perf-gate\.sh"
)

# 文档里「写死一个编号」的样子
ORDINAL_RE = re.compile(r"第\s*\d+\s*项")

SKIP_DIRS = {
    ".git",
    ".gradle",
    ".idea",
    "Library",
    "Temp",
    "build",
    "dist",
    "node_modules",
    "obj",
    "target",
    "vendor",
}

# 文档扫描的范围：**只扫 Markdown**。
# 扫 `.sh` 会误伤 —— 脚本注释里的「第 6 项」常常指的是**计划文档里的条目**。
DOC_SUFFIX = ".md"


class Entry:
    """清单里的一项。"""

    __slots__ = ("num", "name", "lineno")

    def __init__(self, num: int, name: str, lineno: int) -> None:
        self.num = num
        self.name = name
        self.lineno = lineno

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"Entry(num={self.num}, name={self.name!r}, lineno={self.lineno})"


def read_text(path: str) -> str:
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        return fh.read()


def parse_segment(
    lines: list[str],
    begin_marker: str,
    end_marker: str,
    label: str,
    problems: list[str],
) -> list[Entry] | None:
    """解析一个清单块。

    返回 `None` 表示**这块不可信**（标记缺失）→ 调用方要跳过顺序对账
    （否则会连带报出「顺序不一致」→ 一条缺陷红两条 → 判据不可用）。
    """
    entries: list[Entry] = []
    inside = False
    saw_begin = False
    saw_end = False
    for n, line in enumerate(lines, 1):
        s = line.strip()
        if s == begin_marker:
            saw_begin = True
            inside = True
            continue
        if s == end_marker:
            saw_end = True
            inside = False
            continue
        if not inside:
            continue
        if not s:
            continue
        m = ENTRY_RE.match(s)
        if not m:
            problems.append(f"{label} 第 {n} 行不是一条清单项：{s}")
            continue
        entries.append(Entry(int(m.group("num")), m.group("name"), n))
    if not saw_begin or not saw_end:
        problems.append(
            f"{label} 的清单块缺失（找不到 {begin_marker} / {end_marker}）"
        )
        return None
    return entries


def collect_run_calls(lines: list[str]) -> tuple[list[str], list[str]]:
    """返回 (无条件执行的脚本序列, 条件执行的脚本序列)。

    「条件执行」的判据是**缩进**：`run_one` 调用写在 `if ...; then` 块里
    就是缩进的 —— 本仓只此一处（`check-determinism.sh`），且缩进是
    shell 里「这段是条件块」最直白的写法。
    """
    unconditional: list[str] = []
    conditional: list[str] = []
    for line in lines:
        m = RUN_ONE_RE.match(line)
        if not m:
            continue
        if m.group("indent"):
            conditional.append(m.group("name"))
        else:
            unconditional.append(m.group("name"))
    return unconditional, conditional


def diff_sequence(manifest: list[str], actual: list[str]) -> list[str]:
    """两个序列的差异描述（**逐项**点名，不只说「不一样」）。"""
    out: list[str] = []
    for i in range(max(len(manifest), len(actual))):
        m = manifest[i] if i < len(manifest) else "（清单里没有）"
        a = actual[i] if i < len(actual) else "（实际没有跑）"
        if m != a:
            out.append(f"第 {i + 1} 项清单写的是 {m}、实际跑的是 {a}")
    return out


def iter_markdown(root: str):
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for fn in sorted(filenames):
            if not fn.endswith(DOC_SUFFIX):
                continue
            fp = os.path.join(dirpath, fn)
            rel = os.path.relpath(fp, root).replace(os.sep, "/")
            try:
                text = read_text(fp)
            except OSError:
                continue
            yield rel, text


def collect_doc_violations(root: str) -> list[tuple[str, int, str]]:
    """文档里「把门禁编号写死」的地方。"""
    hits: list[tuple[str, int, str]] = []
    for rel, text in iter_markdown(root):
        for n, line in enumerate(text.splitlines(), 1):
            if ORDINAL_RE.search(line) and GATE_REF_RE.search(line):
                hits.append((rel, n, line.strip()))
    return hits


def collect_gate_scripts(root: str) -> list[str]:
    """`scripts/` 下**所有**算门禁的脚本（按名字，不按清单）。"""
    out: list[str] = []
    scripts_dir = os.path.join(root, "scripts")
    if not os.path.isdir(scripts_dir):
        return out
    for fn in sorted(os.listdir(scripts_dir)):
        if GATE_SCRIPT_RE.match(fn):
            out.append(fn)
    return out


def fail(message: str, details: list[str] | None = None) -> None:
    """一条断言组 = **一条** `[FAIL]` 行；细节用缩进行补。"""
    print(f"[FAIL] {message}", file=sys.stderr)
    for d in details or []:
        print(f"       {d}", file=sys.stderr)


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(
        description="门禁清单 ↔ 实际执行顺序 对账守卫"
    )
    ap.add_argument("--root", required=True, help="仓库根目录")
    args = ap.parse_args(argv)

    root = os.path.abspath(args.root)
    run_all = os.path.join(root, "scripts", "run-all.sh")
    if not os.path.isfile(run_all):
        fail(f"找不到总线脚本：{run_all}")
        print("SUMMARY\tchecks=7\tpassed=0\tviolations=1\tskipped=6")
        return 1

    lines = read_text(run_all).splitlines()

    problems: list[str] = []
    uncond = parse_segment(lines, BEGIN, END, "无条件段", problems)
    cond = parse_segment(lines, COND_BEGIN, COND_END, "条件段", problems)
    actual_uncond, actual_cond = collect_run_calls(lines)

    failed_groups = 0
    skipped_groups = 0

    # ---- ① 清单块可解析 ------------------------------------------------------
    if problems:
        failed_groups += 1
        fail(
            "门禁清单有格式问题：" + "；".join(problems),
            [
                "清单必须写成 `#   <序号>. <脚本名>   <说明>` 的形式，",
                "并且必须被 BEGIN / END 标记包住。",
            ],
        )
        # ⚠️ 清单不可解析时**跳过**顺序与序号两条对账 ——
        #    否则一条缺陷会红两条（判据不可用：久了就会被调宽到全绿）。
        skipped_groups += 2
    else:
        print(
            f"[PASS] 清单块可解析（无条件 {len(uncond or [])} 项 / "
            f"条件 {len(cond or [])} 项）"
        )

    ordered: list[Entry] = list(uncond or []) + list(cond or [])

    # ---- ② 序号 == 位置 ------------------------------------------------------
    if problems:
        print("[SKIP] 序号对账跳过（清单块不可解析）")
    else:
        numbering_bad: list[str] = []
        for i, e in enumerate(ordered, 1):
            if e.num != i:
                numbering_bad.append(f"第 {i} 项写的是 {e.num}（应为 {i}）")
        if numbering_bad:
            failed_groups += 1
            fail(
                "清单里的序号与它所在的位置对不上：" + "；".join(numbering_bad),
                [
                    "序号是**给人看的**，但它必须由位置推导 ——",
                    "新增一道门禁就要把后面全部 +1，手写编号必然漂。",
                ],
            )
        else:
            print(f"[PASS] 清单序号连续且与位置一致（共 {len(ordered)} 项）")

    # ---- ③ 清单顺序 == 实际执行顺序 -----------------------------------------
    order_failed = False
    if problems:
        print("[SKIP] 顺序对账跳过（清单块不可解析）")
    else:
        order_bad: list[str] = []
        order_bad += [
            "无条件段：" + d
            for d in diff_sequence([e.name for e in uncond or []], actual_uncond)
        ]
        order_bad += [
            "条件段：" + d
            for d in diff_sequence([e.name for e in cond or []], actual_cond)
        ]
        if order_bad:
            order_failed = True
            failed_groups += 1
            fail(
                "门禁清单与实际执行顺序不一致：" + "；".join(order_bad),
                [
                    "清单必须与 `run_one` 调用**逐条对账** ——",
                    "新增 / 删除 / 调换一道门禁时，头部清单要同步改。",
                ],
            )
        else:
            print(
                f"[PASS] 清单与实际执行顺序一致（无条件 {len(actual_uncond)} 项 / "
                f"条件 {len(actual_cond)} 项）"
            )

    # ---- ④ 清单里的脚本必须存在 ---------------------------------------------
    missing: list[str] = []
    for e in ordered:
        if not os.path.isfile(os.path.join(root, "scripts", e.name)):
            missing.append(f"{e.name}（清单第 {e.num} 项）")
    if missing:
        failed_groups += 1
        fail(
            "清单里有脚本在 scripts/ 下不存在：" + "、".join(missing),
        )
    else:
        print("[PASS] 清单里的每个脚本都真实存在")

    # ---- ⑤ 清单里不许有重复 --------------------------------------------------
    seen: dict[str, int] = {}
    for e in ordered:
        seen[e.name] = seen.get(e.name, 0) + 1
    dupes = [f"{name}（{cnt} 次）" for name, cnt in seen.items() if cnt > 1]
    if dupes:
        failed_groups += 1
        fail("门禁清单里有重复登记：" + "、".join(dupes))
    else:
        print("[PASS] 清单里没有重复登记的门禁")

    # ---- ⑥ 仓里的门禁脚本必须登记在清单里 ------------------------------------
    registered = {e.name for e in ordered}
    unregistered = [
        name for name in collect_gate_scripts(root) if name not in registered
    ]
    if problems or order_failed:
        # ⚠️ 清单不可解析 / 清单与实际已经对不上时**跳过** ——
        #    清单残缺会让「每个门禁都登记了」变成假阳性
        #    （一行坏行 → 少一项 → 全仓都「没登记」；顺序错位同理）。
        #    这跟顺序对账是同一类跳过：一条缺陷只该红一条。
        skipped_groups += 1
        print("[SKIP] 登记完整性对账跳过（清单本身已经有偏差）")
    elif unregistered:
        failed_groups += 1
        fail(
            "有门禁脚本没有登记进清单：" + "、".join(unregistered),
            [
                "写好了却没登记 = 它一次都不会被跑到 ——",
                "要么接进 `run_one`，要么它不该叫 check-*.sh。",
            ],
        )
    else:
        print("[PASS] 仓里的门禁脚本全部登记在清单里")

    # ---- ⑦ 文档里不许把门禁编号写死 ------------------------------------------
    doc_hits = collect_doc_violations(root)
    if doc_hits:
        failed_groups += 1
        fail(
            f"文档里有 {len(doc_hits)} 处把门禁编号写死：",
            [f"{rel}:{n}  {line}" for rel, n, line in doc_hits],
        )
        print(
            "       门禁编号**必然漂**（插一道门禁，后面全部 +1）。"
            "文档按**脚本名**指认门禁（`scripts/check-xxx.sh`），不写编号。",
            file=sys.stderr,
        )
    else:
        print("[PASS] 文档里没有把门禁编号写死（全部按脚本名指认）")

    checks = 7
    print(
        f"SUMMARY\tchecks={checks}\tpassed={checks - failed_groups - skipped_groups}"
        f"\tviolations={failed_groups}\tskipped={skipped_groups}"
    )
    return 1 if failed_groups else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
