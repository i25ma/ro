#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""**命名守卫的变异自检**（RO 公开仓）。

为什么需要它
------------
一道静态守卫「跑起来是绿的」**不能证明**它有牙齿 ——
它可能只是**什么都没检查**。唯一的证据是：**注入缺陷 → 必须报红 → 且报红的
理由必须是正确的那一条**。

本自检在**临时树**里真跑 `tools/check_naming.py`，逐条注入缺陷并断言：
  ① 返回码 != 0（**真的红**）
  ② 输出里**点名了正确的理由**（不是「某某地方有问题」这种没法定位的描述）

⚠️ **临时树必须包含全部被测文件**
   漏一个 → 基线就红 → 整套变异验证失去意义（而「基线红」会被误读成
   「变异没抓住」）。所以先复制，再逐条改副本。

⚠️ **基线必须先绿**（M1）：基线不绿时，先怀疑临时树，别急着看变异。

设计纪律（都是本仓踩过的坑）
--------------------------
* **负向用例必须点名正确的理由**：只断言「返回码 != 0」的话，
  守卫因为**别的原因**红掉也算通过 —— 那样这道自检保护的是一个坏掉的守卫。
* **变异要打在真源上**：改的是**被测物**（数据 / 检查器本身），
  不是改「期望」去迎合现状。
* **「零命中 = 失败」也要有变异覆盖**：抽取器坏掉时守卫必须报红，
  而不是静默判绿（本仓第一版的 `re.M` 漏写就是这个形状）。

约束：仅使用 Python 3 标准库。

退出码：0 = 全部变异都被抓到；1 = 有变异漏网 / 自检本身出问题。
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except AttributeError:  # pragma: no cover - Python < 3.7
    pass


# ---- 被测对象 ---------------------------------------------------------------
CHECKER_REL = os.path.join("tools", "check_naming.py")

# 需要复制进临时树的子树 / 文件（检查器只读这些）。
# ⚠️ **必须齐** —— 漏一个 → 基线红 → 整套变异验证失去意义。
COPY_TREES = [
    os.path.join("core", "swift", "Sources"),
    os.path.join("core", "swift", "Tests"),
    os.path.join("core", "kotlin", "src", "main", "kotlin", "com", "ro", "core"),
    os.path.join("adapters", "adapter-api", "src", "main", "kotlin", "com", "ro", "adapter"),
    os.path.join("core", "typescript", "src"),
]
COPY_FILES = [
    os.path.join("core", "swift", "Package.swift"),
    CHECKER_REL,
]

SKIP_DIRS = {".build", ".git", "node_modules", ".gradle", "build"}


# ---- 工具 -------------------------------------------------------------------
def copy_tree(src, dst):
    if not os.path.isdir(src):
        return False
    for dirpath, dirs, files in os.walk(src):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        rel = os.path.relpath(dirpath, src)
        out = dst if rel == "." else os.path.join(dst, rel)
        os.makedirs(out, exist_ok=True)
        for f in files:
            shutil.copy2(os.path.join(dirpath, f), os.path.join(out, f))
    return True


def copy_file(src, dst):
    if not os.path.isfile(src):
        return False
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    shutil.copy2(src, dst)
    return True


def build_tree(repo, tmp):
    """造一棵临时树。返回 True = 需要的文件都齐了。"""
    ok = True
    for rel in COPY_TREES:
        if not copy_tree(os.path.join(repo, rel), os.path.join(tmp, rel)):
            ok = False
    for rel in COPY_FILES:
        if not copy_file(os.path.join(repo, rel), os.path.join(tmp, rel)):
            ok = False
    return ok


def patch(path, old, new, count=1):
    """在文件里做**精确**替换。返回 True = 改了。"""
    if not os.path.isfile(path):
        return False
    with open(path, "rb") as fh:
        raw = fh.read()
    text = raw.decode("utf-8")
    if text.count(old) != count:
        return False
    text = text.replace(old, new)
    with open(path, "wb") as fh:
        fh.write(text.encode("utf-8"))
    return True


def run_checker(tree, python):
    proc = subprocess.run(
        [python, "-X", "utf8", os.path.join(tree, CHECKER_REL), "--root", tree],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    out = proc.stdout.decode("utf-8", errors="replace")
    return proc.returncode, out


# ---- 变异用例 ---------------------------------------------------------------
# 每条用例：
#   name    描述
#   apply   (树, repo) -> bool  —— 返回 False = 注入失败（用例本身有问题）
#   expect  输出里**必须**出现的理由片段（至少一条命中才算「点名了正确的理由」）
#   negative=True 表示期望报红；negative=False 表示期望保持绿（对照用例）
CASES = [
    {
        "name": "M1 基线（不改任何东西）→ 必须绿",
        "apply": lambda tree, repo: True,
        "expect": ["通过"],
        "negative": False,
    },
    {
        "name": "M2 模块名 == 顶层类型名（未登记）→ 必须报红并点名「模块名 == 顶层类型名」",
        "apply": lambda tree, repo: patch(
            os.path.join(tree, "core", "swift", "Sources", "RoCoreKit", "RoCore.swift"),
            "public enum RoCore {",
            "public enum RoCoreKit {\npublic enum RoCore {",
        ),
        "expect": ["模块名 == 顶层类型名", "RoCoreKit"],
        "negative": True,
    },
    {
        "name": "M3 旧模块名回到 Package.swift → 必须报红并点名「仍声明了旧模块名」",
        "apply": lambda tree, repo: patch(
            os.path.join(tree, "core", "swift", "Package.swift"),
            '.target(name: "RoCoreKit"',
            '.target(name: "RoCore"',
        ),
        "expect": ["仍声明了旧模块名", "RoCore"],
        "negative": True,
    },
    {
        "name": "M4 旧模块目录复活 → 必须报红并点名「旧模块目录仍然存在」",
        "apply": lambda tree, repo: _make_old_dir(tree),
        "expect": ["旧模块目录仍然存在", "RoCore"],
        "negative": True,
    },
    {
        "name": "M5 旧 import 残留 → 必须报红并点名「仍 `import RoCore`」",
        # ⚠️ 锚点选 `RoCoreHost` 而不是 `RoCoreKit`：**Core 模块刻意不 import
        #    Foundation**（零 I/O 的纯净性约束）→ 在那儿找 `import Foundation` 找不到。
        #    锚点选错文件 = 「注入失败」= **用例本身坏了**，而不是「变异没被抓住」。
        "apply": lambda tree, repo: patch(
            os.path.join(tree, "core", "swift", "Sources", "RoCoreHost", "HostExecutor.swift"),
            "import Dispatch",
            "import Dispatch\nimport RoCore",
        ),
        "expect": ["import RoCore"],
        "negative": True,
    },
    {
        "name": "M6 台账漂移（新模块名在 Package.swift 里不存在）→ 必须报红并点名「台账」",
        "apply": lambda tree, repo: patch(
            os.path.join(tree, CHECKER_REL),
            '"new_module": "RoCoreKit"',
            '"new_module": "RoCoreKitty"',
        ),
        "expect": ["台账", "RoCoreKitty"],
        "negative": True,
    },
    {
        "name": "M7 三端类型名漂移（Kotlin 端改名）→ 必须报红并点名「找不到」",
        "apply": lambda tree, repo: patch(
            os.path.join(tree, "core", "kotlin", "src", "main", "kotlin",
                         "com", "ro", "core", "RoCore.kt"),
            "object RoCore {",
            "object RoCoreKit {",
        ),
        "expect": ["找不到", "RoCore"],
        "negative": True,
    },
    {
        "name": "M8 同一端出现两处同名声明 → 必须报红并点名「恰好一处」",
        "apply": lambda tree, repo: _dup_decl(tree),
        "expect": ["恰好一处"],
        "negative": True,
    },
    {
        "name": "M9 抽取器空转（正则漏 re.M）→ 必须报红并点名「一个顶层公开类型都没抽到」",
        "apply": lambda tree, repo: patch(
            os.path.join(tree, CHECKER_REL),
            r's+([A-Za-z_][A-Za-z0-9_]*)",' "\n        re.M)",
            r's+([A-Za-z_][A-Za-z0-9_]*)",)',
        ),
        "expect": ["一个顶层公开类型都没抽到"],
        "negative": True,
    },
    {
        "name": "M10 扫不到任何源文件 → 必须报红并点名「一个 Swift 源文件都没扫到」",
        "apply": lambda tree, repo: _wipe_sources(tree),
        "expect": ["一个 Swift 源文件都没扫到"],
        "negative": True,
    },
    {
        "name": "M11 台账里的声明形态写错（抽取规则写错）→ 必须报红并点名「找不到」",
        # ⚠️ 这一条在第三处冲突被改掉**之后**才有意义 ——
        #    台账里每个类型的「各端声明形态」写在 `decls` 里，
        #    写错了会让断言**空转**（找不到就报红，但报红的原因要能被区分）。
        "apply": lambda tree, repo: patch(
            os.path.join(tree, CHECKER_REL),
            r'r"^public\s+enum\s+{n}\b",',
            r'r"^public\s+class\s+{n}\b",',
        ),
        "expect": ["找不到", "RoCore"],
        "negative": True,
    },
    {
        "name": "M12 台账凭空多出一笔债（登记了不存在的冲突）→ 必须报红并点名「台账漂了」",
        # ⚠️ 2026-11-05：第三处冲突（RoTelemetry）改掉后 `KNOWN_CONFLICTS` 变空，
        #    原来的「销账」变异没有锚点了 → 改成「凭空登记」：
        #    登记了**实际不存在**的冲突 → 同样必须报红（否则台账就成了可以随便写的表）。
        "apply": lambda tree, repo: patch(
            os.path.join(tree, CHECKER_REL),
            "KNOWN_CONFLICTS = []",
            'KNOWN_CONFLICTS = [{"module": "RoTelemetryGone", '
            '"type_name": "RoTelemetryGone", '
            '"file": "core/swift/Sources/RoTelemetryKit/RoTelemetry.swift", '
            '"since": "2026-11-05", "reason": "凭空登记"}]',
        ),
        "expect": ["台账漂了"],
        "negative": True,
    },
]


def _make_old_dir(tree):
    d = os.path.join(tree, "core", "swift", "Sources", "RoCore")
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "Empty.swift"), "w", encoding="utf-8") as fh:
        fh.write("// 占位\n")
    return True


def _dup_decl(tree):
    p = os.path.join(tree, "core", "kotlin", "src", "main", "kotlin",
                     "com", "ro", "core", "RoCore.kt")
    if not os.path.isfile(p):
        return False
    with open(p, "rb") as fh:
        text = fh.read().decode("utf-8")
    text = text.replace("object RoCore {", "object RoCore {\n", 1)
    text += "\nobject RoCore {\n}\n"
    with open(p, "wb") as fh:
        fh.write(text.encode("utf-8"))
    return True


def _wipe_sources(tree):
    """清空 **Sources 与 Tests**。

    ⚠️ 只清 Sources 不够：`checked` 数的是**两个目录**里的文件，
    Tests 还在 → `checked != 0` → 走的是「抽不到类型」那条分支，
    而不是「一个源文件都没扫到」这条 → 变异打偏了（用例的期望理由不对）。
    """
    ok = True
    for sub in ("Sources", "Tests"):
        d = os.path.join(tree, "core", "swift", sub)
        if not os.path.isdir(d):
            ok = False
            continue
        shutil.rmtree(d)
        os.makedirs(d)
    return ok


# ---- 主流程 -----------------------------------------------------------------
def main(argv=None):
    ap = argparse.ArgumentParser(description="命名守卫的变异自检")
    ap.add_argument("--root", default=os.getcwd(), help="仓库根目录")
    args = ap.parse_args(argv)

    repo = os.path.abspath(args.root)
    python = sys.executable

    tmp_base = tempfile.mkdtemp(prefix="ro-naming-selftest-")
    passed = 0
    failed = 0
    try:
        for i, case in enumerate(CASES, 1):
            tree = os.path.join(tmp_base, "case%02d" % i)
            os.makedirs(tree, exist_ok=True)
            if not build_tree(repo, tree):
                print("[FAIL] M%d 临时树建不全 —— 被测文件没复制齐"
                      % i)
                failed += 1
                continue
            if not case["apply"](tree, repo):
                print("[FAIL] M%d 注入失败 —— 变异用例本身坏了（锚点没命中）"
                      % i)
                failed += 1
                continue
            rc, out = run_checker(tree, python)
            if case["negative"]:
                if rc == 0:
                    print("[FAIL] %s → **没有报红**（返回码 0）" % case["name"])
                    print("       " + out.replace("\n", "\n       ")[:1500])
                    failed += 1
                    continue
                if not any(e in out for e in case["expect"]):
                    print("[FAIL] %s → 报红了，但**没有点名正确的理由**（期望其中之一：%s）"
                          % (case["name"], " / ".join(case["expect"])))
                    print("       " + out.replace("\n", "\n       ")[:1500])
                    failed += 1
                    continue
                print("[PASS] %s" % case["name"])
            else:
                if rc != 0:
                    print("[FAIL] %s → 基线**不绿**（返回码 %d）—— 先怀疑临时树，"
                          "别急着看变异" % (case["name"], rc))
                    print("       " + out.replace("\n", "\n       ")[:1500])
                    failed += 1
                    continue
                print("[PASS] %s" % case["name"])
            passed += 1
    finally:
        shutil.rmtree(tmp_base, ignore_errors=True)

    total = passed + failed
    print("\n变异自检: %d/%d 全中" % (passed, total))
    if failed:
        print("结果: 失败（%d 条变异漏网或用例本身坏了）" % failed)
        return 1
    print("结果: 通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
