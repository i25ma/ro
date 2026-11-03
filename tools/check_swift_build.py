#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Swift 包「编译 + 全量测试」的判定器。

为什么要有它
------------
本仓的本地门禁**只跑选中的几个 Swift 测试**（`check-golden.sh` 的 golden runner
+ `check-event-id.sh` 的 `EventIdVectorTests`）—— 其余 ~170 个测试**只有 CI 会跑**。
→ 一处 Swift 回归在本地**看不见**，要等到推送之后、由 CI 报出来。

而每一次推送都会触发流水线 → **CI 额度**。把全量 Swift 测试搬到本地，
就是在**烧额度之前**把它拦住。

⚠️ **最要紧的一条：断言「真的跑了测试」。**
`swift test` 的退出码 0 **不等于**它跑了测试。本仓用的是 **XCTest**，
而输出末尾是 **swift-testing** 框架的行：

    √ Test run with 0 tests in 0 suites passed after 0.001 seconds.

（那是 swift-testing 那一套找不到用例 —— **不是** XCTest 的总数。）
只看最后一行、或只看退出码，就会得出「0 个测试也通过」的空转结论。

→ 所以这里**必须**从输出里把**真正跑了多少个测试**算出来，
   并且 **> 0** 才算通过（`0 个测试` 与 `0 个失败` 是两件事）。

两条独立的算法交叉对账
----------------------
  · `xctest_total`   —— XCTest 聚合行（每个 test target 一份 'All tests' 的 Executed）
  · `case_total`     —— 直接数 `Test Case '…' passed|failed` 行
两者必须**相等**（不一致 → 解析逻辑坏了 → 报红），且**都 > 0**。

输出契约
--------
  打印 [PASS] / [FAIL] / [SKIP] 行；
  退出码 0 = 通过，1 = 失败，3 = 跳过（本机没有 Swift 工具链 = 环境限制）。
"""

from __future__ import annotations

import argparse
import io
import os
import re
import shutil
import subprocess
import sys

# ⚠️ **必须强制 UTF-8** —— Windows 控制台默认走本地代码页（GBK）。
#    本工具的输出要被**父进程**读（门禁壳脚本 grep 它、自检断言它），
#    走 GBK 就意味着父进程按 UTF-8 解码时拿到**乱码** →
#    断言「输出里点了名某个理由」会**假失败**，而失败原因长得跟真缺陷一模一样。
#    （本机真踩过：三个负向用例的判定**全对**，却因为乱码被判「找不到理由」。）
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):  # pragma: no cover
        pass

# XCTest 聚合：`Test Suite 'All tests' passed at <ts>` 之后紧跟的那一行
# `Executed N tests, with M failures (…)` 才是**这个 target** 的总数。
ALL_TESTS_RE = re.compile(r"^Test Suite 'All tests' (passed|failed) at ", re.M)
EXECUTED_RE = re.compile(r"Executed (\d+) tests?, with (\d+) failures?")
# 单个用例的结果行（每个测试**一条**）
CASE_RE = re.compile(r"^Test Case '.+' (passed|failed) ", re.M)
# swift-testing 框架的汇总
SWIFT_TESTING_RE = re.compile(r"Test run with (\d+) tests? in (\d+) suites?")
# swift-testing 的失败行
SWIFT_TESTING_FAIL_RE = re.compile(r"Test run with \d+ tests? in \d+ suites? failed")

DEFAULT_TIMEOUT = 900


def find_swift(explicit: str | None = None) -> str | None:
    """找 swift 可执行文件。

    优先序：`--swift` > `RO_SWIFT` 环境变量 > PATH > Windows 常见安装位置。
    ⚠️ 找**不到**是**环境限制**（SKIP），不是缺陷 —— 门禁必须**点名**，
       不能静默跳过（静默跳过 = 没有门禁）。
    """
    if explicit:
        return explicit if os.path.isfile(explicit) else None
    env = os.environ.get("RO_SWIFT", "").strip()
    if env and os.path.isfile(env):
        return env
    found = shutil.which("swift")
    if found:
        return found
    bases = [
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Swift", "Toolchains"),
        r"C:\Program Files\Swift\Toolchains",
        "/usr/share/swift",
    ]
    for base in bases:
        if not base or not os.path.isdir(base):
            continue
        for d in sorted(os.listdir(base), reverse=True):
            for rel in (("usr", "bin", "swift"), ("usr", "bin", "swift.exe"),
                        ("bin", "swift")):
                p = os.path.join(base, d, *rel)
                if os.path.isfile(p):
                    return p
    return None


def run(cmd: list[str], cwd: str, timeout: int) -> tuple[int, str]:
    """跑一条命令，**带超时**。

    ⚠️ 超时必须处理：`swift build` 在**陈旧的模块缓存锁**上会**无限挂起**
    （`.build/out/ModuleCache.noindex/*.swiftmodule.lock`）——
    不设超时的话，一颗坏锁就能把整条门禁挂死。
    """
    try:
        proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired:
        return 124, "（超时 %d 秒）\n" % timeout
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def parse_counts(output: str) -> dict:
    """从 `swift test` 的输出里算出「真的跑了多少个测试 / 失败多少个」。"""
    # --- XCTest：每个 test target 一份 'All tests' 聚合 ---
    xctest_total = 0
    xctest_failures = 0
    xctest_targets = 0
    for m in ALL_TESTS_RE.finditer(output):
        tail = output[m.end():]
        em = EXECUTED_RE.search(tail)
        if not em:
            continue
        xctest_targets += 1
        xctest_total += int(em.group(1))
        xctest_failures += int(em.group(2))

    # --- XCTest：直接数用例行（独立算法，用来交叉对账）---
    cases = CASE_RE.findall(output)
    case_total = len(cases)
    case_failures = sum(1 for c in cases if c == "failed")

    # --- swift-testing 框架（本仓没有用例，但别的包可能有）---
    st_total = 0
    for m in SWIFT_TESTING_RE.finditer(output):
        st_total += int(m.group(1))
    st_failures = len(SWIFT_TESTING_FAIL_RE.findall(output))

    return {
        "xctest_total": xctest_total,
        "xctest_failures": xctest_failures,
        "xctest_targets": xctest_targets,
        "case_total": case_total,
        "case_failures": case_failures,
        "swift_testing_total": st_total,
        "swift_testing_failures": st_failures,
    }


# ---- CI 接线 --------------------------------------------------------------
# 这道门禁的价值有两半：① 本地跑全量（省 CI 额度）；② CI 也跑**同样的**断言。
# 后一半靠的是 `ci.yml` 里那一行接线 —— 而**接线被删掉时没有任何人会注意到**：
# 门禁照样全绿，只是从此不再有 CI 侧的对应。
# → 所以「接线还在」也必须是一条**机械断言**，而不是一句约定。
WIRING_SCRIPT = "scripts/check-swift-build.sh"


def check_ci_wiring(repo_root: str) -> tuple[bool, str]:
    """断言 CI 真的接上了这道门禁。

    判定：**恰好一条**非注释行里出现 `scripts/check-swift-build.sh`。

    两条规则各有代价：
    · **注释行不算** —— 解释性注释里提到脚本名是常态，把注释算进去 = 接线
      被删掉之后门禁仍然绿。
    · **必须恰好一条** —— 「有 X」分不清「一个」和「两个」；接两处意味着
      有一处可能没接在 swift 作业上。
    """
    ci_yml = os.path.join(repo_root, ".github", "workflows", "ci.yml")
    if not os.path.isfile(ci_yml):
        return False, "找不到 CI 工作流：%s" % ci_yml
    hits: list[tuple[int, str]] = []
    with io.open(ci_yml, "r", encoding="utf-8", errors="replace") as fh:
        for lineno, line in enumerate(fh, 1):
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            if WIRING_SCRIPT in line:
                hits.append((lineno, stripped))
    if not hits:
        return False, ("CI 里没有调用 %s —— 这道门禁没接进流水线，"
                       "「CI 也跑同样的断言」这一半就没了" % WIRING_SCRIPT)
    if len(hits) > 1:
        return False, ("CI 里调用 %s 的地方有 %d 处（行 %s）—— 应当**恰好一处**，"
                       "多处意味着有一处可能没接在 swift 作业上"
                       % (WIRING_SCRIPT, len(hits),
                          ", ".join(str(n) for n, _ in hits)))
    return True, "CI 已接上 %s（第 %d 行）" % (WIRING_SCRIPT, hits[0][0])


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="Swift 包编译 + 全量测试判定器")
    ap.add_argument("--package", default=None, help="SwiftPM 包目录")
    ap.add_argument("--swift", default=None, help="swift 可执行文件路径")
    ap.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT,
                    help="每条命令的超时秒数")
    ap.add_argument("--expect-min-tests", type=int, default=1,
                    help="至少要跑多少个测试才算通过（默认 1）")
    ap.add_argument("--repo-root", default=None,
                    help="仓库根目录（给了就额外断言 CI 接线）")
    ap.add_argument("--ci-wiring-only", action="store_true",
                    help="只做 CI 接线断言（自检用；不需要 Swift 工具链）")
    args = ap.parse_args(argv)

    # ---- ⓪ CI 接线（放最前面：坏接线要**快速**失败，别白烧编译时间）--------
    if args.ci_wiring_only:
        if not args.repo_root:
            print("[FAIL] --ci-wiring-only 必须配 --repo-root", file=sys.stderr)
            return 1
        ok, msg = check_ci_wiring(args.repo_root)
        if ok:
            print("[PASS] %s" % msg)
            return 0
        print("[FAIL] %s" % msg, file=sys.stderr)
        return 1

    pkg = os.path.abspath(args.package) if args.package else ""
    if not args.package:
        print("[FAIL] 缺少 --package（要判定的 SwiftPM 包目录）", file=sys.stderr)
        return 1
    if not os.path.isfile(os.path.join(pkg, "Package.swift")):
        print("[FAIL] 找不到 SwiftPM 包：%s" % os.path.join(pkg, "Package.swift"),
              file=sys.stderr)
        return 1

    if args.repo_root:
        ok, msg = check_ci_wiring(args.repo_root)
        if not ok:
            print("[FAIL] %s" % msg, file=sys.stderr)
            return 1
        print("[PASS] %s" % msg)

    swift = find_swift(args.swift)
    if not swift:
        print("[SKIP] 本机没有 Swift 工具链（PATH 上没有 `swift`，常见安装位置也没有）"
              " → 这一层无法在本机验证")
        print("       · 设 RO_SWIFT=<swift 路径> 可以显式指定")
        print("       · 这一层由 CI 的 swift 作业闭合")
        return 3

    print("[INFO] Swift 工具链：%s" % swift)

    # ---- ① 编译（含测试目标）-------------------------------------------------
    print("")
    print("--- swift build --build-tests ---")
    rc, out = run([swift, "build", "--build-tests"], pkg, args.timeout)
    if rc != 0:
        print("[FAIL] Swift 包编译失败（退出码 %d）" % rc, file=sys.stderr)
        if rc == 124:
            print("       · **超时** —— 优先怀疑陈旧的模块缓存锁："
                  "删掉 `.build/out/ModuleCache.noindex/*.swiftmodule.lock` 再试",
                  file=sys.stderr)
        for line in out.splitlines()[-40:]:
            print("       " + line, file=sys.stderr)
        return 1
    print("[PASS] Swift 包编译通过")

    # ---- ② 全量测试 ----------------------------------------------------------
    print("")
    print("--- swift test ---")
    rc, out = run([swift, "test"], pkg, args.timeout)
    counts = parse_counts(out)
    total = counts["xctest_total"] + counts["swift_testing_total"]
    failures = (counts["xctest_failures"] + counts["case_failures"]
                + counts["swift_testing_failures"])

    if rc != 0:
        print("[FAIL] Swift 测试未通过（退出码 %d）" % rc, file=sys.stderr)
        if rc == 124:
            print("       · **超时** —— 优先怀疑陈旧的模块缓存锁："
                  "删掉 `.build/out/ModuleCache.noindex/*.swiftmodule.lock` 再试",
                  file=sys.stderr)
        for line in out.splitlines()[-40:]:
            print("       " + line, file=sys.stderr)
        return 1

    # ---- ③ 交叉对账：两条独立算法必须一致 -----------------------------------
    if counts["xctest_targets"] > 0 and counts["xctest_total"] != counts["case_total"]:
        print("[FAIL] 测试计数对不上：XCTest 聚合说 %d 个，逐条用例数却是 %d 个"
              " → 解析逻辑坏了（不是代码坏了）"
              % (counts["xctest_total"], counts["case_total"]), file=sys.stderr)
        return 1

    # ---- ④ **空转判定**：真的跑了测试吗？-------------------------------------
    if total < args.expect_min_tests:
        print("[FAIL] `swift test` 退出码 0，但只跑了 %d 个测试"
              "（期望 ≥ %d）→ **这是空转，不算通过**"
              % (total, args.expect_min_tests), file=sys.stderr)
        print("       · 本仓用 XCTest；输出末尾那行「Test run with 0 tests in 0 suites」"
              "是 **swift-testing** 框架的汇总（它没有用例），**不是** XCTest 的总数",
              file=sys.stderr)
        print("       · 真实数字要从 XCTest 的 `Executed N tests` 行取",
              file=sys.stderr)
        return 1

    if failures:
        print("[FAIL] 有 %d 个测试失败" % failures, file=sys.stderr)
        for line in out.splitlines()[-40:]:
            print("       " + line, file=sys.stderr)
        return 1

    print("[PASS] Swift 测试通过：%d 个 test target · %d 个测试 · 0 失败"
          % (counts["xctest_targets"], total))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
