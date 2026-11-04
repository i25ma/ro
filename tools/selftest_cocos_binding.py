#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""`@ro/cocos` 门禁的**变异自检**。

为什么需要它
------------
守卫自己全绿 **不等于** 它真的会红。
一条从没被触发过的检查，和一条根本没有的检查，**在结果上长得一模一样**。

所以本文件对门禁的每一轮各造一个「假仓库树」，注入一个具体缺陷，
要求守卫 **当场报红** **并且点名正确的理由**；
同时用一批「必须保持绿」的对照钉住误报边界。

⚠️ **负向用例必须断言输出点名了正确的理由**
   —— 只断言「返回码非 0」的话，守卫**因为别的理由**红了也算过，
   那就证明不了「这一条断言真的会红」。

⚠️ **空集合必须判红**
   —— 「扫了 0 个文件」的守卫返回 0，看起来和「全部检查通过」完全一样。

用法
----
    python tools/selftest_cocos_binding.py

需要 node（vectors 轮要真跑 TS 解码器）。
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

# ---------------------------------------------------------------------------
# 临时树要装哪些文件
# ---------------------------------------------------------------------------

FILES = [
    "tools/check_cocos_binding.py",
    "tools/gen_plan_vectors.py",
    # ⚠️ **共用模块也要进临时树** —— 检查器 import 它，
    #    漏了它 → 临时树里报「No module named tsscan」→
    #    **基线红** → 整套变异验证失去意义（而「基线红」会被误读成「变异没抓住」）。
    "tools/tsscan.py",
    "golden/plan/vectors.json",
    "core/bindings/cocos/package.json",
    "core/bindings/cocos/tsconfig.json",
    "core/bindings/cocos/tools/plan-runner.ts",
    "core/typescript/src/abi.ts",
    "core/kotlin/src/main/kotlin/com/ro/core/host/PlanLoader.kt",
    "core/swift/Sources/RoCoreHost/PlanLoader.swift",
    ".github/workflows/ci.yml",
]

DIRS = [
    "core/bindings/cocos/src",
]


def build_tree(dest: str) -> None:
    """把最小可用的仓库树装到 `dest`。"""
    for rel in FILES:
        src = os.path.join(ROOT, rel)
        dst = os.path.join(dest, rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy2(src, dst)
    for rel in DIRS:
        shutil.copytree(
            os.path.join(ROOT, rel), os.path.join(dest, rel), dirs_exist_ok=True
        )


def find_node() -> str | None:
    env = os.environ.get("RO_NODE")
    if env and os.path.isfile(env):
        return env
    from shutil import which

    found = which("node")
    if found:
        return found
    for candidate in (
        r"C:\nvm4w\nodejs\node.exe",
        r"C:\Program Files\nodejs\node.exe",
    ):
        if os.path.isfile(candidate):
            return candidate
    return None


# ---------------------------------------------------------------------------
# 跑一轮检查
# ---------------------------------------------------------------------------

def run_round(tree: str, round_name: str, report: str | None = None):
    cmd = [
        sys.executable,
        "-X",
        "utf8",
        os.path.join(tree, "tools", "check_cocos_binding.py"),
        round_name,
        "--root",
        tree,
    ]
    if report is not None:
        cmd += ["--report", report]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def make_report(tree: str, node: str, out_path: str):
    """跑 TS plan runner，产出规范化输出（失败时返回非 0）。"""
    cmd = [
        node,
        os.path.join(tree, "core", "bindings", "cocos", "tools", "plan-runner.ts"),
        "--vectors",
        os.path.join(tree, "golden", "plan", "vectors.json"),
        "--out",
        out_path,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


# ---------------------------------------------------------------------------
# 变异工具
# ---------------------------------------------------------------------------

def patch(tree: str, relative: str, old: str, new: str) -> None:
    path = os.path.join(tree, relative)
    with open(path, "r", encoding="utf-8") as fh:
        text = fh.read()
    if old not in text:
        raise AssertionError("变异锚点没命中：%s 里的 %r" % (relative, old[:60]))
    with open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write(text.replace(old, new))


def append_to(tree: str, relative: str, text: str) -> None:
    path = os.path.join(tree, relative)
    with open(path, "a", encoding="utf-8", newline="") as fh:
        fh.write(text)


def edit_json(tree: str, relative: str, mutate) -> None:
    import json

    path = os.path.join(tree, relative)
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    mutate(data)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        json.dump(data, fh, indent=2, ensure_ascii=False)
        fh.write("\n")


# ---------------------------------------------------------------------------
# 变异用例
# ---------------------------------------------------------------------------
#
# 每条 = (名称, 轮, 期望输出里出现的理由, 变异函数)
#
# ⚠️ **期望的理由必须具体** —— 只写 "FAIL" 的话，
#    守卫**因为别的理由**红了也算过。

def m_vector_priority(tree):
    """篡改一条「加载成功」向量的期望值。"""
    def mutate(data):
        for v in data["vectors"]:
            if v["expect"]["kind"] == "loaded" and v["expect"]["plan"]["entries"]:
                v["expect"]["plan"]["entries"][0]["priority"] = 4242
                return
        raise AssertionError("没有可篡改的 loaded 向量")

    edit_json(tree, "golden/plan/vectors.json", mutate)


def m_vector_reason(tree):
    """篡改一条「整份拒绝」向量的期望关键词。"""
    def mutate(data):
        for v in data["vectors"]:
            if v["expect"]["kind"] == "rejected":
                v["expect"]["reason_contains"] = "这个关键词不可能出现"
                return
        raise AssertionError("没有可篡改的 rejected 向量")

    edit_json(tree, "golden/plan/vectors.json", mutate)


def m_vector_drop_reject(tree):
    """删掉一条「整份拒绝」向量 → 那条拒绝分支就没人验证过了。"""
    def mutate(data):
        for i, v in enumerate(data["vectors"]):
            if v["expect"]["kind"] == "rejected":
                del data["vectors"][i]
                return
        raise AssertionError("没有可删除的 rejected 向量")

    edit_json(tree, "golden/plan/vectors.json", mutate)


def m_vector_empty(tree):
    """把向量文件清空 → 空集合必须判红。"""
    edit_json(tree, "golden/plan/vectors.json", lambda d: d.__setitem__("vectors", []))


def m_ts_skip_hash_check(tree):
    """让 TS 解码器**不再校验 static_hash** → 那一类畸形输入会被照常加载。"""
    patch(
        tree,
        "core/bindings/cocos/src/plan.ts",
        "if (expectedHash !== actualHash) {",
        "if (false && expectedHash !== actualHash) {",
    )


def m_ts_skip_requires_mask_check(tree):
    """让 TS 解码器**不再校验 requires_mask 的未知位**。"""
    patch(
        tree,
        "core/bindings/cocos/src/plan.ts",
        "if (((requiresMask & ~REQUIRES_MASK_ALLOWED) >>> 0) !== 0) {",
        "if (false && ((requiresMask & ~REQUIRES_MASK_ALLOWED) >>> 0) !== 0) {",
    )


def m_kotlin_header_size(tree):
    """Kotlin 的 HEADER_SIZE 漂了。"""
    patch(
        tree,
        "core/kotlin/src/main/kotlin/com/ro/core/host/PlanLoader.kt",
        "const val HEADER_SIZE = 96",
        "const val HEADER_SIZE = 100",
    )


def m_ts_entry_size(tree):
    """TypeScript 的 ENTRY_SIZE 漂了。"""
    patch(
        tree,
        "core/bindings/cocos/src/plan.ts",
        "export const PLAN_ENTRY_SIZE = 44;",
        "export const PLAN_ENTRY_SIZE = 48;",
    )


def m_kotlin_rename_override_size(tree):
    """Kotlin 把 OVERRIDE_SIZE 改名了 → 那一端不再显式声明它。"""
    patch(
        tree,
        "core/kotlin/src/main/kotlin/com/ro/core/host/PlanLoader.kt",
        "const val OVERRIDE_SIZE = 24",
        "const val OVERRIDE_LEN = 24",
    )


def m_pkg_add_dependency(tree):
    """包多了一个运行时依赖。"""
    edit_json(
        tree,
        "core/bindings/cocos/package.json",
        lambda d: d.__setitem__("dependencies", {"left-pad": "1.0.0"}),
    )


def m_pkg_not_private(tree):
    """包不再 private。"""
    edit_json(
        tree,
        "core/bindings/cocos/package.json",
        lambda d: d.__setitem__("private", False),
    )


def m_src_import_node(tree):
    """`src/` 里 import 了 Node 内置模块 → 「零原生桥」破口。"""
    append_to(
        tree,
        "core/bindings/cocos/src/cocos.ts",
        '\nimport { createHash } from "node:crypto";\n',
    )


def m_src_import_cc(tree):
    """`src/` 里 import 了 Cocos 的 `cc` 模块 → 本包不再与 Cocos 解耦。"""
    append_to(
        tree,
        "core/bindings/cocos/src/cocos.ts",
        '\nimport { director } from "cc";\n',
    )


def m_src_use_process(tree):
    """`src/` 里用了 `process.*` → 浏览器里没有这个全局。"""
    append_to(tree, "core/bindings/cocos/src/cocos.ts", "\nprocess.exit(1);\n")


def m_src_abi_path(tree):
    """跨包引用 ABI 常量的路径漂了。"""
    patch(
        tree,
        "core/bindings/cocos/src/index.ts",
        "../../../typescript/src/abi.ts",
        "../../../typescript/src/abi2.ts",
    )


def m_ci_unwire(tree):
    """CI 接线被删了。"""
    patch(
        tree,
        ".github/workflows/ci.yml",
        "        run: bash scripts/check-cocos-binding.sh\n",
        "",
    )


def m_ci_double_wire(tree):
    """CI 接线接了两处。"""
    patch(
        tree,
        ".github/workflows/ci.yml",
        "        run: bash scripts/check-cocos-binding.sh\n",
        "        run: bash scripts/check-cocos-binding.sh\n"
        "        run: bash scripts/check-cocos-binding.sh\n",
    )


MUST_FAIL = [
    ("V1 篡改 loaded 向量的期望值", "vectors", "priority", m_vector_priority),
    ("V2 篡改 rejected 向量的期望关键词", "vectors", "不含关键词", m_vector_reason),
    ("V3 删掉一条 rejected 向量（那条分支没人验过了）", "vectors",
     "没有向量覆盖", m_vector_drop_reject),
    ("V4 向量文件被清空（空集合必须判红）", "vectors", "一条向量都没有", m_vector_empty),
    ("V5 TS 解码器不再校验 static_hash", "vectors", "期望 kind=rejected", m_ts_skip_hash_check),
    ("V6 TS 解码器不再校验 requires_mask 未知位", "vectors",
     "期望 kind=rejected", m_ts_skip_requires_mask_check),
    ("C1 Kotlin 的 HEADER_SIZE 漂了", "constants", "header_size", m_kotlin_header_size),
    ("C2 TypeScript 的 ENTRY_SIZE 漂了", "constants", "entry_size", m_ts_entry_size),
    ("C3 Kotlin 把 OVERRIDE_SIZE 改名了", "constants", "override_size", m_kotlin_rename_override_size),
    ("P1 包多了一个运行时依赖", "package", "运行时依赖", m_pkg_add_dependency),
    ("P2 包不再是 private", "package", "private", m_pkg_not_private),
    ("P3 src 里 import 了 node:*", "package", "node:", m_src_import_node),
    ("P4 src 里 import 了 cc", "package", "cc", m_src_import_cc),
    ("P5 src 里用了 process.*", "package", "process.", m_src_use_process),
    ("P6 跨包 ABI 引用路径漂了", "package", "abi.ts", m_src_abi_path),
    ("W1 CI 接线被删了", "wiring", "没接进流水线", m_ci_unwire),
    ("W2 CI 接线接了两处", "wiring", "2 处", m_ci_double_wire),
]

#: **必须保持绿**的对照（无害的改动不得被误报）。
MUST_PASS = [
    ("N1 在 src 里加一段无害注释", "package",
     lambda tree: append_to(
         tree, "core/bindings/cocos/src/cocos.ts", "\n// 这是一段无害的注释。\n")),
    ("N2 改一条向量的描述文字", "vectors",
     lambda tree: edit_json(
         tree, "golden/plan/vectors.json",
         lambda d: d["vectors"][0].__setitem__("description", "换了个说法，契约没变。"))),
    ("N3 在 Kotlin 里加一段无害注释", "constants",
     lambda tree: append_to(
         tree, "core/kotlin/src/main/kotlin/com/ro/core/host/PlanLoader.kt",
         "\n// 这是一段无害的注释。\n")),
]


def main() -> int:
    node = find_node()
    if node is None:
        print("[FAIL] 找不到 node —— vectors 轮的变异**无法验证**。"
              "（门禁本身在没 node 时会整体 SKIP 并点名由 CI 闭合；"
              "但自检跑到这里说明环境与预期不符。）")
        return 1

    hits = 0
    # ⚠️ **基线也算一条** —— 「未变异的树全绿」是其余 20 条用例**有意义**的前提。
    #    基线红 → 整套变异验证失去意义（而「基线红」会被误读成「变异没抓住」）。
    total = len(MUST_FAIL) + len(MUST_PASS) + 1
    passed = 0

    with tempfile.TemporaryDirectory(prefix="ro-cocos-selftest-") as tmp:
        pristine = os.path.join(tmp, "pristine")
        build_tree(pristine)

        # ---- 基线：原始树必须**全绿** ------------------------------------
        # ⚠️ **基线不绿时，先怀疑临时树** ——
        #    「基线红」会被误读成「变异没抓住」，整套变异验证就失去意义。
        for round_name in ("wiring", "constants", "package"):
            rc, out = run_round(pristine, round_name)
            if rc != 0:
                print("[FAIL] 基线：%s 轮在**未变异**的树上就红了 —— 临时树不完整"
                      % round_name)
                print(out)
                return 1
        report = os.path.join(tmp, "baseline.jsonl")
        rc, out = make_report(pristine, node, report)
        if rc != 0:
            print("[FAIL] 基线：plan runner 在**未变异**的树上就失败了")
            print(out)
            return 1
        rc, out = run_round(pristine, "vectors", report)
        if rc != 0:
            print("[FAIL] 基线：vectors 轮在**未变异**的树上就红了 —— 临时树不完整")
            print(out)
            return 1
        passed += 1
        print("[PASS] 基线：四轮在未变异的树上全绿")

        # ---- 必须报红的用例 ----------------------------------------------
        for name, round_name, marker, mutate in MUST_FAIL:
            tree = os.path.join(tmp, "case-%02d" % (hits + 1))
            shutil.copytree(pristine, tree, dirs_exist_ok=True)
            try:
                mutate(tree)
            except AssertionError as exc:
                print("[FAIL] %s：变异没能施加（%s）" % (name, exc))
                hits += 1
                continue

            report = os.path.join(tmp, "report-%02d.jsonl" % (hits + 1))
            if round_name == "vectors":
                # ⚠️ **runner 与检查器都算「守卫」** ——
                #    向量文件被清空时，runner 自己就会拒绝对账（比等到检查器更早失败），
                #    那**同样**是正确的「报红」→ 两处的输出都要看。
                rc_run, out_run = make_report(tree, node, report)
                rc_chk, out_chk = run_round(tree, round_name, report)
                out = out_run + out_chk
                if rc_run == 0 and rc_chk == 0:
                    print("[FAIL] %s：守卫**没有报红** —— 这一条断言是空转的" % name)
                    hits += 1
                    continue
            else:
                rc, out = run_round(tree, round_name)
                if rc == 0:
                    print("[FAIL] %s：守卫**没有报红** —— 这一条断言是空转的" % name)
                    hits += 1
                    continue

            if marker not in out:
                print("[FAIL] %s：守卫报红了，但**没点名正确的理由**"
                      "（期望输出里出现 %r）" % (name, marker))
                print(out[:600])
                hits += 1
                continue
            passed += 1
            print("[PASS] %s：报红且点名了「%s」" % (name, marker))

        # ---- 必须保持绿的对照 --------------------------------------------
        for name, round_name, mutate in MUST_PASS:
            tree = os.path.join(tmp, "neg-%02d" % (passed + 1))
            shutil.copytree(pristine, tree, dirs_exist_ok=True)
            try:
                mutate(tree)
            except AssertionError as exc:
                print("[FAIL] %s：对照没能施加（%s）" % (name, exc))
                hits += 1
                continue

            report = os.path.join(tmp, "neg-report-%02d.jsonl" % (passed + 1))
            if round_name == "vectors":
                rc, out = make_report(tree, node, report)
                if rc != 0:
                    print("[FAIL] %s：runner 崩了" % name)
                    hits += 1
                    continue
                rc, out = run_round(tree, round_name, report)
            else:
                rc, out = run_round(tree, round_name)

            if rc != 0:
                print("[FAIL] %s：守卫**误报**了 —— 会误报的门禁比没有门禁更坏" % name)
                print(out[:600])
                hits += 1
                continue
            passed += 1
            print("[PASS] %s：保持绿（未误报）" % name)

    print("\nSCAN\tpassed=%d\thits=%d\ttotal=%d" % (passed, hits, total))
    if hits:
        print("[FAIL] @ro/cocos 门禁自检未通过 —— %d/%d 条用例没达到预期"
              % (hits, total))
        return 1
    print("[PASS] @ro/cocos 门禁自检通过（%d/%d 条用例全部达到预期）" % (passed, total))
    return 0


if __name__ == "__main__":
    sys.exit(main())
