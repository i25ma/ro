#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""冻结向量契约自检的**变异自检**（RO 公开仓）。

这道自检守的是三样东西：

  1. **参考实现 ↔ 冻结向量**：向量里的 `expect` 必须与
     `tools/gen_core_vectors.py`（规范 `spec/core-abi.md` §5.1 的可执行孪生体）
     算出来的一致 —— 两者不一致时，**参考实现**是错的一方。
  2. **action / reason 闭集**：Core 只产出 init 与 skip，且**永不**产出
     3 / 4 / 5 / 6 这几个归宿主的 reason（core-abi.md §4 的 reason 归属表）。
  3. **四类边界覆盖**：空 plan / 非法 plan / 环依赖 / 预算溢出 —— T7.2 的验收标准。

⚠️ **为什么这三样都要有变异覆盖**：它们此前**从来没有被任何 CI 检查过** ——
   「参考实现与冻结向量一致」这件事，是这个仓里最容易被悄悄破坏、
   又最不容易被发现的性质（参考实现改了，向量没改 → 三端仍然一致 →
   门禁全绿 → 但契约已经和规范脱节）。

用法
----
    python tools/selftest_core_vectors.py

约束：仅使用 Python 3 标准库。
"""

from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except AttributeError:  # pragma: no cover - Python < 3.7
    pass

# 临时树必须包含**全部**被测文件。
# ⚠️ 漏一个 → 检查器在临时树里报「读不到文件」→ 基线红 → 整套变异验证失去意义
#    （而「基线红」会被误读成「变异没抓住」）。
TREE_FILES = (
    "tools/gen_core_vectors.py",
    "golden/core/vectors.json",
    # ⚠️ **文档也必须进临时树** —— 漂移探测器要扫它们，
    #    少一个 → 探测器报「清单里的文件不存在」→ 基线红 → 整套验证失去意义。
    #    ⚠️ **这份清单必须与 `tools/gen_core_vectors.py` 的 `DOC_FILES` 一致** ——
    #    漂移探测器新增了哪些文件，这里就得新增哪些；
    #    漏了 → 基线红 → 「红」的原因与变异无关 → 整套验证失去意义。
    "README.md",
    "docs/plan/phase-1-task-matrix.md",
    "golden/core/README.md",
    "core/kotlin/README.md",
    "core/kotlin/src/main/kotlin/com/ro/golden/GoldenRunner.kt",
    "core/kotlin/src/test/kotlin/com/ro/test/CoreGoldenVectorTest.kt",
    "core/kotlin/src/test/kotlin/com/ro/test/GoldenCoverageTest.kt",
    "core/swift/README.md",
    "core/swift/PARITY.md",
    "core/swift/Sources/RoGoldenRunner/main.swift",
    "core/swift/Sources/RoGoldenSupport/GoldenRunner.swift",
    "core/swift/Tests/RoCoreTests/GoldenVectorsTests.swift",
    "core/swift/docs/round2-components.md",
    "core/typescript/README.md",
    "core/typescript/test/golden.test.ts",
    "scripts/check-golden.sh",
    "scripts/GOLDEN-RUNNER-CONTRACT.md",
)


# ---------------------------------------------------------------------------
# 工具
# ---------------------------------------------------------------------------

def read_text(path: str) -> str:
    with io.open(path, "r", encoding="utf-8", newline="") as fh:
        return fh.read()


def write_text(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with io.open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write(text)


def read_json(path: str):
    with io.open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def write_json(path: str, data) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with io.open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(data, fh, indent=2, ensure_ascii=False)
        fh.write("\n")


def build_tree(dest: str) -> None:
    """把被测文件拷进临时树。"""
    for rel in TREE_FILES:
        src = os.path.join(ROOT, rel)
        if not os.path.isfile(src):
            raise SystemExit("被测文件不存在：%s" % rel)
        dst = os.path.join(dest, rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy2(src, dst)


def run_check(tree: str, mode: str = "check"):
    """在临时树里跑 `gen_core_vectors.py`，返回 (rc, 输出)。

    `mode="check"` → `--check`（门禁跑的就是这一段）；
    `mode="write"` → 生成模式（它必须**拒绝落盘**不合契约的向量集）。
    """
    gen = os.path.join(tree, "tools", "gen_core_vectors.py")
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    argv = [sys.executable, "-X", "utf8", gen]
    if mode == "check":
        argv.append("--check")
    proc = subprocess.run(
        argv, cwd=tree, env=env, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=300)
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


# ---------------------------------------------------------------------------
# 变异用例
#
# ⚠️ 每条都必须**点名正确的理由** —— 只断言「它红了」不够：
#    「红」可能是别的原因（例如文件读不到），那会让这套自检变成一句空话。
# ---------------------------------------------------------------------------

def m_reference_and_vectors_emit_host_reason(tree: str) -> None:
    """**参考实现与向量一起**改成产出宿主职责的 reason（budget=4）→ 必须红并点名。

    这才是闭集检查唯一可达、也是唯一必要的形状：

    · 只改向量 → 「参考实现 ↔ 冻结向量」那条先红；
    · 只改参考实现 → 同上，那条先红；
    · **两个一起改** → 前两条都看不出问题（参考实现与向量确实一致），
      只有「**Core 可产出的 action / reason 闭集**」能拦住。

    而这恰恰是最现实的一种错法：**把宿主职责误当成 Core 的行为**
    （core-abi.md §4 的 reason 归属表：budget(4) 归 T4.1 预算执行器，
    Core 永不产出它）—— 一个人写新用例时很容易顺手写成 `budget(4)`。

    手法：用 `now_ms == 777777` 造一个**只有这一条用例**满足的条件 ——
    于是参考实现与向量可以**只改这一处**就彼此一致。
    """
    # 1) 参考实现：在 now_ms == 777777 时把「同意被拒」的 reason 改成 4
    gen = os.path.join(tree, "tools", "gen_core_vectors.py")
    text = read_text(gen)
    old = "reason = 1 if consent_state == 2 else 2"
    new = ("reason = 4 if (consent_state == 2 and now_ms == 777777) "
           "else (1 if consent_state == 2 else 2)")
    if text.count(old) != 1:
        raise AssertionError("锚点在参考实现里命中 %d 次（期望 1）"
                             % text.count(old))
    write_text(gen, text.replace(old, new))

    # 2) 向量：把**一条**「同意被拒」的用例改成 now_ms=777777 + expect reason=4
    path = os.path.join(tree, "golden", "core", "vectors.json")
    data = read_json(path)
    hit = False
    for v in data:
        for c in v.get("cases") or []:
            expect = c.get("expect") or []
            if len(expect) == 1 and expect[0]["reason"] == 1:
                c["now_ms"] = 777777
                expect[0]["reason"] = 4
                hit = True
                break
        if hit:
            break
    if not hit:
        raise AssertionError("找不到一条「同意被拒」的用例")
    write_json(path, data)


def m_drop_coverage_declaration(tree: str) -> None:
    """把向量里的 `covers` 声明全删掉 → 必须报红并点名缺哪几类。"""
    path = os.path.join(tree, "golden", "core", "vectors.json")
    data = read_json(path)
    removed = 0
    for v in data:
        if v.pop("covers", None):
            removed += 1
    if removed == 0:
        raise AssertionError("向量里没有 covers 声明可删")
    write_json(path, data)


def m_expect_disagrees_with_reference(tree: str) -> None:
    """把一条 expect 改成参考实现不会产出的值 → 参考实现必须报红。"""
    path = os.path.join(tree, "golden", "core", "vectors.json")
    data = read_json(path)
    hit = False
    for v in data:
        for c in v.get("cases") or []:
            if c.get("expect"):
                c["expect"] = []
                hit = True
                break
        if hit:
            break
    if not hit:
        raise AssertionError("找不到非空的 expect")
    write_json(path, data)


def m_case_count_below_target(tree: str) -> None:
    """把用例数砍到目标以下 → 必须报红并点名「用例总数」。"""
    path = os.path.join(tree, "golden", "core", "vectors.json")
    data = read_json(path)
    # 每个向量只留第一条用例 → 用例数必然跌破 100
    for v in data:
        cases = v.get("cases") or []
        if len(cases) > 1:
            v["cases"] = cases[:1]
    write_json(path, data)


def m_doc_count_drift(tree: str) -> None:
    """把文档里的向量计数改成错的 → 漂移探测器必须报红并点名文件与行号。

    这是「写死的计数必然漂移」那道坑的守卫：
    改了向量忘了改文档 → 文档成了一句谎话，而**没有任何检查会发现**。
    """
    path = os.path.join(tree, "golden", "core", "README.md")
    text = read_text(path)
    old = "41 个向量 / 101 条用例"
    new = "40 个向量 / 101 条用例"
    if text.count(old) != 1:
        raise AssertionError("锚点在文档里命中 %d 次（期望 1）" % text.count(old))
    write_text(path, text.replace(old, new))


# ---------------------------------------------------------------------------
# 漂移探测器的变异（V6 起）
#
# ⚠️ 这一组守的是「**探测器本身会不会失效**」——
#    探测器写错了，它会**安静地不查任何东西**，而门禁照绿。
#    上一版就踩过这个坑：两个只有一个捕获组的模式被映射到「第 2 个槽位」，
#    取值时越界变成 None → **被跳过** → 那两个模式一个数字都没检查。
#    「死模式」比「没有模式」更坏 —— 它让人以为守住了。
# ---------------------------------------------------------------------------

def _replace_once(path: str, old: str, new: str) -> None:
    text = read_text(path)
    if text.count(old) != 1:
        raise AssertionError("锚点在 %s 里命中 %d 次（期望 1）"
                             % (os.path.basename(path), text.count(old)))
    write_text(path, text.replace(old, new))


def m_latch_conflict_count_drift(tree: str) -> None:
    """闩锁冲突条数漂移 → 必须报红并点名「闩锁冲突条数」。"""
    _replace_once(
        os.path.join(tree, "golden", "core", "README.md"),
        "闩锁冲突**：3 条用例",
        "闩锁冲突**：4 条用例",
    )


def m_illegal_vector_count_drift(tree: str) -> None:
    """故意非法向量数漂移 → 必须报红并点名「故意非法向量数」。"""
    _replace_once(
        os.path.join(tree, "golden", "core", "README.md"),
        "故意非法向量**：4 个向量",
        "故意非法向量**：5 个向量",
    )


def m_claim_group_undeclared(tree: str) -> None:
    """模式表里少声明一个捕获组 → 必须报红并点名「第 N 组没有被声明」。

    这正是上一版那个洞的**同形变异**：
    「模式有两个捕获组，声明里只写了一个」→ 另一个组的数字**一个都不会被检查**，
    而门禁照绿。
    """
    gen = os.path.join(tree, "tools", "gen_core_vectors.py")
    old = '    (re.compile(r"(\\d+)\\s*/\\s*(\\d+)\\s*条冻结用例"), ((1, "cases"), (2, "cases"))),'
    new = '    (re.compile(r"(\\d+)\\s*/\\s*(\\d+)\\s*条冻结用例"), ((1, "cases"),)),'
    _replace_once(gen, old, new)


def m_fact_kind_becomes_unscanned(tree: str) -> None:
    """把真源块里的一行删掉 → 该事实一个数字都扫不到 → 必须报红点名。

    这是「**每种事实至少要扫到一处**」那条守卫的验证：
    事实从文档里消失时，探测器必须**说出来**，
    而不是安静地「这一族没检查过 → 算它通过」。
    """
    path = os.path.join(tree, "golden", "core", "README.md")
    text = read_text(path)
    line = "> **故意非法向量**：4 个向量\n"
    if text.count(line) != 1:
        raise AssertionError("真源块里的那一行命中 %d 次（期望 1）" % text.count(line))
    write_text(path, text.replace(line, ""))


def m_bold_number_not_normalized(tree: str) -> None:
    """把数字包进 markdown 粗体并写错 → 必须仍然报红（证明归一化真的生效）。

    ⚠️ 不做归一化的话，`**40** 个向量` 根本匹配不上任何模式 →
       那个错数字会**静默通过** —— 又是一种「门禁照绿、文档照漂」。
    """
    _replace_once(
        os.path.join(tree, "golden", "core", "README.md"),
        "> **当前规模**：41 个向量 / 101 条用例",
        "> **当前规模**：**40** 个向量 / 101 条用例",
    )


def m_unrelated_count_must_not_fire(tree: str) -> None:
    """**负向对照**：插一句与冻结向量无关的「N 条用例」→ 必须 **不** 报红。

    ⚠️ 这条守的是「**假阳性**」：本仓里「12 条用例」可能指字节卫生自检，
    「17 条」可能指 event_id 冻结向量 —— 探测器一旦泛化到「N 条用例」，
    就会把不相干的数字判成漂移。**会误报的门禁比没有门禁更坏**：
    被人忽略的门禁，连真漂移也一起放过。
    """
    path = os.path.join(tree, "golden", "core", "README.md")
    text = read_text(path)
    anchor = "## 格式\n"
    if text.count(anchor) != 1:
        raise AssertionError("锚点命中 %d 次（期望 1）" % text.count(anchor))
    write_text(path, text.replace(
        anchor,
        anchor + "\n（旁注：字节卫生自检另有 12 条用例，与本目录无关。）\n",
    ))


def m_history_increment_must_not_fire(tree: str) -> None:
    """**负向对照**：插一句历史增量 → 必须 **不** 报红（证明豁免只作用于增量）。

    「本轮新增 5 条冻结用例」讲的是**增量**，不是**当前规模** ——
    每次扩容都要改历史记录是荒谬的。
    但豁免必须**窄**：只看匹配点之前的一小段，
    否则同一行里的「当前规模」也会被一起放过（那就是给漂移开了后门）。
    """
    path = os.path.join(tree, "golden", "core", "README.md")
    text = read_text(path)
    anchor = "## 格式\n"
    if text.count(anchor) != 1:
        raise AssertionError("锚点命中 %d 次（期望 1）" % text.count(anchor))
    write_text(path, text.replace(
        anchor,
        anchor + "\n（历史：本轮新增 5 条冻结用例。）\n",
    ))


CASES = [
    # ⚠️ 这条是闭集检查**唯一可达**的路径：只改向量或只改参考实现，
    #    都会被「参考实现 ↔ 冻结向量」那条抢先报红。
    {"id": "V1", "name": "参考实现与向量一起产出宿主职责的 reason（budget=4）→ 必须红并点名",
     "mutate": m_reference_and_vectors_emit_host_reason, "mode": "check", "rc": 1,
     "must": ["CONTRACT CHECK FAILED", "reason=4"], "must_not": []},

    {"id": "V2", "name": "`covers` 声明被删 → 必须红并点名缺哪几类边界",
     "mutate": m_drop_coverage_declaration, "mode": "check", "rc": 1,
     "must": ["CONTRACT CHECK FAILED", "这几类边界没有用例"], "must_not": []},

    {"id": "V3", "name": "expect 与参考实现不符 → 必须红并点名「参考实现不一致」",
     "mutate": m_expect_disagrees_with_reference, "mode": "check", "rc": 1,
     "must": ["REFERENCE DISAGREES"], "must_not": []},

    {"id": "V4", "name": "用例数跌破目标 → 必须红并点名「用例总数」",
     "mutate": m_case_count_below_target, "mode": "check", "rc": 1,
     "must": ["CONTRACT CHECK FAILED", "用例总数"], "must_not": []},

    {"id": "V5", "name": "文档里的向量计数漂移 → 必须红并点名文件与行号",
     "mutate": m_doc_count_drift, "mode": "check", "rc": 1,
     "must": ["DOC COUNT DRIFT", "golden/core/README.md"], "must_not": []},

    {"id": "V6", "name": "闩锁冲突条数漂移 → 必须红并点名「闩锁冲突条数」",
     "mutate": m_latch_conflict_count_drift, "mode": "check", "rc": 1,
     "must": ["DOC COUNT DRIFT", "闩锁冲突条数"], "must_not": []},

    {"id": "V7", "name": "故意非法向量数漂移 → 必须红并点名「故意非法向量数」",
     "mutate": m_illegal_vector_count_drift, "mode": "check", "rc": 1,
     "must": ["DOC COUNT DRIFT", "故意非法向量数"], "must_not": []},

    {"id": "V8", "name": "模式表少声明一个捕获组 → 必须红并点名「第 N 组没有被声明」",
     "mutate": m_claim_group_undeclared, "mode": "check", "rc": 1,
     "must": ["DOC COUNT DRIFT", "没有被声明"], "must_not": []},

    {"id": "V9", "name": "真源块少一行 → 该事实一个数字都没扫到 → 必须红并点名",
     "mutate": m_fact_kind_becomes_unscanned, "mode": "check", "rc": 1,
     "must": ["DOC COUNT DRIFT", "一个数字都没扫到", "故意非法向量数"], "must_not": []},

    {"id": "V10", "name": "数字包进 markdown 粗体 → 归一化必须仍然抓到它",
     "mutate": m_bold_number_not_normalized, "mode": "check", "rc": 1,
     "must": ["DOC COUNT DRIFT", "向量数"], "must_not": []},

    # ⚠️ 下面两条是**负向对照**：它们必须**保持绿**。
    #    「会误报的门禁比没有门禁更坏」—— 被人忽略的门禁，连真漂移也一起放过。
    {"id": "V11", "name": "负向对照：无关的「12 条用例」不得误报（探测器不许泛化）",
     "mutate": m_unrelated_count_must_not_fire, "mode": "check", "rc": 0,
     "must": [], "must_not": ["DOC COUNT DRIFT"]},

    {"id": "V12", "name": "负向对照：历史增量「新增 5 条冻结用例」不得误报",
     "mutate": m_history_increment_must_not_fire, "mode": "check", "rc": 0,
     "must": [], "must_not": ["DOC COUNT DRIFT"]},
]


# ---------------------------------------------------------------------------
# 运行
# ---------------------------------------------------------------------------

def main() -> int:
    work = tempfile.mkdtemp(prefix="ro-core-vectors-selftest-")
    print("临时树: %s" % work)
    try:
        build_tree(work)

        # ---- 基线：必须绿 ----
        # ⚠️ **基线不绿就别往下走** —— 那时每条变异都会「红」，
        #    但红的原因与变异无关 → 整套验证失去意义。
        rc, output = run_check(work)
        if rc != 0:
            print("[FAIL] 基线（不改任何东西）→ 必须绿")
            print("       · 退出码 %d（期望 0）" % rc)
            for line in output.splitlines()[-12:]:
                print("       | %s" % line.strip()[:200])
            print("结果: 失败 —— 基线就红，变异验证没有意义")
            return 1
        print("[PASS] 基线（参考实现 ↔ 冻结向量 ↔ 契约自检）→ 必须绿")

        passed = 0
        failed = 0
        for case in CASES:
            # 每条用例都从**干净的树**开始（避免上一条的改动污染下一条）。
            case_tree = os.path.join(work, "case-%s" % case["id"])
            build_tree(case_tree)
            try:
                case["mutate"](case_tree)
            except AssertionError as exc:
                print("[FAIL] %s 变异注入失败：%s" % (case["id"], exc))
                failed += 1
                continue

            rc, output = run_check(case_tree, case.get("mode", "check"))
            problems = []
            if rc != case["rc"]:
                problems.append("退出码 %d（期望 %d）" % (rc, case["rc"]))
            for needle in case["must"]:
                if needle not in output:
                    problems.append("输出里没有「%s」" % needle)
            for needle in case["must_not"]:
                if needle in output:
                    problems.append("输出里不该出现「%s」" % needle)

            if problems:
                failed += 1
                print("[FAIL] %s %s" % (case["id"], case["name"]))
                for problem in problems:
                    print("       · %s" % problem)
                for line in output.splitlines()[-10:]:
                    print("       | %s" % line.strip()[:200])
            else:
                passed += 1
                print("[PASS] %s %s" % (case["id"], case["name"]))

        total = passed + failed
        print("")
        print("变异自检: %d/%d 全中" % (passed, total))
        if failed:
            print("结果: 失败 —— 有 %d 条变异没被抓住" % failed)
            return 1
        if total == 0:
            print("结果: 失败 —— 一条用例都没有（空集合必须判红）")
            return 1
        print("结果: 通过")
        return 0
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
