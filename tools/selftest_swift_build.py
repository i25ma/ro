#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Swift 编译 + 测试判定器的**失败路径自检**。

## 它证明什么
------------
守卫自己全绿**不等于**它真的会红。一条从没被触发过的检查，和一条根本没有的
检查，在结果上长得一模一样 —— 所以「守卫写完了」这句话本身没有证据价值。

这个自检造四个**极小的假 SwiftPM 包**，逐个要求判定器给出**正确的判定**
**并且点名正确的理由**：

  A. 正常包（1 个通过的测试）      → 必须**绿**（基线；不绿的话后面全都不可信）
  B. 源文件有语法错误              → 必须**红**并点名「编译失败」
  C. 测试 target 里**一个测试都没有** → 必须**红**并点名「**空转**」
  D. 测试断言失败                  → 必须**红**并点名「测试未通过」

C 是**最要紧**的一条：`swift test` 退出码 0 **不等于**它跑了测试。
一个「0 个测试也算通过」的判定器，等于没有判定器。

再加三条 **CI 接线**用例（E/F/G）—— 判定器会断言 `ci.yml` 里**恰好一处**
调用这道门禁：

  E. 接线在            → 必须**绿**
  F. 接线被删（只剩注释里提到） → 必须**红**并点名「没接进流水线」
  G. 接线接了两处      → 必须**红**并点名「恰好一处」

F 与 G 各堵一个具体的退化：**注释里提到脚本名不等于接线还在**；
**接两处**里可能有一处没接在 swift 作业上。

## 为什么用「同一个包 + 改源文件」而不是造四个包
----------------------------------------------
SwiftPM 的构建缓存按文件内容判失效 → 改源文件即可复用大部分缓存 →
四个用例总共只付一次「冷启动」的代价。
（每个用例都造新包的话，缓存全部失效，自检会慢到没人愿意在每次门禁里跑。）

用法：python tools/selftest_swift_build.py [仓库根]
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
CHECKER_REL = os.path.join("tools", "check_swift_build.py")

PACKAGE_SWIFT = """// swift-tools-version:5.7
import PackageDescription

let package = Package(
    name: "Probe",
    targets: [
        .target(name: "Probe"),
        .testTarget(name: "ProbeTests", dependencies: ["Probe"]),
    ]
)
"""

SRC_OK = """public func answer() -> Int { 42 }
"""

SRC_BROKEN = """public func answer() -> Int { 42
// 少一个右括号 —— 故意造一个语法错误
"""

TESTS_PASS = """import XCTest
@testable import Probe

final class ProbeTests: XCTestCase {
    func testAnswer() {
        XCTAssertEqual(answer(), 42)
    }
}
"""

TESTS_EMPTY = """import XCTest
@testable import Probe

// 一个**没有任何测试方法**的测试类 —— `swift test` 会「成功」，但一个测试都没跑。
final class ProbeTests: XCTestCase {
}
"""

TESTS_FAILING = """import XCTest
@testable import Probe

final class ProbeTests: XCTestCase {
    func testAnswer() {
        XCTAssertEqual(answer(), 43)
    }
}
"""

CASES = [
    {
        "id": "S1",
        "name": "正常包（1 个通过的测试）→ 必须绿（基线）",
        "src": SRC_OK,
        "tests": TESTS_PASS,
        "rc": 0,
        "must": ["[PASS]"],
        "must_not": ["[FAIL]"],
    },
    {
        "id": "S2",
        "name": "源文件有语法错误 → 必须红并点名「编译失败」",
        "src": SRC_BROKEN,
        "tests": TESTS_PASS,
        "rc": 1,
        "must": ["[FAIL]", "编译失败"],
        "must_not": [],
    },
    {
        "id": "S3",
        "name": "测试 target 里一个测试都没有 → 必须红并点名「空转」"
                "（`swift test` 退出码 0 不等于它跑了测试）",
        "src": SRC_OK,
        "tests": TESTS_EMPTY,
        "rc": 1,
        "must": ["[FAIL]", "空转"],
        "must_not": [],
    },
    {
        "id": "S4",
        "name": "测试断言失败 → 必须红并点名「测试未通过」",
        "src": SRC_OK,
        "tests": TESTS_FAILING,
        "rc": 1,
        "must": ["[FAIL]", "未通过"],
        "must_not": [],
    },
]

# ---- CI 接线的三条用例（**不需要 Swift 工具链**）----------------------------
#
# 这三条判的是判定器自己的一条断言：
# 「`ci.yml` 里恰好一处调用了这道门禁」。接线断了不会有人注意到，
# 所以它必须是一条**机械断言** + **可自检**的断言。

CI_YML_WIRED = """jobs:
  swift:
    steps:
      - name: Swift 整包编译 + 全量测试
        run: bash scripts/check-swift-build.sh
"""

CI_YML_COMMENT_ONLY = """jobs:
  swift:
    steps:
      # 这一步原本跑的是 scripts/check-swift-build.sh，后来被删掉了
      - name: Swift 整包编译 + 全量测试
        run: echo "这一层没有接进流水线"
"""

CI_YML_TWICE = """jobs:
  swift:
    steps:
      - run: bash scripts/check-swift-build.sh
  other:
    steps:
      - run: bash scripts/check-swift-build.sh
"""

WIRING_CASES = [
    {
        "id": "S5",
        "name": "CI 接线在 → 必须绿",
        "yml": CI_YML_WIRED,
        "rc": 0,
        "must": ["[PASS]"],
        "must_not": ["[FAIL]"],
    },
    {
        "id": "S6",
        "name": "CI 接线被删（只剩注释里提到）→ 必须红并点名「没接进流水线」",
        "yml": CI_YML_COMMENT_ONLY,
        "rc": 1,
        "must": ["[FAIL]", "没接进流水线"],
        "must_not": ["[PASS]"],
    },
    {
        "id": "S7",
        "name": "CI 接线接了两处 → 必须红并点名「恰好一处」",
        "yml": CI_YML_TWICE,
        "rc": 1,
        "must": ["[FAIL]", "恰好一处"],
        "must_not": [],
    },
]


def write(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with io.open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def load_checker(root: str):
    """把判定器当模块导入 —— 只为复用它的 `find_swift`。

    ⚠️ **不要在这里另写一份探测逻辑**：两份探测迟早会漂，
    然后「自检说本机有 Swift、真正跑的时候没有」这类失败会长得跟真缺陷一模一样。
    """
    import importlib.util

    path = os.path.join(root, CHECKER_REL)
    spec = importlib.util.spec_from_file_location("ro_check_swift_build", path)
    if spec is None or spec.loader is None:
        raise ImportError("无法加载判定器：%s" % path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def build_package(root: str, src: str, tests: str) -> str:
    write(os.path.join(root, "Package.swift"), PACKAGE_SWIFT)
    write(os.path.join(root, "Sources", "Probe", "Probe.swift"), src)
    write(os.path.join(root, "Tests", "ProbeTests", "ProbeTests.swift"), tests)
    return root


def run_checker(pkg: str, timeout: int = 900) -> tuple[int, str]:
    # ⚠️ 子进程也强制 UTF-8 —— 否则它的 stdout 走本地代码页（GBK），
    #    父进程按 UTF-8 解码 → **乱码** → 断言「输出里点了名某个理由」假失败。
    #    （判定器自己已经强制过了，这里是第二道保险。）
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    proc = subprocess.run(
        [sys.executable, "-X", "utf8", os.path.join(REPO_ROOT, CHECKER_REL),
         "--package", pkg],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=timeout, env=env,
    )
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def run_wiring_check(repo_root: str, timeout: int = 120) -> tuple[int, str]:
    """只跑判定器的「CI 接线」那一段断言（不需要 Swift 工具链）。"""
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    proc = subprocess.run(
        [sys.executable, "-X", "utf8", os.path.join(REPO_ROOT, CHECKER_REL),
         "--repo-root", repo_root, "--ci-wiring-only"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=timeout, env=env,
    )
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def judge(case: dict, rc: int, out: str) -> list[str]:
    """按用例的期望核对判定结果 —— **退出码 + 点名理由**都要对。"""
    problems = []
    if rc != case["rc"]:
        problems.append("退出码是 %d，期望 %d" % (rc, case["rc"]))
    for frag in case["must"]:
        if frag not in out:
            problems.append("输出里找不到 %r" % frag)
    for frag in case["must_not"]:
        if frag in out:
            problems.append("输出里不该出现 %r，但它出现了" % frag)
    return problems


def main(argv: list[str]) -> int:
    root = os.path.abspath(argv[0]) if argv else REPO_ROOT
    checker = os.path.join(root, CHECKER_REL)
    if not os.path.isfile(checker):
        print("[FAIL] 找不到判定器：%s" % CHECKER_REL)
        return 1

    passed = 0
    failed = 0
    skipped = 0

    # ---- 1. CI 接线三条用例（**不需要 Swift 工具链**）------------------------
    # 放在最前面：它们是纯文本判定，没有 Swift 也能跑 →
    # 「本机没装 Swift」不该让这一段整段消失。
    tmp_wiring = tempfile.mkdtemp(prefix="ro-swift-wiring-selftest-")
    try:
        for case in WIRING_CASES:
            ci_yml = os.path.join(tmp_wiring, ".github", "workflows", "ci.yml")
            write(ci_yml, case["yml"])
            rc, out = run_wiring_check(tmp_wiring)
            problems = judge(case, rc, out)
            if problems:
                failed += 1
                print("[FAIL] %s %s —— %s" % (case["id"], case["name"], "；".join(problems)))
                for line in out.splitlines():
                    print("       " + line)
            else:
                passed += 1
                print("[PASS] %s %s" % (case["id"], case["name"]))
    finally:
        shutil.rmtree(tmp_wiring, ignore_errors=True)

    # ---- 2. 本机有没有 Swift 工具链 -----------------------------------------
    # ⚠️ **探测逻辑只有一份** —— 直接复用判定器的 `find_swift`。
    #    另写一份 → 两份迟早漂 → 「自检说有、真跑没有」这类失败长得跟真缺陷一样。
    #
    # ⚠️ 曾经的 bug：这里拿**仓库根**当包目录去探测，而仓库根没有 Package.swift
    #    → 判定器先判「找不到包」返回 1 → **永远进不了 SKIP 分支**
    #    → 本机没装 Swift 时自检报 FAIL（而不是环境限制的 SKIP）。
    try:
        checker_mod = load_checker(root)
        swift = checker_mod.find_swift(None)
    except Exception as exc:  # noqa: BLE001 —— 探测失败也要点名，不能静默
        print("[FAIL] 无法加载判定器模块：%s" % exc)
        return 1

    if not swift:
        skipped = len(CASES)
        print("[SKIP] 本机没有 Swift 工具链 → 四条编译路径用例（S1–S4）无法在本机验证")
        print("       · 设 RO_SWIFT=<swift 路径> 可以显式指定")
        print("       · 这一层由 CI 的 swift 作业闭合")
    else:
        print("[INFO] Swift 工具链：%s" % swift)
        tmp = tempfile.mkdtemp(prefix="ro-swift-build-selftest-")
        pkg = os.path.join(tmp, "Probe")
        try:
            for case in CASES:
                build_package(pkg, case["src"], case["tests"])
                rc, out = run_checker(pkg)
                problems = judge(case, rc, out)
                if problems:
                    failed += 1
                    print("[FAIL] %s %s —— %s" % (case["id"], case["name"], "；".join(problems)))
                    print("       输出：")
                    for line in out.splitlines():
                        print("         " + line)
                else:
                    passed += 1
                    print("[PASS] %s %s" % (case["id"], case["name"]))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    print("")
    print("总计: %d 项 · 通过 %d · 跳过 %d · 失败 %d"
          % (passed + failed + skipped, passed, skipped, failed))
    if failed:
        print("[FAIL] Swift 判定器自检未通过 —— 判定器的「全绿」不可信")
        return 1
    print("[PASS] Swift 判定器自检通过（每条路径都验证过，且不误报）")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
