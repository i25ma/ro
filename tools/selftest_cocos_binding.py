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

import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

#: 变异要用到的几个路径（**只定义一次** —— 定义两次 = 两份真源 = 迟早漂）。
PY_GENERATOR = "tools/gen_plan_vectors.py"
KOTLIN_PLAN_LOADER = "core/kotlin/src/main/kotlin/com/ro/core/host/PlanLoader.kt"
KOTLIN_RO_ENUMS = "core/kotlin/src/main/kotlin/com/ro/core/RoEnums.kt"
SWIFT_PLAN_LOADER = "core/swift/Sources/RoCoreHost/PlanLoader.swift"
TS_PLAN = "core/bindings/cocos/src/plan.ts"
#: Rust 端的取值域常量（2026-11-05 起也进 constants 轮）。
RUST_LAYOUT = "crates/ro-plan-format/src/layout.rs"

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
    # ⚠️ **Kotlin 的冻结枚举在另一个文件里** —— 漏了它 →
    #    「constants」轮在临时树上直接报「找不到 kotlin 端的文件」→ **基线红**
    #    → 整套变异验证失去意义（而「基线红」会被误读成「变异没抓住」）。
    "core/kotlin/src/main/kotlin/com/ro/core/RoEnums.kt",
    "core/swift/Sources/RoCoreHost/PlanLoader.swift",
    ".github/workflows/ci.yml",
    # ---- 常量的**机器可读真源**这一层要读的文件（2026-11-05 新增）----------
    #
    # ⚠️ **漏了它们 → constants 轮在临时树上直接报「找不到真源」→ 基线红**
    #    → 整套变异验证失去意义（而「基线红」会被误读成「变异没抓住」）。
    "spec/plan-constants.json",
    "spec/orchestrator.schema.json",
    "spec/sdk-enum.json",
    "spec/adapter-enum.json",
    # ⚠️ **Rust 端也进 constants 轮了** → 临时树里必须有它的常量文件，
    #    漏了 → 「找不到 rust 端的文件」→ **基线红** → 整套变异验证失去意义。
    "crates/ro-plan-format/src/layout.rs",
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

def run_round(tree: str, round_name: str, report: str | None = None,
              reports: list[str] | None = None):
    cmd = [
        sys.executable,
        "-X",
        "utf8",
        os.path.join(tree, "tools", "check_cocos_binding.py"),
        round_name,
        "--root",
        tree,
    ]
    # ⚠️ **多份报告**（跨端对账）：`--report` 可重复给 →
    #    检查器会把每份报告各自与冻结 expect 对账，**并且**让各端之间互相对账。
    for one in (reports if reports is not None else ([report] if report is not None else [])):
        cmd += ["--report", one]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def read_report_rows(path: str) -> list[dict]:
    """读一份 runner 报告（JSON Lines）→ 逐行的对象。"""
    rows = []
    with io.open(path, "r", encoding="utf-8") as fh:
        for line in fh.read().split("\n"):
            if line.strip():
                rows.append(json.loads(line))
    return rows


def write_report_rows(rows: list[dict], path: str) -> None:
    """写一份 runner 报告（JSON Lines，UTF-8 无 BOM，LF 行尾）。"""
    with io.open(path, "w", encoding="utf-8", newline="") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")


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


# ---------------------------------------------------------------------------
# 取值域上界 / 合法位 / magic 的变异
# ---------------------------------------------------------------------------
#
# ⚠️ **每个新常量都要至少一条变异** ——
#    「加了常量但门禁不会红」= 补齐是**隐形**的（本仓反复踩的形状）。
#    而「变异自检必须真的能红」→ 每条都要有**实际结果**（红/绿 + 点名的常量名）。

def m_py_max_sdk_id(tree):
    """Python 的 MAX_SDK_ID 漂了（31 → 30）。"""
    patch(tree, PY_GENERATOR, "MAX_SDK_ID = 31", "MAX_SDK_ID = 30")


def m_ts_max_sdk_id(tree):
    """TypeScript 的 PLAN_MAX_SDK_ID 漂了（31 → 30）。"""
    patch(tree, TS_PLAN, "export const PLAN_MAX_SDK_ID = 31;",
          "export const PLAN_MAX_SDK_ID = 30;")


def m_kotlin_max_adapter_id(tree):
    """Kotlin 的 MAX_ADAPTER_ID 漂了（31 → 32）。"""
    patch(tree, KOTLIN_PLAN_LOADER, "private const val MAX_ADAPTER_ID = 31",
          "private const val MAX_ADAPTER_ID = 32")


def m_ts_rename_max_adapter_id(tree):
    """TypeScript 把 PLAN_MAX_ADAPTER_ID 改名了 → 那一端不再显式声明它。

    ⚠️ 这一条覆盖的是「**某端抽不到**」那条路径 ——
       改名 ≠ 值不一致（值还是 31）→ 只有「抽不到就报红」才能抓住它。
    """
    patch(tree, TS_PLAN, "export const PLAN_MAX_ADAPTER_ID = 31;",
          "export const PLAN_MAX_ADAPTER_ID_MAX = 31;")


def m_kotlin_requires_mask_allowed(tree):
    """Kotlin 的 REQUIRES_MASK_ALLOWED 漂了（0b11 → 0b1）。"""
    patch(tree, KOTLIN_PLAN_LOADER, "private const val REQUIRES_MASK_ALLOWED = 0b11",
          "private const val REQUIRES_MASK_ALLOWED = 0b1")


def m_ts_field_mask_allowed(tree):
    """TypeScript 的 FIELD_MASK_ALLOWED 漂了（0b1111 → 0b0111）。"""
    patch(tree, TS_PLAN, "const FIELD_MASK_ALLOWED = 0b1111;",
          "const FIELD_MASK_ALLOWED = 0b0111;")


def m_swift_dynamic_allowed_field_mask(tree):
    """Swift 的 dynamicAllowedFieldMask 漂了（0b1111 → 0b1011）。"""
    patch(tree, SWIFT_PLAN_LOADER,
          "public static let dynamicAllowedFieldMask: UInt32 = 0b1111",
          "public static let dynamicAllowedFieldMask: UInt32 = 0b1011")


def m_kotlin_trigger_count(tree):
    """Kotlin 的 RoTrigger.COUNT 漂了（4 → 5）。

    ⚠️ 锚点必须**带上前一行文档注释** —— `RoEnums.kt` 里**好几个** `object`
       各自有一个 `const val COUNT` → 只锚 `const val COUNT = 4` 会**抽错那个**。
    """
    patch(tree, KOTLIN_RO_ENUMS,
          "    /** 触发器总数（用于校验）。 */\n    const val COUNT = 4",
          "    /** 触发器总数（用于校验）。 */\n    const val COUNT = 5")


def m_ts_trigger_count(tree):
    """TypeScript 的 TRIGGER_COUNT 漂了（4 → 5）。"""
    patch(tree, TS_PLAN, "const TRIGGER_COUNT = 4;", "const TRIGGER_COUNT = 5;")


def m_kotlin_consent_mode_count(tree):
    """Kotlin 的 RoConsentMode.COUNT 漂了（3 → 4）。"""
    patch(tree, KOTLIN_RO_ENUMS,
          "    /** 模式总数（用于校验）。 */\n    const val COUNT = 3",
          "    /** 模式总数（用于校验）。 */\n    const val COUNT = 4")


def m_kotlin_condition_timeout_count(tree):
    """Kotlin 的 RoConditionTimeout.COUNT 漂了（2 → 3）。"""
    patch(tree, KOTLIN_RO_ENUMS,
          "    /** 策略总数（用于校验）。 */\n    const val COUNT = 2",
          "    /** 策略总数（用于校验）。 */\n    const val COUNT = 3")


def m_py_magic(tree):
    """Python 的 MAGIC 漂了（"ROPL" → "ROXX"）。"""
    patch(tree, PY_GENERATOR, 'MAGIC = b"ROPL"', 'MAGIC = b"ROXX"')


def m_kotlin_magic(tree):
    """Kotlin 的 MAGIC 漂了（"ROPL" → "ROXX"）。"""
    patch(tree, KOTLIN_PLAN_LOADER, 'const val MAGIC = "ROPL"',
          'const val MAGIC = "ROXX"')


def m_ts_magic(tree):
    """TypeScript 的 PLAN_MAGIC 漂了（"ROPL" → "ROXX"）。"""
    patch(tree, TS_PLAN, 'export const PLAN_MAGIC = "ROPL";',
          'export const PLAN_MAGIC = "ROXX";')


# ---------------------------------------------------------------------------
# Swift 端那 9 格（2026-11-04 从 `None` 补成抽取式）
# ---------------------------------------------------------------------------
#
# ⚠️ **每个新格子都要至少一条变异** ——
#    「Swift 声明了这个常量，但门禁不会红」= 补齐是**隐形**的。
#    → 而且必须**逐条**都有：9 条里漏 1 条，那 1 条就是没人守的。


def m_swift_static_header_size(tree):
    """Swift 的 staticHeaderSize 漂了（40 → 44）。"""
    patch(tree, SWIFT_PLAN_LOADER, "public static let staticHeaderSize = 40",
          "public static let staticHeaderSize = 44")


def m_swift_entry_size(tree):
    """Swift 的 entrySize 漂了（44 → 40）。"""
    patch(tree, SWIFT_PLAN_LOADER, "public static let entrySize = 44",
          "public static let entrySize = 40")


def m_swift_override_size(tree):
    """Swift 的 overrideSize 漂了（24 → 28）。"""
    patch(tree, SWIFT_PLAN_LOADER, "public static let overrideSize = 24",
          "public static let overrideSize = 28")


def m_swift_max_sdk_id(tree):
    """Swift 的 maxSdkId 漂了（31 → 30）。"""
    patch(tree, SWIFT_PLAN_LOADER, "public static let maxSdkId: UInt32 = 31",
          "public static let maxSdkId: UInt32 = 30")


def m_swift_max_adapter_id(tree):
    """Swift 的 maxAdapterId 漂了（31 → 32）。"""
    patch(tree, SWIFT_PLAN_LOADER, "public static let maxAdapterId: UInt32 = 31",
          "public static let maxAdapterId: UInt32 = 32")


def m_swift_requires_mask_allowed(tree):
    """Swift 的 requiresMaskAllowed 漂了（0b11 → 0b1）。"""
    patch(tree, SWIFT_PLAN_LOADER,
          "public static let requiresMaskAllowed: UInt32 = 0b11",
          "public static let requiresMaskAllowed: UInt32 = 0b1")


def m_swift_trigger_count(tree):
    """Swift 的 triggerCount 漂了（4 → 5）。"""
    patch(tree, SWIFT_PLAN_LOADER, "public static let triggerCount: UInt32 = 4",
          "public static let triggerCount: UInt32 = 5")


def m_swift_consent_mode_count(tree):
    """Swift 的 consentModeCount 漂了（3 → 4）。"""
    patch(tree, SWIFT_PLAN_LOADER, "public static let consentModeCount: UInt32 = 3",
          "public static let consentModeCount: UInt32 = 4")


def m_swift_condition_timeout_count(tree):
    """Swift 的 conditionTimeoutCount 漂了（2 → 3）。"""
    patch(tree, SWIFT_PLAN_LOADER,
          "public static let conditionTimeoutCount: UInt32 = 2",
          "public static let conditionTimeoutCount: UInt32 = 3")


def m_swift_rename_max_sdk_id(tree):
    """Swift 把 maxSdkId 改名了 → 那一端不再显式声明它。

    ⚠️ 这一条覆盖的是「**某端抽不到**」那条路径 ——
       改名 ≠ 值不一致（值还是 31）→ 只有「抽不到就报红」才能抓住它。
       （「值漂了」与「声明没了」是**两种**坏法，两条都要有。）
    """
    patch(tree, SWIFT_PLAN_LOADER, "public static let maxSdkId: UInt32 = 31",
          "public static let maxSdkIdMax: UInt32 = 31")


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


# ---------------------------------------------------------------------------
# 各端 plan runner 的单端校验接线（`check-plan-vectors.sh --only <端>`）
# ---------------------------------------------------------------------------
#
# ⚠️ **为什么这两组变异单独列**：
#    「每一端在**它自己的** CI 作业里跑自己的 runner」是新加的一层接线 ——
#    它一旦断了，那一端在 CI 上就**永远不跑**（而门禁照样全绿）→
#    → 必须有变异证明「断了真的会红」。


def m_ci_unwire_kotlin_plan_vectors(tree):
    """Kotlin 端 plan runner 的 CI 接线被删了。"""
    patch(
        tree,
        ".github/workflows/ci.yml",
        "        run: bash scripts/check-plan-vectors.sh --only kotlin\n",
        "",
    )


def m_ci_double_wire_kotlin_plan_vectors(tree):
    """Kotlin 端 plan runner 的 CI 接线接了两处。"""
    patch(
        tree,
        ".github/workflows/ci.yml",
        "        run: bash scripts/check-plan-vectors.sh --only kotlin\n",
        "        run: bash scripts/check-plan-vectors.sh --only kotlin\n"
        "        run: bash scripts/check-plan-vectors.sh --only kotlin\n",
    )


def m_ci_unwire_swift_plan_vectors(tree):
    """Swift 端 plan runner 的 CI 接线被删了。"""
    patch(
        tree,
        ".github/workflows/ci.yml",
        "        run: bash scripts/check-plan-vectors.sh --only swift\n",
        "",
    )


def m_ci_double_wire_swift_plan_vectors(tree):
    """Swift 端 plan runner 的 CI 接线接了两处。"""
    patch(
        tree,
        ".github/workflows/ci.yml",
        "        run: bash scripts/check-plan-vectors.sh --only swift\n",
        "        run: bash scripts/check-plan-vectors.sh --only swift\n"
        "        run: bash scripts/check-plan-vectors.sh --only swift\n",
    )


# ---------------------------------------------------------------------------
# 跨端对账（**多份报告**）的变异
# ---------------------------------------------------------------------------
#
# ⚠️ **为什么这些变异作用在「报告」上，而不是源码上**：
#    这一组要证明的是**门禁的新能力** —— `vectors` 轮能接**多份** runner 报告，
#    并让各端之间**互相对账**。
#    一份「坏报告」正是**某端 runner 坏了**在门禁眼里的样子 →
#    在这一层做变异，才是对着**新能力**开刀。
#
# ⚠️ **第二份报告从第一份派生**：本自检不重跑 Kotlin runner（那要一次 Gradle 构建）→
#    「另一端的报告」用同一份内容派生，再按用例改**一处** →
#    两份报告之间的差异**只有那一处** → 报红的原因只能是那一处。


def m_report_drop_line(rows):
    """少产出一条 → 那一族向量没人验证过。"""
    if len(rows) < 2:
        raise AssertionError("报告里没有足够的行可删")
    return rows[:-1]


def m_report_wrong_value(rows):
    """某条「加载成功」向量的字段值错了。"""
    for row in rows:
        result = row.get("result") or {}
        if result.get("kind") == "loaded" and (result.get("plan") or {}).get("entries"):
            result["plan"]["entries"][0]["priority"] = 4242
            return rows
    raise AssertionError("没有可篡改的 loaded 向量")


def m_report_wrong_field_name(rows):
    """某条向量的**字段名**写错了（camelCase 而不是契约的 snake_case）。"""
    for row in rows:
        result = row.get("result") or {}
        if result.get("kind") == "loaded" and "plan_id" in result:
            result["planId"] = result.pop("plan_id")
            return rows
    raise AssertionError("没有带 plan_id 的 loaded 向量")


def m_report_wrong_kind(rows):
    """某条「整份拒绝」的向量被当成了「加载成功」。"""
    for row in rows:
        result = row.get("result") or {}
        if result.get("kind") == "rejected":
            result["kind"] = "loaded"
            return rows
    raise AssertionError("没有 rejected 向量")


def m_report_reason_wording(rows):
    """只有 `reason` 的**措辞**不同（契约 §4：reason 的全文不是契约）。"""
    for row in rows:
        result = row.get("result") or {}
        if result.get("kind") == "rejected":
            result["reason"] = "【另一端的措辞】" + (result.get("reason") or "")
    return rows


#: **跨端对账**必须报红的用例：(名称, 期望输出里出现的理由, 报告变异函数)
MUST_FAIL_MULTI = [
    ("X1 第二份报告少了一条（那一族向量没人验证过）", "少了一条", m_report_drop_line),
    ("X2 第二份报告某条内容错了", "priority", m_report_wrong_value),
    ("X3 第二份报告某条的字段名写错了", "plan_id", m_report_wrong_field_name),
    ("X4 第二份报告某条的 kind 错了", "kind 不一致", m_report_wrong_kind),
]

#: **跨端对账**必须保持绿的对照：(名称, 报告变异函数)
#:
# ⚠️ N7/N8 是**误报边界** —— 会误报的门禁比没有门禁更坏：
#:   · N7：两份报告完全一致 → 必须绿；
#:   · N8：只有 `reason` 的措辞不同 → **必须绿**（契约 §4：reason 全文不是契约）。
MUST_PASS_MULTI = [
    ("N7 两份报告完全一致", lambda rows: rows),
    ("N8 两份报告只有拒绝理由的措辞不同", m_report_reason_wording),
]


# ---------------------------------------------------------------------------
# 2026-11-05：常量的**机器可读真源**这一层
# ---------------------------------------------------------------------------
#
# ⚠️ **这一层为什么必须有变异** ——
#    原来的 constants 轮只做「各端互比」：**四端一起漂成同一个错值，它抓不到**
#    （互比的基准是「其他端」，而其他端也可能一起错）→ **没有第三方锚点**。
#    新加的「对着真源比」如果**没有变异**，就无法证明它不是死模式。

PLAN_CONSTANTS = "spec/plan-constants.json"
ORCHESTRATOR_SCHEMA = "spec/orchestrator.schema.json"


def _mutate_constant_entry(tree, name, mutate):
    def apply(d):
        for entry in d.get("constants") or []:
            if entry.get("name") == name:
                mutate(entry)
                return
        raise AssertionError("真源表里没有常量 %r" % name)
    edit_json(tree, PLAN_CONSTANTS, apply)


def m_registry_value_drift(tree):
    """真源表里 `priority_max` 的**登记值**漂了（999 → 998）。"""
    _mutate_constant_entry(tree, "priority_max", lambda e: e.__setitem__("value", 998))


def m_registry_dead_entry(tree):
    """真源表里某条常量变成**死条目**（既无 sources 也无 anchored_by）。"""
    def mutate(entry):
        entry.pop("sources", None)
        entry.pop("anchored_by", None)
    _mutate_constant_entry(tree, "ms_max", mutate)


def m_registry_bad_pointer(tree):
    """真源表里 source 的 JSON 指针指错（解析不到）。"""
    _mutate_constant_entry(
        tree, "priority_max",
        lambda e: e["sources"][0].__setitem__(
            "pointer", "/properties/sdks/items/properties/priority/maximumXX"))


def m_registry_missing_entry(tree):
    """真源表里**少登记**了一条常量（constants 表有、真源表没有）。"""
    def apply(d):
        d["constants"] = [e for e in d.get("constants") or []
                          if e.get("name") != "priority_max"]
    edit_json(tree, PLAN_CONSTANTS, apply)


def m_registry_ambiguous_entry(tree):
    """真源表里某条常量**同时**有 sources 与 anchored_by（口径歧义）。

    ⚠️ **`sources` 必须是非空列表** ——
       守卫判的是 `if sources and anchored`（真值判断），
       写成 `[]` 就是**假值** → 那条守卫压根不会触发 →
       变异「看起来改了，其实什么也没测到」。
       （本条就是这么空转过一次：**断言空转 = 这条变异等于没写**。）
    """
    _mutate_constant_entry(
        tree, "magic",
        lambda e: e.__setitem__("sources", [{
            "file": ORCHESTRATOR_SCHEMA,
            "pointer": "/properties/sdks/items/properties/priority/maximum",
        }]))


def m_schema_priority_maximum_drift(tree):
    """**规范里的** `priority.maximum` 漂了（999 → 1000）——
    登记值必须被规范拽住，而不是反过来。"""
    def apply(d):
        d["$defs"]["sdkEntry"]["properties"]["priority"]["maximum"] = 1000
    edit_json(tree, ORCHESTRATOR_SCHEMA, apply)


def m_schema_ms_maximum_drift(tree):
    """**规范里的** 毫秒字段 `maximum` 漂了（2^31−1 → 2^31−2）。"""
    def apply(d):
        d["$defs"]["sdkEntry"]["properties"]["timeoutMs"]["maximum"] = 2147483646
    edit_json(tree, ORCHESTRATOR_SCHEMA, apply)


def m_registry_why_text(tree):
    """真源表里某条常量的 `why` 说明文字改了（**不参与判定** → 必须绿）。"""
    _mutate_constant_entry(
        tree, "magic", lambda e: e.__setitem__("why", "换了个说法，值没变。"))


# ---- 新增两个常量的**各端**漂移（每个新常量至少一条）------------------------

def m_py_priority_max(tree):
    """Python 的 PRIORITY_MAX 漂了（999 → 998）。"""
    patch(tree, PY_GENERATOR, "PRIORITY_MAX = 999", "PRIORITY_MAX = 998")


def m_kotlin_priority_max(tree):
    """Kotlin 的 PRIORITY_MAX 漂了（999 → 998）。"""
    patch(tree, KOTLIN_PLAN_LOADER, "const val PRIORITY_MAX = 999",
          "const val PRIORITY_MAX = 998")


def m_swift_priority_max(tree):
    """Swift 的 priorityMax 漂了（999 → 998）。"""
    patch(tree, SWIFT_PLAN_LOADER, "public static let priorityMax: UInt32 = 999",
          "public static let priorityMax: UInt32 = 998")


def m_ts_priority_max(tree):
    """TypeScript 的 PLAN_PRIORITY_MAX 漂了（999 → 998）。"""
    patch(tree, TS_PLAN, "export const PLAN_PRIORITY_MAX = 999;",
          "export const PLAN_PRIORITY_MAX = 998;")


def m_py_ms_max(tree):
    """Python 的 MS_MAX 漂了（2^31−1 → 2^31−2）。"""
    patch(tree, PY_GENERATOR, "MS_MAX = 2147483647", "MS_MAX = 2147483646")


def m_rust_priority_max(tree):
    """Rust 的 PRIORITY_MAX 漂了（999 → 998）。

    ⚠️ Rust 端的这一份是**构建端 + 解码端 + 服务端**共用的上界 ——
       它漂了，Rust 自己的测试**照样全绿**（一起漂 = 一起错）
       → 只有对着规范比才抓得到。
    """
    patch(tree, RUST_LAYOUT, "pub const PRIORITY_MAX: u32 = 999;",
          "pub const PRIORITY_MAX: u32 = 998;")


def m_rust_ms_max(tree):
    """Rust 的 MS_MAX 漂了（2^31−1 → 2^31−2）。"""
    patch(tree, RUST_LAYOUT, "pub const MS_MAX: u32 = 2_147_483_647;",
          "pub const MS_MAX: u32 = 2_147_483_646;")


def m_kotlin_ms_max(tree):
    """Kotlin 的 MS_MAX 漂了（2^31−1 → 2^31−2）。"""
    patch(tree, KOTLIN_PLAN_LOADER, "const val MS_MAX = 2147483647",
          "const val MS_MAX = 2147483646")


def m_swift_ms_max(tree):
    """Swift 的 msMax 漂了（2^31−1 → 2^31−2）。"""
    patch(tree, SWIFT_PLAN_LOADER, "public static let msMax: UInt32 = 2147483647",
          "public static let msMax: UInt32 = 2147483646")


def m_ts_ms_max(tree):
    """TypeScript 的 PLAN_MS_MAX 漂了（2^31−1 → 2^31−2）。"""
    patch(tree, TS_PLAN, "export const PLAN_MS_MAX = 2147483647;",
          "export const PLAN_MS_MAX = 2147483646;")


# ---- 2026-11-05：`deps_mask` 的上界（第五个端各一条）----------------------
#
# ⚠️ **为什么它和毫秒类字段一样要逐端一条变异** ——
#    `deps_mask` 的上界是「**放行还是拒绝**」的分界线：
#    一端把它写成 2^31−2 → 那个端**多拒绝**一份合法的计划
#    （`deps_mask = 2^31−1` 本身是合法的）→ 而「各端各写各的」根本发现不了。

def m_py_deps_mask_max(tree):
    """Python 的 DEPS_MASK_MAX 漂了（2^31−1 → 2^31−2）。"""
    patch(tree, PY_GENERATOR, "DEPS_MASK_MAX = 2147483647",
          "DEPS_MASK_MAX = 2147483646")


def m_kotlin_deps_mask_max(tree):
    """Kotlin 的 DEPS_MASK_MAX 漂了（2^31−1 → 2^31−2）。"""
    patch(tree, KOTLIN_PLAN_LOADER, "const val DEPS_MASK_MAX = 2147483647",
          "const val DEPS_MASK_MAX = 2147483646")


def m_swift_deps_mask_max(tree):
    """Swift 的 depsMaskMax 漂了（2^31−1 → 2^31−2）。"""
    patch(tree, SWIFT_PLAN_LOADER, "public static let depsMaskMax: UInt32 = 2147483647",
          "public static let depsMaskMax: UInt32 = 2147483646")


def m_ts_deps_mask_max(tree):
    """TypeScript 的 PLAN_DEPS_MASK_MAX 漂了（2^31−1 → 2^31−2）。"""
    patch(tree, TS_PLAN, "export const PLAN_DEPS_MASK_MAX = 2147483647;",
          "export const PLAN_DEPS_MASK_MAX = 2147483646;")


def m_rust_deps_mask_max(tree):
    """Rust 的 DEPS_MASK_MAX 漂了（2^31−1 → 2^31−2）。

    ⚠️ Rust 端的这一份是**构建端 + 解码端 + 服务端**共用的上界 ——
       它漂了，Rust 自己的测试**照样全绿**（一起漂 = 一起错）
       → 只有对着真源表比才抓得到。
    """
    patch(tree, RUST_LAYOUT, "pub const DEPS_MASK_MAX: u32 = 2_147_483_647;",
          "pub const DEPS_MASK_MAX: u32 = 2_147_483_646;")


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
    # ---- 取值域上界 / 合法位 / magic（每个新常量至少一条）--------------------
    ("C4 Python 的 MAX_SDK_ID 漂了", "constants", "max_sdk_id", m_py_max_sdk_id),
    ("C5 TypeScript 的 PLAN_MAX_SDK_ID 漂了", "constants", "max_sdk_id", m_ts_max_sdk_id),
    ("C6 Kotlin 的 MAX_ADAPTER_ID 漂了", "constants", "max_adapter_id",
     m_kotlin_max_adapter_id),
    ("C7 TypeScript 把 PLAN_MAX_ADAPTER_ID 改名了（该端不再声明它）", "constants",
     "max_adapter_id", m_ts_rename_max_adapter_id),
    ("C8 Kotlin 的 REQUIRES_MASK_ALLOWED 漂了", "constants", "requires_mask_allowed",
     m_kotlin_requires_mask_allowed),
    ("C9 TypeScript 的 FIELD_MASK_ALLOWED 漂了", "constants", "field_mask_allowed",
     m_ts_field_mask_allowed),
    ("C10 Swift 的 dynamicAllowedFieldMask 漂了", "constants", "field_mask_allowed",
     m_swift_dynamic_allowed_field_mask),
    ("C11 Kotlin 的 RoTrigger.COUNT 漂了", "constants", "trigger_count",
     m_kotlin_trigger_count),
    ("C12 TypeScript 的 TRIGGER_COUNT 漂了", "constants", "trigger_count",
     m_ts_trigger_count),
    ("C13 Kotlin 的 RoConsentMode.COUNT 漂了", "constants", "consent_mode_count",
     m_kotlin_consent_mode_count),
    ("C14 Kotlin 的 RoConditionTimeout.COUNT 漂了", "constants",
     "on_condition_timeout_count", m_kotlin_condition_timeout_count),
    ("C15 Python 的 MAGIC 漂了", "constants", "magic", m_py_magic),
    ("C16 Kotlin 的 MAGIC 漂了", "constants", "magic", m_kotlin_magic),
    ("C17 TypeScript 的 PLAN_MAGIC 漂了", "constants", "magic", m_ts_magic),
    # ---- Swift 端那 9 格（2026-11-04 从 `None` 补成抽取式）--------------------
    ("C18 Swift 的 staticHeaderSize 漂了", "constants", "static_header_size",
     m_swift_static_header_size),
    ("C19 Swift 的 entrySize 漂了", "constants", "entry_size", m_swift_entry_size),
    ("C20 Swift 的 overrideSize 漂了", "constants", "override_size",
     m_swift_override_size),
    ("C21 Swift 的 maxSdkId 漂了", "constants", "max_sdk_id", m_swift_max_sdk_id),
    ("C22 Swift 的 maxAdapterId 漂了", "constants", "max_adapter_id",
     m_swift_max_adapter_id),
    ("C23 Swift 的 requiresMaskAllowed 漂了", "constants", "requires_mask_allowed",
     m_swift_requires_mask_allowed),
    ("C24 Swift 的 triggerCount 漂了", "constants", "trigger_count",
     m_swift_trigger_count),
    ("C25 Swift 的 consentModeCount 漂了", "constants", "consent_mode_count",
     m_swift_consent_mode_count),
    ("C26 Swift 的 conditionTimeoutCount 漂了", "constants",
     "on_condition_timeout_count", m_swift_condition_timeout_count),
    ("C27 Swift 把 maxSdkId 改名了（该端不再声明它）", "constants",
     "max_sdk_id", m_swift_rename_max_sdk_id),
    # ---- 2026-11-05：新增两个取值域上界常量（每个端至少一条）----------------
    ("C28 Python 的 PRIORITY_MAX 漂了", "constants", "priority_max", m_py_priority_max),
    ("C29 Kotlin 的 PRIORITY_MAX 漂了", "constants", "priority_max", m_kotlin_priority_max),
    ("C30 Swift 的 priorityMax 漂了", "constants", "priority_max", m_swift_priority_max),
    ("C31 TypeScript 的 PLAN_PRIORITY_MAX 漂了", "constants", "priority_max",
     m_ts_priority_max),
    ("C32 Python 的 MS_MAX 漂了", "constants", "ms_max", m_py_ms_max),
    ("C33 Kotlin 的 MS_MAX 漂了", "constants", "ms_max", m_kotlin_ms_max),
    ("C34 Swift 的 msMax 漂了", "constants", "ms_max", m_swift_ms_max),
    ("C35 TypeScript 的 PLAN_MS_MAX 漂了", "constants", "ms_max", m_ts_ms_max),
    # ---- 2026-11-05：常量的**机器可读真源**这一层 --------------------------
    #
    # ⚠️ 这几条是 A4 的**全部意义**所在：
    #    没有它们，「四端一起漂成同一个错值」永远抓不到。
    ("C36 真源表里 priority_max 的登记值漂了", "constants",
     "真源对不上", m_registry_value_drift),
    ("C37 真源表里 ms_max 变成死条目（既无 sources 也无 anchored_by）", "constants",
     "死条目", m_registry_dead_entry),
    ("C38 真源表里 source 的 JSON 指针指错", "constants",
     "解析失败", m_registry_bad_pointer),
    ("C39 真源表里少登记了一条常量", "constants",
     "没有登记进", m_registry_missing_entry),
    ("C40 真源表里某条常量同时有 sources 与 anchored_by", "constants",
     "口径歧义", m_registry_ambiguous_entry),
    ("C41 **规范里的** priority.maximum 漂了（登记值必须被规范拽住）", "constants",
     "真源对不上", m_schema_priority_maximum_drift),
    ("C42 **规范里的** 毫秒字段 maximum 漂了", "constants",
     "真源对不上", m_schema_ms_maximum_drift),
    # ---- 2026-11-05：Rust 端也进 constants 轮 --------------------------------
    #
    # ⚠️ 这一端是**构建端 + 解码端 + 服务端**共用的上界 ——
    #    它漂了，Rust 自己的测试**照样全绿**（一起漂 = 一起错）→
    #    所以它比别的端**更需要**第三方锚点。
    ("C43 Rust 的 PRIORITY_MAX 漂了", "constants", "priority_max", m_rust_priority_max),
    ("C44 Rust 的 MS_MAX 漂了", "constants", "ms_max", m_rust_ms_max),
    # ---- 2026-11-05：`deps_mask` 的上界（逐端各一条）------------------------
    #
    # ⚠️ **第五个端（Rust）更要紧** ——
    #    它是**构建端 + 解码端 + 服务端**共用的上界；
    #    它漂了，Rust 自己的测试**照样全绿**（一起漂 = 一起错）。
    ("C45 Python 的 DEPS_MASK_MAX 漂了", "constants", "deps_mask_max", m_py_deps_mask_max),
    ("C46 Kotlin 的 DEPS_MASK_MAX 漂了", "constants", "deps_mask_max", m_kotlin_deps_mask_max),
    ("C47 Swift 的 depsMaskMax 漂了", "constants", "deps_mask_max", m_swift_deps_mask_max),
    ("C48 TypeScript 的 PLAN_DEPS_MASK_MAX 漂了", "constants", "deps_mask_max", m_ts_deps_mask_max),
    ("C49 Rust 的 DEPS_MASK_MAX 漂了", "constants", "deps_mask_max", m_rust_deps_mask_max),
    ("P1 包多了一个运行时依赖", "package", "运行时依赖", m_pkg_add_dependency),
    ("P2 包不再是 private", "package", "private", m_pkg_not_private),
    ("P3 src 里 import 了 node:*", "package", "node:", m_src_import_node),
    ("P4 src 里 import 了 cc", "package", "cc", m_src_import_cc),
    ("P5 src 里用了 process.*", "package", "process.", m_src_use_process),
    ("P6 跨包 ABI 引用路径漂了", "package", "abi.ts", m_src_abi_path),
    ("W1 CI 接线被删了", "wiring", "没接进流水线", m_ci_unwire),
    ("W2 CI 接线接了两处", "wiring", "2 处", m_ci_double_wire),
    ("W3 Kotlin 端 plan runner 的 CI 接线被删了", "wiring",
     "check-plan-vectors.sh --only kotlin", m_ci_unwire_kotlin_plan_vectors),
    ("W4 Kotlin 端 plan runner 的 CI 接线接了两处", "wiring",
     "2 处", m_ci_double_wire_kotlin_plan_vectors),
    ("W5 Swift 端 plan runner 的 CI 接线被删了", "wiring",
     "check-plan-vectors.sh --only swift", m_ci_unwire_swift_plan_vectors),
    ("W6 Swift 端 plan runner 的 CI 接线接了两处", "wiring",
     "2 处", m_ci_double_wire_swift_plan_vectors),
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
    # ⚠️ 下面三条覆盖「新加的那批常量」的**误报边界** ——
    #    会误报的门禁比没有门禁更坏。
    ("N4 在 Kotlin 枚举的 object 里加一段含花括号的无害注释", "constants",
     lambda tree: patch(
         tree, KOTLIN_RO_ENUMS,
         "    /** 触发器总数（用于校验）。 */\n    const val COUNT = 4",
         "    /** 触发器总数（用于校验）。 */\n"
         "    // 这是一段无害的注释，里面有个 } 花括号。\n"
         "    const val COUNT = 4")),
    ("N5 在 Swift 里加一段无害注释（该端声明的那批常量不该被注释影响）",
     "constants",
     lambda tree: append_to(tree, SWIFT_PLAN_LOADER, "\n// 这是一段无害的注释。\n")),
    ("N6 在 TypeScript 里加一行被注释掉的常量声明", "constants",
     lambda tree: append_to(tree, TS_PLAN, "\n// const TRIGGER_COUNT = 4;\n")),
    # ⚠️ 下面这条覆盖「**注释行不算接线**」那条规则 ——
    #    注释里提到那条命令**不等于**接了线 → 必须绿（否则会误报）。
    ("N9 在 ci.yml 里加一段注释提到那条命令（注释不算接线）", "wiring",
     lambda tree: append_to(
         tree, ".github/workflows/ci.yml",
         "\n# 备注：scripts/check-plan-vectors.sh --only kotlin 与 --only swift "
         "分别在 kotlin / swift 作业里跑。\n")),
    # ⚠️ 下面这条覆盖「真源表里**说明文字**不参与判定」——
    #    `why` 只是给人看的 → 改它必须绿（否则会误报）。
    ("N10 真源表里某条常量的 why 说明文字改了", "constants", m_registry_why_text),
]


def main() -> int:
    node = find_node()
    if node is None:
        print("[FAIL] 找不到 node —— vectors 轮的变异**无法验证**。"
              "（门禁本身在没 node 时会整体 SKIP 并点名由 CI 闭合；"
              "但自检跑到这里说明环境与预期不符。）")
        return 1

    hits = 0
    # ⚠️ **基线也算一条** —— 「未变异的树全绿」是其余用例**有意义**的前提。
    #    基线红 → 整套变异验证失去意义（而「基线红」会被误读成「变异没抓住」）。
    total = len(MUST_FAIL) + len(MUST_PASS) + len(MUST_FAIL_MULTI) + len(MUST_PASS_MULTI) + 2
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

        # ---- 基线：**两份一致**的报告必须也全绿 --------------------------
        # ⚠️ 这是「跨端对账（多份报告）」这一格的基线 ——
        #    两份报告一模一样时判红 = 门禁在**误报**（会误报的门禁比没有门禁更坏）。
        baseline_second = os.path.join(tmp, "baseline-second.jsonl")
        write_report_rows(read_report_rows(report), baseline_second)
        rc, out = run_round(pristine, "vectors", reports=[report, baseline_second])
        if rc != 0:
            print("[FAIL] 基线：两份**一致**的报告在 vectors 轮就红了 —— 互相对账判据有问题")
            print(out)
            return 1
        passed += 1
        print("[PASS] 基线：两份一致的报告在 vectors 轮全绿")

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

        # ---- 跨端对账（多份报告）：必须报红 --------------------------------
        #
        # ⚠️ **这一组证明的是门禁的新能力**：`vectors` 轮能接**多份** runner 报告，
        #    并让各端之间互相对账 → 「某端的报告少了一条 / 内容错了」必须当场报红。
        for name, marker, mutate_report in MUST_FAIL_MULTI:
            tree = os.path.join(tmp, "multi-%02d" % (hits + 1))
            shutil.copytree(pristine, tree, dirs_exist_ok=True)
            first = os.path.join(tmp, "multi-first-%02d.jsonl" % (hits + 1))
            second = os.path.join(tmp, "multi-second-%02d.jsonl" % (hits + 1))
            rc_run, out_run = make_report(tree, node, first)
            if rc_run != 0:
                print("[FAIL] %s：TS runner 自己崩了" % name)
                print(out_run[:600])
                hits += 1
                continue
            try:
                rows = mutate_report(read_report_rows(first))
            except AssertionError as exc:
                print("[FAIL] %s：变异没能施加（%s）" % (name, exc))
                hits += 1
                continue
            write_report_rows(rows, second)
            rc_chk, out_chk = run_round(tree, "vectors", reports=[first, second])
            if rc_chk == 0:
                print("[FAIL] %s：守卫**没有报红** —— 这一条断言是空转的" % name)
                hits += 1
                continue
            if marker not in out_chk:
                print("[FAIL] %s：守卫报红了，但**没点名正确的理由**"
                      "（期望输出里出现 %r）" % (name, marker))
                print(out_chk[:600])
                hits += 1
                continue
            passed += 1
            print("[PASS] %s：报红且点名了「%s」" % (name, marker))

        # ---- 跨端对账（多份报告）：必须保持绿 --------------------------------
        for name, mutate_report in MUST_PASS_MULTI:
            tree = os.path.join(tmp, "multi-neg-%02d" % (passed + 1))
            shutil.copytree(pristine, tree, dirs_exist_ok=True)
            first = os.path.join(tmp, "multi-neg-first-%02d.jsonl" % (passed + 1))
            second = os.path.join(tmp, "multi-neg-second-%02d.jsonl" % (passed + 1))
            rc_run, out_run = make_report(tree, node, first)
            if rc_run != 0:
                print("[FAIL] %s：TS runner 自己崩了" % name)
                hits += 1
                continue
            try:
                rows = mutate_report(read_report_rows(first))
            except AssertionError as exc:
                print("[FAIL] %s：对照没能施加（%s）" % (name, exc))
                hits += 1
                continue
            write_report_rows(rows, second)
            rc_chk, out_chk = run_round(tree, "vectors", reports=[first, second])
            if rc_chk != 0:
                print("[FAIL] %s：守卫**误报**了 —— 会误报的门禁比没有门禁更坏" % name)
                print(out_chk[:600])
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
