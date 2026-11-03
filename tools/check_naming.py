#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""**命名守卫**（RO 公开仓）：Swift 模块名与顶层类型名**不得同名**，且改名后的
「模块名 / 类型名」必须与台账一致。

为什么需要它
------------
2026-10-31 第三次真跑（iOS）的首因：**模块名 == 顶层类型名** →
SwiftPM 的 `.swiftinterface`（`BUILD_LIBRARY_FOR_DISTRIBUTION=YES` 的产物）
**过不了往返**：

    RoCore.private.swiftinterface:188:18: error:
      'RoTrigger' is not a member type of enum 'RoCore.RoCore'

模块 `RoCore` 里**又有一个顶层枚举也叫 `RoCore`** → interface 把同模块的引用
写成**模块限定名** `RoCore.RoTrigger` → 重新解析时 `RoCore` **被同名的枚举遮蔽**
→「枚举 `RoCore` 的成员 `RoTrigger`」不存在。

这个形态当时有**三处**（模块 `RoCore` + 模块 `RoAdapter` + 模块 `RoTelemetry`），
且「模块名 == 顶层类型名」是本仓的一种**写法习惯**，不是一处手滑
→ 所以它需要一道**机械守卫**，而不是靠人的记性。

⚠️ **当年只数到两处** —— 第三处（`RoTelemetry`）是**本守卫抓出来的**
（见下面的 `KNOWN_CONFLICTS`）。

2026-11-05 已处置：Swift 的**模块名**改成 `RoCoreKit` / `RoAdapterKit`，
**三端的类型名一个都没动**。这道守卫守的就是这次处置的**边界**：
改了模块名、没改类型名、没留残留。

四组断言
--------
  A. **模块名 ≠ 顶层类型名**（对 Package.swift 推导出的**每一个** target）
  B. **旧模块名不得残留**：Package.swift 里没有、目录不存在、`.swift` 里没有 `import`
  C. **新模块名必须在** Package.swift 里（台账不许漂）
  D. **三端类型名一致且未变**（Swift / Kotlin / TypeScript 逐端点名）
  E. **Swift 模块名 ≠ 该模块的类型名**（这次改名的核心承诺）

设计纪律（都是本仓踩过的坑）
--------------------------
* **零命中 = 失败**，不是跳过：扫不到东西说明抽取器坏了或路径挪了，
  静默跳过会让「什么都没检查」伪装成「通过」。
* **「恰好一个」不是「至少一个」**：类型声明必须**恰好一处**；
  两处同名声明本身就是缺陷（客户 import 哪一个？）。
* **写死的名字必须用**完整词边界**匹配**：
  本仓第一次扫描器用子串匹配，把 `IRoCoreBridge` / `RoCoreC` / `RoCoreHost`
  全判成了「旧模块名残留」—— **假阳性一片**，而真阳性反而被淹了。
  → 一律用**带引号的名字**（`"RoCore"`）或**带词边界的正则**。
* **抽取结果必须打印出来**：本仓踩过「两端集合碰巧相等 → 判成一致」。
  本检查器逐条点名，人能一眼扫过。

约束：仅使用 Python 3 标准库。

退出码：0 = 通过；1 = 有违规；2 = 用法 / IO 错误。
"""

from __future__ import annotations

import argparse
import io
import os
import re
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except AttributeError:  # pragma: no cover - Python < 3.7
    pass


# ---------------------------------------------------------------------------
# **改名的唯一台账**
# ---------------------------------------------------------------------------
#
# ⚠️ **为什么写下来而不是算出来**：
#   「哪些名字是旧名」是一条**历史事实** —— 旧名已经从代码里消失了，
#   现在的代码里**推导不出来**。
#   → 台账是唯一记录这段关系的地方；将来再改名就**在这里加一行**。
#
# ⚠️ **它不会悄悄漂**：断言 C 会拿台账里的新名去 `Package.swift` 里核对 ——
#   改了包里的名却没更新台账 → **当场报红**，而不是让台账变成一句谎话。
#
# `type_name` = 三端**共同**的类型名（**改名不许碰它**）：
#   · Core：Kotlin `object RoCore` / Swift `enum RoCore` / TS `const RoCore`
#   · SPI ：Kotlin `interface RoAdapter` / Swift `protocol RoAdapter`
RENAMES = [
    {
        "old_module": "RoCore",
        "new_module": "RoCoreKit",
        "type_name": "RoCore",
        "kind": "core",
    },
    {
        "old_module": "RoAdapter",
        "new_module": "RoAdapterKit",
        "type_name": "RoAdapter",
        "kind": "spi",
    },
]

# 台账里允许存在的「非 Swift 端」——TS 端**没有**客户 SPI（SPI 只在 Kotlin / Swift 两侧）。
# TypeScript 只实现了 Core。
TS_KINDS = {"core"}

# ---------------------------------------------------------------------------
# **已知的「模块名 == 顶层类型名」冲突**（登记在案，**不是被忽略**）
# ---------------------------------------------------------------------------
#
# 2026-11-05 改名扫描时**漏掉**的第三处：
#
#   模块 `RoTelemetry` 里有一个 `public final class RoTelemetry`
#   （`core/swift/Sources/RoTelemetry/RoTelemetry.swift`）。
#
#   → 它的后果与 `RoCore` / `RoAdapter` 当年那两处**完全同形**：
#     若将来开 library evolution，interface 会把同模块的引用写成
#     `RoTelemetry.RoTelemetryStore` → 重新解析时 `RoTelemetry`
#     **被同名的类遮蔽** → 「类 `RoTelemetry` 的成员 `RoTelemetryStore`」不存在
#     → 编译失败。
#
#   → **为什么现在不判红**：
#     「静态库不许开 library evolution」这条禁令（`scripts/check-xcframework.sh`
#     的 5d 段）**覆盖**着它 —— interface 根本不会被生成，
#     所以这个冲突**当前不会产生任何失败**。
#
#   → **为什么必须登记在案而不是默默放过**：
#     登记 = 「将来有人要开 library evolution 时，这条会**当场**报出来」；
#     而**未登记**的新冲突一律**判红**（见 `assert_module_vs_type`）。
#     → 本表**不是**豁免清单，是**欠账清单**。
#
# ⚠️ 将来处理它时，正确做法是**改模块名**（`RoTelemetry` → `RoTelemetryKit`），
#    **不是**改类型名 —— 类型名是三端契约的一部分，改它要牵动冻结向量与三方对账。
KNOWN_CONFLICTS = [
    {
        "module": "RoTelemetry",
        "type_name": "RoTelemetry",
        "file": "core/swift/Sources/RoTelemetry/RoTelemetry.swift",
        "since": "2026-11-05",
        "reason": "静态库不开 library evolution（check-xcframework.sh 的 5d 段）→ "
                  "interface 不会被生成 → 当前不产生任何失败",
    },
]

# Swift 包的根
SWIFT_PKG_REL = os.path.join("core", "swift")

# 三端类型声明的定位方式：
#   (端, 相对路径或 None, 声明正则模板)
#   —— 相对路径为 None 表示「在该端的整个目录里扫」
DECL_SPECS = {
    "core": [
        ("swift", os.path.join(SWIFT_PKG_REL, "Sources"), r"^public\s+enum\s+{n}\b"),
        ("kotlin", os.path.join("core", "kotlin", "src", "main", "kotlin", "com", "ro", "core"),
         r"^object\s+{n}\b"),
        ("typescript", os.path.join("core", "typescript", "src"),
         r"^export\s+const\s+{n}\s*="),
    ],
    "spi": [
        ("swift", os.path.join(SWIFT_PKG_REL, "Sources"), r"^public\s+protocol\s+{n}\b"),
        ("kotlin", os.path.join("adapters", "adapter-api", "src", "main", "kotlin",
                                "com", "ro", "adapter"),
         r"^\s*interface\s+{n}\b"),
    ],
}

# 端名 → 展示用
END_LABEL = {"swift": "Swift", "kotlin": "Kotlin", "typescript": "TypeScript"}

# ---------------------------------------------------------------------------
# ⑥ wiring：CI 必须**恰好一处**调用这道门禁
# ---------------------------------------------------------------------------
#
# 这道门禁的价值有一半是「CI 也跑同样的断言」。
# 而「接线断了没人会注意到」—— 门禁照样全绿，只是从此不再有 CI 侧的对应。
# → 所以「接线还在」必须是一条**机械断言**，而不是一句约定。
#
# 两条规则各有代价：
#   · **注释行不算** —— 解释性注释里提到脚本名是常态；把注释算进去，
#     接线被删掉之后门禁仍然绿。
#   · **必须恰好一条** —— 「有 X」分不清「一个」和「两个」；接两处意味着
#     有一处可能没接在真正该跑的作业上。
WIRING_SCRIPT = "scripts/check-naming.sh"


def cmd_wiring(root):
    ci_yml = os.path.join(root, ".github", "workflows", "ci.yml")
    if not os.path.isfile(ci_yml):
        print("HIT\tci.yml\t-\tmissing\t找不到 CI 工作流")
        print("SCAN\thits=1")
        return 1
    hits = []
    with open(ci_yml, "r", encoding="utf-8", errors="replace") as fh:
        for lineno, line in enumerate(fh, 1):
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            if WIRING_SCRIPT in line:
                hits.append((lineno, stripped))
    if not hits:
        print("HIT\tci.yml\t-\tnot-wired\tCI 里没有调用 %s —— 这道门禁没接进流水线，"
              "「CI 也跑同样的断言」这一半就没了" % WIRING_SCRIPT)
        print("SCAN\thits=1")
        return 1
    if len(hits) > 1:
        print("HIT\tci.yml\t-\twired-twice\t调用 %s 的地方有 %d 处（行 %s）—— 应当**恰好一处**，"
              "多处意味着有一处可能没接在真正该跑的作业上"
              % (WIRING_SCRIPT, len(hits), ", ".join(str(n) for n, _ in hits)))
        print("SCAN\thits=1")
        return 1
    print("PASS\tci.yml\t已接上 %s（第 %d 行）" % (WIRING_SCRIPT, hits[0][0]))
    print("SCAN\thits=0")
    return 0


class Problems(object):
    """收集违规项 —— **逐条点名**，不留「某处有问题」这种没法定位的描述。"""

    def __init__(self):
        self.items = []

    def add(self, where, what):
        self.items.append((where, what))

    def __len__(self):
        return len(self.items)

    def dump(self):
        for where, what in self.items:
            print("  [FAIL] %s —— %s" % (where, what))


# ---------------------------------------------------------------------------
# 工具
# ---------------------------------------------------------------------------
def read_text(path):
    with io.open(path, encoding="utf-8", errors="replace") as fh:
        return fh.read()


def swift_targets(pkg_text):
    """从 `Package.swift` 解析出**全部** target 名（.target / .testTarget）。"""
    names = []
    for m in re.finditer(r'\.(?:testTarget|target)\(\s*name:\s*"([^"]+)"', pkg_text):
        names.append(m.group(1))
    # 去重但**保留顺序**（可读性）
    seen = set()
    out = []
    for n in names:
        if n not in seen:
            seen.add(n)
            out.append(n)
    return out


def declared_types(text):
    """抽出一份 Swift 源文件里的**顶层公开类型**声明名。

    只认 `public` —— 因为只有公开 API 会进 `.swiftinterface`，
    而「遮蔽」正是发生在 `.swiftinterface` 的往返里。
    （内部类型同名不会进 interface，不会造成那个失败形态。）

    ⚠️ 按**行首**匹配（顶层声明不缩进）—— 缩进的同名声明是**局部**类型，
    不构成遮蔽。
    """
    pat = re.compile(
        r"^public\s+(?:final\s+)?(?:enum|struct|class|actor|protocol)\s+([A-Za-z_][A-Za-z0-9_]*)",
        re.M)
    return pat.findall(text)


def swift_source_files(root):
    """仓里所有 `.swift` 文件（排除构建产物目录）。"""
    out = []
    for dirpath, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in (".build", ".git", "node_modules")]
        for f in files:
            if f.endswith(".swift"):
                out.append(os.path.join(dirpath, f))
    return sorted(out)


def scan_imports(files):
    """扫出所有 `import <模块名>`，返回 {模块名: [(文件, 行号, 行)]}。"""
    pat = re.compile(r"^\s*import\s+([A-Za-z_][A-Za-z0-9_]*)\s*$", re.M)
    hits = {}
    for path in files:
        text = read_text(path)
        for i, line in enumerate(text.splitlines(), 1):
            m = pat.match(line)
            if m:
                hits.setdefault(m.group(1), []).append((path, i, line.strip()))
    return hits


# ---------------------------------------------------------------------------
# 断言组
# ---------------------------------------------------------------------------
def assert_module_vs_type(root, problems):
    """A —— **模块名 ≠ 顶层类型名**（对每一个 target）。"""
    pkg_path = os.path.join(root, SWIFT_PKG_REL, "Package.swift")
    if not os.path.isfile(pkg_path):
        problems.add("Package.swift", "文件不存在（%s）—— 断言无法执行" % pkg_path)
        return
    targets = swift_targets(read_text(pkg_path))
    if not targets:
        problems.add("Package.swift", "**解析不出任何 target** —— 抽取器坏了或包结构变了")
        return

    checked = 0
    rows = []
    conflicts = []
    for name in targets:
        for sub in ("Sources", "Tests"):
            d = os.path.join(root, SWIFT_PKG_REL, sub, name)
            if not os.path.isdir(d):
                continue
            for fn in sorted(os.listdir(d)):
                if not fn.endswith(".swift"):
                    continue
                p = os.path.join(d, fn)
                checked += 1
                for t in declared_types(read_text(p)):
                    rel = os.path.relpath(p, root).replace("\\", "/")
                    rows.append((name, t, rel))
                    if t == name:
                        conflicts.append((name, t, rel))
    if checked == 0:
        problems.add("Package.swift",
                     "**一个 Swift 源文件都没扫到**（target 有 %d 个）—— "
                     "路径约定失效的话，这道断言会空转（扫 0 个 → 判绿）" % len(targets))
        return
    if not rows:
        # ⚠️ **零命中 = 失败**（不是跳过）：
        #   本检查器第一版把 `re.M` 漏了 → `^` 只匹配文本开头 →
        #   抽不到任何类型 → 照样判绿。**守卫自己空转过一次**。
        #   → 「扫到了文件却一个类型都没抽到」必须当场报红。
        problems.add("Package.swift",
                     "**一个顶层公开类型都没抽到**（扫了 %d 个源文件）—— "
                     "抽取器坏了（正则 / re.M / 文件格式），否则这道断言会空转" % checked)
        return
    print("[naming] A. 模块名 ≠ 顶层类型名：target %d 个 / 源文件 %d 个 / 顶层公开类型 %d 个"
          % (len(targets), checked, len(rows)))
    for m, t, p in rows:
        flag = "  <<< 冲突" if m == t else ""
        print("        %-16s %-18s %s%s" % (m, t, p, flag))

    # ---- 冲突分流：**已登记** → 提醒；**未登记** → 判红 -----------------------
    #
    # ⚠️ 这里的分流是这道守卫的**核心**：
    #   · 「已登记」= 欠账（登记在案，将来开 library evolution 时当场报出来）
    #   · 「未登记」= **新缺陷** → 一律判红
    # → 「登记」不是「豁免」：登记项的位置若与实际对不上，**照样判红**。
    known = {}
    for k in KNOWN_CONFLICTS:
        known[(k["module"], k["type_name"])] = k
    seen_conflicts = set()
    for m, t, rel in conflicts:
        seen_conflicts.add((m, t))
        k = known.get((m, t))
        if k is None:
            problems.add(
                rel,
                "**模块名 == 顶层类型名（未登记）**：模块 `%s` 里声明了 `public ... %s` —— "
                "这会让 `.swiftinterface` 的模块限定名被同名类型遮蔽"
                "（interface 往返失败：'%s' is not a member type of ...）"
                "。要么改模块名，要么登记进 KNOWN_CONFLICTS 并写明理由。"
                % (m, t, t))
            continue
        print("[NOTE] **已登记**的冲突（欠账，不是豁免）：模块 `%s` 里的 `%s` —— %s（%s 起）"
              % (m, t, k.get("reason", "（没写理由）"), k.get("since", "?")))
        want_file = k.get("file")
        if want_file and want_file != rel:
            problems.add(
                rel,
                "登记的冲突位置与实际不符：台账写的是 `%s`，实际在 `%s` —— 台账漂了"
                % (want_file, rel))
    for k in KNOWN_CONFLICTS:
        if (k["module"], k["type_name"]) not in seen_conflicts:
            problems.add(
                "tools/check_naming.py",
                "台账登记了「模块 `%s` 里的 `%s`」这个冲突，但**实际已经不存在** —— "
                "台账漂了（要么冲突被解掉了，该销账；要么抽取器坏了）"
                % (k["module"], k["type_name"]))


def assert_no_residue(root, problems):
    """B —— **旧模块名不得残留**（Package.swift / 目录 / import 三处）。"""
    pkg_path = os.path.join(root, SWIFT_PKG_REL, "Package.swift")
    pkg_text = read_text(pkg_path) if os.path.isfile(pkg_path) else ""

    files = swift_source_files(os.path.join(root, SWIFT_PKG_REL))
    imports = scan_imports(files)

    for r in RENAMES:
        old = r["old_module"]
        # ---- B1. Package.swift 里不得再有这个 target/product 名 ----
        # ⚠️ 用**带引号的名字**匹配：`"RoCore"` 不会命中 `"RoCoreC"` / `"RoCoreHost"`。
        pat = re.compile(r'\.(?:target|testTarget|library|executable)\(\s*name:\s*"%s"' % re.escape(old))
        for m in pat.finditer(pkg_text):
            line = pkg_text[:m.start()].count("\n") + 1
            problems.add("core/swift/Package.swift:%d" % line,
                         "仍声明了旧模块名 `%s`（应为 `%s`）" % (old, r["new_module"]))
        # ---- B2. 旧目录不得存在 ----
        # ⚠️ 用**精确路径**判存在：`Sources/RoCoreC` 不算 `Sources/RoCore`。
        for sub in ("Sources", "Tests"):
            d = os.path.join(root, SWIFT_PKG_REL, sub, old)
            if os.path.isdir(d):
                problems.add("core/swift/%s/%s" % (sub, old),
                             "旧模块目录仍然存在（应为 `%s`）" % r["new_module"])
        # ---- B3. 不得有 `import <旧名>` ----
        # ⚠️ 扫描器返回的是**完整**模块名（`import RoCoreKit` 与 `import RoCore` 是两条不同的键）
        #    → 不存在子串误判。
        for path, line, text in imports.get(old, []):
            problems.add("%s:%d" % (os.path.relpath(path, root).replace("\\", "/"), line),
                         "仍 `import %s`（模块已改名为 `%s`）" % (old, r["new_module"]))
    print("[naming] B. 旧模块名残留检查：%s"
          % ("、".join("%s→%s" % (r["old_module"], r["new_module"]) for r in RENAMES)))


def assert_ledger_matches_package(root, problems):
    """C —— **台账里的新模块名必须真的在** Package.swift 里（台账不许漂）。"""
    pkg_path = os.path.join(root, SWIFT_PKG_REL, "Package.swift")
    if not os.path.isfile(pkg_path):
        problems.add("Package.swift", "文件不存在 —— 台账无法核对")
        return
    pkg_text = read_text(pkg_path)
    targets = set(swift_targets(pkg_text))
    for r in RENAMES:
        if r["new_module"] not in targets:
            problems.add("core/swift/Package.swift",
                         "台账说新模块名是 `%s`，但 Package.swift 里**没有**这个 target"
                         "（现有 target：%s）—— 台账与真源漂了" %
                         (r["new_module"], "、".join(sorted(targets))))
    print("[naming] C. 台账 ↔ Package.swift 对账：%d 条改名记录" % len(RENAMES))


def assert_type_names(root, problems):
    """D —— **三端类型名一致且未变**（逐端点名，**恰好一处**声明）。"""
    for r in RENAMES:
        name = r["type_name"]
        kind = r["kind"]
        specs = DECL_SPECS.get(kind, [])
        for end, rel_dir, tmpl in specs:
            if kind not in TS_KINDS and end == "typescript":
                continue
            d = os.path.join(root, rel_dir)
            if not os.path.isdir(d):
                problems.add(rel_dir, "目录不存在 —— 断言无法执行")
                continue
            pat = re.compile(tmpl.replace("{n}", re.escape(name)), re.M)
            hits = []
            for dirpath, dirs, files in os.walk(d):
                dirs[:] = [x for x in dirs if x not in (".build", ".git", "node_modules")]
                for f in sorted(files):
                    if not f.endswith((".swift", ".kt", ".ts")):
                        continue
                    p = os.path.join(dirpath, f)
                    for i, line in enumerate(read_text(p).splitlines(), 1):
                        if pat.match(line):
                            hits.append((os.path.relpath(p, root).replace("\\", "/"), i, line.strip()))
            if len(hits) == 0:
                problems.add("%s（%s 端）" % (rel_dir, END_LABEL[end]),
                             "**找不到** `%s` 的类型声明（模式 %s）—— "
                             "要么类型名被改了，要么这份声明被挪了/删了"
                             % (name, tmpl.replace("{n}", name)))
            elif len(hits) > 1:
                problems.add("%s（%s 端）" % (rel_dir, END_LABEL[end]),
                             "`%s` 的类型声明有 **%d 处**（必须恰好一处）：%s"
                             % (name, len(hits),
                                "、".join("%s:%d" % (h[0], h[1]) for h in hits)))
            else:
                print("[naming] D. %-12s %-6s %-10s %s:%d  %s"
                      % (kind, END_LABEL[end], name, hits[0][0], hits[0][1], hits[0][2]))


def assert_module_differs_from_type(root, problems):
    """E —— **Swift 模块名 ≠ 该模块的类型名**（这次改名的核心承诺）。"""
    for r in RENAMES:
        if r["new_module"] == r["type_name"]:
            problems.add("tools/check_naming.py",
                         "模块名 `%s` 与类型名 `%s` **相同** —— 遮蔽会重现"
                         % (r["new_module"], r["type_name"]))
    print("[naming] E. Swift 模块名 ≠ 类型名：%s"
          % "、".join("%s≠%s" % (r["new_module"], r["type_name"]) for r in RENAMES))


def main(argv=None):
    ap = argparse.ArgumentParser(description="命名守卫：模块名 ≠ 顶层类型名 + 改名台账对账")
    ap.add_argument("command", nargs="?", default="all",
                    choices=["all", "wiring"],
                    help="all = 全部断言组；wiring = 只查 CI 接线")
    ap.add_argument("--root", default=os.getcwd(), help="仓库根目录")
    args = ap.parse_args(argv)

    root = os.path.abspath(args.root)
    if not os.path.isdir(root):
        print("[FAIL] 仓库根目录不存在：%s" % root, file=sys.stderr)
        return 2

    if args.command == "wiring":
        return cmd_wiring(root)

    problems = Problems()
    print("[naming] 仓库根：%s" % root)
    assert_module_vs_type(root, problems)
    assert_no_residue(root, problems)
    assert_ledger_matches_package(root, problems)
    assert_type_names(root, problems)
    assert_module_differs_from_type(root, problems)

    if len(problems):
        print("\n[naming] 违规 %d 条：" % len(problems))
        problems.dump()
        return 1
    print("\n[naming] 通过：模块名 ≠ 顶层类型名 / 旧名零残留 / 台账与真源一致 / 三端类型名未变")
    return 0


if __name__ == "__main__":
    sys.exit(main())
