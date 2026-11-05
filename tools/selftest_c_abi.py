#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""C ABI 对账检查器的**失败路径自检**（变异验证）。

## 它证明什么
------------
守卫自己全绿**不等于**它真的会红。一条从没被触发过的检查，和一条根本没有的检查，
在结果上长得一模一样 —— 所以「守卫写完了」这句话本身没有证据价值。

这个自检把**真仓**里被检查器读到的那几个文件拷进临时目录，逐个注入缺陷，
要求检查器**报红**、**点名正确的理由**，并且**不牵连另一族断言**。

## 为什么这些用例特别重要
------------------------
2026-11-04 之前，检查器里只有一条版本断言：

    `RO_CORE_ABI_VERSION` == Swift == `spec/core-abi.md` 的 `core_abi_version`

它把两个**互不相干**的版本号绑在了一起：

* `RO_CORE_ABI_VERSION` 管的是 **C 函数签名**；
* `core_abi_version` 管的是 **plan.bin 的逻辑契约**（写在 plan.bin 的头里）。

后果：给 C ABI 加一个只读 getter（只读、不改任何调度语义）→ 也被迫升
plan 契约版本 → plan.bin 的头变了 → 全部冻结向量 + 三端全部作废。

现在拆成 **两条独立断言**：

* 第 4 条：C ABI 版本 = C 头 ↔ Swift ↔ `spec/c-abi.md`；
* 第 5 条：plan 契约版本 = `spec/core-abi.md`（真源）↔ `plan-layout.md`
  ↔ Kotlin ↔ Swift ↔ C# ↔ Rust。

**「拆开」这件事本身必须被验证**，否则就只是「拆掉了一道门禁，却没补上门禁」。
所以用例分成两族：

* **单点漂移**（M2–M10）：改一处 → 必须红，且**只**红在对应的那一族；
* **整族升级**（M11 / M12）：
  * M11 只把 C ABI 版本整族升到 5 → plan 契约版本必须**仍然全绿**；
  * M12 只把 plan 契约版本整族升到 4 → C ABI 版本必须**仍然全绿**。

⚠️ **只断言「退出了非 0」是不够的**：那可能是因为文件读不出来，而不是因为
检查器抓到了那个缺陷。所以每个负向用例都**点名理由**，并且断言
**另一族没有被牵连**。

## 用法
----
    python tools/selftest_c_abi.py [仓库根]

退出码：0 = 全部用例符合预期；1 = 有用例逃过或误报。
"""

from __future__ import annotations

import io
import os
import re
import shutil
import subprocess
import sys
import tempfile

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CHECKER_REL = os.path.join("core", "swift", "tools", "check_c_abi.py")

# 检查器会读到的全部文件（相对仓库根）。
# ⚠️ **必须包含全部被测文件**：漏一个 → 检查器在临时树里报「找不到 X」
# → 基线红 → 整套变异验证失去意义（而「基线红」很容易被误读成「变异没抓住」）。
FILES = [
    "core/swift/include/ro_core.h",
    "core/bindings/unity/Plugins/iOS/ro_core.h",
    "core/bindings/unity/Plugins/iOS/RoUnityBridge.mm",
    "spec/core-abi.md",
    "spec/c-abi.md",
    "spec/plan-layout.md",
    "core/kotlin/src/main/kotlin/com/ro/core/host/PlanLoader.kt",
    "core/swift/Sources/RoCoreHost/PlanLoader.swift",
    "core/bindings/unity/Runtime/Core/RoAbi.cs",
    "crates/ro-plan-format/src/layout.rs",
]

# Swift 导出目录：里面每个 `.swift` 都要拷（检查器扫的是整个目录）。
SWIFT_EXPORT_DIR = "core/swift/Sources/RoCoreC"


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
    updated = text.replace(old, new, 1)
    write(path, updated)

    after = read(path)
    if new not in after:
        raise AssertionError("%s：替换后回读不到新内容 %r" % (rel, new))
    if old in after:
        raise AssertionError("%s：替换后回读还能看到旧内容 %r" % (rel, old))


def replace_all_checked(root: str, rel: str, old: str, new: str, expected: int) -> None:
    """把 **全部** 命中换掉，并回读校验命中数。

    ⚠️ 为什么需要它：`spec/c-abi.md` 里有 **两处** C ABI 版本号
    （§1 的散文 + §8 的代码块）。只改一处 →
    检查器会判「规范内部出现了两个不同的版本号」→ 硬失败（退出码 2）。
    那个行为 **是对的**（规范不自洽本来就该红），
    但它验证的 **不是** 我们想验的那条断言 —— 所以变异必须改全。
    """
    path = os.path.join(root, rel)
    text = read(path)
    count = text.count(old)
    if count != expected:
        raise AssertionError("%s：锚点 %r 命中 %d 次（期望 %d 次）"
                             % (rel, old, count, expected))
    updated = text.replace(old, new)
    write(path, updated)

    after = read(path)
    if after.count(old) != 0:
        raise AssertionError("%s：替换后回读还能看到旧内容 %r" % (rel, old))
    if after.count(new) < expected:
        raise AssertionError("%s：替换后回读不到足够的新内容 %r" % (rel, new))


# ---------------------------------------------------------------------------
# 版本号：**从仓库里读**，不写死
# ---------------------------------------------------------------------------
#
# ⚠️ **为什么不能写死**：2026-11-05 给 C ABI 追加遥测符号时，
# 版本从 4 升到了 5 —— 而这个自检原本把 4 / 5 **硬编码**在好几处
# （变异的目标值、M11 / M12 的期望输出）。
# 那意味着「升一次版本号，这个自检自己就先过期了」，
# 而过期自检给出的结论（"全部通过"）**恰恰是最不可信的**。
#
# 所以这里的版本号一律 **现读现用**。


def read_c_abi_version(root: str) -> int:
    """读当前仓库的 C ABI 版本号（真源 = C 头）。"""
    path = os.path.join(root, "core/swift/include/ro_core.h")
    match = re.search(r"#define[ \t]+RO_CORE_ABI_VERSION[ \t]+(\d+)",
                      read(path))
    if not match:
        raise AssertionError("C 头里读不出 RO_CORE_ABI_VERSION")
    return int(match.group(1))


def read_plan_version(root: str) -> int:
    """读当前仓库的 plan 契约版本号（真源 = spec/core-abi.md）。"""
    path = os.path.join(root, "spec/core-abi.md")
    match = re.search(r"core_abi_version[ \t]*=[ \t]*(\d+)", read(path))
    if not match:
        raise AssertionError("spec/core-abi.md 里读不出 core_abi_version")
    return int(match.group(1))


# ---------------------------------------------------------------------------
# 变异
# ---------------------------------------------------------------------------


def mut_header_abi(root: str) -> None:
    current = read_c_abi_version(root)
    replace_once(root, "core/swift/include/ro_core.h",
                 "#define RO_CORE_ABI_VERSION %d" % current,
                 "#define RO_CORE_ABI_VERSION %d" % (current + 1))


def mut_swift_abi(root: str) -> None:
    current = read_c_abi_version(root)
    replace_once(root, os.path.join(SWIFT_EXPORT_DIR, "RoCoreC.swift"),
                 "public func roCoreAbiVersion() -> Int32 {\n    return %d\n}" % current,
                 "public func roCoreAbiVersion() -> Int32 {\n    return %d\n}" % (current + 1))


def mut_c_abi_spec(root: str, current: int = None) -> None:
    """规范里的 C ABI 版本号有 **两处**（§1 散文 + §8 代码块），必须一起改。

    ⚠️ `current` 允许由调用方传入：`mut_whole_c_abi_family` **先**改了 C 头，
    再调本函数时若现读版本号，读到的已是 **改过之后** 的值 →
    替换目标就错位了（2026-11-05 实测：M11 直接挂在「锚点命中 0 次」）。
    """
    if current is None:
        current = read_c_abi_version(root)
    replace_all_checked(root, "spec/c-abi.md",
                        "RO_CORE_ABI_VERSION` = %d" % current,
                        "RO_CORE_ABI_VERSION` = %d" % (current + 1), 1)
    replace_all_checked(root, "spec/c-abi.md",
                        "#define RO_CORE_ABI_VERSION %d" % current,
                        "#define RO_CORE_ABI_VERSION %d" % (current + 1), 1)


def mut_kotlin_plan_version(root: str) -> None:
    replace_once(root,
                 "core/kotlin/src/main/kotlin/com/ro/core/host/PlanLoader.kt",
                 "const val CORE_ABI_VERSION = 3", "const val CORE_ABI_VERSION = 4")


def mut_swift_plan_version(root: str) -> None:
    replace_once(root, "core/swift/Sources/RoCoreHost/PlanLoader.swift",
                 "supportedCoreAbiVersion: UInt16 = 3",
                 "supportedCoreAbiVersion: UInt16 = 4")


def mut_cs_plan_version(root: str) -> None:
    replace_once(root, "core/bindings/unity/Runtime/Core/RoAbi.cs",
                 "public const int CoreAbiVersion = 3;",
                 "public const int CoreAbiVersion = 4;")


def mut_rust_plan_version(root: str) -> None:
    replace_once(root, "crates/ro-plan-format/src/layout.rs",
                 "pub const CORE_ABI_VERSION: u16 = 3;",
                 "pub const CORE_ABI_VERSION: u16 = 4;")


def mut_layout_plan_version(root: str) -> None:
    replace_once(root, "spec/plan-layout.md",
                 "u16 = **3**", "u16 = **4**")


def mut_spec_plan_version(root: str) -> None:
    replace_once(root, "spec/core-abi.md",
                 "core_abi_version = 3", "core_abi_version = 4")


def mut_whole_c_abi_family(root: str) -> None:
    """**整族**升 C ABI 版本（C 头 ↔ Swift ↔ spec/c-abi.md）。

    这条用例证明「拆开」真的拆开了：plan 契约版本 **一个字都不该动**，
    也不该被牵连成红。
    """
    current = read_c_abi_version(root)
    replace_once(root, "core/swift/include/ro_core.h",
                 "#define RO_CORE_ABI_VERSION %d" % current,
                 "#define RO_CORE_ABI_VERSION %d" % (current + 1))
    replace_once(root, os.path.join(SWIFT_EXPORT_DIR, "RoCoreC.swift"),
                 "public func roCoreAbiVersion() -> Int32 {\n    return %d\n}" % current,
                 "public func roCoreAbiVersion() -> Int32 {\n    return %d\n}" % (current + 1))
    mut_c_abi_spec(root, current)
    # 两份 C 头必须保持逐字节相同，否则门禁会先在「逐字节相同」那条红掉，
    # 变成「因为别的原因红」——那就不是我们想验的那条断言了。
    shutil.copyfile(os.path.join(root, "core/swift/include/ro_core.h"),
                    os.path.join(root, "core/bindings/unity/Plugins/iOS/ro_core.h"))


def mut_whole_plan_family(root: str) -> None:
    """**整族**升 plan 契约版本（真源 + 五个实现）。

    这条用例证明 C ABI 版本 **一个字都不该动**，
    也不该被牵连成红。
    """
    replace_once(root, "spec/core-abi.md",
                 "core_abi_version = 3", "core_abi_version = 4")
    replace_once(root, "spec/plan-layout.md",
                 "u16 = **3**", "u16 = **4**")
    replace_once(root,
                 "core/kotlin/src/main/kotlin/com/ro/core/host/PlanLoader.kt",
                 "const val CORE_ABI_VERSION = 3", "const val CORE_ABI_VERSION = 4")
    replace_once(root, "core/swift/Sources/RoCoreHost/PlanLoader.swift",
                 "supportedCoreAbiVersion: UInt16 = 3",
                 "supportedCoreAbiVersion: UInt16 = 4")
    replace_once(root, "core/bindings/unity/Runtime/Core/RoAbi.cs",
                 "public const int CoreAbiVersion = 3;",
                 "public const int CoreAbiVersion = 4;")
    replace_once(root, "crates/ro-plan-format/src/layout.rs",
                 "pub const CORE_ABI_VERSION: u16 = 3;",
                 "pub const CORE_ABI_VERSION: u16 = 4;")


C_ABI_REASON = "C ABI 版本号不一致"
PLAN_REASON = "plan 契约版本"


def mut_pragma_hides_missing_forward(root: str) -> None:
    """把 `.mm` 里的一个遥测转发 **换成一条 `#pragma` 注释**。

    这条用例盯的是 **一个假绿的方向**（2026-11-05 实测踩到）：

    `#pragma` 是 **预处理指令**，不是注释 —— 旧的符号扫描器只认
    `//` 与 `/* */`，于是 `#pragma mark ro_core_telemetry_flush`
    里的字面量会被当成 **代码** 扫到。
    → 扫描器以为「这个 C ABI 导出已经被转发过」→ **门禁放行** →
    而 `.mm` 里 **根本没有** 那个转发函数 → **真缺陷逃逸**。

    所以：删掉转发 + 留一条提到它的 `#pragma` → 检查器 **必须** 报红，
    而且必须报的是「没有用到这些 C ABI 导出」，
    **不是**「调用了不存在的 C ABI 符号」（后者说明 pragma 没被剥掉）。
    """
    replace_once(root, "core/bindings/unity/Plugins/iOS/RoUnityBridge.mm",
                 "void ro_unity_telemetry_flush(void) {\n"
                 "    @autoreleasepool {\n"
                 "        ro_core_telemetry_flush();\n"
                 "    }\n"
                 "}",
                 "#pragma mark ro_core_telemetry_flush")


def build_cases(source_root: str) -> list:
    """按 **当前仓库里的版本号** 生成用例（版本号一律现读，不写死）。"""
    c_abi = read_c_abi_version(source_root)
    plan = read_plan_version(source_root)
    return [
    {
        "id": "M1",
        "name": "原样（基线）→ 必须绿",
        "mutate": None,
        "rc": 0,
        "must": ["[PASS]"],
        "must_not": ["[FAIL]"],
    },
    {
        "id": "M2",
        "name": "C 头的版本号漂移 → 必须红并点名「C ABI 版本」",
        "mutate": mut_header_abi,
        "rc": 1,
        "must": ["[FAIL]", C_ABI_REASON],
        "must_not": [PLAN_REASON + "漂移"],
    },
    {
        "id": "M3",
        "name": "Swift 导出的版本号漂移 → 必须红并点名「C ABI 版本」",
        "mutate": mut_swift_abi,
        "rc": 1,
        "must": ["[FAIL]", C_ABI_REASON],
        "must_not": [PLAN_REASON + "漂移"],
    },
    {
        "id": "M4",
        "name": "spec/c-abi.md 的版本号漂移 → 必须红并点名「C ABI 版本」",
        "mutate": mut_c_abi_spec,
        "rc": 1,
        "must": ["[FAIL]", C_ABI_REASON],
        "must_not": [PLAN_REASON + "漂移"],
    },
    {
        "id": "M5",
        "name": "Kotlin 的 plan 契约版本漂移 → 必须红并点名「plan 契约版本」",
        "mutate": mut_kotlin_plan_version,
        "rc": 1,
        "must": ["[FAIL]", PLAN_REASON + "漂移"],
        "must_not": [C_ABI_REASON],
    },
    {
        "id": "M6",
        "name": "Swift 的 plan 契约版本漂移 → 必须红并点名「plan 契约版本」",
        "mutate": mut_swift_plan_version,
        "rc": 1,
        "must": ["[FAIL]", PLAN_REASON + "漂移"],
        "must_not": [C_ABI_REASON],
    },
    {
        "id": "M7",
        "name": "C# 的 plan 契约版本漂移 → 必须红并点名「plan 契约版本」",
        "mutate": mut_cs_plan_version,
        "rc": 1,
        "must": ["[FAIL]", PLAN_REASON + "漂移"],
        "must_not": [C_ABI_REASON],
    },
    {
        "id": "M8",
        "name": "Rust 的 plan 契约版本漂移 → 必须红并点名「plan 契约版本」",
        "mutate": mut_rust_plan_version,
        "rc": 1,
        "must": ["[FAIL]", PLAN_REASON + "漂移"],
        "must_not": [C_ABI_REASON],
    },
    {
        "id": "M9",
        "name": "plan-layout.md 的版本号漂移 → 必须红并点名「plan 契约版本」",
        "mutate": mut_layout_plan_version,
        "rc": 1,
        "must": ["[FAIL]", PLAN_REASON + "漂移"],
        "must_not": [C_ABI_REASON],
    },
    {
        "id": "M10",
        "name": "spec/core-abi.md 的版本号漂移 → 必须红并点名「plan 契约版本」",
        "mutate": mut_spec_plan_version,
        "rc": 1,
        "must": ["[FAIL]", PLAN_REASON + "漂移"],
        "must_not": [C_ABI_REASON],
    },
    {
        "id": "M11",
        "name": "整族升 C ABI 版本 → plan 契约版本必须**仍然全绿**",
        "mutate": mut_whole_c_abi_family,
        "rc": 0,
        "must": ["[PASS] plan 契约版本真源（spec/core-abi.md）= %d" % plan,
                 "[PASS] plan 契约版本一致：spec/plan-layout.md = %d" % plan,
                 "[PASS] plan 契约版本一致：core/kotlin/src/main/kotlin/com/ro/core/host/PlanLoader.kt = %d" % plan,
                 "[PASS] plan 契约版本一致：core/swift/Sources/RoCoreHost/PlanLoader.swift = %d" % plan,
                 "[PASS] plan 契约版本一致：core/bindings/unity/Runtime/Core/RoAbi.cs = %d" % plan,
                 "[PASS] plan 契约版本一致：crates/ro-plan-format/src/layout.rs = %d" % plan],
        "must_not": ["[FAIL]"],
    },
    {
        "id": "M12",
        "name": "整族升 plan 契约版本 → C ABI 版本必须**仍然全绿**",
        "mutate": mut_whole_plan_family,
        "rc": 0,
        "must": ["[PASS] C ABI 版本号三方一致：C 头 %d / Swift %d / spec/c-abi.md %d"
                 % (c_abi, c_abi, c_abi)],
        "must_not": ["[FAIL]"],
    },
    {
        "id": "M13",
        "name": "`.mm` 少一个转发（只留一条 `#pragma` 提到它）→ 必须红",
        "mutate": mut_pragma_hides_missing_forward,
        "rc": 1,
        "must": ["[FAIL]", "没有用到这些 C ABI 导出", "ro_core_telemetry_flush"],
        # ⚠️ **不能** 报成「调用了不存在的 C ABI 符号」——
        # 那说明 `#pragma` 没被剥掉，扫描器读出了幽灵符号。
        "must_not": ["调用了 **不存在** 的 C ABI 符号"],
    },
    ]


# ---------------------------------------------------------------------------
# 执行
# ---------------------------------------------------------------------------


def build_tree(root: str, source_root: str) -> None:
    """把被检查器读到的文件 **原样** 拷进临时树。

    ⚠️ **自检的临时树必须包含全部被测文件** —— 漏一个 →
    检查器在临时树里报「找不到 X」→ 基线红 → 整套变异验证失去意义。
    """
    for rel in FILES:
        src = os.path.join(source_root, rel)
        if not os.path.isfile(src):
            raise AssertionError("仓库里缺少被测文件：%s" % rel)
        dst = os.path.join(root, rel)
        parent = os.path.dirname(dst)
        if not os.path.isdir(parent):
            os.makedirs(parent)
        shutil.copyfile(src, dst)

    export_dir = os.path.join(source_root, SWIFT_EXPORT_DIR)
    if not os.path.isdir(export_dir):
        raise AssertionError("仓库里缺少 Swift 导出目录：%s" % SWIFT_EXPORT_DIR)
    dst_dir = os.path.join(root, SWIFT_EXPORT_DIR)
    if not os.path.isdir(dst_dir):
        os.makedirs(dst_dir)
    for name in sorted(os.listdir(export_dir)):
        if not name.endswith(".swift"):
            continue
        shutil.copyfile(os.path.join(export_dir, name),
                        os.path.join(dst_dir, name))


def run_checker(root: str, timeout: int = 120) -> tuple:
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    checker = os.path.join(REPO_ROOT, CHECKER_REL)
    proc = subprocess.run(
        [sys.executable, "-X", "utf8", checker, "--root", root],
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
    for case in build_cases(source_root):
        tmp = tempfile.mkdtemp(prefix="ro-c-abi-selftest-")
        try:
            try:
                build_tree(tmp, source_root)
                if case["mutate"] is not None:
                    case["mutate"](tmp)
            except (AssertionError, OSError) as exc:
                failed += 1
                print("[FAIL] %s %s —— 变异注入失败：%s" % (case["id"], case["name"], exc))
                continue

            rc, out = run_checker(tmp)

            problems = []
            if rc != case["rc"]:
                problems.append("退出码是 %d，期望 %d" % (rc, case["rc"]))
            for frag in case["must"]:
                if frag not in out:
                    problems.append("输出里找不到 %r" % frag)
            for frag in case["must_not"]:
                if frag in out:
                    problems.append("输出里不该出现 %r，但它出现了" % frag)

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
        print("[FAIL] C ABI 对账检查器自检未通过 —— 检查器的「全绿」不可信")
        return 1
    print("[PASS] C ABI 对账检查器自检通过（每条路径都验证过，且不误报）")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
