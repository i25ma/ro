#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""RO 适配器层门禁的**变异自检**。

## 它证明什么
------------
守卫自己全绿**不等于**它真的会红。一条从没被触发过的检查，和一条根本没有的
检查，在结果上长得一模一样 —— 所以「守卫写完了」这句话本身没有证据价值。

这个自检造一份**真实仓库的副本**（不是玩具夹具），然后逐条注入缺陷，
要求判定器给出**正确的判定**并且**点名正确的理由**：

  基线  真实仓库 / 未变异的副本        → 必须**绿**（不绿的话后面全都不可信）

  接线类
  W1  ci.yml 里的接线被删（只剩注释）   → 必须**红**并点名「没接进流水线」
  W2  ci.yml 里的接线接了两处           → 必须**红**并点名「恰好一处」
  W3  run-all.sh 里的接线被删           → 必须**红**并点名「run-all.sh」

  结构类
  M1  settings.gradle.kts 少一个 include      → 必须**红**并点名「没有被 include」
  M2  磁盘上多出一个适配器模块目录             → 必须**红**并点名「没有被 include」
  M3  注册表 registeredAdapterIds 少一个编号   → 必须**红**并点名「registeredAdapterIds」
  M4  注册表的 when 多一个分支                  → 必须**红**并点名「when 分支」
  M5  conformance 被测清单少一个模块            → 必须**红**并点名「逃逸」
  M6  枚举表里删掉一个已实现的 artifact        → 必须**红**并点名「枚举表」
  M7  适配器模块不声明 mainClass                → 必须**红**并点名「mainClass」
  M8  gradle-version.txt 不见了                 → 必须**红**并点名「gradle-version.txt」
  M9  ci.yml 里写死了 Gradle 版本              → 必须**红**并点名「唯一真源」

  输出判定类（合成一份 gradle 输出，**不需要真的跑 gradle**）
  R1  正常输出                              → 必须**绿**（基线）
  R2  某个模块的用例数是 0                  → 必须**红**并点名「空转」
  R3  conformance 报告块缺失                → 必须**红**并点名「conformance 报告」
  R4  conformance 汇总里有失败项            → 必须**红**并点名「失败」
  R5  conformance 扫描有违例                → 必须**红**并点名「扫描违例」
  R6  某个模块的 roTest 被 SKIPPED          → 必须**红**并点名「SKIPPED」

## 为什么副本来自**真实仓库**
--------------------------
用玩具夹具的话，判定器可能只对夹具的形状成立、对真实仓库不成立 ——
而那种失败长得跟「门禁有缺陷」一模一样。
→ 副本由真实仓库拷出来：基线绿 = **判定器与真实仓库一致**。

用法：python tools/selftest_adapters_conformance.py [仓库根]
退出码：0 = 全部用例符合预期；1 = 有用例逃过或误报。
"""

from __future__ import annotations

import io
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

import check_adapters_conformance as checker  # noqa: E402

CHECKER_REL = os.path.join("tools", "check_adapters_conformance.py")

# 拷贝时要跳过的目录（Gradle 的构建产物）
IGNORE_DIRS = {"build", ".gradle", ".kotlin"}

# 要拷进副本的文件 / 目录
COPY_TREE = [
    os.path.join("adapters", "adapters"),
]
COPY_FILES = [
    os.path.join("adapters", "settings.gradle.kts"),
    os.path.join("adapters", "gradle-version.txt"),
    os.path.join("adapters", "conformance", "src", "main", "kotlin",
                 "com", "ro", "conformance", "ConformanceSuite.kt"),
    os.path.join("spec", "adapter-enum.json"),
    os.path.join(".github", "workflows", "ci.yml"),
    os.path.join("scripts", "run-all.sh"),
]

SYNTHETIC_CI_JOB = """
  adapters:
    name: adapters conformance
    runs-on: ubuntu-latest
    steps:
      - name: 适配器层门禁
        run: bash scripts/check-adapters-conformance.sh
"""

SYNTHETIC_RUN_ALL_LINE = 'run_one "check-adapters-conformance.sh" "适配器 conformance"\n'


# ---- 文件操作 -----------------------------------------------------------------
def write(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with io.open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def read(path: str) -> str:
    with io.open(path, "r", encoding="utf-8", errors="replace") as fh:
        return fh.read()


def copy_tree(src: str, dst: str) -> None:
    for base, dirs, files in os.walk(src):
        dirs[:] = [d for d in dirs if d not in IGNORE_DIRS]
        rel = os.path.relpath(base, src)
        target = dst if rel == "." else os.path.join(dst, rel)
        os.makedirs(target, exist_ok=True)
        for name in files:
            shutil.copy2(os.path.join(base, name), os.path.join(target, name))


def build_fixture(src_root: str, dst_root: str) -> None:
    """把真实仓库的**相关部分**拷成一份副本，并**装上确定的接线**。

    ⚠️ 接线是**装上去的**，不是从真实仓里继承的 —— 否则真实仓一改接线，
    夹具的基线就跟着变，自检就再也证明不了任何事。
    """
    for rel in COPY_TREE:
        src = os.path.join(src_root, rel)
        if os.path.isdir(src):
            copy_tree(src, os.path.join(dst_root, rel))
    for rel in COPY_FILES:
        src = os.path.join(src_root, rel)
        if os.path.isfile(src):
            dst = os.path.join(dst_root, rel)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(src, dst)

    # ci.yml：先去掉所有提到门禁脚本的行，再装上**恰好一处**接线
    ci_path = os.path.join(dst_root, ".github", "workflows", "ci.yml")
    if os.path.isfile(ci_path):
        kept = [ln for ln in read(ci_path).splitlines(keepends=True)
                if "check-adapters-conformance.sh" not in ln]
        text = "".join(kept).rstrip("\n") + "\n" + SYNTHETIC_CI_JOB
        write(ci_path, text)

    # run-all.sh：同样装上**恰好一处**接线
    ra_path = os.path.join(dst_root, "scripts", "run-all.sh")
    if os.path.isfile(ra_path):
        kept = [ln for ln in read(ra_path).splitlines(keepends=True)
                if "check-adapters-conformance.sh" not in ln]
        text = "".join(kept).rstrip("\n") + "\n" + SYNTHETIC_RUN_ALL_LINE
        write(ra_path, text)


# ---- 跑判定器 -----------------------------------------------------------------
def run_checker(root: str, mode: str, out_file: str | None = None) -> tuple[int, str]:
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    cmd = [sys.executable, "-X", "utf8", os.path.join(REPO_ROOT, CHECKER_REL),
           mode, "--root", root]
    if out_file:
        cmd += ["--file", out_file]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=300, env=env)
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


# ---- 合成 gradle 输出 ---------------------------------------------------------
def synth_gradle_output(lay: checker.Layout) -> str:
    """按夹具的结构**合成**一份 gradle 输出。

    ⚠️ 不用真跑 gradle：这一层要验的是「**判定器**能不能识别空转 / 失败 /
    缺失」，不是「gradle 能不能跑」。真跑那一层由门禁本身负责。
    """
    lines: list[str] = []
    # 没有 mainClass 的模块 → roTest 被 SKIPPED（与真实行为一致）
    for path in (":adapter-api", ":stubs", ":testkit", ":adapters:registry"):
        lines.append("> Task %s:roTest SKIPPED" % path)
    lines.append("")

    for path in lay.test_modules:
        lines.append("> Task %s:roTest" % path)
        lines.append("  [PASS] 用例 1")
        lines.append("  [PASS] 用例 2")
        lines.append("")
        lines.append("=== %s: 通过 2 / 失败 0 ===" % path.lstrip(":"))
        lines.append("")

    # conformance 的报告块
    lines.append("> Task :conformance:roTest")
    lines.append("  [PASS] 扫描器自检")
    lines.append("================ RO 适配器 conformance 报告 ================")
    lines.append("")
    lines.append("--- C1 ---")
    lines.append("  [PASS] 合成样本")
    lines.append("")
    lines.append("汇总：通过 60 / 失败 0 / 扫描违例 0")
    lines.append("=============================================================")
    lines.append("  [PASS] conformance 套件")
    lines.append("")
    lines.append("=== conformance suite: 通过 6 / 失败 0 ===")
    lines.append("")
    lines.append("> Task :roTestAll")
    lines.append("")
    lines.append("BUILD SUCCESSFUL in 23s")
    lines.append("")
    return "\n".join(lines)


# ---- 变异 ---------------------------------------------------------------------
def mutate_drop_include(root: str) -> None:
    path = os.path.join(root, checker.SETTINGS_REL)
    text = read(path)
    for line in text.splitlines(keepends=True):
        if line.strip().startswith('include(":adapters:ro-adapter-'):
            write(path, text.replace(line, ""))
            return
    raise AssertionError("settings.gradle.kts 里找不到适配器模块的 include")


def mutate_add_module_dir(root: str) -> None:
    module = "ro-adapter-fake-android"
    base = os.path.join(root, checker.ADAPTER_MODULES_REL, module,
                        "src", "main", "kotlin", "com", "ro", "adapter", "fake")
    os.makedirs(base, exist_ok=True)
    write(os.path.join(base, "FakeAndroidAdapter.kt"),
          "package com.ro.adapter.fake\n\nclass FakeAndroidAdapter\n")
    write(os.path.join(root, checker.ADAPTER_MODULES_REL, module, "build.gradle.kts"),
          "plugins {\n    kotlin(\"jvm\")\n}\n\n"
          "tasks.named<JavaExec>(\"roTest\") {\n"
          "    mainClass.set(\"com.ro.adapter.fake.FakeAndroidAdapterTest\")\n}\n")


def mutate_registry_drop_id(root: str) -> None:
    path = os.path.join(root, checker.REGISTRY_REL)
    text = read(path)
    import re as _re
    m = _re.search(r"registeredAdapterIds\s*:\s*Set<Int>\s*=\s*setOf\(([^)]*)\)", text)
    if not m:
        raise AssertionError("注册表里读不到 registeredAdapterIds")
    ids = [int(x) for x in _re.findall(r"\d+", m.group(1))]
    new_ids = ids[:-1]
    new_set = "setOf(%s)" % ", ".join(str(i) for i in new_ids)
    write(path, text[:m.start()] + _re.sub(r"setOf\([^)]*\)", new_set, text[m.start():m.end()])
          + text[m.end():])


def mutate_registry_extra_branch(root: str) -> None:
    path = os.path.join(root, checker.REGISTRY_REL)
    text = read(path)
    needle = "        else -> null"
    if needle not in text:
        raise AssertionError("注册表里找不到 when 的 else 分支")
    write(path, text.replace(needle, "        99 -> CrashlyticsAndroidAdapter()\n" + needle, 1))


def mutate_covered_drop_module(root: str) -> None:
    """把 conformance 的被测清单**整块删掉**一个适配器。

    ⚠️ **必须删整块**，不能只改模块名 ——
    「注册了却没被覆盖」= **编号集合**少了；而只改名字的话编号还在，
    触发的是「模块集合不一致」，那不是逃逸。
    """
    path = os.path.join(root, checker.CONFORMANCE_SUITE_REL)
    text = read(path)
    marker = '        AdapterUnderTest(\n            module = "ro-adapter-crashlytics-android",'
    start = text.find(marker)
    if start < 0:
        raise AssertionError("conformance 套件里找不到被测模块块")
    end = text.find("\n        )", start)
    if end < 0:
        raise AssertionError("被测模块块没有正常结束")
    end_of_line = text.find("\n", end + 1)
    write(path, text[:start] + text[end_of_line + 1:])


def mutate_enum_drop_artifact(root: str) -> None:
    import json
    path = os.path.join(root, checker.ADAPTER_ENUM_REL)
    data = json.loads(read(path))
    data["adapters"] = [a for a in data["adapters"]
                        if a["artifact"] != "ro-adapter-crashlytics-android"]
    write(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def mutate_drop_main_class(root: str) -> None:
    path = os.path.join(root, checker.ADAPTER_MODULES_REL,
                        "ro-adapter-crashlytics-android", "build.gradle.kts")
    text = read(path)
    import re as _re
    new = _re.sub(r'tasks\.named<JavaExec>\("roTest"\)\s*\{[^}]*\}\s*', "", text)
    if new == text:
        raise AssertionError("适配器模块里找不到 roTest 的 mainClass 声明")
    write(path, new)


def mutate_drop_gradle_version(root: str) -> None:
    path = os.path.join(root, checker.GRADLE_VERSION_REL)
    if os.path.isfile(path):
        os.remove(path)


def mutate_hardcode_gradle_version(root: str) -> None:
    path = os.path.join(root, checker.CI_YML_REL)
    text = read(path)
    write(path, text + "\n      - uses: gradle/actions/setup-gradle@v3\n"
                       "        with:\n          gradle-version: 8.14.3\n")


def mutate_wiring_drop_ci(root: str) -> None:
    path = os.path.join(root, checker.CI_YML_REL)
    text = read(path)
    kept = [ln for ln in text.splitlines(keepends=True)
            if "check-adapters-conformance.sh" not in ln]
    write(path, "".join(kept))


def mutate_wiring_twice(root: str) -> None:
    path = os.path.join(root, checker.CI_YML_REL)
    text = read(path)
    write(path, text + "\n  other:\n    steps:\n"
                       "      - run: bash scripts/check-adapters-conformance.sh\n")


def mutate_wiring_drop_run_all(root: str) -> None:
    path = os.path.join(root, checker.RUN_ALL_REL)
    text = read(path)
    kept = [ln for ln in text.splitlines(keepends=True)
            if "check-adapters-conformance.sh" not in ln]
    write(path, "".join(kept))


# ---- 用例 ---------------------------------------------------------------------
def judge(case: dict, rc: int, out: str) -> list[str]:
    problems: list[str] = []
    if rc != case["rc"]:
        problems.append("退出码是 %d，期望 %d" % (rc, case["rc"]))
    for frag in case.get("must", []):
        if frag not in out:
            problems.append("输出里找不到 %r" % frag)
    for frag in case.get("must_not", []):
        if frag in out:
            problems.append("输出里不该出现 %r，但它出现了" % frag)
    return problems


LAYOUT_CASES = [
    {"id": "M1", "name": "settings.gradle.kts 少一个 include → 必须红并点名「没有被 include」",
     "mutate": mutate_drop_include, "mode": "layout", "rc": 1, "must": ["没有被 include"]},
    {"id": "M2", "name": "磁盘上多出一个适配器模块目录 → 必须红并点名「没有被 include」",
     "mutate": mutate_add_module_dir, "mode": "layout", "rc": 1, "must": ["没有被 include"]},
    {"id": "M3", "name": "注册表 registeredAdapterIds 少一个编号 → 必须红并点名",
     "mutate": mutate_registry_drop_id, "mode": "layout", "rc": 1,
     "must": ["registeredAdapterIds"]},
    {"id": "M4", "name": "注册表的 when 多一个分支 → 必须红并点名「when 分支」",
     "mutate": mutate_registry_extra_branch, "mode": "layout", "rc": 1, "must": ["when 分支"]},
    {"id": "M5", "name": "conformance 被测清单少一个模块 → 必须红并点名「逃逸」",
     "mutate": mutate_covered_drop_module, "mode": "layout", "rc": 1, "must": ["逃逸"]},
    {"id": "M6", "name": "枚举表里删掉一个已实现的 artifact → 必须红并点名「枚举表」",
     "mutate": mutate_enum_drop_artifact, "mode": "layout", "rc": 1, "must": ["枚举表"]},
    {"id": "M7", "name": "适配器模块不声明 mainClass → 必须红并点名「mainClass」",
     "mutate": mutate_drop_main_class, "mode": "layout", "rc": 1, "must": ["mainClass"]},
    {"id": "M8", "name": "gradle-version.txt 不见了 → 必须红并点名",
     "mutate": mutate_drop_gradle_version, "mode": "layout", "rc": 1,
     "must": ["gradle-version.txt"]},
    {"id": "M9", "name": "ci.yml 里写死 Gradle 版本 → 必须红并点名「唯一真源」",
     "mutate": mutate_hardcode_gradle_version, "mode": "layout", "rc": 1,
     "must": ["唯一真源"]},
]

WIRING_CASES = [
    {"id": "W1", "name": "ci.yml 里的接线被删 → 必须红并点名「没接进流水线」",
     "mutate": mutate_wiring_drop_ci, "mode": "wiring", "rc": 1, "must": ["没接进流水线"]},
    {"id": "W2", "name": "ci.yml 里的接线接了两处 → 必须红并点名「恰好一处」",
     "mutate": mutate_wiring_twice, "mode": "wiring", "rc": 1, "must": ["恰好一处"]},
    {"id": "W3", "name": "run-all.sh 里的接线被删 → 必须红并点名「run-all.sh」",
     "mutate": mutate_wiring_drop_run_all, "mode": "wiring", "rc": 1, "must": ["run-all.sh"]},
]


def report_mutations(base_text: str, lay: checker.Layout) -> list[dict]:
    """产出 5 条**输出判定**的变异用例。"""
    modules = list(lay.test_modules)
    victim = modules[0] if modules else ":conformance"

    def replace_summary(text: str, path: str, new_summary: str) -> str:
        old = "=== %s: 通过 2 / 失败 0 ===" % path.lstrip(":")
        if old not in text:
            raise AssertionError("合成输出里找不到 %s 的套件汇总行" % path)
        return text.replace(old, new_summary, 1)

    empty = replace_summary(base_text, victim, "=== %s: 通过 0 / 失败 0 ===" % victim.lstrip(":"))

    no_report = base_text
    start = no_report.find("================ RO 适配器 conformance 报告 ================")
    end = no_report.find("=============================================================", start)
    if start < 0 or end < 0:
        raise AssertionError("合成输出里找不到 conformance 报告块")
    no_report = no_report[:start] + no_report[end + len("============================================================="):]

    failed = base_text.replace("汇总：通过 60 / 失败 0 / 扫描违例 0",
                               "汇总：通过 60 / 失败 2 / 扫描违例 0", 1)
    violations = base_text.replace("汇总：通过 60 / 失败 0 / 扫描违例 0",
                                   "汇总：通过 60 / 失败 0 / 扫描违例 3", 1)
    skipped = base_text.replace("> Task %s:roTest\n" % victim,
                                "> Task %s:roTest SKIPPED\n" % victim, 1)

    return [
        {"id": "R1", "name": "正常的 gradle 输出 → 必须绿（基线）",
         "text": base_text, "rc": 0, "must": ["[PASS]"], "must_not": ["[FAIL]"]},
        {"id": "R2", "name": "某个模块的用例数是 0 → 必须红并点名「空转」",
         "text": empty, "rc": 1, "must": ["[FAIL]", "空转"]},
        {"id": "R3", "name": "conformance 报告块缺失 → 必须红并点名「conformance 报告」",
         "text": no_report, "rc": 1, "must": ["[FAIL]", "conformance 报告"]},
        {"id": "R4", "name": "conformance 汇总里有失败项 → 必须红并点名「失败」",
         "text": failed, "rc": 1, "must": ["[FAIL]", "失败"]},
        {"id": "R5", "name": "conformance 扫描有违例 → 必须红并点名「扫描违例」",
         "text": violations, "rc": 1, "must": ["[FAIL]", "扫描违例"]},
        {"id": "R6", "name": "某个模块的 roTest 被 SKIPPED → 必须红并点名「SKIPPED」",
         "text": skipped, "rc": 1, "must": ["[FAIL]", "SKIPPED"]},
    ]


# ---- 主流程 -------------------------------------------------------------------
def main(argv: list[str]) -> int:
    root = os.path.abspath(argv[0]) if argv else REPO_ROOT
    if not os.path.isfile(os.path.join(root, CHECKER_REL)):
        print("[FAIL] 找不到判定器：%s" % CHECKER_REL)
        return 1

    passed = 0
    failed = 0

    def report(case_id: str, name: str, problems: list[str], out: str) -> None:
        nonlocal passed, failed
        if problems:
            failed += 1
            print("[FAIL] %s %s —— %s" % (case_id, name, "；".join(problems)))
            for line in out.splitlines():
                print("       " + line)
        else:
            passed += 1
            print("[PASS] %s %s" % (case_id, name))

    # ---- 0. 真实仓库的基线 ---------------------------------------------------
    # ⚠️ 判定器与真实仓库**必须一致** —— 不一致的话，下面那些变异用例
    #    证明的只是「判定器对夹具成立」，而夹具可能早就和仓库分家了。
    for mode, label in (("wiring", "CI 接线"), ("layout", "结构对账")):
        rc, out = run_checker(root, mode)
        problems = judge({"rc": 0, "must": ["[PASS]"], "must_not": ["[FAIL]"]}, rc, out)
        report("B0-%s" % mode, "真实仓库的%s判定 → 必须绿（基线）" % label, problems, out)

    # ---- 1. 副本基线 ---------------------------------------------------------
    tmp = tempfile.mkdtemp(prefix="ro-adapters-selftest-")
    try:
        pristine = os.path.join(tmp, "pristine")
        build_fixture(root, pristine)

        rc, out = run_checker(pristine, "wiring")
        problems = judge({"rc": 0, "must": ["[PASS]"], "must_not": ["[FAIL]"]}, rc, out)
        report("B1", "未变异的副本 → 接线判定必须绿（基线）", problems, out)

        rc, out = run_checker(pristine, "layout")
        problems = judge({"rc": 0, "must": ["[PASS]"], "must_not": ["[FAIL]"]}, rc, out)
        report("B2", "未变异的副本 → 结构对账必须绿（基线）", problems, out)

        # ---- 2. 接线类变异 ---------------------------------------------------
        for case in WIRING_CASES:
            case_dir = os.path.join(tmp, "case-%s" % case["id"])
            shutil.copytree(pristine, case_dir)
            case["mutate"](case_dir)
            rc, out = run_checker(case_dir, case["mode"])
            report(case["id"], case["name"], judge(case, rc, out), out)

        # ---- 3. 结构类变异 ---------------------------------------------------
        for case in LAYOUT_CASES:
            case_dir = os.path.join(tmp, "case-%s" % case["id"])
            shutil.copytree(pristine, case_dir)
            case["mutate"](case_dir)
            rc, out = run_checker(case_dir, case["mode"])
            report(case["id"], case["name"], judge(case, rc, out), out)

        # ---- 4. 输出判定类变异 ------------------------------------------------
        lay = checker.collect_layout(pristine)
        base_text = synth_gradle_output(lay)
        for case in report_mutations(base_text, lay):
            out_file = os.path.join(tmp, "out-%s.log" % case["id"])
            write(out_file, case["text"])
            rc, out = run_checker(pristine, "report", out_file)
            report(case["id"], case["name"], judge(case, rc, out), out)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print("")
    print("总计: %d 项 · 通过 %d · 失败 %d" % (passed + failed, passed, failed))
    if failed:
        print("[FAIL] 适配器层门禁自检未通过 —— 上面那次「全绿」不可信")
        return 1
    print("[PASS] 适配器层门禁自检通过（每条变异都验证过会红，且不误报）")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
