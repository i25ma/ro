#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""`@ro/cocos` 绑定包的门禁检查器（T7.3）。

它判四件事
----------

1. `wiring`    —— **CI 接线**：`ci.yml` 里**恰好一处**调用了这道门禁。
2. `vectors`   —— **跨端对账**：TS 解码器解出来的结果，逐条对上
   `golden/plan/vectors.json` 里的 `expect`（**Python 参考编码器**写下的契约）。
   → 这是本仓最要紧的一类检查：各端各写各的解码器、各自测试全绿，
   却可能**解出不同的计划**。
3. `constants` —— **plan 布局常量四方对账**：Python 参考实现 ↔ Kotlin ↔ Swift ↔ TypeScript。
4. `package`   —— **包契约**：`package.json` 的形状 + `src/` 的「零原生桥」。

为什么分成四轮
--------------
每一轮的**失败形态完全不同**，所以诊断必须分开：

| 轮 | 失败意味着 |
|---|---|
| `wiring` | 这道门禁**根本没接进流水线** —— 门禁的价值有一半在 CI |
| `vectors` | TS 解码器与契约**对不上**（或契约本身坏了） |
| `constants` | 某一端的布局常量**漂了** |
| `package` | 包的**形状**变了（多了依赖 / 碰了原生 / 依赖 `cc`） |

⚠️ **每一轮都必须有「负向对照」** ——
   守卫「会红」不等于「该红的红、不该红的不红」。
   `tools/selftest_cocos_binding.py` 负责这件事。

输出契约
--------
退出码 0 = 通过；1 = 失败（问题写 stderr，逐条点名）。
"""

from __future__ import annotations

import argparse
import io
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

# 拒绝分支的**全集**从生成器 import —— **单一真源**，不许在这里复述一份。
sys.path.insert(0, HERE)
try:
    import gen_plan_vectors as gpv
except ImportError as exc:  # pragma: no cover
    print("[FAIL] 导入 tools/gen_plan_vectors.py 失败：%s" % exc, file=sys.stderr)
    raise

# ---------------------------------------------------------------------------
# 各端的路径
# ---------------------------------------------------------------------------

PKG = "core/bindings/cocos"
VECTORS = "golden/plan/vectors.json"

KOTLIN_PLAN_LOADER = "core/kotlin/src/main/kotlin/com/ro/core/host/PlanLoader.kt"
SWIFT_PLAN_LOADER = "core/swift/Sources/RoCoreHost/PlanLoader.swift"
TS_PLAN = PKG + "/src/plan.ts"
PY_GENERATOR = "tools/gen_plan_vectors.py"

CI_WORKFLOW = ".github/workflows/ci.yml"


def read_text(root: str, relative: str) -> str:
    with io.open(os.path.join(root, relative), "r", encoding="utf-8") as fh:
        return fh.read()


def read_json(root: str, relative: str):
    with io.open(os.path.join(root, relative), "r", encoding="utf-8") as fh:
        return json.load(fh)


# ---------------------------------------------------------------------------
# 轮 1：CI 接线
# ---------------------------------------------------------------------------

def check_wiring(root: str) -> list[str]:
    """断言 CI 里**恰好一处**调用了 `check-cocos-binding.sh`。

    为什么是「恰好一处」而不是「至少一处」：
    · **零处** = 这道门禁**根本没接进流水线** —— 它的价值有一半在 CI；
    · **两处以上** = 同一道门禁跑两遍，白烧额度（而且两处可能跑在不同配置上）。
    """
    problems: list[str] = []
    path = os.path.join(root, CI_WORKFLOW)
    if not os.path.isfile(path):
        return ["找不到 CI 工作流文件：%s" % CI_WORKFLOW]

    text = read_text(root, CI_WORKFLOW)
    hits = [
        (i + 1, line)
        for i, line in enumerate(text.split("\n"))
        # ⚠️ **注释行不算接线** —— 否则「在注释里解释这道门禁干什么」就会被判成
        #    「接了两次」。这正是本仓踩过的形状：断言太粗 → 正常的说明文字被误报
        #    → **会误报的门禁比没有门禁更坏**。
        if "check-cocos-binding.sh" in line and not line.strip().startswith("#")
    ]
    if len(hits) == 0:
        problems.append(
            "CI 里**没有**调用 check-cocos-binding.sh —— 这道门禁没接进流水线，"
            "它的价值有一半在 CI（本地绿了也没用）"
        )
    elif len(hits) > 1:
        problems.append(
            "CI 里调用了 check-cocos-binding.sh **%d 处**（行 %s）—— "
            "应当**恰好一处**（两处 = 白烧额度，且两处可能跑在不同配置上）"
            % (len(hits), ", ".join(str(h[0]) for h in hits))
        )
    return problems


# ---------------------------------------------------------------------------
# 轮 2：跨端对账（TS 解码器 ↔ 冻结契约）
# ---------------------------------------------------------------------------

def _diff_plan(expected: dict, actual: dict) -> list[str]:
    """逐字段比两份逻辑计划。"""
    problems: list[str] = []
    for key in (
        "entry_count",
        "consent_mode",
        "consent_timeout_ms",
        "on_timeout_deny",
        "init_budget_ms",
    ):
        if expected.get(key) != actual.get(key):
            problems.append(
                "plan.%s: 期望 %r，实际 %r" % (key, expected.get(key), actual.get(key))
            )
    exp_entries = expected.get("entries") or []
    act_entries = actual.get("entries") or []
    if len(exp_entries) != len(act_entries):
        problems.append(
            "plan.entries 条数: 期望 %d，实际 %d" % (len(exp_entries), len(act_entries))
        )
        return problems
    for i, (e, a) in enumerate(zip(exp_entries, act_entries)):
        for key in (
            "sdk_id",
            "adapter_id",
            "priority",
            "trigger",
            "requires_consent",
            "requires_login",
            "on_main_thread",
            "timeout_ms",
            "condition_timeout_ms",
            "on_condition_timeout",
            "deps_mask",
            "enabled",
        ):
            if e.get(key) != a.get(key):
                problems.append(
                    "plan.entries[%d].%s: 期望 %r，实际 %r"
                    % (i, key, e.get(key), a.get(key))
                )
    return problems


def check_vectors(root: str, report_path: str) -> list[str]:
    """把 TS runner 的输出与冻结 `expect` 逐条对账。

    ⚠️ **空集合必须判红**：一份向量都没有、或 runner 一条都没产出，
    都与「全部通过」在结果上长得一模一样。
    """
    problems: list[str] = []
    doc = read_json(root, VECTORS)
    vectors = doc.get("vectors") or []
    if not vectors:
        return ["%s 里一条向量都没有（空集合必须判红）" % VECTORS]

    if not os.path.isfile(report_path):
        return ["找不到 runner 的输出文件：%s（runner 没跑起来 / 没产出）" % report_path]

    with io.open(report_path, "r", encoding="utf-8") as fh:
        raw_lines = [line for line in fh.read().split("\n") if line.strip()]
    if not raw_lines:
        return ["runner 的输出是空的（空集合必须判红 —— 「产出 0 条」和「全部通过」长得一样）"]

    if len(raw_lines) != len(vectors):
        problems.append(
            "runner 产出了 %d 条，向量文件里有 %d 条（数量对不上 —— "
            "要么漏了向量，要么多产了行）" % (len(raw_lines), len(vectors))
        )

    reported = {}
    for lineno, line in enumerate(raw_lines, 1):
        try:
            obj = json.loads(line)
        except ValueError as exc:
            problems.append("runner 输出的第 %d 行不是合法 JSON：%s" % (lineno, exc))
            continue
        vid = obj.get("id")
        if not isinstance(vid, str):
            problems.append("runner 输出的第 %d 行没有 id" % lineno)
            continue
        if vid in reported:
            problems.append("runner 输出了重复的向量 id：%s" % vid)
        reported[vid] = obj.get("result")

    covered_branches = set()
    for vector in vectors:
        vid = vector.get("id")
        expect = vector.get("expect") or {}
        if vid not in reported:
            problems.append("runner 没有产出向量 %s" % vid)
            continue
        result = reported[vid]
        if not isinstance(result, dict):
            problems.append("%s：runner 产出的 result 不是对象" % vid)
            continue

        kind = expect.get("kind")
        if result.get("kind") != kind:
            extra = ""
            if result.get("kind") == "rejected":
                extra = "（理由：%s）" % result.get("reason")
            problems.append(
                "%s：期望 kind=%s，实际 kind=%s%s" % (vid, kind, result.get("kind"), extra)
            )
            continue

        if kind == "rejected":
            branch = expect.get("branch")
            if branch:
                covered_branches.add(branch)
            keyword = expect.get("reason_contains") or ""
            reason = result.get("reason") or ""
            if keyword not in reason:
                problems.append(
                    "%s：拒绝理由不含关键词「%s」——实际理由：%s" % (vid, keyword, reason)
                )
            continue

        problems.extend(
            "%s：%s" % (vid, p) for p in _diff_plan(expect.get("plan") or {},
                                                    result.get("plan") or {})
        )
        if expect.get("adapter_ids") != result.get("adapter_ids"):
            problems.append(
                "%s：adapter_ids 期望 %r，实际 %r"
                % (vid, expect.get("adapter_ids"), result.get("adapter_ids"))
            )
        if expect.get("plan_id") != result.get("plan_id"):
            problems.append(
                "%s：plan_id 期望 %r，实际 %r"
                % (vid, expect.get("plan_id"), result.get("plan_id"))
            )
        if expect.get("static_hash") != result.get("static_hash"):
            problems.append(
                "%s：static_hash 期望 %r，实际 %r"
                % (vid, expect.get("static_hash"), result.get("static_hash"))
            )

    # ---- 拒绝分支覆盖：22 条**每一条**都要被覆盖过 ------------------------
    for branch in gpv.REJECTION_BRANCHES:
        if branch not in covered_branches:
            problems.append(
                "拒绝分支「%s」没有向量覆盖（这一族根本没被验证过 —— "
                "「没被跑过的代码路径」是盲区）" % branch
            )
    return problems


# ---------------------------------------------------------------------------
# 轮 3：plan 布局常量四方对账
# ---------------------------------------------------------------------------
#
# ⚠️ **「四端都有这个常量」不是假设，是被断言的事实** ——
#    某一端把常量改名 / 改成内联推导 / 删了 → 这里当场报红并点名哪一端缺了。
#
# ⚠️ Swift 端有两条常量**没有单独声明**（`staticHeaderSize` / `entrySize` /
#    `overrideSize` 是**内联推导**的）→ 那一格写 `None`，
#    表示「该端不单独声明这个常量」。**不许**假装它有。

_NUM = r"(0[xX][0-9a-fA-F]+|\d+|0[bB][01]+)"

CONSTANT_SPECS = [
    {
        "name": "format_version",
        "ends": {
            "python": (PY_GENERATOR, r"^FORMAT_VERSION\s*=\s*(%s)\s*$" % _NUM),
            "kotlin": (KOTLIN_PLAN_LOADER, r"const val FORMAT_VERSION\s*=\s*(%s)\s*$" % _NUM),
            "swift": (SWIFT_PLAN_LOADER, r"supportedFormatVersion:\s*UInt16\s*=\s*(%s)\s*$" % _NUM),
            "typescript": (TS_PLAN, r"^export const PLAN_FORMAT_VERSION\s*=\s*(%s)\s*;" % _NUM),
        },
    },
    {
        "name": "core_abi_version",
        "ends": {
            "python": (PY_GENERATOR, r"^CORE_ABI_VERSION\s*=\s*(%s)\s*$" % _NUM),
            "kotlin": (KOTLIN_PLAN_LOADER, r"const val CORE_ABI_VERSION\s*=\s*(%s)\s*$" % _NUM),
            "swift": (SWIFT_PLAN_LOADER, r"supportedCoreAbiVersion:\s*UInt16\s*=\s*(%s)\s*$" % _NUM),
            "typescript": (TS_PLAN, r"^export const PLAN_CORE_ABI_VERSION\s*=\s*(%s)\s*;" % _NUM),
        },
    },
    {
        "name": "header_size",
        "ends": {
            "python": (PY_GENERATOR, r"^HEADER_SIZE\s*=\s*(%s)\s*$" % _NUM),
            "kotlin": (KOTLIN_PLAN_LOADER, r"const val HEADER_SIZE\s*=\s*(%s)\s*$" % _NUM),
            "swift": (SWIFT_PLAN_LOADER, r"public static let headerSize\s*=\s*(%s)\s*$" % _NUM),
            "typescript": (TS_PLAN, r"^export const PLAN_HEADER_SIZE\s*=\s*(%s)\s*;" % _NUM),
        },
    },
    {
        "name": "static_header_size",
        "ends": {
            "python": (PY_GENERATOR, r"^STATIC_HEADER_SIZE\s*=\s*(%s)\s*$" % _NUM),
            "kotlin": (KOTLIN_PLAN_LOADER, r"const val STATIC_HEADER_SIZE\s*=\s*(%s)\s*$" % _NUM),
            "swift": None,
            "typescript": (TS_PLAN, r"^export const PLAN_STATIC_HEADER_SIZE\s*=\s*(%s)\s*;" % _NUM),
        },
    },
    {
        "name": "entry_size",
        "ends": {
            "python": (PY_GENERATOR, r"^ENTRY_SIZE\s*=\s*(%s)\s*$" % _NUM),
            "kotlin": (KOTLIN_PLAN_LOADER, r"const val ENTRY_SIZE\s*=\s*(%s)\s*$" % _NUM),
            "swift": None,
            "typescript": (TS_PLAN, r"^export const PLAN_ENTRY_SIZE\s*=\s*(%s)\s*;" % _NUM),
        },
    },
    {
        "name": "override_size",
        "ends": {
            "python": (PY_GENERATOR, r"^OVERRIDE_SIZE\s*=\s*(%s)\s*$" % _NUM),
            "kotlin": (KOTLIN_PLAN_LOADER, r"const val OVERRIDE_SIZE\s*=\s*(%s)\s*$" % _NUM),
            "swift": None,
            "typescript": (TS_PLAN, r"^export const PLAN_OVERRIDE_SIZE\s*=\s*(%s)\s*;" % _NUM),
        },
    },
    {
        "name": "max_entries",
        "ends": {
            "python": (PY_GENERATOR, r"^MAX_ENTRIES\s*=\s*(%s)\s*$" % _NUM),
            "kotlin": (KOTLIN_PLAN_LOADER, r"const val MAX_ENTRIES\s*=\s*(%s)\s*$" % _NUM),
            "swift": (SWIFT_PLAN_LOADER, r"public static let maxEntries\s*=\s*(%s)\s*$" % _NUM),
            "typescript": (TS_PLAN, r"^export const PLAN_MAX_ENTRIES\s*=\s*(%s)\s*;" % _NUM),
        },
    },
]


def _parse_int(raw: str) -> int:
    return int(raw, 0)


def _extract(root: str, relative: str, pattern: str):
    text = read_text(root, relative)
    m = re.search(pattern, text, re.MULTILINE)
    if m is None:
        return None
    return m.group(1)


def check_constants(root: str) -> list[str]:
    """plan 布局常量四方对账。"""
    problems: list[str] = []
    for spec in CONSTANT_SPECS:
        name = spec["name"]
        values = {}
        for end, spec_end in spec["ends"].items():
            if spec_end is None:
                continue
            relative, pattern = spec_end
            path = os.path.join(root, relative)
            if not os.path.isfile(path):
                problems.append("%s：找不到 %s 端的文件 %s" % (name, end, relative))
                continue
            raw = _extract(root, relative, pattern)
            if raw is None:
                problems.append(
                    "%s：在 %s 里**找不到**这个常量（%s）—— "
                    "要么它被改名了，要么被内联推导了（后者 = 该端不再显式声明它）"
                    % (name, end, relative)
                )
                continue
            values[end] = _parse_int(raw)
        if len(values) < 2:
            continue
        distinct = set(values.values())
        if len(distinct) > 1:
            detail = "，".join("%s=%s" % (k, v) for k, v in sorted(values.items()))
            problems.append(
                "常量 %s 各端不一致：%s —— "
                "plan.bin 的布局是**一份**契约（spec/plan-layout.md），"
                "某一端漂了就解出不同的计划" % (name, detail)
            )
    return problems


# ---------------------------------------------------------------------------
# 轮 4：包契约 + 零原生桥
# ---------------------------------------------------------------------------

def _strip_ts_comments(text: str) -> str:
    """剥掉 TS 的行注释与块注释（保留字符串字面量里的内容）。

    为什么必须剥：**注释里出现 `node:crypto` 是合法的说明文字**，
    而「源码里真的 import 了 `node:crypto`」才是缺陷。
    不剥就会误报 —— 而**会误报的门禁比没有门禁更坏**。
    """
    out = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "/" and i + 1 < n and text[i + 1] == "/":
            j = text.find("\n", i)
            i = n if j < 0 else j
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "*":
            j = text.find("*/", i + 2)
            i = n if j < 0 else j + 2
            continue
        if ch in "\"'`":
            quote = ch
            out.append(ch)
            i += 1
            while i < n:
                out.append(text[i])
                if text[i] == "\\" and i + 1 < n:
                    out.append(text[i + 1])
                    i += 2
                    continue
                if text[i] == quote:
                    i += 1
                    break
                i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


#: `src/` 里**绝对不许**出现的东西（全部是「H5 场景零原生桥」的破口）。
FORBIDDEN_IN_SRC = [
    (re.compile(r"""from\s+["']node:"""), "import 了 Node 内置模块 `node:*`"),
    (re.compile(r"""import\s+["']node:"""), "import 了 Node 内置模块 `node:*`"),
    (re.compile(r"\brequire\s*\("), "用了 CommonJS 的 `require(`（ESM 里没有它）"),
    (re.compile(r"""from\s+["']cc["']"""), "import 了 Cocos 的 `cc` 模块"),
    (re.compile(r"""import\s+["']cc["']"""), "import 了 Cocos 的 `cc` 模块"),
    (re.compile(r"\bprocess\."), "用了 `process.*`（Node 全局，浏览器里没有）"),
    (re.compile(r"\b__dirname\b|\b__filename\b"), "用了 `__dirname` / `__filename`（Node 全局）"),
]


def check_package(root: str) -> list[str]:
    """包契约 + 「零原生桥」静态扫描。"""
    problems: list[str] = []

    pkg_path = os.path.join(root, PKG, "package.json")
    if not os.path.isfile(pkg_path):
        return ["找不到包清单：%s/package.json" % PKG]
    pkg = read_json(root, PKG + "/package.json")

    if pkg.get("name") != "@ro/cocos":
        problems.append("包名是 %r，应当是 '@ro/cocos'" % pkg.get("name"))
    if pkg.get("private") is not True:
        problems.append("包必须是 private: true（本轮是**仓内**消费，不是发到 npm 上的）")
    if pkg.get("type") != "module":
        problems.append("包必须是 ESM（type: module），实际是 %r" % pkg.get("type"))

    exports = pkg.get("exports")
    if not isinstance(exports, dict) or exports.get(".") != "./src/index.ts":
        problems.append(
            "exports['.'] 必须是 './src/index.ts'（直接发 TS 源码，没有构建步骤），实际是 %r"
            % (exports.get(".") if isinstance(exports, dict) else exports)
        )
    for key in ("main", "types"):
        if pkg.get(key) != "./src/index.ts":
            problems.append("%s 必须是 './src/index.ts'，实际是 %r" % (key, pkg.get(key)))

    deps = pkg.get("dependencies") or {}
    if deps:
        problems.append(
            "运行时依赖必须是**零**（H5 场景零原生桥 + 不拖第三方进包），实际有：%s"
            % ", ".join(sorted(deps))
        )
    scripts = pkg.get("scripts") or {}
    if scripts.get("test") != 'node --test "test/*.test.ts"':
        problems.append("scripts.test 必须是 'node --test \"test/*.test.ts\"'，实际是 %r"
                        % scripts.get("test"))

    # ---- `src/` 的零原生桥扫描 --------------------------------------------
    src_dir = os.path.join(root, PKG, "src")
    if not os.path.isdir(src_dir):
        return problems + ["找不到包源码目录：%s/src" % PKG]

    ts_files = []
    for dirpath, _dirnames, filenames in os.walk(src_dir):
        for name in sorted(filenames):
            if name.endswith(".ts"):
                ts_files.append(os.path.join(dirpath, name))
    if not ts_files:
        return problems + ["%s/src 里一个 .ts 文件都没有（空集合必须判红）" % PKG]

    for path in sorted(ts_files):
        relative = os.path.relpath(path, root).replace("\\", "/")
        with io.open(path, "r", encoding="utf-8") as fh:
            code = _strip_ts_comments(fh.read())
        for pattern, why in FORBIDDEN_IN_SRC:
            m = pattern.search(code)
            if m is not None:
                problems.append("%s：%s（%r）" % (relative, why, m.group(0)[:60]))

    # ---- 跨包 import 的目标必须钉死 ---------------------------------------
    # 本包通过**仓库内相对路径**引用 `@ro/core` 的 ABI 常量与 Core 函数。
    # 这条路径一旦漂了，**编译期就会红** —— 但「漂到另一个仍然存在的文件」
    # 就不会红（例如改成 `core.ts` 的相对路径）→ 所以这里钉死。
    expected_import = "../../../typescript/src/abi.ts"
    index_path = os.path.join(root, PKG, "src", "index.ts")
    with io.open(index_path, "r", encoding="utf-8") as fh:
        index_code = _strip_ts_comments(fh.read())
    if expected_import not in index_code:
        problems.append(
            "src/index.ts 里对 ABI 常量的引用必须是 %r（跨包相对路径）—— "
            "改路径就改了「引用的是哪一份契约」" % expected_import
        )

    return problems


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------

def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="@ro/cocos 绑定包门禁检查器")
    ap.add_argument("round", choices=["wiring", "vectors", "constants", "package"])
    ap.add_argument("--root", default=ROOT, help="仓库根目录")
    ap.add_argument("--report", default=None, help="vectors 轮：runner 的输出文件")
    args = ap.parse_args(argv)

    if args.round == "wiring":
        problems = check_wiring(args.root)
    elif args.round == "vectors":
        if args.report is None:
            print("[FAIL] vectors 轮需要 --report <runner 输出文件>", file=sys.stderr)
            return 1
        problems = check_vectors(args.root, args.report)
    elif args.round == "constants":
        problems = check_constants(args.root)
    else:
        problems = check_package(args.root)

    if problems:
        for p in problems:
            print("[FAIL] %s" % p, file=sys.stderr)
        print("[FAIL] @ro/cocos 门禁（%s 轮）未通过 —— %d 项问题"
              % (args.round, len(problems)), file=sys.stderr)
        return 1
    print("[PASS] @ro/cocos 门禁（%s 轮）通过" % args.round)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
