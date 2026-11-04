#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""workflow 可解析性守卫的**变异自检**。

守卫自己全绿**不等于**它真的会红。一条从没被触发过的检查，
和一条根本没有的检查，在结果上长得一模一样。

所以这里对每条规则各造一个**假仓库树**，要求守卫当场报红**并点名正确的理由**；
同时用对照用例钉住误报边界。

⚠️ 用例 W2 是**本仓真实踩过的那一个**：
   `- name: @ro/cocos 绑定包（...）` —— `@` 是 YAML 的保留指示符，
   不能作为 plain scalar 的开头 → **整个 ci.yml 加载不了**。
   这条用例要是抓不住，守卫就没有存在的意义。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GUARD_REL = os.path.join("tools", "check_workflow_yaml.py")

VALID_WORKFLOW = """\
name: demo
on:
  push:
    branches: [main]
jobs:
  demo:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - name: 跑点什么
        run: echo hello
"""


def run_guard(root: str) -> tuple[int, str]:
    # ⚠️ 必须强制子进程用 **UTF-8** 输出 —— 否则 Windows 上子进程的 stdout
    #    走本地代码页（GBK）→ 父进程按 UTF-8 解码 → 中文全成乱码 →
    #    「输出里找不到某个词」这种断言会**假失败**
    #    （而且失败原因长得跟真缺陷一模一样）。
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    proc = subprocess.run(
        [sys.executable, "-X", "utf8", os.path.join(REPO_ROOT, GUARD_REL),
         "--root", root],
        capture_output=True,
        env=env,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return proc.returncode, proc.stdout + proc.stderr


def build_tree(files: dict[str, str], make_dir: bool = True) -> str:
    root = tempfile.mkdtemp(prefix="ro_workflow_yaml_")
    wf_dir = os.path.join(root, ".github", "workflows")
    if make_dir:
        os.makedirs(wf_dir, exist_ok=True)
    for rel, content in files.items():
        path = os.path.join(wf_dir, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(content)
    return root


CASES = [
    {
        "id": "W1",
        "name": "正常 workflow → 必须绿",
        "files": {"ci.yml": VALID_WORKFLOW},
        "rc": 0,
        "must": ["[PASS]"],
        "must_not": ["[FAIL]"],
    },
    {
        "id": "W2",
        "name": "历史缺陷：`- name: @ro/cocos ...`（@ 是保留指示符）"
                "→ 必须报红并点名文件与字符",
        "files": {"ci.yml": VALID_WORKFLOW
                            + "      - name: @ro/cocos 绑定包（跨端对账）\n"
                              + "        run: bash scripts/check-cocos-binding.sh\n"},
        "rc": 1,
        "must": ["ci.yml", "@"],
        "must_not": [],
    },
    {
        "id": "W3",
        "name": "重复的映射键 → 必须报红（GitHub 的解析器对它报错，"
                "而 PyYAML 默认静默覆盖）",
        "files": {"ci.yml": "name: demo\non: [push]\njobs:\n  a:\n"
                            "    runs-on: ubuntu-latest\n  a:\n"
                            "    runs-on: ubuntu-latest\n"},
        "rc": 1,
        "must": ["ci.yml", "duplicate"],
        "must_not": [],
    },
    {
        "id": "W4",
        "name": "`jobs: {}` → 必须报红（能解析 ≠ 有作业可跑）",
        "files": {"ci.yml": "name: demo\non: [push]\njobs: {}\n"},
        "rc": 1,
        "must": ["ci.yml", "jobs"],
        "must_not": [],
    },
    {
        "id": "W5",
        "name": "一个 workflow 文件都没有 → 必须报红（空转不算通过）",
        "files": {},
        "rc": 1,
        "must": ["一个"],
        "must_not": [],
    },
    {
        "id": "W6",
        "name": "缺 `.github/workflows` 目录 → 必须报红（不是「没有 workflow」，"
                "是路径不对）",
        "files": {},
        "make_dir": False,
        "rc": 1,
        "must": ["路径"],
        "must_not": [],
    },
    {
        "id": "W7",
        "name": "没有 `jobs` 键 → 必须报红",
        "files": {"ci.yml": "name: demo\non: [push]\n"},
        "rc": 1,
        "must": ["ci.yml", "jobs"],
        "must_not": [],
    },
]


def main() -> int:
    passed = 0
    failed = 0
    for case in CASES:
        root = build_tree(case["files"], make_dir=case.get("make_dir", True))
        try:
            rc, out = run_guard(root)
        finally:
            shutil.rmtree(root, ignore_errors=True)

        problems = []
        if rc != case["rc"]:
            problems.append("退出码 %s，期望 %s" % (rc, case["rc"]))
        for needle in case["must"]:
            if needle not in out:
                problems.append("输出里找不到 %r" % needle)
        for needle in case["must_not"]:
            if needle in out:
                problems.append("输出里不该出现 %r" % needle)

        if problems:
            failed += 1
            print("[FAIL] %s %s —— %s" % (case["id"], case["name"],
                                          "；".join(problems)))
            print("       输出：%s" % out.replace("\n", "\n             "))
        else:
            passed += 1
            print("[PASS] %s %s" % (case["id"], case["name"]))

    print("")
    print("总计: %d 项 · 通过 %d · 失败 %d" % (len(CASES), passed, failed))
    if failed:
        print("[FAIL] 守卫自检未通过 —— 守卫的「全绿」不可信（守卫本身可能坏了）",
              file=sys.stderr)
        return 1
    print("[PASS] 守卫自检通过（每条规则都验证过会红，且不误报）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
