#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""RO 适配器层（Kotlin）门禁的判定器。

为什么需要它
------------
本仓曾有 **32 道门禁，一道也没有**指向 `ro/adapters/` ——
第 5 个适配器（`ro-adapter-crashlytics-android`）建出来之后，
它在 CI 里 **完全没有任何保护**：改坏了没人拦、单测烂了没人知道。

这道门禁闭合五件事：

  ⓪  **CI 接线** —— `ci.yml` 与 `scripts/run-all.sh` 里**各恰好一处**调用了它。
  ①  **结构对账** —— 适配器模块目录 ↔ `settings.gradle.kts` 的 `include` ↔
      `RoAdapterRegistry.registeredAdapterIds` ↔ 注册表的 `when` 映射 ↔
      `spec/adapter-enum.json` ↔ conformance 的被测清单。
  ②  **每个适配器模块都声明了 `mainClass`** —— 否则它的 `roTest` 被 `SKIPPED`，
      **一个用例都没跑**，而 `roTestAll` 照样 BUILD SUCCESSFUL。
  ③  **conformance 套件真跑**，且**真的跑出了检查项**（空转不算通过）。
  ④  **适配器全量测试真跑**，且**每个适配器模块都有真跑过的用例**。

为什么静态对账不能省（Kotlin 单测证不了的那几条）
--------------------------------------------------
conformance 的 Kotlin 单测已经守住了「注册表 == 被测清单」。但它**读不到**
`settings.gradle.kts`，也**看不见**磁盘上的目录：

  · **模块目录存在、却没被 `include`** → gradle 根本不编译它 →
    它不在注册表里 → 客户按 `spec/adapter-enum.json` 配了它 →
    宿主报 `adapter_not_found` → **适配器静默缺席**。
  · **注册表的 `when` 多了一个分支、而 `registeredAdapterIds` 没有** →
    `create(id)` 能返回适配器，但注册表说「没注册」→ **两份清单漂了**。
  · **适配器模块没声明 `mainClass`** → 它的 `roTest` 被 `SKIPPED` → 空转。

这三条都是「**各写各的、看着都齐整**」的漂移 —— 必须机械守住。

⚠️ **gradle 输出不是 UTF-8**
----------------------------
Windows 上 gradle 会把子进程输出**重编码成控制台代码页**（GBK），
Linux 上是 UTF-8 → 同一份正则要吃两套字节。
→ 逐行容错解码（UTF-8 → GBK → 替换字符），复用
  `scripts/lib/summary.py` 的 `decode_line`（**唯一真源**，不另写一份）。

用法
----
    python tools/check_adapters_conformance.py wiring --root <仓库根>
    python tools/check_adapters_conformance.py layout --root <仓库根>
    python tools/check_adapters_conformance.py report --root <仓库根> --file <gradle 输出>

退出码：0 = 通过；1 = 失败；2 = 用法错误。
"""

from __future__ import annotations

import argparse
import io
import json
import os
import re
import sys

# ⚠️ **必须强制 UTF-8** —— Windows 控制台默认走本地代码页（GBK）。
#    本工具的输出要被**父进程**读（门禁壳脚本 grep 它、自检断言它），
#    走 GBK 就意味着父进程按 UTF-8 解码时拿到**乱码** →
#    断言「输出里点了名某个理由」会**假失败**。
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):  # pragma: no cover
        pass

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(HERE)

# 复用汇总器的容错解码（**唯一真源**）—— 不另写一份，否则两份迟早漂。
sys.path.insert(0, os.path.join(REPO_ROOT, "scripts", "lib"))
from summary import decode_line  # noqa: E402  （必须在 sys.path 调整之后 import）

# ---- 路径（相对仓库根）-------------------------------------------------------
GATE_SCRIPT = "scripts/check-adapters-conformance.sh"
SETTINGS_REL = os.path.join("adapters", "settings.gradle.kts")
ADAPTER_MODULES_REL = os.path.join("adapters", "adapters")
REGISTRY_REL = os.path.join(
    "adapters", "adapters", "registry", "src", "main", "kotlin",
    "com", "ro", "adapter", "registry", "RoAdapterRegistry.kt",
)
CONFORMANCE_SUITE_REL = os.path.join(
    "adapters", "conformance", "src", "main", "kotlin",
    "com", "ro", "conformance", "ConformanceSuite.kt",
)
ADAPTER_ENUM_REL = os.path.join("spec", "adapter-enum.json")
GRADLE_VERSION_REL = os.path.join("adapters", "gradle-version.txt")
CI_YML_REL = os.path.join(".github", "workflows", "ci.yml")
RUN_ALL_REL = os.path.join("scripts", "run-all.sh")

# 适配器模块在 gradle 里的路径前缀（`:adapters:` 是**容器工程**，
# 后面那段才是模块名 == artifact 名 == 目录名）
GRADLE_ADAPTER_DIR = ":adapters:"
ADAPTER_PREFIX = GRADLE_ADAPTER_DIR + "ro-adapter-"

# ---- 正则 ---------------------------------------------------------------------
INCLUDE_RE = re.compile(r'^\s*include\(\s*"([^"]+)"\s*\)', re.M)
REGISTERED_SET_RE = re.compile(
    r"registeredAdapterIds\s*:\s*Set<Int>\s*=\s*setOf\(([^)]*)\)",
)
INT_RE = re.compile(r"\d+")
WHEN_BRANCH_RE = re.compile(r"^\s*(\d+)\s*->\s*([A-Za-z_][A-Za-z0-9_]*)\s*\(", re.M)
CLASS_DECL_RE_CACHE: dict[str, re.Pattern] = {}
MODULE_FIELD_RE = re.compile(r'\bmodule\s*=\s*"([^"]+)"')
ADAPTER_ID_FIELD_RE = re.compile(r"\badapterId\s*=\s*(\d+)")
MAIN_CLASS_RE = re.compile(r'mainClass\.set\(\s*"([^"]+)"\s*\)')

# gradle 输出
TASK_ROTEST_RE = re.compile(r"^> Task (?P<path>:\S+):roTest(?P<skip>\s+SKIPPED)?\s*$")
SUITE_RE = re.compile(
    r"^===\s*(?P<name>[^:]+?)\s*:\s*[^\d]*?(?P<passed>\d+)\s*/\s*[^\d]*?(?P<failed>\d+)\s*===\s*$"
)
REPORT_HEADER_RE = re.compile(r"^=+.*conformance.*=+\s*$")
SEPARATOR_RE = re.compile(r"^=+\s*$")

# gradle 版本在 ci.yml 里**不许写死**（必须从唯一真源文件读）
GRADLE_VERSION_LITERAL_RE = re.compile(r"gradle-version\s*:\s*['\"]?\s*\d")


# ---- 读文件 -------------------------------------------------------------------
def read_text(path: str) -> str:
    with io.open(path, "r", encoding="utf-8", errors="replace") as fh:
        return fh.read()


def decode_text_file(path: str) -> str:
    """逐行**容错**解码一个文件（UTF-8 → GBK → 替换字符）。

    ⚠️ 逐行而不是整块：gradle 的输出可能**混着**两种编码
    （子进程自己写的 UTF-8 + gradle 自己写的控制台代码页），
    整块解码一旦失败就退化成「全部替换字符」→ 中文线索全丢。
    """
    parts: list[str] = []
    with open(path, "rb") as fh:
        for raw in fh:
            parts.append(decode_line(raw))
    return "".join(parts)


# ---- 解析 ---------------------------------------------------------------------
def parse_includes(text: str) -> list[str]:
    """`settings.gradle.kts` 里 `include("...")` 的全部路径（保持声明顺序）。"""
    return [m.group(1) for m in INCLUDE_RE.finditer(text)]


def extract_function_body(text: str, signature: str) -> str:
    """截出某个函数的函数体（按花括号配平）。

    ⚠️ **不用正则去数括号**：函数体里有字符串、有注释，
    正则会数错 —— 而数错的后果是「解析到了别人的分支」。
    """
    idx = text.find(signature)
    if idx < 0:
        return ""
    start = text.find("{", idx)
    if start < 0:
        return ""
    depth = 0
    for i in range(start, len(text)):
        ch = text[i]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[start + 1:i]
    return text[start + 1:]


def parse_registry(text: str) -> tuple[set[int], dict[int, str]]:
    """注册表里两份清单：`registeredAdapterIds` 与 `create()` 的 `when` 分支。

    返回 `(已登记编号集合, {编号: 适配器类名})`。
    """
    registered: set[int] = set()
    m = REGISTERED_SET_RE.search(text)
    if m:
        registered = {int(x) for x in INT_RE.findall(m.group(1))}

    body = extract_function_body(text, "override fun create(adapterId: Int)")
    branches: dict[int, str] = {}
    for bm in WHEN_BRANCH_RE.finditer(body):
        branches[int(bm.group(1))] = bm.group(2)
    return registered, branches


def parse_covered(text: str) -> dict[str, int]:
    """conformance 被测清单：`模块名 -> adapter_id`。

    ⚠️ 按 `AdapterUnderTest(` **切块**，块内**分别**找 `module =` 与
    `adapterId =` —— **不靠两者的先后顺序**（顺序是巧合，不是契约）。
    """
    covered: dict[str, int] = {}
    for chunk in text.split("AdapterUnderTest(")[1:]:
        m = MODULE_FIELD_RE.search(chunk)
        i = ADAPTER_ID_FIELD_RE.search(chunk)
        if m and i:
            covered[m.group(1)] = int(i.group(1))
    return covered


def parse_adapter_enum(text: str) -> dict[str, dict]:
    """`spec/adapter-enum.json` → `{artifact: {adapter_id, sdk_id, platform}}`。"""
    data = json.loads(text)
    out: dict[str, dict] = {}
    for item in data.get("adapters", []):
        out[item["artifact"]] = {
            "adapter_id": int(item["adapter_id"]),
            "sdk_id": int(item["sdk_id"]),
            "platform": item["platform"],
        }
    return out


def class_decl_regex(class_name: str) -> re.Pattern:
    if class_name not in CLASS_DECL_RE_CACHE:
        CLASS_DECL_RE_CACHE[class_name] = re.compile(
            r"\b(?:class|object)\s+%s\b" % re.escape(class_name)
        )
    return CLASS_DECL_RE_CACHE[class_name]


def find_class_module(modules_dir: str, class_name: str) -> str | None:
    """在适配器模块目录里找「哪个模块声明了这个类」。

    ⚠️ **不靠 `when` 分支旁边的注释**（注释会被改、也可能压根没有）。
    """
    rx = class_decl_regex(class_name)
    if not os.path.isdir(modules_dir):
        return None
    for module in sorted(os.listdir(modules_dir)):
        if not module.startswith("ro-adapter-"):
            continue
        module_dir = os.path.join(modules_dir, module)
        if not os.path.isdir(module_dir):
            continue
        for base, _dirs, files in os.walk(module_dir):
            for name in files:
                if not name.endswith(".kt"):
                    continue
                if rx.search(read_text(os.path.join(base, name))):
                    return module
    return None


def module_declares_main_class(module_dir: str) -> bool:
    """模块的 `build.gradle.kts` 是否声明了 `roTest` 的 `mainClass`。"""
    build_file = os.path.join(module_dir, "build.gradle.kts")
    if not os.path.isfile(build_file):
        return False
    return MAIN_CLASS_RE.search(read_text(build_file)) is not None


# ---- 结构模型 -----------------------------------------------------------------
class Layout:
    """适配器层的结构事实（全部**从仓里读出来**，没有一处是写死的）。"""

    def __init__(self, root: str) -> None:
        self.root = os.path.abspath(root)
        self.includes: list[str] = []
        self.disk_modules: set[str] = set()
        self.registered_ids: set[int] = set()
        self.when_branches: dict[int, str] = {}
        self.when_modules: set[str] = set()
        self.when_unknown: list[str] = []
        self.enum_by_artifact: dict[str, dict] = {}
        self.covered: dict[str, int] = {}
        self.test_modules: list[str] = []      # 声明了 mainClass 的 gradle 路径
        self.adapter_paths: list[str] = []     # 适配器模块的 gradle 路径
        self.problems: list[str] = []

    @property
    def adapter_modules(self) -> set[str]:
        """被 `include` 的适配器模块名（artifact 名 == 模块目录名）。

        ⚠️ 剥掉的只是 `:adapters:` 这段**容器工程前缀** ——
        `ro-adapter-` 是模块名的一部分（它同时是 artifact 名），
        剥掉它会让「模块名 == 枚举表 artifact 名」这条对账永远对不上。
        """
        return {
            p[len(GRADLE_ADAPTER_DIR):]
            for p in self.includes
            if p.startswith(ADAPTER_PREFIX)
        }

    @property
    def registered_modules(self) -> set[str]:
        """注册表 `when` 分支**实际指向**的模块集合。"""
        return self.when_modules


def collect_layout(root: str) -> Layout:
    """把适配器层的结构事实**读出来**（不做判断，只采集）。"""
    lay = Layout(root)
    settings_path = os.path.join(root, SETTINGS_REL)
    if os.path.isfile(settings_path):
        lay.includes = parse_includes(read_text(settings_path))

    modules_dir = os.path.join(root, ADAPTER_MODULES_REL)
    if os.path.isdir(modules_dir):
        for name in sorted(os.listdir(modules_dir)):
            if name.startswith("ro-adapter-") and os.path.isdir(os.path.join(modules_dir, name)):
                lay.disk_modules.add(name)

    registry_path = os.path.join(root, REGISTRY_REL)
    if os.path.isfile(registry_path):
        lay.registered_ids, lay.when_branches = parse_registry(read_text(registry_path))
        for _adapter_id, class_name in lay.when_branches.items():
            module = find_class_module(modules_dir, class_name)
            if module is None:
                lay.when_unknown.append(class_name)
            else:
                lay.when_modules.add(module)

    enum_path = os.path.join(root, ADAPTER_ENUM_REL)
    if os.path.isfile(enum_path):
        lay.enum_by_artifact = parse_adapter_enum(read_text(enum_path))

    suite_path = os.path.join(root, CONFORMANCE_SUITE_REL)
    if os.path.isfile(suite_path):
        lay.covered = parse_covered(read_text(suite_path))

    # 哪些模块声明了 mainClass（= 它的 roTest 会真的跑）
    for path in lay.includes:
        # ⚠️ **不写死「哪些模块该有测试」** —— 判据是「它自己声明了 mainClass」。
        #    写死的清单迟早漂（新增模块忘了改清单 → 那个模块的测试就没人管了）。
        module_dir = os.path.join(root, "adapters", path.lstrip(":").replace(":", os.sep))
        if not os.path.isdir(module_dir):
            continue
        if module_declares_main_class(module_dir):
            lay.test_modules.append(path)
        if path.startswith(ADAPTER_PREFIX):
            lay.adapter_paths.append(path)
    return lay


# ---- 检查 ⓪：CI 接线 ----------------------------------------------------------
def count_wiring(path: str, needle: str) -> tuple[int, list[int]]:
    """数「非注释行」里出现 `needle` 的次数。

    ⚠️ **注释行不算**：解释性注释里提到脚本名是常态，
    把注释算进去 = 接线被删掉之后门禁仍然绿。
    """
    hits: list[int] = []
    if not os.path.isfile(path):
        return -1, hits
    with io.open(path, "r", encoding="utf-8", errors="replace") as fh:
        for lineno, line in enumerate(fh, 1):
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            if needle in line:
                hits.append(lineno)
    return len(hits), hits


def check_wiring(root: str) -> list[str]:
    problems: list[str] = []

    ci_path = os.path.join(root, CI_YML_REL)
    count, hits = count_wiring(ci_path, GATE_SCRIPT)
    if count == 0:
        problems.append(
            "CI 里没有调用 %s —— 这道门禁没接进流水线，"
            "「CI 也跑同样的断言」这一半就没了" % GATE_SCRIPT
        )
    elif count > 1:
        problems.append(
            "CI 里调用 %s 的地方有 %d 处（行 %s）—— 应当**恰好一处**，"
            "多处意味着有一处可能没接在 adapters 作业上"
            % (GATE_SCRIPT, count, ", ".join(str(n) for n in hits))
        )

    ra_path = os.path.join(root, RUN_ALL_REL)
    count, hits = count_wiring(ra_path, "check-adapters-conformance.sh")
    if count == 0:
        problems.append(
            "scripts/run-all.sh 里没有调用 check-adapters-conformance.sh —— "
            "本地门禁跑不到它，本机回归看不见"
        )
    elif count > 1:
        problems.append(
            "scripts/run-all.sh 里调用 check-adapters-conformance.sh 的地方有 %d 处"
            "（行 %s）—— 应当**恰好一处**" % (count, ", ".join(str(n) for n in hits))
        )
    return problems


# ---- 检查 ①：结构对账 --------------------------------------------------------
def check_layout(root: str) -> list[str]:
    problems: list[str] = []
    lay = collect_layout(root)

    if not lay.includes:
        return ["%s 里读不到任何 include —— 解析失败或工程不存在" % SETTINGS_REL]
    if not lay.enum_by_artifact:
        return ["%s 读不到适配器条目 —— 枚举表缺失或格式变了" % ADAPTER_ENUM_REL]
    if not lay.registered_ids and not lay.when_branches:
        return ["%s 读不到注册表 —— 注册表缺失或格式变了" % REGISTRY_REL]
    if not lay.covered:
        return ["%s 读不到被测清单 —— conformance 套件缺失或格式变了" % CONFORMANCE_SUITE_REL]

    included = lay.adapter_modules
    disk = lay.disk_modules

    # L1 目录 ↔ include（**双向**）
    missing_include = sorted(disk - included)
    if missing_include:
        problems.append(
            "适配器模块目录存在但**没有被 include**（gradle 不会编译它 → "
            "它不在注册表里 → 客户按枚举表配了它就会拿到 adapter_not_found）：%s"
            % ", ".join(missing_include)
        )
    missing_dir = sorted(included - disk)
    if missing_dir:
        problems.append(
            "settings.gradle.kts include 了不存在的适配器模块目录：%s" % ", ".join(missing_dir)
        )

    # L2 每个实现的模块都必须在枚举表里登记（platform 必须是 android/ios）
    for module in sorted(included):
        spec = lay.enum_by_artifact.get(module)
        if spec is None:
            problems.append(
                "适配器模块 %s 不在 %s 里登记 —— 客户按枚举表配了它就会落空"
                % (module, ADAPTER_ENUM_REL)
            )
        elif spec["platform"] not in ("android", "ios"):
            problems.append(
                "适配器模块 %s 在枚举表里的 platform=%s —— Kotlin 适配器只能是 android/ios"
                % (module, spec["platform"])
            )

    # L3 实现 ↔ 注册表（编号集合相等）
    impl_ids = {
        lay.enum_by_artifact[m]["adapter_id"]
        for m in included
        if m in lay.enum_by_artifact
    }
    if impl_ids != lay.registered_ids:
        only_reg = sorted(lay.registered_ids - impl_ids)
        only_impl = sorted(impl_ids - lay.registered_ids)
        detail = []
        if only_reg:
            detail.append("注册表多出 %s" % only_reg)
        if only_impl:
            detail.append("注册表缺少 %s" % only_impl)
        problems.append(
            "已实现的适配器编号集合与注册表的 registeredAdapterIds 不一致（%s）"
            "—— 宿主会拿到一个它以为没注册的适配器" % "；".join(detail)
        )

    # L4 注册表的 `when` 分支 ↔ registeredAdapterIds（两份清单漂了）
    when_ids = set(lay.when_branches)
    if when_ids != lay.registered_ids:
        problems.append(
            "注册表的 when 分支编号集合（%s）与 registeredAdapterIds（%s）不一致"
            " —— 两份清单漂了：create() 能返回一个「注册表说没注册」的适配器"
            % (sorted(when_ids), sorted(lay.registered_ids))
        )

    # L5 注册表 `when` 分支指向的模块 ↔ include 的模块
    if lay.when_unknown:
        problems.append(
            "注册表的 when 分支引用了找不到的适配器类：%s" % ", ".join(lay.when_unknown)
        )
    else:
        only_when = sorted(lay.when_modules - included)
        only_inc = sorted(included - lay.when_modules)
        if only_when or only_inc:
            detail = []
            if only_when:
                detail.append("注册表多出模块 %s" % only_when)
            if only_inc:
                detail.append("注册表缺少模块 %s" % only_inc)
            problems.append(
                "注册表的 when 分支指向的模块与 settings include 的模块不一致（%s）"
                % "；".join(detail)
            )

    # L6 conformance 被测清单 ↔ 注册表（逃逸）
    covered_ids = set(lay.covered.values())
    if covered_ids != lay.registered_ids:
        problems.append(
            "conformance 覆盖的 adapter_id 集合（%s）与注册表（%s）不一致 —— "
            "注册了却没被 conformance 覆盖的适配器 = **逃逸**（它进了包体，却没人验过它）"
            % (sorted(covered_ids), sorted(lay.registered_ids))
        )

    # L7 conformance 被测清单的模块 ↔ include 的模块
    covered_modules = set(lay.covered)
    if covered_modules != included:
        problems.append(
            "conformance 被测清单的模块集合（%s）与 settings include 的适配器模块（%s）不一致"
            % (sorted(covered_modules), sorted(included))
        )

    # L8 每个适配器模块都必须声明 mainClass（否则它的 roTest 被 SKIPPED → 空转）
    for path in lay.adapter_paths:
        module_dir = os.path.join(
            root, "adapters", path.lstrip(":").replace(":", os.sep)
        )
        if not module_declares_main_class(module_dir):
            problems.append(
                "适配器模块 %s 的 build.gradle.kts 没有声明 roTest 的 mainClass —— "
                "它的测试会被 SKIPPED，**一个用例都不会跑**" % path
            )

    # L9 gradle 版本唯一真源
    problems.extend(check_gradle_version(root))
    return problems


def check_gradle_version(root: str) -> list[str]:
    problems: list[str] = []
    version_path = os.path.join(root, GRADLE_VERSION_REL)
    if not os.path.isfile(version_path):
        problems.append(
            "找不到 %s —— Gradle 版本没有唯一真源，CI 与本机会各跑各的版本"
            % GRADLE_VERSION_REL
        )
        return problems
    version = read_text(version_path).strip()
    if not re.match(r"^\d+\.\d+(?:\.\d+)?$", version):
        problems.append(
            "%s 的内容不是合法的版本号（%r）—— 期望形如 8.14.3" % (GRADLE_VERSION_REL, version)
        )

    ci_path = os.path.join(root, CI_YML_REL)
    if os.path.isfile(ci_path):
        ci_text = read_text(ci_path)
        if "gradle-version.txt" not in ci_text:
            problems.append(
                "ci.yml 没有引用 %s —— CI 用的 Gradle 版本与真源脱钩了"
                % GRADLE_VERSION_REL
            )
        literal = GRADLE_VERSION_LITERAL_RE.search(ci_text)
        if literal:
            problems.append(
                "ci.yml 里写死了 Gradle 版本（%r）—— 版本必须**只写在 %s 一处**"
                "（那是**唯一真源**；两处各写一遍 = 给版本漂移开了口子）"
                % (literal.group(0), GRADLE_VERSION_REL)
            )
    return problems


# ---- 检查 ②③④：gradle 输出的判定 -------------------------------------------
def parse_gradle_output(text: str) -> tuple[dict[str, list[tuple[str, int, int]]], set[str]]:
    """把 gradle 输出解析成「模块 -> [(套件名, 通过数, 失败数)]」与「被 SKIPPED 的模块」。

    ⚠️ **不按中文词匹配**（那会随编码漂）：只认 ASCII 结构
    （`> Task :path:roTest` 与 `=== 名字: 通过 N / 失败 M ===` 的数字位）。
    """
    per_module: dict[str, list[tuple[str, int, int]]] = {}
    skipped: set[str] = set()
    current: str | None = None
    for line in text.splitlines():
        task = TASK_ROTEST_RE.match(line)
        if task:
            path = task.group("path")
            if task.group("skip"):
                skipped.add(path)
                current = None
            else:
                current = path
                per_module.setdefault(path, [])
            continue
        suite = SUITE_RE.match(line)
        if suite and current is not None:
            per_module[current].append(
                (suite.group("name").strip(), int(suite.group("passed")), int(suite.group("failed")))
            )
    return per_module, skipped


def extract_conformance_summary(text: str) -> tuple[int, int, int] | None:
    """从 conformance 报告块里取出 `(通过数, 失败数, 扫描违例数)`。

    ⚠️ 报告块的结束标记是「一整行 `=`」；汇总行是**结束标记前最后一个非空行**。
    找不到就返回 None（= 报告块缺失或格式变了）。
    """
    lines = text.splitlines()
    start = None
    for i, line in enumerate(lines):
        if REPORT_HEADER_RE.match(line):
            start = i
            break
    if start is None:
        return None
    end = None
    for j in range(start + 1, len(lines)):
        if SEPARATOR_RE.match(lines[j]):
            end = j
            break
    if end is None:
        return None
    summary = ""
    for k in range(end - 1, start, -1):
        if lines[k].strip():
            summary = lines[k]
            break
    if not summary:
        return None
    nums = [int(x) for x in INT_RE.findall(summary)]
    if len(nums) != 3:
        return None
    return nums[0], nums[1], nums[2]


def check_report(root: str, output_path: str) -> list[str]:
    problems: list[str] = []
    lay = collect_layout(root)
    if not lay.test_modules:
        return ["读不到「声明了 mainClass 的模块」清单 —— 结构层没跑通，先修结构"]

    text = decode_text_file(output_path)
    per_module, skipped = parse_gradle_output(text)

    # ③ conformance 套件：报告块必须在，且真的跑出了检查项
    summary = extract_conformance_summary(text)
    if summary is None:
        problems.append(
            "gradle 输出里找不到 conformance 报告块 —— 套件**没有真跑**"
            "（或者报告格式变了）"
        )
    else:
        passed, failed, violations = summary
        if passed <= 0:
            problems.append(
                "conformance 报告里「通过 0 项」—— **空转不算通过**"
            )
        if failed:
            problems.append("conformance 报告里有 %d 个失败项" % failed)
        if violations:
            problems.append(
                "conformance 的静态扫描发现 %d 处**扫描违例**（C4/C5/C6 红线被越过）"
                % violations
            )

    # ④ 每个适配器模块 + 模板 + 套件，都必须**真跑过用例**
    for path in lay.test_modules:
        suites = per_module.get(path)
        if path in skipped or not suites:
            problems.append(
                "模块 %s 的 roTest **没有真跑**（被 SKIPPED 或没有输出）—— "
                "它一个用例都没跑，等于没测" % path
            )
            continue
        total = sum(s[1] for s in suites)
        failed = sum(s[2] for s in suites)
        if total <= 0:
            problems.append(
                "模块 %s 的用例数是 0 —— **空转不算通过**（套件：%s）"
                % (path, ", ".join(s[0] for s in suites))
            )
        if failed:
            problems.append(
                "模块 %s 有 %d 个用例失败" % (path, failed)
            )

    # 兜底：适配器模块被 SKIPPED 一律红（注册了却没测 = 逃逸）
    for path in sorted(skipped):
        if path.startswith(ADAPTER_PREFIX):
            problems.append(
                "适配器模块 %s 的 roTest 被 SKIPPED —— 它没有 mainClass，"
                "**一个用例都没跑**" % path
            )

    # 兜底：全局用例总数
    grand_total = sum(sum(s[1] for s in v) for v in per_module.values())
    if grand_total <= 0:
        problems.append("整次 gradle 运行的用例总数是 0 —— **空转不算通过**")
    return problems


# ---- 入口 ---------------------------------------------------------------------
def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="RO 适配器层门禁判定器")
    ap.add_argument("mode", choices=["wiring", "layout", "report", "dump"],
                    help="wiring=CI 接线 / layout=结构对账 / report=gradle 输出判定 / dump=打印日志尾部")
    ap.add_argument("--root", required=True, help="仓库根目录")
    ap.add_argument("--file", default=None, help="gradle 输出文件（report / dump 模式用）")
    ap.add_argument("--tail", type=int, default=60, help="dump 模式打印末尾多少行")
    args = ap.parse_args(argv)

    root = os.path.abspath(args.root)
    if not os.path.isdir(root):
        print("[FAIL] 仓库根目录不存在：%s" % root, file=sys.stderr)
        return 1

    if args.mode == "dump":
        if not args.file:
            print("[FAIL] dump 模式必须给 --file", file=sys.stderr)
            return 2
        if not os.path.isfile(args.file):
            print("[FAIL] 找不到文件：%s" % args.file, file=sys.stderr)
            return 1
        for line in decode_text_file(args.file).splitlines()[-args.tail:]:
            print(line)
        return 0

    if args.mode == "wiring":
        problems = check_wiring(root)
        if problems:
            for p in problems:
                print("[FAIL] %s" % p, file=sys.stderr)
            return 1
        print("[PASS] CI 接线断言通过（ci.yml 与 scripts/run-all.sh 各恰好一处）")
        return 0

    if args.mode == "layout":
        problems = check_layout(root)
        if problems:
            for p in problems:
                print("[FAIL] %s" % p, file=sys.stderr)
            return 1
        lay = collect_layout(root)
        print(
            "[PASS] 结构对账通过（%d 个适配器模块 · 注册 %d 个编号 · "
            "conformance 覆盖 %d 个）"
            % (len(lay.adapter_modules), len(lay.registered_ids), len(lay.covered))
        )
        return 0

    # report
    if not args.file:
        print("[FAIL] report 模式必须给 --file（gradle 输出文件）", file=sys.stderr)
        return 2
    if not os.path.isfile(args.file):
        print("[FAIL] 找不到 gradle 输出文件：%s" % args.file, file=sys.stderr)
        return 1
    problems = check_report(root, args.file)
    if problems:
        for p in problems:
            print("[FAIL] %s" % p, file=sys.stderr)
        return 1
    lay = collect_layout(root)
    text = decode_text_file(args.file)
    per_module, _skipped = parse_gradle_output(text)
    total = sum(sum(s[1] for s in v) for v in per_module.values())
    print(
        "[PASS] gradle 输出判定通过（%d 个模块真跑 · 共 %d 条用例 · conformance 报告在案）"
        % (len(per_module), total)
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
