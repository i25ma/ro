#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""TypeScript 门禁的 **变异自检**（RO 公开仓）。

为什么需要它
------------
**门禁自己全绿 ≠ 它真的会红。**

本仓已经吃过这个亏：`event_id` 三端各写各的编码、各自测试全绿，
却**从不产生相同的值** —— 因为没有任何一条检查把两端放在一起。
一道「守卫自检」如果只跑基线，绿的只是「基线绿」，
证明不了「它能不能拦住回归」。

所以这里造 **20 条变异**，逐条要求门禁给出正确判定 **并点名正确的理由**：

  · 基线绿（不改任何东西）
  · 三端常量各自漂移（TS / Kotlin / Swift）
  · 枚举成员缺失
  · 导出面漏转
  · 工程契约被改（运行时依赖 / 可擦除语法）
  · CI 接线被删 / 接了两处
  · Core 算法被改坏
  · **golden runner 入口失效**（重注入本仓真踩过的那个缺陷，
    但**改成与平台无关**的形态 —— 历史形态在 POSIX 上恰好拼对、根本不生效）
  · golden 输出格式被改坏
  · 单测空转
  · **三端同时漂移**（静态对账**看不出来**，只能靠冻结向量兜住）
  · 端特有成员未登记
  · **哨兵被摘掉**（不许无限套娃）
  · **类型检查入口又依赖 `.bin/tsc` 形态**（不许依赖平台相关的派生产物）
  · **入口强退**（`process.exit()` → Windows 上 Node 会在**退出期**崩溃 → 门禁假红）

最后一条（M17）是本自检的**核心**：把三端**同时**改成同一个错值，
静态对账会判「三端一致」而**放行** —— 这正是「两端集合相等不等于抽取是对的」。
只有冻结向量的 expect 能抓住它。**没有这一条，自检就只是自欺欺人。**

⚠️ **每一条变异都必须与平台无关**（2026-11-03 CI 首次真跑暴露的教训）：
平台相关的变异在 CI 上会「假绿」或「假红」，两种都会把门禁的可信度悄悄毁掉。

用法
----
    python tools/selftest_typescript.py [--keep]

环境变量：
    RO_BASH=...   指定 bash（**必须**是 Git Bash；PATH 上的 `bash` 在 Windows 上
                   是 WSL 启动器，行为完全不同）
    RO_NODE=...   指定 node

约束：仅使用 Python 3 标准库。
"""

from __future__ import annotations

import argparse
import io
import os
import re
import shutil
import subprocess
import sys
import tempfile

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except AttributeError:  # pragma: no cover - Python < 3.7
    pass


REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# 临时树必须包含**全部**被测文件。
# ⚠️ 漏一个 → 门禁在临时树里报「读不到文件」→ 基线红 → 整套变异验证失去意义
#    （而「基线红」会被误读成「变异没抓住」）。
TREE_FILES = (
    "core/typescript/src/abi.ts",
    "core/typescript/src/core.ts",
    "core/typescript/src/vectors.ts",
    "core/typescript/src/golden-runner.ts",
    "core/typescript/src/index.ts",
    "core/typescript/test/core.test.ts",
    "core/typescript/test/golden.test.ts",
    "core/typescript/package.json",
    "core/typescript/tsconfig.json",
    # ⚠️ 它**不**被这道门禁执行（只被「入口不许强退」那一轮**扫**）——
    #    选它做变异对象，正是因为「改了它只有那一条规则会红」→ **单理由红**，
    #    与平台无关（Windows / Linux 上表现一致）。
    "core/bindings/cocos/tools/plan-runner.ts",
    "core/kotlin/src/main/kotlin/com/ro/core/RoEnums.kt",
    "core/kotlin/src/main/kotlin/com/ro/core/RoCore.kt",
    "core/swift/Sources/RoCoreKit/RoEnums.swift",
    "core/swift/Sources/RoCoreKit/RoCore.swift",
    "golden/core/vectors.json",
    "scripts/check-typescript.sh",
    "scripts/lib/common.sh",
    "tools/check_typescript.py",
    # ⚠️ `check_typescript.py` 现在 **import** 它（「怎么把 TS 源码变成可扫描的文本」
    #    的共用真源）→ 临时树里缺它 → **基线就红**（会被误读成「变异没抓住」）。
    "tools/tsscan.py",
    ".github/workflows/ci.yml",
)

# node_modules 要不要一起拷进临时树？
# 拷了 → 类型检查那一环也会被执行（更完整，但每次变异多花几秒）；
# 不拷 → 类型检查走 SKIP 分支（其余断言照样跑）。
COPY_NODE_MODULES = True


# ---------------------------------------------------------------------------
# 工具
# ---------------------------------------------------------------------------

def find_bash() -> str:
    """找一个**真的是 Git Bash** 的 bash。

    ⚠️ PATH 上的 `bash` 在 Windows 上是 `C:\\Windows\\System32\\bash.exe`
    —— 那是 **WSL 启动器**，它会把 `/d/...` 当成 WSL 路径，行为与 Git Bash 完全不同。
    → 必须显式排除它。
    """
    env = os.environ.get("RO_BASH")
    if env and os.path.isfile(env):
        return env
    candidates = [
        r"C:\Program Files\Git\bin\bash.exe",
        r"C:\Program Files (x86)\Git\bin\bash.exe",
        "/usr/bin/bash",
        "/bin/bash",
    ]
    for path in candidates:
        if os.path.isfile(path):
            return path
    found = shutil.which("bash")
    if found and "system32" not in found.replace("\\", "/").lower():
        return found
    raise SystemExit("找不到 Git Bash（可用 RO_BASH=... 指定）")


def find_node() -> str:
    env = os.environ.get("RO_NODE")
    if env and os.path.isfile(env):
        return env
    candidates = [
        r"C:\nvm4w\nodejs\node.exe",
        r"C:\Program Files\nodejs\node.exe",
        "/usr/local/bin/node",
        "/usr/bin/node",
    ]
    for path in candidates:
        if os.path.isfile(path):
            return path
    found = shutil.which("node")
    if found:
        return found
    raise SystemExit("找不到 node（可用 RO_NODE=... 指定）")


def write_text(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with io.open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write(text)


def read_text(path: str) -> str:
    with io.open(path, "r", encoding="utf-8", newline="") as fh:
        return fh.read()


def patch(root: str, rel: str, old: str, new: str, count: int = 1) -> None:
    """在临时树里替换一段文本，并 **回读校验**。

    ⚠️ **计数器不是证据，回读才是**（本仓踩过：补丁脚本报「改了 N 处」
    却一处都没改 —— 那只是重新绑定了局部名）。
    ⚠️ 回读要比对**整份文件**，不能只判断「旧文本还在不在」——
       当 `new` 本身**包含** `old` 时（例如在行尾追加内容），
       「旧文本还在」是**正常**的，用它当判据会误报。
    """
    path = os.path.join(root, rel)
    text = read_text(path)
    actual = text.count(old)
    if actual != count:
        raise AssertionError(
            "锚点在 %s 里命中 %d 次（期望 %d）：%r" % (rel, actual, count, old))
    expected = text.replace(old, new)
    write_text(path, expected)
    back = read_text(path)
    if back != expected:
        raise AssertionError("回读校验失败：落盘内容与预期不一致（%s）" % rel)


# ---------------------------------------------------------------------------
# 变异用例
# ---------------------------------------------------------------------------

def m_baseline(root: str) -> None:
    """基线：什么都不改。"""


def m_ts_constant(root: str) -> None:
    patch(root, "core/typescript/src/abi.ts",
          "  CONSENT_DENIED: 1,\n", "  CONSENT_DENIED: 9,\n")


def m_kotlin_constant(root: str) -> None:
    patch(root, "core/kotlin/src/main/kotlin/com/ro/core/RoEnums.kt",
          "const val CONSENT_DENIED = 1", "const val CONSENT_DENIED = 9")


def m_swift_constant(root: str) -> None:
    patch(root, "core/swift/Sources/RoCoreKit/RoEnums.swift",
          "case consentDenied = 1", "case consentDenied = 9")


def m_ts_missing_member(root: str) -> None:
    patch(root, "core/typescript/src/abi.ts",
          "  /** 该 SDK 被禁用（`enabled: false`）。 */\n  DISABLED: 6,\n", "")


def m_index_missing_export(root: str) -> None:
    patch(root, "core/typescript/src/index.ts", "  RoTrigger,\n", "")


def m_runtime_dependency(root: str) -> None:
    patch(root, "core/typescript/package.json",
          '  "license": "Apache-2.0",',
          '  "license": "Apache-2.0",\n  "dependencies": { "left-pad": "1.0.0" },')


def m_not_erasable(root: str) -> None:
    patch(root, "core/typescript/tsconfig.json",
          '"erasableSyntaxOnly": true', '"erasableSyntaxOnly": false')


def m_ci_unwired(root: str) -> None:
    patch(root, ".github/workflows/ci.yml",
          "run: bash scripts/check-typescript.sh",
          "run: echo 这一层没有接进流水线")


def m_ci_wired_twice(root: str) -> None:
    patch(root, ".github/workflows/ci.yml",
          "run: bash scripts/check-typescript.sh",
          "run: bash scripts/check-typescript.sh\n      - name: 第二处\n"
          "        run: bash scripts/check-typescript.sh")


def m_core_algorithm(root: str) -> None:
    """把 init 动作改成 report —— 语义坏了，单测必须抓到。"""
    patch(root, "core/typescript/src/core.ts",
          "    // (f) 初始化\n    out.push({\n      action: RoActionType.INIT_SDK,",
          "    // (f) 初始化\n    out.push({\n      action: RoActionType.REPORT,")


def m_runner_entry_broken(root: str) -> None:
    """**重注入本仓真踩过的缺陷**：入口判断用手工拼的 `file://` 路径。

    Windows 上 `file://D:/...` ≠ `file:///D:/...` → 入口永不触发 →
    进程以 0 退出但**什么也没产出**。
    → 门禁必须靠「输出文件存在 + 行数 == 用例数」把它抓住。

    ⚠️ **这条变异必须与平台无关** —— 这是本仓 2026-11-03 CI 首次真跑暴露的
    第二个独立缺陷：

    历史上那个缺陷**只在 Windows 上显形**：POSIX 上 `file://` + `/abs/path`
    **恰好**等于 `file:///abs/path`（斜杠数正好对上）→ 照抄历史形态的变异
    在 Linux 上**根本不生效** → 门禁不会红 → 自检在 CI 上判「这条变异没被抓住」。

    （当时 CI 上 M12 报的是「类型检查失败」，那只是**另一处缺陷的输出把它淹没了**；
      等类型检查修好，M12 会从「被淹没」变成「变异没生效」继续红。）

    → 这里保留「手工拼 `file://`、斜杠数不对」这个缺陷形状，
      但让它在**所有平台**都拼错：额外去掉开头的 `/`
      （POSIX 少一个斜杠、Windows 本来就少一个斜杠）。
    """
    patch(root, "core/typescript/src/golden-runner.ts",
          "import.meta.url === pathToFileURL(process.argv[1]).href",
          r'import.meta.url === `file://${process.argv[1].replace(/\\/g, "/").replace(/^\//, "")}`')


def m_output_format(root: str) -> None:
    """分隔符从「一个空格」改成「两个空格」—— 冻结用例的格式断言必须抓到。"""
    patch(root, "core/typescript/src/golden-runner.ts",
          '    line += " ";', '    line += "  ";')


def m_empty_tests(root: str) -> None:
    """单测空转：一个测试都没有也算通过 → 必须报红。

    ⚠️ 只**覆盖**已有的测试文件，不新增文件 ——
       新增的文件不会被 `restore()` 删掉，会污染后续用例。
    """
    for rel in ("core/typescript/test/core.test.ts",
                "core/typescript/test/golden.test.ts"):
        write_text(os.path.join(root, rel), "// 故意留空：一个测试都没有。\n")


def m_all_three_drift(root: str) -> None:
    """**三端同时漂移** —— 静态对账会判「三端一致」而放行。

    这正是「两端集合相等不等于抽取是对的」：
    · 静态对账：两端都变成 2 → **一致** → 放行；
    · 自洽单测：实现与断言都读同一个常量 → **一起错** → 放行；
    · **只有**冻结向量的 `expect`（字面量）能抓住它。
    """
    patch(root, "core/typescript/src/abi.ts",
          "  CONSENT_DENIED: 1,\n", "  CONSENT_DENIED: 2,\n")
    patch(root, "core/kotlin/src/main/kotlin/com/ro/core/RoEnums.kt",
          "const val CONSENT_DENIED = 1", "const val CONSENT_DENIED = 2")
    patch(root, "core/swift/Sources/RoCoreKit/RoEnums.swift",
          "case consentDenied = 1", "case consentDenied = 2")


def m_undeclared_member(root: str) -> None:
    """端特有公开成员不登记 → 必须报红（防止「随便加成员」）。"""
    patch(root, "core/kotlin/src/main/kotlin/com/ro/core/RoCore.kt",
          "    const val MAX_SDK_ID = 31",
          "    const val MAX_SDK_ID = 31\n\n"
          "    /** 故意多出来的公开成员（应当触发「未登记」断言）。 */\n"
          "    fun extraHelper(): Int = 0")


def m_sentinel_removed(root: str) -> None:
    """**哨兵被摘掉** → 必须当场报红并点名「递归」，而不是无限套娃。

    哨兵是「门禁 → 自检 → 门禁」这条回边的唯一断点。
    把它摘掉而不设深度守卫，就是**无限递归**（会挂死，
    而且症状长得像「路径传错了」）。
    → 深度守卫必须把它变成一句响亮的红。
    """
    patch(root, "scripts/check-typescript.sh",
          'if [ "${RO_TS_SELFTEST:-1}" != "1" ]; then',
          'if [ "${RO_TS_SELFTEST:-1}" == "__never__" ]; then')


# 门禁里 `find_tsc()` 的**两个候选入口**（顺序敏感）。
# M19 变异要把它们**对调** → 门禁又去依赖 `.bin/tsc` 的形态。
_FIND_TSC_HEAD = r"""  if [ -f "$TS_DIR/node_modules/typescript/bin/tsc" ]; then
    printf '%s\n' "$TS_DIR/node_modules/typescript/bin/tsc"
    return 0
  fi
  if [ -f "$TS_DIR/node_modules/.bin/tsc" ]; then
    printf '%s\n' "$TS_DIR/node_modules/.bin/tsc"
    return 0
  fi
"""

_FIND_TSC_HEAD_SWAPPED = r"""  if [ -f "$TS_DIR/node_modules/.bin/tsc" ]; then
    printf '%s\n' "$TS_DIR/node_modules/.bin/tsc"
    return 0
  fi
  if [ -f "$TS_DIR/node_modules/typescript/bin/tsc" ]; then
    printf '%s\n' "$TS_DIR/node_modules/typescript/bin/tsc"
    return 0
  fi
"""


def m_tsc_entry_depends_on_bin(root: str) -> None:
    """类型检查入口又依赖 `.bin/tsc` 的形态 → 必须红。

    ⚠️ **这条变异必须与平台无关**，否则它会**假绿**：

    临时树里的 `.bin/tsc` 被 `materialize_hostile_bin_tsc()` **主动**做成了
    「普通文件副本」（最坏形态）。若门禁优先选它 → 那条 `require('../lib/tsc.js')`
    会从 `.bin/` 解析 → 找不到 `node_modules/lib/tsc.js` → tsc 退出码 1 →
    门禁红。**在 Linux 与 Windows 上都成立**。

    → 反过来说：如果哪天这条变异在某个平台上不红了，
      说明 `materialize_hostile_bin_tsc()` 没生效（形态没被做坏），
      **不是**说明门禁变好了。
    """
    patch(root, "scripts/check-typescript.sh",
          _FIND_TSC_HEAD, _FIND_TSC_HEAD_SWAPPED)


def m_forced_exit(root: str) -> None:
    """把 `@ro/cocos` 的 plan runner 改回 **强退**（`process.exit(...)`）。

    ⚠️ **选这个文件是刻意的**：
    这道门禁**不执行** cocos runner（只被「入口不许强退」那一轮**扫**）
    → 改了它**只有那一条规则**会红 → **单理由红**，
    且与平台无关（Windows / Linux 表现一致）。
    """
    patch(root, "core/bindings/cocos/tools/plan-runner.ts",
          "process.exitCode = main();", "process.exit(main());")


CASES = [
    {"id": "M1", "name": "基线（不改任何东西）→ 必须绿",
     "mutate": m_baseline, "rc": 0,
     "must": ["[PASS]"], "must_not": ["[FAIL]"]},

    {"id": "M2", "name": "TS 端 ABI 常量漂移 → 必须红并点名「value-mismatch」",
     "mutate": m_ts_constant, "rc": 1,
     "must": ["value-mismatch", "RoReason"], "must_not": []},

    {"id": "M3", "name": "Kotlin 端 ABI 常量漂移 → 必须红并点名「value-mismatch」",
     "mutate": m_kotlin_constant, "rc": 1,
     "must": ["value-mismatch", "RoReason"], "must_not": []},

    {"id": "M4", "name": "Swift 端 ABI 常量漂移 → 必须红并点名「value-mismatch」",
     "mutate": m_swift_constant, "rc": 1,
     "must": ["value-mismatch", "RoReason"], "must_not": []},

    {"id": "M5", "name": "TS 端少一个枚举成员 → 必须红并点名「undeclared-member」",
     "mutate": m_ts_missing_member, "rc": 1,
     "must": ["undeclared-member", "DISABLED"], "must_not": []},

    {"id": "M6", "name": "index.ts 漏转一个导出 → 必须红并点名「not-reexported」",
     "mutate": m_index_missing_export, "rc": 1,
     "must": ["not-reexported", "RoTrigger"], "must_not": []},

    {"id": "M7", "name": "package.json 出现运行时依赖 → 必须红并点名「not-zero」",
     "mutate": m_runtime_dependency, "rc": 1,
     "must": ["not-zero"], "must_not": []},

    {"id": "M8", "name": "tsconfig 关掉可擦除语法 → 必须红并点名「erasableSyntaxOnly」",
     "mutate": m_not_erasable, "rc": 1,
     "must": ["erasableSyntaxOnly"], "must_not": []},

    {"id": "M9", "name": "CI 接线被删 → 必须红并点名「没接进流水线」",
     "mutate": m_ci_unwired, "rc": 1,
     "must": ["not-wired", "没接进流水线"], "must_not": []},

    {"id": "M10", "name": "CI 接线接了两处 → 必须红并点名「恰好一处」",
     "mutate": m_ci_wired_twice, "rc": 1,
     "must": ["wired-twice", "恰好一处"], "must_not": []},

    {"id": "M11", "name": "Core 算法被改坏 → 单测必须红",
     "mutate": m_core_algorithm, "rc": 1,
     "must": ["[FAIL]", "单测"], "must_not": []},

    {"id": "M12", "name": "**golden runner 入口失效**（退出码 0 但无产出）→ 必须红",
     "mutate": m_runner_entry_broken, "rc": 1,
     "must": ["[FAIL]", "没有产出输出文件"], "must_not": []},

    {"id": "M13", "name": "golden 输出格式被改坏 → 单测必须红",
     "mutate": m_output_format, "rc": 1,
     "must": ["[FAIL]", "单测"], "must_not": []},

    {"id": "M14", "name": "单测空转（0 个测试）→ 必须红并点名「空转」",
     "mutate": m_empty_tests, "rc": 1,
     "must": ["[FAIL]", "空转"], "must_not": []},

    {"id": "M15", "name": "端特有公开成员未登记 → 必须红并点名「undeclared-function」",
     "mutate": m_undeclared_member, "rc": 1,
     "must": ["undeclared-function", "extraHelper"], "must_not": []},

    {"id": "M16", "name": "**三端同时漂移**（静态对账与自洽单测都看不出来）→ 冻结向量必须兜住",
     "mutate": m_all_three_drift, "rc": 1,
     "must": ["[FAIL]", "单测"], "must_not": []},

    {"id": "M17", "name": "TS 端算法语义漂移（同意门闩失效）→ 单测必须红",
     "mutate": lambda root: patch(
         root, "core/typescript/src/core.ts",
         "state.consentState !== RoConsentState.GRANTED",
         "state.consentState === RoConsentState.DENIED"),
     "rc": 1,
     "must": ["[FAIL]", "单测"], "must_not": []},

    {"id": "M18", "name": "**哨兵被摘掉** → 必须当场报红并点名「递归」，不许无限套娃",
     "mutate": m_sentinel_removed, "rc": 1,
     "must": ["[FAIL]", "递归"], "must_not": []},

    {"id": "M19", "name": "类型检查入口又依赖 `.bin/tsc` 形态 → 必须红并点名「类型检查失败」",
     "mutate": m_tsc_entry_depends_on_bin, "rc": 1,
     "must": ["[FAIL]", "类型检查失败"], "must_not": []},

    {"id": "M20", "name": "**入口强退**（`process.exit()`）→ 必须红并点名「forced-exit」",
     "mutate": m_forced_exit, "rc": 1,
     "must": ["[FAIL]", "forced-exit", "plan-runner.ts"], "must_not": []},
]


# ---------------------------------------------------------------------------
# 运行
# ---------------------------------------------------------------------------

def build_tree(dest: str) -> None:
    """把被测文件拷进临时树。"""
    for rel in TREE_FILES:
        src = os.path.join(REPO_ROOT, rel)
        if not os.path.isfile(src):
            raise SystemExit("被测文件不存在：%s" % rel)
        dst = os.path.join(dest, rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy2(src, dst)
    if COPY_NODE_MODULES:
        src = os.path.join(REPO_ROOT, "core", "typescript", "node_modules")
        if os.path.isdir(src):
            dst = os.path.join(dest, "core", "typescript", "node_modules")
            # ⚠️ **拷贝要保形**（`symlinks=True`）：
            #
            #    Linux 上 npm 装的 `node_modules/.bin/tsc` 是**符号链接** →
            #    `../typescript/bin/tsc`，而那个文件的内容是 `require('../lib/tsc.js')`。
            #    `copytree` 默认 `symlinks=False` 会**解引用**它 → 拷成**普通文件副本** →
            #    它的相对 require 从 `typescript/bin/` 变成了 `.bin/` →
            #    找不到 `node_modules/lib/tsc.js` → node 加载失败 → `tsc` 退出码 1。
            #
            #    ⚠️ 但**保形不是门禁可以依赖的前提**：
            #    `.bin/tsc` 的形态由 npm 在哪个平台怎么装决定（符号链接 / cmd shim /
            #    POSIX shell shim / 手工拷贝的普通副本），门禁若拿它当入口，
            #    就会在某种形态下必然失败（2026-11-03 CI 首次真跑就栽在 Linux 上；
            #    本机 Windows 装的恰好**本来就是**副本 → 症状一模一样）。
            #    → 门禁改用**包内真实入口** `node_modules/typescript/bin/tsc`
            #      （相对 require 相对它自己的真实路径解析 → 与形态无关）。
            #    → 并且临时树里**主动**把 `.bin/tsc` 做成最坏形态（见下），
            #      让「门禁不依赖 `.bin` 形态」这条性质在**任何平台**都能被本地基线覆盖。
            try:
                shutil.copytree(src, dst, dirs_exist_ok=True, symlinks=True)
            except (OSError, shutil.Error):
                # Windows 上没有 symlink 权限 → 退回「解引用」拷贝。
                # ⚠️ **必须先清掉半成品**：copytree 失败会留下**部分树**，
                #    直接重拷会与残留混在一起 → 临时树不再是「干净基线」。
                shutil.rmtree(dst, ignore_errors=True)
                shutil.copytree(src, dst, dirs_exist_ok=True, symlinks=False)
            materialize_hostile_bin_tsc(dst)
        else:
            print("[NOTE] node_modules 不存在 → 类型检查那一环在临时树里走 SKIP")


def materialize_hostile_bin_tsc(node_modules: str) -> None:
    """把临时树里的 `node_modules/.bin/tsc` 强行变成「**普通文件副本**」。

    ⚠️ **为什么要在临时树里主动制造这个形态**：

    `.bin/tsc` 的形态取决于 npm 在哪个平台怎么装：

    | 平台 / 手法            | `.bin/tsc` 的形态                    |
    |------------------------|-------------------------------------|
    | Linux（`npm ci`）      | **符号链接** → `../typescript/bin/tsc` |
    | Windows（`npm`）       | `.cmd` shim + POSIX shell shim        |
    | `copytree` 解引用      | **普通文件副本**                      |
    | 手工拷贝                | **普通文件副本**                      |

    副本的内容是 `require('../lib/tsc.js')`，这条**相对 require** 相对
    「副本自己所在的目录」解析：

    * 副本在 `typescript/bin/` → `typescript/lib/tsc.js` ✅
    * 副本在 `.bin/`           → `node_modules/lib/tsc.js` ❌ **不存在**

    → 拿 `.bin/tsc` 当入口的写法在这种形态下**必然失败**。

    为什么不能只靠「本机恰好是坏的」来发现问题：

    * 如果临时树里 `.bin/tsc` 恰好是**好的**（Linux + 保形拷贝），
      那么「门禁依赖了 `.bin` 形态」这件事**根本测不出来** ——
      变异用例会**假绿**，而 CI 上却会炸。
    * 反过来，如果临时树里它是**坏的**，而门禁已经改用包内真实入口，
      基线就仍然绿 —— 说明门禁**不依赖**形态 ✅。

    → 所以这里**主动**把临时树做成最坏形态：让这条性质在**任何平台**
      都被本地基线覆盖，也被 M19 变异覆盖。
    """
    bin_tsc = os.path.join(node_modules, ".bin", "tsc")
    real_tsc = os.path.join(node_modules, "typescript", "bin", "tsc")
    if not os.path.lexists(bin_tsc) or not os.path.isfile(real_tsc):
        return
    if os.path.islink(bin_tsc):
        # ⚠️ **必须先删链接本身**：直接 copy 会**穿过符号链接**写坏真入口。
        os.remove(bin_tsc)
    # copy2 保留权限位 → Linux 上仍是 755 → 直接执行也可用（失败原因跨平台一致）。
    shutil.copy2(real_tsc, bin_tsc)
    try:
        # ⚠️ **显式钉死可执行位**：
        #    若源文件不是 755，副本就不可直接执行 → M19 的失败原因会变成
        #    「Permission denied」（退出码 126）而不是「Cannot find module」（退出码 1）
        #    → **跨平台的失败理由不一致**，会让「点名了正确的理由」这条判据失真。
        os.chmod(bin_tsc, 0o755)
    except OSError:
        pass


def snapshot(root: str) -> dict:
    """记下所有被测文件的原始内容（用于逐条还原）。"""
    out = {}
    for rel in TREE_FILES:
        out[rel] = read_text(os.path.join(root, rel))
    return out


def restore(root: str, snap: dict) -> None:
    for rel, text in snap.items():
        write_text(os.path.join(root, rel), text)


def run_gate(root: str, bash: str, node: str):
    env = dict(os.environ)
    env["RO_NODE"] = node
    # ⚠️ **必须显式指定 Python**：PATH 上的 `python3` 在 Windows 上常常是
    #    Microsoft Store 的**占位桩**（`WindowsApps\python3.exe`）——
    #    它存在、能被 `command -v` 找到，一跑就退出 127。
    #    不指定的话，门禁会以 127 结束，而那**看起来**像「门禁脚本坏了」。
    env["RO_PYTHON"] = sys.executable
    env["PYTHONIOENCODING"] = "utf-8"
    # ⚠️ **哨兵**：门禁末尾会调本自检，而本自检调的是**门禁本身**
    #    （「空转判定」「golden 无产出判定」这两条断言住在门禁里）。
    #    不设这个哨兵就是**无限递归** —— 症状长得像「路径传错了」，
    #    实际是递归把自己套进去了。
    env["RO_TS_SELFTEST"] = "0"
    env["RO_TS_SELFTEST_DEPTH"] = "1"
    # 在临时树里跑，让门禁自己解析仓库根（避免路径形态的差异）。
    proc = subprocess.run(
        [bash, "scripts/check-typescript.sh"],
        cwd=root, env=env, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=900)
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def main() -> int:
    parser = argparse.ArgumentParser(description="TypeScript 门禁的变异自检")
    parser.add_argument("--keep", action="store_true", help="保留临时树（调试用）")
    args = parser.parse_args()

    bash = find_bash()
    node = find_node()
    print("bash: %s" % bash)
    print("node: %s" % node)

    work = tempfile.mkdtemp(prefix="ro-ts-selftest-")
    print("临时树: %s" % work)
    try:
        build_tree(work)
        snap = snapshot(work)

        passed = 0
        failed = 0
        for case in CASES:
            restore(work, snap)
            try:
                case["mutate"](work)
            except AssertionError as exc:
                print("[FAIL] %s 变异注入失败：%s" % (case["id"], exc))
                failed += 1
                continue

            rc, output = run_gate(work, bash, node)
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
                # ⚠️ **诊断不能只挑 `[FAIL]` 行** ——
                #    那会把**真正的错误行**过滤掉
                #    （`node:internal/modules/cjs/loader` / `error TS2304: ...`），
                #    只剩下「类型检查失败（退出码 1）」这种**没法定位**的结论 ——
                #    而「报错离原因很远」正是本仓反复吃亏的那一类。
                #    → **先捞错误行**，再给 `[FAIL]` 行，都没有就给尾部。
                lines = output.splitlines()
                errs = [ln for ln in lines
                        if re.search(r"error TS|error:|Error:|Cannot find|not found|"
                                     r"loader|ENOENT|Traceback", ln)]
                fails = [ln for ln in lines if "[FAIL]" in ln or "HIT" in ln]
                shown = (errs + fails)[:10]
                if not shown:
                    shown = lines[-12:]
                for line in shown:
                    print("       | %s" % line.strip()[:200])
            else:
                passed += 1
                print("[PASS] %s %s" % (case["id"], case["name"]))

        total = passed + failed
        print("")
        print("变异自检: %d/%d 全中" % (passed, total))
        if failed:
            print("结果: 失败 —— 有 %d 条变异没被门禁抓住" % failed)
            return 1
        if total == 0:
            print("结果: 失败 —— 一条用例都没有（空集合必须判红）")
            return 1
        print("结果: 通过")
        return 0
    finally:
        if args.keep:
            print("（--keep：临时树保留在 %s）" % work)
        else:
            shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
