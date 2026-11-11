#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""客户接入文档对账检查器的**失败路径自检**（变异验证）。

## 它证明什么
------------
守卫自己全绿**不等于**它真的会红。一条从没被触发过的检查，和一条根本没有的检查，
在结果上长得一模一样 —— 所以「守卫写完了」这句话本身没有证据价值。

这个自检把**真仓里的文档**拷进临时树，逐个注入 2026-11-06 真跑实测**当场抓到过**
的那几类缺陷，要求检查器**报红**、**点名正确的理由**，并且**只红一条**。

## 为什么每条用例都要求「恰好一条 [FAIL]」
------------------------------------------
一条缺陷同时红两三条检查，看起来更「严格」，实际上是**判据不可用**：
读输出的人分不清哪一条才是真正的原因，久了就会把断言调宽到全绿。

所以每条负向用例都断言 **失败条数 == 1**，并点名那一条的理由。

## 用法
----
    python tools/selftest_onboarding_docs.py [仓库根]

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
CHECKER_REL = os.path.join("tools", "check_onboarding_docs.py")

# 被检查的文档（相对仓库根）—— 必须与检查器里的清单一致。
# ⚠️ **漏一个 → 检查器在临时树里报「找不到被检查的文档」→ 基线红**
#    → 整套变异验证失去意义（而「基线红」很容易被误读成「变异没抓住」）。
DOCS = [
    "docs/onboarding/quickstart-5min.md",
    "docs/onboarding/unity.md",
    "docs/onboarding/README.md",
    "docs/client-profiles.md",
    "core/bindings/unity/README.md",
    "core/bindings/unity/Plugins/README.md",
]


# ---------------------------------------------------------------------------
# 文件读写
# ---------------------------------------------------------------------------


def read(path: str) -> str:
    with io.open(path, "r", encoding="utf-8", newline="") as fh:
        return fh.read()


def write(path: str, text: str) -> None:
    parent = os.path.dirname(path)
    if parent and not os.path.isdir(parent):
        os.makedirs(parent)
    with io.open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def replace_once(root: str, rel: str, old: str, new: str) -> None:
    """在临时树里把一处锚点换掉，并 **回读校验**。

    ⚠️ **回读才是证据**：一个只数命中的替换脚本可能什么都没改
    （局部名重绑定那种坑），而计数照样自增。
    """
    path = os.path.join(root, rel)
    text = read(path)
    count = text.count(old)
    if count != 1:
        raise AssertionError("%s：锚点 %r 命中 %d 次（期望恰好 1 次）" % (rel, old, count))
    write(path, text.replace(old, new, 1))

    after = read(path)
    if new not in after:
        raise AssertionError("%s：替换后回读不到新内容 %r" % (rel, new))
    if old in after:
        raise AssertionError("%s：替换后回读还能看到旧内容 %r" % (rel, old))


# ---------------------------------------------------------------------------
# 变异
# ---------------------------------------------------------------------------


def mut_cli_positional(root: str) -> None:
    """把 `bypass-scan --path X` 改回 **位置参数**（2026-11-06 实测抓到的那一类）。"""
    replace_once(root, "docs/onboarding/quickstart-5min.md",
                 "ro-cli bypass-scan --path path/to/your/project\n# 期望：0 findings",
                 "ro-cli bypass-scan path/to/your/project\n# 期望：0 findings")


def mut_cli_unknown_flag(root: str) -> None:
    """把 `--out` 写成一个不存在的 flag。"""
    replace_once(root, "docs/onboarding/quickstart-5min.md",
                 "ro-cli build orchestrator.yaml --out app/src/main/assets/plan.bin",
                 "ro-cli build orchestrator.yaml --outt app/src/main/assets/plan.bin")


def mut_cli_unknown_subcommand(root: str) -> None:
    """把子命令名写错。"""
    replace_once(root, "docs/onboarding/README.md",
                 "| 1 | 配置合法 | `ro-cli validate orchestrator.yaml` | ❌ |",
                 "| 1 | 配置合法 | `ro-cli validat orchestrator.yaml` | ❌ |")


def mut_spm_unknown_product(root: str) -> None:
    """把 product 名写回 v1 门面时代的 `ROOrchestrator`（2026-11-06 实测抓到的那一类）。"""
    replace_once(root, "docs/onboarding/quickstart-5min.md",
                 '.product(name: "RoCoreKit", package: "swift"),',
                 '.product(name: "ROOrchestrator", package: "swift"),')


def mut_spm_wrong_package_label(root: str) -> None:
    """把本地路径依赖的 `package:` 标签写成包名（实测会报 unknown package）。"""
    replace_once(root, "docs/onboarding/quickstart-5min.md",
                 '.product(name: "RoCoreHost", package: "swift"),',
                 '.product(name: "RoCoreHost", package: "RuntimeOrchestrator"),')


def mut_gradle_fake_coordinate(root: str) -> None:
    """把坐标写回没发布过的 `com.ro:ro-core-android:1.0.0`（2026-11-06 实测抓到的那一类）。"""
    replace_once(root, "docs/onboarding/quickstart-5min.md",
                 "`com.ro.core:ro-core:0.1.1`",
                 "`com.ro:ro-core-android:1.0.0`")


def mut_repo_wrong_owner(root: str) -> None:
    """把仓库地址指向别的仓库。"""
    replace_once(root, "docs/onboarding/unity.md",
                 '"com.ro.unity": "https://github.com/i25ma/ro.git?path=core/bindings/unity"',
                 '"com.ro.unity": "https://github.com/someone/else.git?path=core/bindings/unity"')


def mut_repo_placeholder(root: str) -> None:
    """把仓库地址写回没替换的占位符（2026-11-06 实测抓到的那一类）。"""
    replace_once(root, "docs/onboarding/unity.md",
                 '"com.ro.unity": "https://github.com/i25ma/ro.git?path=core/bindings/unity"',
                 '"com.ro.unity": "https://github.com/<org>/ro.git?path=core/bindings/unity"')


def mut_cs_unknown_symbol(root: str) -> None:
    """凭空发明一个 C# 符号。"""
    replace_once(root, "docs/onboarding/unity.md",
                 "RoUnityRuntime.RegisterAdapter(new AppsFlyerAdapter());",
                 "RoUnityRuntimeX.RegisterAdapter(new AppsFlyerAdapter());")


def mut_broken_link(root: str) -> None:
    """把一条相对链接指向不存在的文件。"""
    replace_once(root, "docs/onboarding/quickstart-5min.md",
                 "[`spec/orchestrator.schema.json`](../../spec/orchestrator.schema.json)",
                 "[`spec/orchestrator.schema.json`](../../spec/orchestrator-schema.json)")


def mut_drop_all_products(root: str) -> None:
    """把文档里所有 `.product(…)` 删掉 —— 检查对象消失时必须**判红**（空集合必须判红）。"""
    replace_once(root, "docs/onboarding/quickstart-5min.md",
                 '>            .product(name: "RoCoreKit", package: "swift"),\n'
                 '>            .product(name: "RoCoreHost", package: "swift"),\n',
                 "")


def mut_ios_artifact_never_ran(root: str) -> None:
    """把 iOS 发布件的状态写回「那个作业一次都没跑过」。

    ⚠️ 这句话**曾经真的在 4 份文档里**（2026-11-12 修掉）——
    而它是假的：发布史记着 2026-10-31 那批真跑，那条作业在真 macOS runner 上跑过，
    只是**从未产出产物**。
    """
    replace_once(root, "core/bindings/unity/Plugins/README.md",
                 "> **跑过、但一次都没产出**（2026-10-31 那批真跑全红；修好之后尚未在真 macOS runner 上验证过）。",
                 "> **一次都没跑过**。")


# ---------------------------------------------------------------------------
# 用例
# ---------------------------------------------------------------------------


def build_cases():
    return [
    {
        "id": "M1",
        "name": "原样（基线）→ 必须绿",
        "mutate": None,
        "rc": 0,
        "must": ["[PASS]"],
        "must_not": ["[FAIL]"],
        "fail_lines": 0,
    },
    {
        "id": "M2",
        "name": "`bypass-scan` 写成位置参数 → 必须红并点名「不接受位置参数」",
        "mutate": mut_cli_positional,
        "rc": 1,
        "must": ["[FAIL]", "不接受位置参数", "bypass-scan"],
        "must_not": [],
        "fail_lines": 1,
    },
    {
        "id": "M3",
        "name": "`--out` 写错成 `--outt` → 必须红并点名「flag 不存在」",
        "mutate": mut_cli_unknown_flag,
        "rc": 1,
        "must": ["[FAIL]", "flag `--outt` 不存在"],
        "must_not": [],
        "fail_lines": 1,
    },
    {
        "id": "M4",
        "name": "子命令名写错 → 必须红并点名「未知子命令」",
        "mutate": mut_cli_unknown_subcommand,
        "rc": 1,
        "must": ["[FAIL]", "未知子命令 `validat`"],
        "must_not": [],
        "fail_lines": 1,
    },
    {
        "id": "M5",
        "name": "SPM product 名写错 → 必须红并点名「product 不存在」",
        "mutate": mut_spm_unknown_product,
        "rc": 1,
        "must": ["[FAIL]", "SPM product `ROOrchestrator` 不存在"],
        "must_not": [],
        "fail_lines": 1,
    },
    {
        "id": "M6",
        "name": "`package:` 标签写成包名 → 必须红并点名「package 标签不对」",
        "mutate": mut_spm_wrong_package_label,
        "rc": 1,
        "must": ["[FAIL]", "package 标签 `RuntimeOrchestrator` 不对"],
        "must_not": [],
        "fail_lines": 1,
    },
    {
        "id": "M7",
        "name": "Gradle 坐标写成没发布过的 → 必须红并点名「坐标在仓里不存在」",
        "mutate": mut_gradle_fake_coordinate,
        "rc": 1,
        "must": ["[FAIL]", "Gradle 坐标 `com.ro:ro-core-android:1.0.0` 在仓里不存在"],
        "must_not": [],
        "fail_lines": 1,
    },
    {
        "id": "M8",
        "name": "仓库地址指向别的仓库 → 必须红并点名「仓库地址不对」",
        "mutate": mut_repo_wrong_owner,
        "rc": 1,
        "must": ["[FAIL]", "仓库地址 `someone/else` 不对"],
        "must_not": [],
        "fail_lines": 1,
    },
    {
        "id": "M9",
        "name": "凭空发明 C# 符号 → 必须红并点名「在实现里不存在」",
        "mutate": mut_cs_unknown_symbol,
        "rc": 1,
        "must": ["[FAIL]", "符号 `RoUnityRuntimeX` 在实现里不存在"],
        "must_not": [],
        "fail_lines": 1,
    },
    {
        "id": "M10",
        "name": "相对链接指向不存在的文件 → 必须红并点名「指向不存在的路径」",
        "mutate": mut_broken_link,
        "rc": 1,
        "must": ["[FAIL]", "指向不存在的路径"],
        "must_not": [],
        "fail_lines": 1,
    },
    {
        "id": "M11",
        "name": "URL 里留占位符 → 必须红并点名「占位符」",
        "mutate": mut_repo_placeholder,
        "rc": 1,
        "must": ["[FAIL]", "占位符"],
        # 只排除「仓库地址不对」那一条 —— 不能笼统地排除「仓库地址」，
        # 因为 PASS 行里也有这三个字。
        "must_not": ["仓库地址 `"],
        "fail_lines": 1,
    },
    {
        "id": "M12",
        "name": "文档里一个 .product(…) 都没有 → 必须红（空集合必须判红）",
        "mutate": mut_drop_all_products,
        "rc": 1,
        "must": ["[FAIL]", "空集合必须判红"],
        "must_not": [],
        "fail_lines": 1,
    },
    {
        "id": "M13",
        "name": "把 iOS 发布件写回「那个作业一次都没跑过」→ 必须红并点名「与发布史矛盾」",
        "mutate": mut_ios_artifact_never_ran,
        "rc": 1,
        "must": ["[FAIL]", "与发布史矛盾", "一次都没跑过"],
        "must_not": [],
        "fail_lines": 1,
    },
    ]


# ---------------------------------------------------------------------------
# 执行
# ---------------------------------------------------------------------------


def build_tree(root: str, source_root: str) -> None:
    """把被检查的文档 **原样** 拷进临时树（保持相对路径）。

    ⚠️ **实现真源不拷**：检查器用 `--root` 指向真仓读实现，
    只把**文档**换成临时树 —— 这正是「文档漂移了」的真实场景。
    """
    for rel in DOCS:
        src = os.path.join(source_root, rel)
        if not os.path.isfile(src):
            raise AssertionError("仓库里缺少被检查的文档：%s" % rel)
        dst = os.path.join(root, rel)
        parent = os.path.dirname(dst)
        if not os.path.isdir(parent):
            os.makedirs(parent)
        shutil.copyfile(src, dst)


def run_checker(source_root: str, docs_root: str, timeout: int = 180):
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    checker = os.path.join(source_root, CHECKER_REL)
    proc = subprocess.run(
        [sys.executable, "-X", "utf8", checker,
         "--root", source_root, "--docs-root", docs_root],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=timeout, env=env,
    )
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def main(argv: list) -> int:
    source_root = os.path.abspath(argv[0]) if argv else REPO_ROOT
    checker = os.path.join(source_root, CHECKER_REL)
    if not os.path.isfile(checker):
        print("[FAIL] 找不到检查器：%s" % CHECKER_REL)
        return 1

    passed = 0
    failed = 0
    for case in build_cases():
        tmp = tempfile.mkdtemp(prefix="ro-onboarding-selftest-")
        try:
            try:
                build_tree(tmp, source_root)
                if case["mutate"] is not None:
                    case["mutate"](tmp)
            except (AssertionError, OSError) as exc:
                failed += 1
                print("[FAIL] %s %s —— 变异注入失败：%s"
                      % (case["id"], case["name"], exc))
                continue

            rc, out = run_checker(source_root, tmp)

            problems = []
            if rc != case["rc"]:
                problems.append("退出码是 %d，期望 %d" % (rc, case["rc"]))
            for fragment in case["must"]:
                if fragment not in out:
                    problems.append("输出里找不到 %r" % fragment)
            for fragment in case["must_not"]:
                if fragment in out:
                    problems.append("输出里不该出现 %r，但它出现了" % fragment)
            fail_lines = len([line for line in out.splitlines()
                              if line.startswith("[FAIL]")])
            if fail_lines != case["fail_lines"]:
                problems.append("失败条数是 %d，期望 %d（一条缺陷只该红一次）"
                                % (fail_lines, case["fail_lines"]))

            if problems:
                failed += 1
                print("[FAIL] %s %s —— %s" % (case["id"], case["name"], "；".join(problems)))
                for line in out.splitlines()[:16]:
                    print("       " + line)
            else:
                passed += 1
                print("[PASS] %s %s" % (case["id"], case["name"]))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    print("")
    print("总计: %d 项 · 通过 %d · 失败 %d" % (passed + failed, passed, failed))
    if failed:
        print("[FAIL] 文档对账检查器自检未通过 —— 检查器的「全绿」不可信")
        return 1
    print("[PASS] 文档对账检查器自检通过（每条路径都验证过，且不误报）")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
