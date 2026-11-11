#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""客户接入文档 ↔ 实现 **对账**（主计划 T5.3）。

为什么需要它
------------
接入文档是 **唯一会离开这个仓** 的产物：客户照着它写代码、照着它接 CI，
**照抄错的代价由客户承担**，而本仓没有任何编译期手段能发现「文档写错了」。

2026-11-06 的**真跑实测**（照着 `docs/onboarding/` 逐条真跑）当场抓到 **7 类缺陷**，
其中 5 类是「照抄必失败」：

1. `ro-cli bypass-scan path/to/your/project` —— CLI 只认 `--path <PATH>`，
   位置参数会直接 `error: unexpected argument`（**退出码 2**）；
2. `com.ro:ro-core-android:1.0.0` 等 5 个 Gradle 坐标 **仓里根本不存在**；
3. `.product(name: "ROOrchestrator", package: "ro")` —— 真实 product 名是
   `RoCoreKit` / `RoCoreHost` / …，包名是 `RuntimeOrchestrator`；
4. `https://github.com/<org>/ro.git` —— **占位符没替换**，真实仓库是 `i25ma/ro`；
5. Unity §1.2 要求放的 **AAR / XCFramework 至今没有任何流水线产出**。

这 5 类缺陷有一个共同点：**它们全都不会让本仓的任何一道门禁变红**。
文档里的坐标、product 名、命令行，**没有一个字进入编译期或运行期**——
所以「文档看起来对」与「文档真的对」在结果上长得一模一样。

这个检查器把那 5 类（外加 3 类）变成**可机械判定**的断言：

* **C1 `ro-cli` 调用语法** —— 真源 = `crates/ro-cli/src/*.rs` 的 clap 声明
  （子命令 / 位置参数 / flag 全部**从源码推导**，不写死清单）；
* **C2 SwiftPM product 与 package 标签** —— 真源 = `core/swift/Package.swift`；
* **C3 Gradle 坐标** —— 真源 = `core/kotlin` 与 `adapters` 的 Gradle 构建；
* **C4 仓库地址** —— 真源 = `release-targets.json` 的 `install.repo`；
* **C5 C# 符号** —— 真源 = `core/bindings/unity/Runtime/**/*.cs`；
* **C6 相对链接** —— 真源 = 仓内文件系统；
* **C7 URL 占位符** —— `<org>` 这类没替换的占位符不许出现在 URL 里；
* **C8 iOS 发布件的状态陈述** —— 真源 = `release/README.md` 的**发布史**。

**每一个「真源」都是从实现里现读的**，没有一处写死清单 ——
写死的清单在改名 / 改版本时会自己过期，而过期自检给出的「全绿」恰恰最不可信。

⚠️ **它不替代真人**：
它能证明「文档里引用的东西都存在、写法都对得上实现」，
但证不了「客户照着能在 1 小时内接完」——那件事由真实客户与真机验证。

用法
----
    python tools/check_onboarding_docs.py [--root <仓库根>]

退出码：0 = 全部一致；1 = 有不一致；2 = 用法 / IO 错误。
"""

from __future__ import annotations

import argparse
import io
import json
import os
import re
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except AttributeError:  # pragma: no cover - Python < 3.7
    pass


# ---------------------------------------------------------------------------
# 被检查的文档
# ---------------------------------------------------------------------------
#
# ⚠️ **只收「客户会照抄」的文档**：内部文档（`docs/plan/` / `docs/adr/`）里
# 出现 `<tag>`、`dist/ro-core-android.aar` 这类**示意性**写法是正常的，
# 把它们拉进来会让这道门禁变成噪声源。

DOCS = [
    ("docs/onboarding/quickstart-5min.md", "onboarding"),
    ("docs/onboarding/unity.md", "unity"),
    ("docs/onboarding/README.md", "onboarding"),
    ("docs/client-profiles.md", "onboarding"),
    ("core/bindings/unity/README.md", "unity"),
    ("core/bindings/unity/Plugins/README.md", "unity"),
]

# 允许出现在文档里的全局 flag（clap 的 `global = true` + 内建）。
GLOBAL_FLAGS = {
    "--format": True,   # 要吃一个值
    "--help": False,
    "--version": False,
}

# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------


class CheckError(Exception):
    """解析失败 —— 必须报错退出，**不许静默跳过**。"""


def read_text(path: str) -> str:
    with io.open(path, "r", encoding="utf-8", newline="") as fh:
        return fh.read()


def kebab(name: str) -> str:
    """`BypassScan` → `bypass-scan`；`Plan` → `plan`。"""
    out = []
    for index, ch in enumerate(name):
        if ch.isupper() and index > 0:
            out.append("-")
        out.append(ch.lower())
    return "".join(out)


def strip_rust_comments(text: str) -> str:
    """去掉 Rust 注释（行注释 + 文档注释），**保留字符串字面量**。

    为什么必须去掉：clap 的枚举体里有一堆 `///` 文档注释，
    而注释里也会出现大写单词 —— 不去掉就会把注释里的词当成子命令名。
    """
    text = re.sub(r"'(\\.|[^\\'])'", "'x'", text)   # char 字面量（不动生命周期）
    out = []
    index = 0
    length = len(text)
    in_string = False
    while index < length:
        ch = text[index]
        if in_string:
            out.append(ch)
            if ch == "\\" and index + 1 < length:
                out.append(text[index + 1])
                index += 2
                continue
            if ch == '"':
                in_string = False
            index += 1
            continue
        if ch == '"':
            in_string = True
            out.append(ch)
            index += 1
            continue
        if ch == "/" and index + 1 < length and text[index + 1] == "/":
            while index < length and text[index] != "\n":
                index += 1
            continue
        out.append(ch)
        index += 1
    return "".join(out)


def extract_brace_block(text: str, header: str) -> str:
    """取 `header` 后面那对花括号里的内容（按括号配平）。"""
    index = text.find(header)
    if index < 0:
        raise CheckError("找不到 %r" % header)
    start = text.find("{", index)
    if start < 0:
        raise CheckError("%r 后面没有花括号" % header)
    depth = 0
    for pos in range(start, len(text)):
        if text[pos] == "{":
            depth += 1
        elif text[pos] == "}":
            depth -= 1
            if depth == 0:
                return text[start + 1:pos]
    raise CheckError("%r 的花括号不配平" % header)


# ---------------------------------------------------------------------------
# C1 · `ro-cli` 调用语法（真源 = clap 声明）
# ---------------------------------------------------------------------------


def derive_cli_contract(root: str) -> dict:
    """从 `crates/ro-cli/src/*.rs` 推导每个子命令的**真实签名**。

    推导规则（与 clap 的 derive 语义一一对应）：
    * `#[arg(long, ...)]` → 一个 **flag**，名字 = `--` + 字段名（`_` → `-`）；
    * `#[arg(long)]` 且字段类型是 `bool` → flag **不吃值**；其它类型 → **要吃值**；
    * 没有任何属性 → **位置参数**；
    * `#[command(subcommand)]` → 该命令要一个 **子命令名**。
    """
    src_dir = os.path.join(root, "crates", "ro-cli", "src")
    main_path = os.path.join(src_dir, "main.rs")
    if not os.path.isfile(main_path):
        raise CheckError("找不到 %s" % main_path)
    main = strip_rust_comments(read_text(main_path))
    body = extract_brace_block(main, "enum Command")
    variants = re.findall(
        r"([A-Z][A-Za-z0-9]*)\s*\(\s*([A-Za-z0-9_]+)\s*::\s*([A-Za-z0-9_]+)\s*\)",
        body)
    if not variants:
        raise CheckError("在 main.rs 里解析不出任何子命令")

    contract = {}
    for variant, module, struct_name in variants:
        name = kebab(variant)
        module_path = os.path.join(src_dir, module + ".rs")
        if not os.path.isfile(module_path):
            raise CheckError("找不到 %s" % module_path)
        text = strip_rust_comments(read_text(module_path))
        struct_body = extract_brace_block(text, "pub struct " + struct_name)

        flags = {}
        positionals = 0
        subcommands = {}
        attribute = None
        for line in struct_body.splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            if stripped.startswith("#["):
                attribute = stripped
                continue
            match = re.match(r"pub\s+(\w+)\s*:\s*(.+?)\s*,?\s*$", stripped)
            if not match:
                continue
            field, field_type = match.group(1), match.group(2)
            if attribute and "subcommand" in attribute:
                subcommands = derive_subcommands(text, field_type)
                attribute = None
                continue
            if attribute and "long" in attribute:
                flag = "--" + field.replace("_", "-")
                flags[flag] = not field_type.strip().startswith("bool")
                attribute = None
                continue
            positionals += 1
            attribute = None
        contract[name] = {
            "flags": flags,
            "positionals": positionals,
            "subcommands": subcommands,
        }
    return contract


def derive_subcommands(text: str, enum_type: str) -> dict:
    """从 `enum <Type> { Variant { field: T } }` 推导子命令名与位置参数个数。"""
    body = extract_brace_block(text, "enum " + enum_type)
    result = {}
    for match in re.finditer(r"([A-Z][A-Za-z0-9]*)\s*(\{[^}]*\})?", body):
        name = kebab(match.group(1))
        fields = match.group(2)
        count = 0
        if fields:
            count = len(re.findall(r"^\s*[a-z_]\w*\s*:", fields, re.M))
        result[name] = {"positionals": count}
    return result


def extract_invocations(text: str):
    """抽出文档里所有 `ro-cli ...` 调用（代码块 + 行内代码）。

    返回 `(行号, 原文, 是否完整调用)`。
    「完整调用」= 至少带了一个参数（flag 或位置参数）。
    **只提到子命令名**（比如「`ro-cli validate` / `build` 都是真实子命令」）
    不算完整调用 —— 它在讲「有这个子命令」，不是在教人怎么敲。
    """
    found = []
    in_fence = False
    for number, line in enumerate(text.splitlines(), 1):
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            stripped = line.strip()
            if stripped.startswith("$ "):
                stripped = stripped[2:].strip()
            if stripped.startswith("ro-cli"):
                found.append((number, stripped, True))
        else:
            for match in re.finditer(r"`([^`\n]+)`", line):
                stripped = match.group(1).strip()
                if stripped.startswith("ro-cli"):
                    found.append((number, stripped, False))
    return found


def strip_inline_comment(text: str) -> str:
    """去掉行尾的 `# 注释`（文档里统一用 ` #` 起头）。"""
    index = text.find(" #")
    if index >= 0:
        return text[:index].rstrip()
    return text.rstrip()


def validate_invocation(tokens, contract, complete: bool = True):
    """校验一条 `ro-cli` 调用；返回问题列表（空 = 通过）。

    `complete=False` 表示「只是提到了这个子命令」——
    这时**只**检查子命令存在，不检查参数（`ro-cli validate` 在散文里是合法的提及）。
    """
    problems = []
    if not tokens or tokens[0] != "ro-cli":
        return problems
    rest = tokens[1:]
    if not rest:
        return problems
    name = rest[0]

    # `ro-cli --version` / `ro-cli --help` / `ro-cli --format json` —— 全局选项。
    if name.startswith("-"):
        if name in ("--help", "-h", "--version", "-V"):
            return problems
        if name == "--format":
            if not complete:
                return problems
            if len(rest) < 2:
                problems.append("flag `--format` 后面缺值")
            return problems
        problems.append("未知全局选项 `%s`" % name)
        return problems

    if name not in contract:
        return ["未知子命令 `%s`（仓里没有这个子命令）" % name]
    if not complete:
        return problems
    spec = contract[name]

    positionals = []
    index = 1
    while index < len(rest):
        token = rest[index]
        if token == "--":
            positionals.extend(rest[index + 1:])
            break
        if token.startswith("--"):
            flag_text, _, inline_value = token[2:].partition("=")
            flag = "--" + flag_text
            if flag in GLOBAL_FLAGS:
                if GLOBAL_FLAGS[flag]:
                    if inline_value:
                        index += 1
                        continue
                    if index + 1 >= len(rest):
                        problems.append("flag `%s` 后面缺值" % flag)
                        break
                    index += 2
                    continue
                index += 1
                continue
            if flag not in spec["flags"]:
                problems.append("flag `%s` 不存在（`%s` 子命令没有这个选项）" % (flag, name))
                index += 1
                continue
            if spec["flags"][flag]:
                if inline_value:
                    index += 1
                    continue
                if index + 1 >= len(rest) or rest[index + 1].startswith("--"):
                    problems.append("flag `%s` 后面缺值" % flag)
                    index += 1
                    continue
                index += 2
                continue
            if inline_value:
                problems.append("flag `%s` 不吃值" % flag)
            index += 1
            continue
        if token.startswith("-") and len(token) > 1:
            if token not in ("-h", "-V"):
                problems.append("未知短选项 `%s`" % token)
            index += 1
            continue
        positionals.append(token)
        index += 1

    if spec["subcommands"]:
        if not positionals:
            problems.append("`%s` 后面缺子命令" % name)
            return problems
        sub_name = positionals[0]
        if sub_name not in spec["subcommands"]:
            problems.append("未知子命令 `%s %s`" % (name, sub_name))
            return problems
        expected = spec["subcommands"][sub_name]["positionals"]
        actual = len(positionals) - 1
        if actual != expected:
            problems.append(
                "`%s %s` 后面应该有 %d 个位置参数，文档里给了 %d 个"
                % (name, sub_name, expected, actual))
        return problems

    expected = spec["positionals"]
    actual = len(positionals)
    if actual != expected:
        if actual < expected:
            problems.append(
                "`%s` 少了 %d 个位置参数（文档里只给了 %d 个）"
                % (name, expected - actual, actual))
        else:
            problems.append(
                "`%s` 不接受位置参数（文档里多给了 %d 个：%s）"
                % (name, actual - expected, " ".join(positionals[expected:])))
    return problems


# ---------------------------------------------------------------------------
# C2 · SwiftPM（真源 = core/swift/Package.swift）
# ---------------------------------------------------------------------------


def derive_spm(root: str):
    path = os.path.join(root, "core", "swift", "Package.swift")
    if not os.path.isfile(path):
        raise CheckError("找不到 %s" % path)
    text = read_text(path)
    match = re.search(r"let\s+package\s*=\s*Package\(", text)
    if not match:
        raise CheckError("Package.swift 里解析不出 `let package = Package(`")
    name_match = re.search(r"name:\s*\"([^\"]+)\"", text[match.end():])
    if not name_match:
        raise CheckError("Package.swift 里解析不出包名")
    products = set(re.findall(r"\.library\(\s*name:\s*\"([^\"]+)\"", text))
    if not products:
        raise CheckError("Package.swift 里解析不出任何 library product")
    return name_match.group(1), products


def derive_package_labels(text):
    """从文档里的 `.package(...)` 声明推出**合法的 package 标签集合**。

    * `.package(path: "…/core/swift")` → 标签 = 路径最后一段（SwiftPM 的本地路径规则，
      本机实测：`package:` 用包名会报 `unknown package`）；
    * `.package(url: "…/ro.git")` → 标签 = 仓库名最后一段（去 `.git`）。
    """
    labels = set()
    for match in re.finditer(r"\.package\(\s*path:\s*\"([^\"]+)\"", text):
        path = match.group(1).rstrip("/")
        labels.add(path.rsplit("/", 1)[-1])
    for match in re.finditer(r"\.package\(\s*url:\s*\"([^\"]+)\"", text):
        url = match.group(1).split("?")[0].rstrip("/")
        name = url.rsplit("/", 1)[-1]
        if name.endswith(".git"):
            name = name[:-4]
        labels.add(name)
    return labels


def release_version(root: str) -> str:
    """发布版本的唯一真源 = `Cargo.toml` 的 `[workspace.package] version`。

    为什么读它而不是写死：发布件坐标里的版本号随 tag 变 ——
    写死 = 下一个版本发布时，文档里的坐标**静默过期**
    （检查器拿写死的旧值去比对同样写着旧值的文档，**照样全绿**）。
    """
    cargo_path = os.path.join(root, "Cargo.toml")
    if not os.path.isfile(cargo_path):
        return ""
    with open(cargo_path, "r", encoding="utf-8") as fh:
        text = fh.read()
    m = re.search(r"^\[workspace\.package\]\s*$", text, re.M)
    if m is None:
        return ""
    rest = text[m.end():]
    nxt = re.search(r"^\[", rest, re.M)
    body = rest[: nxt.start()] if nxt else rest
    vm = re.search(r'^version\s*=\s*"([^"]+)"', body, re.M)
    return vm.group(1) if vm else ""


# ---------------------------------------------------------------------------
# C3 · Gradle 坐标（真源 = 两个 Gradle 构建 + 发布计划里的发布件坐标）
# ---------------------------------------------------------------------------


def derive_gradle_coordinates(root: str):
    coordinates = set()

    core_dir = os.path.join(root, "core", "kotlin")
    core_build = read_text(os.path.join(core_dir, "build.gradle.kts"))
    group_match = re.search(r"group\s*=\s*\"([^\"]+)\"", core_build)
    version_match = re.search(r"version\s*=\s*\"([^\"]+)\"", core_build)
    name_match = re.search(
        r"rootProject\.name\s*=\s*\"([^\"]+)\"",
        read_text(os.path.join(core_dir, "settings.gradle.kts")))
    if not (group_match and version_match and name_match):
        raise CheckError("解析不出 core/kotlin 的 group / version / 根工程名")
    coordinates.add((group_match.group(1), name_match.group(1), version_match.group(1)))

    adapters_dir = os.path.join(root, "adapters")
    adapters_build = read_text(os.path.join(adapters_dir, "build.gradle.kts"))
    group_match = re.search(r"group\s*=\s*\"([^\"]+)\"", adapters_build)
    version_match = re.search(r"version\s*=\s*\"([^\"]+)\"", adapters_build)
    if not (group_match and version_match):
        raise CheckError("解析不出 adapters 的 group / version")
    group = group_match.group(1)
    version = version_match.group(1)

    settings = read_text(os.path.join(adapters_dir, "settings.gradle.kts"))
    includes = re.findall(r"include\(\"([^\"]+)\"\)", settings)
    if not includes:
        raise CheckError("解析不出 adapters 的 include 列表")

    # `base { archivesName.set("…") }` 会覆盖 artifact 名。
    archive_names = {}
    for dirpath, _dirnames, filenames in os.walk(adapters_dir):
        if "build.gradle.kts" not in filenames:
            continue
        text = read_text(os.path.join(dirpath, "build.gradle.kts"))
        match = re.search(r"archivesName\.set\(\"([^\"]+)\"\)", text)
        if match:
            archive_names[os.path.basename(dirpath)] = match.group(1)

    for include in includes:
        artifact = include.rsplit(":", 1)[-1]
        artifact = archive_names.get(artifact, artifact)
        coordinates.add((group, artifact, version))

    # ---- **发布出来的**坐标（真源 = release-targets.json + 发布版本真源）-----
    #
    # 为什么要单列：上面那些是**源码树里**的坐标（模块在仓里，但没发布）。
    # 而端上 Core 的 AAR 是**发布件** —— 它由 `release.yml` 的 android 作业产出，
    # 坐标写在 `release-targets.json` 里，**不在任何 Gradle 构建文件里**
    # （AAR 是自组装的，见 `tools/build_android_artifacts.py`）。
    #
    # 不把它加进「真实坐标」集合的话，文档里写
    # `com.ro.core:ro-core-android:0.1.1` 会被判成**假坐标** ——
    # 而那恰恰是**唯一**能让客户一行坐标装上的那个坐标。
    plan_path = os.path.join(root, "release-targets.json")
    if os.path.isfile(plan_path):
        with open(plan_path, "r", encoding="utf-8") as fh:
            plan = json.load(fh)
        aars = [a for a in plan.get("artifacts", []) if a.get("kind") == "aar"]
        for art in aars:
            maven = art.get("maven") or {}
            pub_group = str(maven.get("group_id", "")).strip()
            pub_artifact = str(maven.get("artifact_id", "")).strip()
            if not pub_group or not pub_artifact:
                continue
            pub_version = release_version(root)
            if pub_version:
                coordinates.add((pub_group, pub_artifact, pub_version))

    if len(coordinates) < 2:
        raise CheckError("推导出的 Gradle 坐标少于 2 个 —— 解析多半出了问题")
    return coordinates


# ---------------------------------------------------------------------------
# C4 · 仓库地址（真源 = release-targets.json）
# ---------------------------------------------------------------------------


def derive_repo(root: str) -> str:
    path = os.path.join(root, "release-targets.json")
    if not os.path.isfile(path):
        raise CheckError("找不到 %s" % path)
    with io.open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    repo = data.get("install", {}).get("repo")
    if not repo:
        raise CheckError("release-targets.json 里读不出 install.repo")
    return repo


# ---------------------------------------------------------------------------
# C5 · C# 符号（真源 = core/bindings/unity/Runtime/**/*.cs）
# ---------------------------------------------------------------------------


def derive_cs_symbols(root: str):
    """Unity 侧「实现里真实存在过的符号」集合。

    ⚠️ **为什么不止 C#**：Unity 文档里同时出现 C# 类型（`RoUnityRuntime`）、
    Swift 类型（`RoEvent` / `RoPlan`）、Kotlin 类型（`RoUnityTelemetry`）
    与文件名（`RoUnityBridge`）。只认 C# 会把它们全判成「不存在」——
    那是**误报**，而误报的门禁会被「调宽正则调到全绿」，最后什么都拦不住。

    所以这里收的是「**实现里出现过**的名字」，覆盖面要宽；
    真正要拦的是**凭空发明的 API 名**（`RoUnityRuntimeX`）与**打错的成员名**。
    """
    types = set()
    namespaces = set()
    identifiers = set()

    def harvest(directory, suffixes):
        for dirpath, _dirnames, filenames in os.walk(directory):
            for filename in filenames:
                if not filename.endswith(suffixes):
                    continue
                text = read_text(os.path.join(dirpath, filename))
                for match in re.finditer(
                        r"^\s*(?:public|internal|private|protected)?\s*"
                        r"(?:static\s+|sealed\s+|abstract\s+|partial\s+|readonly\s+|const\s+|unsafe\s+)*"
                        r"(?:class|interface|enum|struct|record)\s+(\w+)", text, re.M):
                    types.add(match.group(1))
                for match in re.finditer(r"^\s*namespace\s+([\w.]+)", text, re.M):
                    for part in match.group(1).split("."):
                        namespaces.add(part)
                for match in re.finditer(r"\b\w+\b", text):
                    identifiers.add(match.group(0))

    harvest(os.path.join(root, "core", "bindings", "unity", "Runtime"), (".cs",))
    harvest(os.path.join(root, "core", "swift", "Sources"), (".swift",))
    harvest(os.path.join(root, "core", "kotlin", "src", "main"), (".kt",))

    # Swift target 目录名（`RoCoreC` 之类）+ Unity 包内的文件名（`RoUnityBridge`）。
    for dirpath, dirnames, filenames in os.walk(
            os.path.join(root, "core", "swift", "Sources")):
        for name in dirnames:
            identifiers.add(name)
    for dirpath, _dirnames, filenames in os.walk(
            os.path.join(root, "core", "bindings", "unity")):
        for filename in filenames:
            identifiers.add(os.path.splitext(filename)[0])

    if not types:
        raise CheckError("在 Unity Runtime 下解析不出任何 C# 类型")
    return types, namespaces, identifiers


# ---------------------------------------------------------------------------
# 报告
# ---------------------------------------------------------------------------


class Report:
    def __init__(self) -> None:
        self.passes = 0
        self.failures = []

    def ok(self, message: str) -> None:
        self.passes += 1
        print("[PASS] %s" % message)

    def fail(self, message: str) -> None:
        self.failures.append(message)
        print("[FAIL] %s" % message)


# ---------------------------------------------------------------------------
# 各项检查
# ---------------------------------------------------------------------------


def check_cli_syntax(report, root, docs):
    contract = derive_cli_contract(root)
    report.ok("ro-cli 子命令集（从 clap 声明推导）：%s" % ", ".join(sorted(contract)))
    total = 0
    for rel, _kind, text in docs:
        for number, invocation, complete in extract_invocations(text):
            cleaned = strip_inline_comment(invocation)
            tokens = cleaned.split()
            if not tokens or tokens[0] != "ro-cli":
                continue
            total += 1
            problems = validate_invocation(tokens, contract, complete)
            if problems:
                report.fail("%s:%d `ro-cli` 调用不合法：%s —— %s"
                            % (rel, number, cleaned, "；".join(problems)))
    if total == 0:
        report.fail("文档里一条 `ro-cli` 调用都没有 —— 这条检查没有对象（空集合必须判红）")
        return
    report.ok("文档里的 %d 处 `ro-cli` 引用与 clap 声明逐条对得上" % total)


def check_spm(report, root, docs):
    package_name, products = derive_spm(root)
    report.ok("SwiftPM 包名（core/swift/Package.swift）= %s" % package_name)
    report.ok("SwiftPM library product 共 %d 个" % len(products))
    total = 0
    for rel, _kind, text in docs:
        labels = derive_package_labels(text)
        products_used = re.findall(
            r"\.product\(\s*name:\s*\"([^\"]+)\"\s*,\s*package:\s*\"([^\"]+)\"", text)
        if products_used and not labels:
            report.fail("%s: 用了 %d 个 .product(…)，但没有 .package(…) 声明 —— "
                        "package 标签无从校对" % (rel, len(products_used)))
        for product, label in products_used:
            total += 1
            if product not in products:
                report.fail("%s: SPM product `%s` 不存在（core/swift/Package.swift 里没有它）"
                            % (rel, product))
            elif labels and label not in labels:
                report.fail("%s: .product 的 package 标签 `%s` 不对"
                            "（声明过的标签是：%s）" % (rel, label, ", ".join(sorted(labels))))
    if total == 0:
        report.fail("文档里一个 .product(…) 都没有 —— 这条检查没有对象（空集合必须判红）")
        return
    report.ok("文档里的 %d 处 .product(…) 引用与 Package.swift 对得上" % total)


def check_gradle_coordinates(report, root, docs):
    coordinates = derive_gradle_coordinates(root)
    report.ok("仓里真实存在的 Gradle 坐标共 %d 个" % len(coordinates))
    total = 0
    pattern = re.compile(
        r"\b([a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+):([A-Za-z0-9_.\-]+):([0-9][A-Za-z0-9_.\-]*)\b")
    for rel, _kind, text in docs:
        for match in pattern.finditer(text):
            coordinate = (match.group(1), match.group(2), match.group(3))
            total += 1
            if coordinate not in coordinates:
                report.fail("%s: Gradle 坐标 `%s:%s:%s` 在仓里不存在"
                            % (rel, coordinate[0], coordinate[1], coordinate[2]))
    if total == 0:
        report.fail("文档里一个 Gradle 坐标都没有 —— 这条检查没有对象（空集合必须判红）")
        return
    report.ok("文档里的 %d 处 Gradle 坐标都能在仓里找到" % total)


def check_repo_url(report, root, docs):
    repo = derive_repo(root)
    report.ok("发布目标仓库（release-targets.json 的 install.repo）= %s" % repo)
    total = 0
    pattern = re.compile(
        r"https?://(?:raw\.)?github(?:usercontent)?\.com/([^/\s)\"'>]+)/([^/\s)\"'>]+)")
    for rel, _kind, text in docs:
        for match in pattern.finditer(text):
            owner = match.group(1)
            name = match.group(2).split("?")[0]
            if name.endswith(".git"):
                name = name[:-4]
            total += 1
            # 带占位符的 URL 交给 C7 报（**单理由红**：一条缺陷只该红一次）。
            if "<" in owner or ">" in owner:
                continue
            if "%s/%s" % (owner, name) != repo:
                report.fail("%s: 仓库地址 `%s/%s` 不对（真实仓库是 `%s`）"
                            % (rel, owner, name, repo))
    if total == 0:
        report.fail("文档里一个仓库地址都没有 —— 这条检查没有对象（空集合必须判红）")
        return
    report.ok("文档里的 %d 处仓库地址都指向 `%s`" % (total, repo))


def check_cs_symbols(report, root, docs):
    types, namespaces, identifiers = derive_cs_symbols(root)
    report.ok("Unity 侧实现里的符号：公开类型 %d 个、命名空间段 %d 个、可引用标识符 %d 个"
              % (len(types), len(namespaces), len(identifiers)))
    total = 0
    type_pattern = re.compile(r"\b(I?Ro[A-Z][A-Za-z0-9_]*)\b")
    member_pattern = re.compile(
        r"\b(I?Ro[A-Z][A-Za-z0-9_]*)\.([A-Z][A-Za-z0-9_]*)\b")
    # 文件引用（`RoUnityBridge.mm` / `RoUnityBridgeSwift.swift`）是**文件名**，不是 API 符号。
    file_suffix = re.compile(r"\.(?:mm|swift|java|cs|kt|h|hpp|json|yaml|yml|md)\b")
    for rel, kind, text in docs:
        if kind != "unity":
            continue
        for match in type_pattern.finditer(text):
            token = match.group(1)
            # 后面紧跟文件扩展名 → 这是文件引用，跳过。
            if file_suffix.match(text, match.end()):
                continue
            total += 1
            if token in identifiers or token in namespaces:
                continue
            report.fail("%s: 符号 `%s` 在实现里不存在（凭空发明的 API 名）"
                        % (rel, token))
        for match in member_pattern.finditer(text):
            owner, member = match.group(1), match.group(2)
            if owner not in types:
                continue
            if member not in identifiers:
                report.fail("%s: `%s.%s` 里的 `%s` 在 Unity C# 源码里不存在"
                            % (rel, owner, member, member))
    if total == 0:
        report.fail("Unity 文档里一个符号都没有 —— 这条检查没有对象（空集合必须判红）")
        return
    report.ok("Unity 文档里的 %d 处符号引用都能在实现里找到" % total)


def check_links(report, root, docs):
    total = 0
    broken = 0
    pattern = re.compile(r"\]\(([^)\s]+)\)")
    for rel, _kind, text in docs:
        # ⚠️ 链接按 **仓库根** 解析，而不是按文档所在目录：
        # 文档可能来自别处（变异自检的临时树），但**它指向的文件永远在真仓里**。
        base = os.path.join(root, os.path.dirname(rel))
        for match in pattern.finditer(text):
            target = match.group(1)
            if target.startswith(("http://", "https://", "mailto:", "#")):
                continue
            path = target.split("#", 1)[0]
            if not path:
                continue
            total += 1
            resolved = os.path.normpath(os.path.join(base, path))
            if not os.path.exists(resolved):
                broken += 1
                report.fail("%s: 链接 `%s` 指向不存在的路径" % (rel, target))
    if total == 0:
        report.fail("文档里一个相对链接都没有 —— 这条检查没有对象（空集合必须判红）")
        return
    if broken == 0:
        report.ok("文档里的 %d 条相对链接全部指向存在的文件" % total)


def check_url_placeholders(report, root, docs):
    total = 0
    pattern = re.compile(r"https?://[^\s)\"'>]+")
    for rel, _kind, text in docs:
        for match in pattern.finditer(text):
            url = match.group(0)
            total += 1
            if "<" in url or ">" in url:
                report.fail("%s: URL `%s` 里还有没替换的占位符" % (rel, url))
    if total == 0:
        report.fail("文档里一个 URL 都没有 —— 这条检查没有对象（空集合必须判红）")
        return
    report.ok("文档里的 %d 个 URL 都没有未替换的占位符" % total)


# ---------------------------------------------------------------------------
# C8 iOS 发布件的状态陈述 ↔ 发布史
# ---------------------------------------------------------------------------

# 「那条作业**从没跑过**」这类措辞。
# ⚠️ 词表是**否定形态的枚举**，不是「哪些词算」的猜测 ——
#    宁可漏掉一个新写法（那时它只是没被守住），也不要把正常句子误伤。
NEVER_RAN_CLAIM = re.compile(
    r"(一次都没跑过|一次也没跑过|至今没跑过|至今一次都没跑过|"
    r"从来没跑过|从未跑过|从没跑过|一次都没跑起来)"
)

# 「这句话说的是不是 iOS 发布件」——
# 只有这些词在场时，「没跑过」才是在说**发布件作业**；
# 否则它说的是别的（例如「Unity CI 的那份 workflow 之前没被 GitHub 跑过」——
# 那是另一件事、也是真的，不许被这条检查误伤）。
IOS_ARTIFACT_SUBJECT = re.compile(r"(xcframework|RoCoreC|iOS 端上 Core)")

# 发布史里「第 N 次真跑」的小节 —— 数量**现算**，不写死。
# ⚠️ 「第三次真跑**续**」是那一次的诊断与复盘，**不是又跑了一次** →
#    所以用 `(?!续)` 把它排除掉，否则计数会多算一次。
# ⚠️ 序号是**中文数字**（「第一次真跑」），不是阿拉伯数字 ——
#    写错的话这条检查会「查不到依据」而报红（空集合判红），
#    那种报错形态与「真的没有发布史」一模一样，容易被误读。
# ⚠️ **按「不同的序数」计数**，不是按小节条数 ——
#    「第二次真跑」在发布史里有**两条**小节（一次讲 `collect`，一次讲 iOS 缺席），
#    按小节数数会把 6 次真跑数成 7 次 —— 而这个数字是要写进报错消息里的，
#    消息里的数字必须是真的。
RUN_SECTION = re.compile(r"### .*第([一二三四五六七八九十]+)次真跑(?!续)")


def check_ios_artifact_status(report, root, docs):
    """C8 —— 文档里关于「iOS 发布件」的陈述必须与发布史一致。

    **为什么要有这条**（2026-11-12）：4 份面向客户的文档都写着
    「那个作业需要 macOS runner，**一次都没跑过**」——
    而 `release/README.md` 记着 2026-10-31 那批真跑
    （第六次那条错误路径 `/Users/runner/work/ro/ro/...` 就是真 macOS runner 的实锤）。
    → **作业跑过，只是从未产出产物**。

    两句话会导向完全不同的下一步：
    「没跑过」= 没人试过；「跑过但没产出」= 试过多遍、首因已逐条定位、
    **修好之后还没在真 macOS runner 上验证过**。
    前者会让人以为「等 CI 跑一次就能好」。

    **真源** = `release/README.md`（发布史的权威记录）。
    那里记着真跑 → 文档就**不许**说它没跑过。

    ⚠️ **依据缺失必须判红**：发布史里查不到真跑记录时，
    这条检查没有依据 —— 那时报红，而不是「没有可查的就放过」。
    """
    history_path = os.path.join(root, "release", "README.md")
    if not os.path.isfile(history_path):
        raise CheckError("找不到发布史文档：release/README.md")
    history = read_text(history_path)
    ordinals = set()
    for line in history.split("\n"):
        match = RUN_SECTION.match(line)
        if match:
            ordinals.add(match.group(1))
    if not ordinals:
        report.fail("发布史里查不到任何「第 N 次真跑」小节 —— 这条检查没有依据（空集合必须判红）")
        return

    subjects = 0
    claims = 0
    for rel, _kind, text in docs:
        lines = text.split("\n")
        for index, line in enumerate(lines):
            if IOS_ARTIFACT_SUBJECT.search(line):
                subjects += 1
            for match in NEVER_RAN_CLAIM.finditer(line):
                # 这句话常被折成两行（「……那个作业需要 macOS runner，」/
                # 「**一次都没跑过**。」）→ 看上下文窗口，而不是只看它自己那一行。
                window = "\n".join(lines[max(0, index - 2): index + 2])
                if not IOS_ARTIFACT_SUBJECT.search(window):
                    continue
                claims += 1
                report.fail(
                    "%s: 文档说这个 iOS 发布件作业「%s」，与发布史矛盾 —— "
                    "release/README.md 记着 %d 次真跑"
                    "（那条作业在真 macOS runner 上跑过，只是**从未产出产物**）"
                    % (rel, match.group(1), len(ordinals)))
    if subjects == 0:
        report.fail("文档里一句关于 iOS 发布件的状态都没有 —— 这条检查没有对象（空集合必须判红）")
        return
    if claims == 0:
        report.ok("文档里关于 iOS 发布件的 %d 处陈述与发布史一致"
                  "（作业跑过、只是从未产出）" % subjects)


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------


def main() -> int:
    parser = argparse.ArgumentParser(description="客户接入文档 ↔ 实现 对账")
    parser.add_argument("--root", default=None,
                        help="仓库根目录（**实现真源**从这里读）")
    parser.add_argument("--docs-root", default=None,
                        help="文档根目录（默认与仓库根相同）；变异自检用它把文档"
                             "换到临时树，而真源仍指向真仓")
    args = parser.parse_args()

    root = os.path.abspath(args.root) if args.root else os.path.dirname(
        os.path.dirname(os.path.abspath(__file__)))
    docs_root = os.path.abspath(args.docs_root) if args.docs_root else root

    report = Report()
    try:
        docs = []
        for rel, kind in DOCS:
            doc_path = os.path.join(docs_root, rel)
            if not os.path.isfile(doc_path):
                raise CheckError("找不到被检查的文档：%s" % rel)
            docs.append((rel, kind, read_text(doc_path)))

        check_cli_syntax(report, root, docs)
        check_spm(report, root, docs)
        check_gradle_coordinates(report, root, docs)
        check_repo_url(report, root, docs)
        check_cs_symbols(report, root, docs)
        check_links(report, root, docs)
        check_url_placeholders(report, root, docs)
        check_ios_artifact_status(report, root, docs)
    except CheckError as error:
        print("[FAIL] 解析失败：%s" % error)
        print("SUMMARY\tchecks_passed=%d\tviolations=1" % report.passes)
        return 2
    except (IOError, OSError) as error:
        print("[FAIL] IO 错误：%s" % error)
        return 2

    print("")
    print("SUMMARY\tchecks_passed=%d\tviolations=%d"
          % (report.passes, len(report.failures)))
    if report.failures:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
