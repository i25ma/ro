#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""任务矩阵结构自检的**失败路径自检**（变异验证）。

## 它证明什么
------------
守卫自己全绿**不等于**它真的会红。一条从没被触发过的检查，和一条根本没有的检查，
在结果上长得一模一样 —— 所以「守卫写完了」这句话本身没有证据价值。

这个自检把**真矩阵**拷进临时目录，逐个注入缺陷，要求检查器**报红**
**并且点名正确的理由**：

  M1. 原样（基线）           → 必须**绿**（不绿的话后面全都不可信）
  M2. 改掉一行的状态          → 必须**红**并点名「分布」
  M3. 删掉一行                → 必须**红**并点名「行数」
  M4. 单元格里塞一个未转义的 `|` → 必须**红**并点名「未转义」
  M5. 把一行拆成两行（续行不以 `|` 开头）→ 必须**红**并点名「关掉整张表」
  M6. 改掉表头声明的条数       → 必须**红**并点名「声明」
  M7. 续行写成「4 个空格 + `|`」→ 必须**红**并点名「关掉整张表」
  M8. 在表格中间插一个空行     → 必须**红**并点名「空行」

⚠️ **M8 是 2026-11-04 补的**：本文件「门禁表」的最后 4 行之前 **真的** 有过一个空行
→ 那 4 行脱离表格、渲染成裸文本，而检查器 **当时是绿的**
（它只查「表格行 + 续行」，**没查「空行劈开」**）。
→ 补断言 + 补这条变异用例，两者必须同时到。

⚠️ **只断言「退出了非 0」是不够的**：那可能是因为文件读不出来，而不是因为
检查器抓到了那个缺陷。所以每个负向用例都**点名理由**。

用法：python tools/selftest_task_matrix.py [仓库根]
退出码：0 = 全部用例符合预期；1 = 有用例逃过或误报。
"""

from __future__ import annotations

import io
import os
import shutil
import subprocess
import sys
import tempfile

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CHECKER_REL = os.path.join("tools", "check_task_matrix.py")
MATRIX_REL = os.path.join("docs", "plan", "phase-1-task-matrix.md")


def read(path: str) -> str:
    with io.open(path, "r", encoding="utf-8", newline="") as fh:
        return fh.read()


def write(path: str, text: str) -> None:
    with io.open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def run_checker(matrix_path: str, timeout: int = 120) -> tuple[int, str]:
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    proc = subprocess.run(
        [sys.executable, "-X", "utf8", os.path.join(REPO_ROOT, CHECKER_REL),
         "--matrix", matrix_path],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=timeout, env=env,
    )
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


# ---- 六个变异 ---------------------------------------------------------------


def mut_status(text: str) -> str:
    """把 T1.4 那一行的「已实现」改成「部分实现」→ 分布行对不上。"""
    old = "| T1.4 |"
    lines = text.split("\n")
    for i, line in enumerate(lines):
        if line.startswith(old):
            new = line.replace("**已实现**", "**部分实现**", 1)
            if new == line:
                raise AssertionError("T1.4 那一行里没找到「**已实现**」")
            lines[i] = new
            return "\n".join(lines)
    raise AssertionError("找不到 T1.4 那一行")


def mut_delete_row(text: str) -> str:
    """删掉 T1.9 那一行 → 行数变成 46。"""
    lines = text.split("\n")
    for i, line in enumerate(lines):
        if line.startswith("| T1.9 |"):
            del lines[i]
            return "\n".join(lines)
    raise AssertionError("找不到 T1.9 那一行")


def mut_unescaped_pipe(text: str) -> str:
    """在 T1.4 的产物路径格里塞一个**未转义**的竖线 → 多切出一列。"""
    old = "`golden/core/vectors.json`"
    if text.count(old) != 1:
        raise AssertionError("锚点 %r 命中 %d 次" % (old, text.count(old)))
    return text.replace(old, "`golden/core/vectors.json` | 多了一列", 1)


def mut_broken_row(text: str) -> str:
    """把 T1.1 那一行拆成两行，续行是普通文本（4 个空格缩进）→ GFM 会关掉整张表。

    ⚠️ 复现的是**真踩过**的那种形态：单元格里塞了硬换行，续行以缩进起手。
    """
    lines = text.split("\n")
    for i, line in enumerate(lines):
        if line.startswith("| T1.1 |"):
            cut = line.rfind(" | ")
            if cut < 0:
                raise AssertionError("T1.1 那一行找不到切分点")
            head = line[:cut]
            tail = line[cut:]
            lines[i] = head
            lines.insert(i + 1, "    续行：这一格被硬换行拆开了")
            return "\n".join(lines)
    raise AssertionError("找不到 T1.1 那一行")


def mut_total_header(text: str) -> str:
    """把表头「任务总数」里的 T2.x 条数从 6 改成 7 → 与实际行数不符。"""
    old = "T2.x 6"
    if text.count(old) != 1:
        raise AssertionError("锚点 %r 命中 %d 次" % (old, text.count(old)))
    return text.replace(old, "T2.x 7", 1)


def mut_indented_pipe_row(text: str) -> str:
    """续行写成「4 个空格 + `| ...`」→ 那是**缩进代码块**，同样切断整张表。

    ⚠️ 单独一个用例：只看「续行是否以 `|` 开头」的规则**抓不到它**
    （`lstrip()` 之后它确实以 `|` 开头）—— 但 GFM 只认**至多 3 个空格**的缩进。
    """
    lines = text.split("\n")
    for i, line in enumerate(lines):
        if line.startswith("| T1.2 |"):
            cut = line.rfind(" | ")
            if cut < 0:
                raise AssertionError("T1.2 那一行找不到切分点")
            lines[i] = line[:cut]
            lines.insert(i + 1, "    | **已实现** |")
            return "\n".join(lines)
    raise AssertionError("找不到 T1.2 那一行")


def mut_blank_line_split(text: str) -> str:
    """在 **门禁表** 中间插一个空行 → 后面的行脱离表格。

    ⚠️ 这条曾经是 **盲区**（2026-11-04 实踩）：检查器原本只查
    「表格行 + **续行**」，**没查「空行劈开表格」** ——
    而本文件「门禁表」的最后 4 行之前就真的有一个空行，
    那 4 行在 GitHub 上渲染成裸文本，而门禁 **当时是绿的**。
    """
    lines = text.split("\n")
    for i, line in enumerate(lines):
        if line.startswith("| Unity 绑定静态一致性 |"):
            lines.insert(i + 1, "")
            return "\n".join(lines)
    raise AssertionError("找不到「Unity 绑定静态一致性」那一行")


CASES = [
    {
        "id": "M1",
        "name": "原样（基线）→ 必须绿",
        "mutate": None,
        "rc": 0,
        "must": ["[PASS]"],
        "must_not": ["[FAIL]"],
    },
    {
        "id": "M2",
        "name": "改掉一行的状态 → 必须红并点名「分布」",
        "mutate": mut_status,
        "rc": 1,
        "must": ["[FAIL]", "分布"],
        "must_not": [],
    },
    {
        "id": "M3",
        "name": "删掉一行 → 必须红并点名「行数」",
        "mutate": mut_delete_row,
        "rc": 1,
        "must": ["[FAIL]", "行"],
        "must_not": [],
    },
    {
        "id": "M4",
        "name": "单元格里塞一个未转义的竖线 → 必须红并点名「未转义」",
        "mutate": mut_unescaped_pipe,
        "rc": 1,
        "must": ["[FAIL]", "未转义"],
        "must_not": [],
    },
    {
        "id": "M5",
        "name": "把一行拆成两行 → 必须红并点名「关掉整张表」",
        "mutate": mut_broken_row,
        "rc": 1,
        "must": ["[FAIL]", "整张表"],
        "must_not": [],
    },
    {
        "id": "M6",
        "name": "改掉表头声明的条数 → 必须红并点名「声明」",
        "mutate": mut_total_header,
        "rc": 1,
        "must": ["[FAIL]", "声明"],
        "must_not": [],
    },
    {
        "id": "M7",
        "name": "续行写成「4 个空格 + `|`」→ 必须红并点名「整张表」",
        "mutate": mut_indented_pipe_row,
        "rc": 1,
        "must": ["[FAIL]", "整张表"],
        "must_not": [],
    },
    {
        "id": "M8",
        "name": "在门禁表中间插一个空行 → 必须红并点名「空行」",
        "mutate": mut_blank_line_split,
        "rc": 1,
        "must": ["[FAIL]", "空行"],
        "must_not": [],
    },
]


def main(argv: list[str]) -> int:
    root = os.path.abspath(argv[0]) if argv else REPO_ROOT
    checker = os.path.join(root, CHECKER_REL)
    matrix = os.path.join(root, MATRIX_REL)
    if not os.path.isfile(checker):
        print("[FAIL] 找不到检查器：%s" % CHECKER_REL)
        return 1
    if not os.path.isfile(matrix):
        print("[FAIL] 找不到任务矩阵：%s" % MATRIX_REL)
        return 1

    original = read(matrix)

    tmp = tempfile.mkdtemp(prefix="ro-task-matrix-selftest-")
    target = os.path.join(tmp, "phase-1-task-matrix.md")
    passed = 0
    failed = 0
    try:
        for case in CASES:
            try:
                text = original if case["mutate"] is None else case["mutate"](original)
            except AssertionError as exc:
                failed += 1
                print("[FAIL] %s %s —— 变异注入失败：%s" % (case["id"], case["name"], exc))
                continue
            write(target, text)
            rc, out = run_checker(target)

            problems = []
            if rc != case["rc"]:
                problems.append("退出码是 %d，期望 %d" % (rc, case["rc"]))
            for frag in case["must"]:
                if frag not in out:
                    problems.append("输出里找不到 %r" % frag)
            for frag in case["must_not"]:
                if frag in out:
                    problems.append("输出里不该出现 %r，但它出现了" % frag)

            if problems:
                failed += 1
                print("[FAIL] %s %s —— %s" % (case["id"], case["name"], "；".join(problems)))
                for line in out.splitlines()[:12]:
                    print("       " + line)
            else:
                passed += 1
                print("[PASS] %s %s" % (case["id"], case["name"]))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print("")
    print("总计: %d 项 · 通过 %d · 失败 %d" % (passed + failed, passed, failed))
    if failed:
        print("[FAIL] 任务矩阵检查器自检未通过 —— 检查器的「全绿」不可信")
        return 1
    print("[PASS] 任务矩阵检查器自检通过（每条路径都验证过，且不误报）")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
