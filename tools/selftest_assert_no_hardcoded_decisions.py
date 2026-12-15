#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# =============================================================================
# selftest_assert_no_hardcoded_decisions.py —— 断言 ② 门禁的**变异自检**
#
# ## 它证明什么
# -------------
# 门禁全绿**不等于**它真的会红。`scripts/assert-no-hardcoded-decisions.sh`
# 调 `scripts/lib/specscan.py` 做两件事：
#   ②-A  `spec/*.json` 的字段名里不许有经验判断类名字；
#   ②-B  `core/` 与 `adapters/` 的源码里不许有按 SDK 的硬编码排期决策。
#
# 本自检把门禁与扫描器拷进临时树，逐条注入缺陷后要求：
#   ① 门禁当场报红（退出码 1）；
#   ② **只红一条**断言（另一条仍打印 `[PASS]`）；
#   ③ **恰好一条 `HIT` 行**，并点名正确的理由
#      （`forbidden-key` / `per-sdk-branch` / `hardcoded-table` /
#        `sdk-enum-unavailable` / `empty-scan` / `json-parse-error`）；
#   ④ 负向对照（合法写法）必须保持绿 —— 会误报的门禁比没有门禁更坏。
#
# ## 为什么必须用哨兵断开回边
# --------------------------
# 门禁末尾会调用本自检；本自检又执行**门禁本身** → 不加哨兵就是无限递归
# （症状是临时树里报「找不到自检脚本」，看着像路径传错了）。
# 门禁见到 `RO_HARDCODED_SELFTEST=0` 就跳过自检；另有 `RO_HARDCODED_SELFTEST_DEPTH`
# 深度守卫，哨兵被摘掉时当场报红而不是无声套娃（由本自检的 S1 变异验证）。
#
# 用法：python tools/selftest_assert_no_hardcoded_decisions.py [仓库根]
# 退出码：0 = 全部用例符合预期；1 = 有用例逃过或误报。
# =============================================================================
from __future__ import annotations

import io
import os
import shutil
import subprocess
import sys
import tempfile

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

GATE_REL = os.path.join("scripts", "assert-no-hardcoded-decisions.sh")
NEEDED = (
    os.path.join("scripts", "assert-no-hardcoded-decisions.sh"),
    os.path.join("scripts", "lib", "common.sh"),
    os.path.join("scripts", "lib", "specscan.py"),
)

# ---------------------------------------------------------------------------
# 假仓库的默认内容（基线）
# ---------------------------------------------------------------------------

# `$comment` 里**真的写了** `init_cost` / `suggested_trigger`：
# ②-A 只看字段名，不看说明文字 —— 这条注释同时是「不许误报」的对照。
SDK_ENUM = """{
  "$comment": "init_cost / suggested_trigger / regional_risk 是云端判断，不进 spec；只检查字段名，说明文字不算违规",
  "version": 1,
  "sdks": [
    {"sdk_id": 0, "id": "appsflyer"},
    {"sdk_id": 1, "id": "max"},
    {"sdk_id": 2, "id": "adjust"}
  ]
}
"""

CLEAN_CORE = """package ro.core

fun clean(plan: List<String>): List<String> = plan.sorted()

val note = "sdk_id == 0 is data, not a branch"
"""

CLEAN_ADAPTERS = """export function noop(): void {
  // nothing to see here
}
"""


def base_files(core: str | None = CLEAN_CORE,
               adapters: str | None = CLEAN_ADAPTERS,
               extra: dict[str, str] | None = None) -> dict[str, str | None]:
    files: dict[str, str | None] = {
        "spec/sdk-enum.json": SDK_ENUM,
        "core/Clean.kt": core,
        "adapters/Clean.ts": adapters,
    }
    if extra:
        files.update(extra)
    return files


def mutate_remove_sentinel(work: str) -> None:
    """把门禁的递归哨兵判断改坏（`if ... then` → `if false then`）。"""
    path = os.path.join(work, GATE_REL)
    with io.open(path, "r", encoding="utf-8", newline="") as fh:
        text = fh.read()
    old = 'if [ "${RO_HARDCODED_SELFTEST:-1}" != "1" ]; then'
    if text.count(old) != 1:
        raise AssertionError("哨兵行出现 %d 次（期望 1 次）：%s" % (text.count(old), old))
    text = text.replace(old, "if false; then")
    with io.open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write(text)


# ---------------------------------------------------------------------------
# 用例表
# ---------------------------------------------------------------------------
#
# 每条负向用例必须：
#   · rc == 1；
#   · `[FAIL]` 行恰好 1 条（**只红一条**）；
#   · `HIT` 行恰好 1 条，并点名正确的理由；
#   · 另一条子断言仍然 `[PASS]`（证明确实只红了该红的那条）。
#
# 每条对照用例必须：rc == 0、无 `[FAIL]`、无 `HIT`、两条子断言全 `[PASS]`。

A_FAIL = "断言 ②-A 失败"
B_FAIL = "断言 ②-B 失败"
A_PASS = "[PASS] 断言 ②-A 通过"
B_PASS = "[PASS] 断言 ②-B 通过"

CASES = [
    # ---------------- 基线 ----------------
    {
        "id": "B0",
        "name": "干净假仓库 → 必须绿（基线；不绿的话后面全都不可信）",
        "files": base_files(),
        "rc": 0,
        "fails": 0,
        "hits": 0,
        "must": [
            A_PASS, B_PASS,
            "SCAN\tfiles=1\thits=0",
            "SCAN\tfiles=2\thits=0",
        ],
        "must_not": [],
    },
    # ---------------- ②-A 字段名 ----------------
    {
        "id": "A1",
        "name": "spec 顶层出现精确禁用字段 init_cost → ②-A 必须报红并点名",
        "files": base_files(extra={
            "spec/extra.json": '{"version": 1, "init_cost": 7}\n',
        }),
        "rc": 1,
        "fails": 1,
        "hits": 1,
        "must": [
            "HIT\textra.json\t$.init_cost\tforbidden-key\tinit_cost",
            "[FAIL] " + A_FAIL,
            B_PASS,
        ],
        "must_not": ["[FAIL] " + B_FAIL],
    },
    {
        "id": "A2",
        "name": "嵌套对象 + 数组里的 suggested_trigger → 必须递归抓到并给全路径",
        "files": base_files(extra={
            "spec/extra.json":
                '{"nodes": [{"meta": {"suggested_trigger": "first_frame"}}]}\n',
        }),
        "rc": 1,
        "fails": 1,
        "hits": 1,
        "must": [
            "HIT\textra.json\t$.nodes[0].meta.suggested_trigger\tforbidden-key\tsuggested_trigger",
            "[FAIL] " + A_FAIL,
            B_PASS,
        ],
        "must_not": ["[FAIL] " + B_FAIL],
    },
    {
        "id": "A3",
        "name": "前缀形式 recommendation_priority（recommend*）→ 必须报红",
        "files": base_files(extra={
            "spec/extra.json": '{"ranking": {"recommendation_priority": 3}}\n',
        }),
        "rc": 1,
        "fails": 1,
        "hits": 1,
        "must": [
            "HIT\textra.json\t$.ranking.recommendation_priority\tforbidden-key\trecommendation_priority",
            "[FAIL] " + A_FAIL,
            B_PASS,
        ],
        "must_not": ["[FAIL] " + B_FAIL],
    },
    {
        "id": "A4",
        "name": "大小写变体 Init_Cost → 必须报红（匹配不区分大小写）",
        "files": base_files(extra={
            "spec/extra.json": '{"Init_Cost": 9}\n',
        }),
        "rc": 1,
        "fails": 1,
        "hits": 1,
        "must": [
            "HIT\textra.json\t$.Init_Cost\tforbidden-key\tInit_Cost",
            "[FAIL] " + A_FAIL,
            B_PASS,
        ],
        "must_not": ["[FAIL] " + B_FAIL],
    },
    {
        "id": "A5",
        "name": "非法 JSON → 必须报红并点名 json-parse-error（不许静默吞掉）",
        "files": base_files(extra={
            "spec/broken.json": "{ not valid json\n",
        }),
        "rc": 1,
        "fails": 1,
        "hits": 1,
        "must": [
            "HIT\tbroken.json\t-\tjson-parse-error",
            "[FAIL] " + A_FAIL,
            B_PASS,
        ],
        "must_not": ["[FAIL] " + B_FAIL],
    },
    {
        "id": "A6",
        "name": "对照：$comment 与普通字段里提到禁用词 → 不许误报（只看字段名）",
        "files": base_files(extra={
            "spec/extra.json":
                '{"$comment": "init_cost / suggested_trigger / regional_risk 只能留在云端",'
                ' "init_anchors": [], "priority": 1, "region": "us"}\n',
        }),
        "rc": 0,
        "fails": 0,
        "hits": 0,
        "must": [A_PASS, B_PASS],
        "must_not": ["[FAIL]"],
    },
    # ---------------- ②-B 按 SDK 分支 ----------------
    {
        "id": "B1",
        "name": "Kotlin when (\"appsflyer\") 直接按 SDK 名字分支 → ②-B 必须报红",
        "files": base_files(core=(
            'fun pick(): Int = when ("appsflyer") {\n'
            "    1 -> 1\n"
            "    else -> 0\n"
            "}\n"
        )),
        "rc": 1,
        "fails": 1,
        "hits": 1,
        "must": [
            'when ("appsflyer")',
            "\tper-sdk-branch\t",
            "[FAIL] " + B_FAIL,
            A_PASS,
        ],
        "must_not": ["[FAIL] " + A_FAIL],
    },
    {
        "id": "B2",
        "name": "Swift case \"max\": 按 SDK 名字分支 → 必须报红",
        "files": base_files(adapters=(
            "func pick(_ name: String) -> Int {\n"
            "    switch name {\n"
            '    case "max":\n'
            "        return 1\n"
            "    default:\n"
            "        return 0\n"
            "    }\n"
            "}\n"
        )),
        "rc": 1,
        "fails": 1,
        "hits": 1,
        "must": [
            'case "max":',
            "\tper-sdk-branch\t",
            "[FAIL] " + B_FAIL,
            A_PASS,
        ],
        "must_not": ["[FAIL] " + A_FAIL],
    },
    {
        "id": "B3",
        "name": "TS 里 == \"adjust\" 按 SDK 名字比较 → 必须报红",
        "files": base_files(adapters=(
            "export function isTarget(name: string): boolean {\n"
            '  return name == "adjust";\n'
            "}\n"
        )),
        "rc": 1,
        "fails": 1,
        "hits": 1,
        "must": [
            '== "adjust"',
            "\tper-sdk-branch\t",
            "[FAIL] " + B_FAIL,
            A_PASS,
        ],
        "must_not": ["[FAIL] " + A_FAIL],
    },
    {
        "id": "B4",
        "name": "Kotlin sdkId == 0 数字比较 → 必须报红",
        "files": base_files(core=(
            "fun start(sdkId: Int): Boolean {\n"
            "    return sdkId == 0\n"
            "}\n"
        )),
        "rc": 1,
        "fails": 1,
        "hits": 1,
        "must": [
            "sdkId == 0",
            "\tper-sdk-branch\t",
            "[FAIL] " + B_FAIL,
            A_PASS,
        ],
        "must_not": ["[FAIL] " + A_FAIL],
    },
    {
        "id": "B5",
        "name": "TS 里 sdk_id == 2 下划线形式数字比较 → 必须报红",
        "files": base_files(adapters=(
            "export function pick(sdk_id: number): boolean {\n"
            "  return sdk_id == 2;\n"
            "}\n"
        )),
        "rc": 1,
        "fails": 1,
        "hits": 1,
        "must": [
            "sdk_id == 2",
            "\tper-sdk-branch\t",
            "[FAIL] " + B_FAIL,
            A_PASS,
        ],
        "must_not": ["[FAIL] " + A_FAIL],
    },
    {
        "id": "B6",
        "name": "Kotlin when (sdkId) { 0 -> ... } 分派 → 必须报红",
        "files": base_files(core=(
            "fun dispatch(sdkId: Int): Int = when (sdkId) {\n"
            "    0 -> 1\n"
            "    else -> 0\n"
            "}\n"
        )),
        "rc": 1,
        "fails": 1,
        "hits": 1,
        "must": [
            "0 -> 1",
            "\tper-sdk-branch\t",
            "[FAIL] " + B_FAIL,
            A_PASS,
        ],
        "must_not": ["[FAIL] " + A_FAIL],
    },
    {
        "id": "B7",
        "name": "Swift switch sdkId { case 0: ... }（无括号）→ 必须报红",
        "files": base_files(core=(
            "func dispatch(sdkId: Int) -> Int {\n"
            "    switch sdkId {\n"
            "    case 0:\n"
            "        return 1\n"
            "    default:\n"
            "        return 0\n"
            "    }\n"
            "}\n"
        )),
        "rc": 1,
        "fails": 1,
        "hits": 1,
        "must": [
            "case 0:",
            "\tper-sdk-branch\t",
            "[FAIL] " + B_FAIL,
            A_PASS,
        ],
        "must_not": ["[FAIL] " + A_FAIL],
    },
    {
        "id": "B8",
        "name": "Kotlin when (name) { \"appsflyer\" -> ... } 分支臂 → 必须报红",
        "files": base_files(core=(
            "fun choose(name: String): Int = when (name) {\n"
            '    "appsflyer" -> 1\n'
            "    else -> 0\n"
            "}\n"
        )),
        "rc": 1,
        "fails": 1,
        "hits": 1,
        "must": [
            '"appsflyer" -> 1',
            "\tper-sdk-branch\t",
            "[FAIL] " + B_FAIL,
            A_PASS,
        ],
        "must_not": ["[FAIL] " + A_FAIL],
    },
    {
        "id": "B9",
        "name": "多个 SDK 名 + priority 并存的硬编码表 → 必须报红并点名表里的 SDK",
        "files": base_files(adapters=(
            "export const ORDER = {\n"
            '  "appsflyer": { priority: 1 },\n'
            '  "adjust": { priority: 2 },\n'
            "};\n"
        )),
        "rc": 1,
        "fails": 1,
        "hits": 1,
        "must": [
            "hardcoded-table\tsdk=adjust,appsflyer",
            "[FAIL] " + B_FAIL,
            A_PASS,
        ],
        "must_not": ["[FAIL] " + A_FAIL],
    },
    # ---------------- 空转 / 枚举表不可用 ----------------
    {
        "id": "B10",
        "name": "sdk-enum.json 合法但 sdks 为空 → ②-B 必须报红（不许静默判绿）",
        "files": base_files(extra={
            "spec/sdk-enum.json": '{"version": 1, "sdks": []}\n',
        }),
        "rc": 1,
        "fails": 1,
        "hits": 1,
        "must": [
            "sdk-enum-unavailable",
            "[FAIL] " + B_FAIL,
            A_PASS,
        ],
        "must_not": ["[FAIL] " + A_FAIL],
    },
    {
        "id": "B11",
        "name": "core/ 与 adapters/ 存在但没有任何可扫描源码 → 空转必须报红",
        "files": {"spec/sdk-enum.json": SDK_ENUM},
        "dirs": ("core", "adapters"),
        "rc": 1,
        "fails": 1,
        "hits": 1,
        "must": [
            "empty-scan",
            "SCAN\tfiles=0\thits=1",
            "[FAIL] " + B_FAIL,
            A_PASS,
        ],
        "must_not": ["[FAIL] " + A_FAIL],
    },
    # ---------------- 负向对照（合法写法不许误报） ----------------
    {
        "id": "C1",
        "name": "对照：字符串字面量里的 sdkId == 0 不算分支 → 必须绿",
        "files": base_files(core=(
            "package ro.core\n\n"
            'fun note(): String = "sdkId == 0 and sdk_id == 2 are data, not branches"\n'
        )),
        "rc": 0,
        "fails": 0,
        "hits": 0,
        "must": [A_PASS, B_PASS],
        "must_not": ["[FAIL]"],
    },
    {
        "id": "C2",
        "name": "对照：未知 SDK 数字 id（99）不构成按 SDK 分支 → 必须绿",
        "files": base_files(core=(
            "fun probe(sdkId: Int): Int = when (sdkId) {\n"
            "    99 -> 1\n"
            "    else -> 0\n"
            "}\n"
            "\n"
            "fun probe2(sdkId: Int): Boolean = sdkId == 99\n"
        )),
        "rc": 0,
        "fails": 0,
        "hits": 0,
        "must": [A_PASS, B_PASS],
        "must_not": ["[FAIL]"],
    },
    {
        "id": "C3",
        "name": "对照：只有一个 SDK 名 + priority 不成「表」→ 必须绿",
        "files": base_files(adapters=(
            "export const CFG = {\n"
            '  "appsflyer": { priority: 1 },\n'
            "};\n"
        )),
        "rc": 0,
        "fails": 0,
        "hits": 0,
        "must": [A_PASS, B_PASS],
        "must_not": ["[FAIL]"],
    },
    {
        "id": "C4",
        "name": "对照：非源码扩展名（.md）里写分支字样 → 不扫，必须绿",
        "files": base_files(extra={
            "core/NOTES.md":
                'when ("appsflyer") and sdkId == 0 are prose, not code\n',
        }),
        "rc": 0,
        "fails": 0,
        "hits": 0,
        "must": [A_PASS, B_PASS, "SCAN\tfiles=2\thits=0"],
        "must_not": ["[FAIL]"],
    },
    {
        "id": "C5",
        "name": "对照：build/ 生成目录里的分支字样 → 按设计跳过，必须绿",
        "files": base_files(extra={
            "core/build/Generated.kt":
                "fun generated(sdkId: Int): Boolean = sdkId == 0\n"
                'fun generated2(): Int = when ("appsflyer") { 1 -> 1 else -> 0 }\n',
        }),
        "rc": 0,
        "fails": 0,
        "hits": 0,
        "must": [A_PASS, B_PASS, "SCAN\tfiles=2\thits=0"],
        "must_not": ["[FAIL]"],
    },
    # ---------------- 递归哨兵（门禁自身的缺陷） ----------------
    {
        "id": "S1",
        "name": "哨兵被摘掉 → 深度守卫必须当场报红（而不是无限套娃）",
        "files": base_files(),
        "mutate": mutate_remove_sentinel,
        "rc": 1,
        "fails": 1,
        "hits": 0,
        "must": [
            "[FAIL] 递归进入第二层",
            "哨兵 RO_HARDCODED_SELFTEST 失效",
            A_PASS, B_PASS,
        ],
        "must_not": ["[FAIL] " + A_FAIL, "[FAIL] " + B_FAIL],
    },
]


# ---------------------------------------------------------------------------
# 执行
# ---------------------------------------------------------------------------

def find_bash() -> str:
    """定位一个**真 bash**（Windows 上 PATH 上的 `bash` 是 WSL 启动器）。"""
    if os.name == "nt":
        for cand in (
            r"C:\Program Files\Git\bin\bash.exe",
            r"C:\Program Files\Git\usr\bin\bash.exe",
            r"C:\Program Files (x86)\Git\bin\bash.exe",
        ):
            if os.path.isfile(cand):
                return cand
    found = shutil.which("bash")
    if not found:
        raise SystemExit("[FAIL] 找不到 bash —— 无法执行门禁自检")
    return found


def build_tree(root: str, work: str, case: dict) -> None:
    for rel in NEEDED:
        src = os.path.join(root, rel)
        if not os.path.isfile(src):
            raise SystemExit("[FAIL] 找不到被测文件：%s" % rel)
        dst = os.path.join(work, rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy2(src, dst)
    for rel in case.get("dirs", ()):
        os.makedirs(os.path.join(work, rel), exist_ok=True)
    for rel, text in case["files"].items():
        if text is None:
            continue
        path = os.path.join(work, rel)
        os.makedirs(os.path.dirname(path) or work, exist_ok=True)
        with io.open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
    mutate = case.get("mutate")
    if mutate:
        mutate(work)


def run_gate(work: str, bash: str) -> tuple[int, str]:
    env = dict(os.environ)
    # 显式指定 Python：Windows 上的 `python3` 常是 Microsoft Store 占位桩。
    env["RO_PYTHON"] = sys.executable
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    # 哨兵：自检内部再调门禁时断开回边；depth 让「哨兵失效」当场报红。
    env["RO_HARDCODED_SELFTEST"] = "0"
    env["RO_HARDCODED_SELFTEST_DEPTH"] = "1"
    proc = subprocess.run(
        [bash, "scripts/assert-no-hardcoded-decisions.sh"],
        cwd=work,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
    )
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def check_case(case: dict, rc: int, out: str) -> list[str]:
    problems = []
    if rc != case["rc"]:
        problems.append("退出码是 %d，期望 %d" % (rc, case["rc"]))

    lines = out.splitlines()
    fail_lines = [ln for ln in lines if ln.startswith("[FAIL]")]
    hit_lines = [ln for ln in lines if ln.startswith("HIT\t")]

    if len(fail_lines) != case["fails"]:
        problems.append(
            "`[FAIL]` 行数是 %d，期望 %d（只红一条）"
            % (len(fail_lines), case["fails"])
        )
    if len(hit_lines) != case["hits"]:
        problems.append(
            "`HIT` 行数是 %d，期望 %d（恰好一条并点名理由）"
            % (len(hit_lines), case["hits"])
        )
    for frag in case.get("must", ()):
        if frag not in out:
            problems.append("输出里找不到 %r" % frag)
    for frag in case.get("must_not", ()):
        if frag in out:
            problems.append("输出里不该出现 %r，但它出现了" % frag)
    return problems


def main(argv: list[str]) -> int:
    root = os.path.abspath(argv[0]) if argv else REPO_ROOT
    for rel in NEEDED:
        if not os.path.isfile(os.path.join(root, rel)):
            print("[FAIL] 找不到被测文件：%s" % rel)
            return 1

    if not CASES:
        print("[FAIL] 一条用例都没有（空集合必须判红）")
        return 1
    ids = [c["id"] for c in CASES]
    if len(ids) != len(set(ids)):
        print("[FAIL] 用例编号重复：%s" % ids)
        return 1

    bash = find_bash()
    passed = 0
    failed = 0
    for case in CASES:
        work = tempfile.mkdtemp(prefix="ro-hardcoded-selftest-%s-" % case["id"])
        try:
            build_tree(root, work, case)
            rc, out = run_gate(work, bash)
        finally:
            shutil.rmtree(work, ignore_errors=True)
        problems = check_case(case, rc, out)
        if problems:
            failed += 1
            print("[FAIL] %s %s" % (case["id"], case["name"]))
            for problem in problems:
                print("       · %s" % problem)
            print("       输出：")
            for line in out.splitlines():
                print("         | " + line)
        else:
            passed += 1
            print("[PASS] %s %s" % (case["id"], case["name"]))

    print("")
    print("总计: %d 项 · 通过 %d · 失败 %d" % (passed + failed, passed, failed))
    if failed:
        print("[FAIL] 断言 ② 门禁自检未通过 —— 门禁的「全绿」不可信")
        return 1
    print("[PASS] 断言 ② 门禁自检通过（每条规则都验证过会红，且不误报）")
    return 0


if __name__ == "__main__":
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):  # pragma: no cover
            pass
    sys.exit(main(sys.argv[1:]))
