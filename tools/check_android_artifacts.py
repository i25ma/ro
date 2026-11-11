#!/usr/bin/env python3
"""核对 Android 端上 Core 的发布件（AAR + Maven 布局包）。

为什么这道门禁不是「组装器的自述」
--------------------------------
`tools/build_android_artifacts.py` 组装完会自己说「PASS」。但**自己说自己对**
不算证据 —— 组装器与检查器若是同一份逻辑，它俩会一起错。

→ 这里**重新读盘**：把产出的字节从磁盘上读回来，逐项核对。
真源全部来自**别处**（发布计划 / Cargo.toml / Gradle 元数据），不是组装器的输出。

它核对什么
----------
A1  AAR 是合法 zip，条目**恰好**是那 4 个（不多不少）。
A2  `classes.jar` 含端上 Core 本体（`com/ro/core/**`）。
A3  `classes.jar` 含适配器 SPI（`com/ro/adapter/**`）—— SPI 必须并进来，
    否则 Unity 那种「没有任何依赖解析」的接法一跑就是 `NoClassDefFoundError`。
A4  `classes.jar` **不含**冻结向量的 runner（`com/ro/golden/**`）——
    那是门禁工具，不是端上运行时（而且白占 76KB）。
A5  `classes.jar` **不含** kotlin-stdlib（`kotlin/**`）——
    AAR 里的 jar 会被原样塞进客户 App 的 classpath；客户自己用 Kotlin 时
    就会与它重复定义 → AGP 报 `Duplicate class` → **客户构建直接失败**。
A6  SPI 在 classpath 上**只有一份**（`com/ro/adapter/X.class` 不重复出现）。
A7  `AndroidManifest.xml` 的 `package` 是发布计划声明的那个 ——
    AGP 消费 AAR 时靠它取 namespace（少了会报 "Namespace not specified"）。
A8  `aar-metadata.properties` **不含** `minCompileSdk` / `minAgpVersion` ——
    那两项是**对消费者的下限要求**，会挡掉 Unity 2021/2022（AGP 7.x）。
A9  Maven 布局包的路径是标准的 `groupId/artifactId/version/`。
A10 POM 的坐标 / 版本 / 依赖正确：只有 kotlin-stdlib 一个依赖，
    且版本 = Gradle **解析出来的**那个。
A11 版本一致：产物版本 == Cargo.toml 的发布版本真源 == Gradle 元数据里的版本。
A12 登记一致：发布计划里声明的归档名与磁盘上的文件名**逐字相等**，
    而且发布计划里**确实有**这个产物（空集合判红）。
A13 确定性：同样输入再组装一次 → 字节**逐字相同**。

用法：python tools/check_android_artifacts.py --root <仓> --out-dir <产物目录>
退出码：0 = 全部成立；1 = 有不成立。
"""

from __future__ import annotations

import argparse
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from xml.etree import ElementTree

AAR_NAME = "ro-core-android.aar"
MAVEN_NAME = "ro-core-android-maven.zip"

EXPECTED_AAR_ENTRIES = {
    "AndroidManifest.xml",
    "R.txt",
    "META-INF/com/android/build/gradle/aar-metadata.properties",
    "classes.jar",
}

EXCLUDED_PREFIXES = ("com/ro/golden/",)
KOTLIN_PREFIX = "kotlin/"

# AAR 里 `classes.jar` 的**包集合**（清单要穷尽，不能只断言「该有的在」）。
#
#   · `com/ro/core/**`    —— 端上 Core 本体
#   · `com/ro/adapter/**` —— 适配器 SPI（Core 的公开 API 直接暴露 SPI 类型）
#   · `com/ro/json/**`    —— Core 在用的迷你 JSON 解析器（**运行时真依赖**，
#                            `TelemetryEvent` / `CrashCircuitBreaker` /
#                            `RemotePolicy` 都在用）
#
# ⚠️ **为什么必须穷尽**：只断言「该有的在、不该有的不在」的话，
#    组装器将来**多塞**一个包（某个测试工具、某个第三方库），
#    门禁照样绿 —— 而那个包会**跟着客户走**，客户那边既不知道它是什么，
#    也没法删（它被 Core 引用着）。
#    → 清单之外的包一律判红，要加就**改清单**（一次有意识的动作）。
EXPECTED_AAR_PACKAGES = (
    "com/ro/adapter",
    "com/ro/core",
    "com/ro/json",
)


class CheckError(RuntimeError):
    """核对失败 —— 一律致命。"""


class Report:
    def __init__(self) -> None:
        self.passes: list[str] = []
        self.failures: list[str] = []

    def ok(self, label: str) -> None:
        self.passes.append(label)
        print(f"[PASS] {label}")

    def fail(self, label: str) -> None:
        self.failures.append(label)
        print(f"[FAIL] {label}")

    def check(self, cond: bool, label: str, detail: str = "") -> bool:
        if cond:
            self.ok(label)
        else:
            self.fail(f"{label}{('：' + detail) if detail else ''}")
        return bool(cond)


def read_text(path: str) -> str:
    with open(path, "r", encoding="utf-8") as fh:
        return fh.read()


def cargo_version(root: str) -> str:
    """发布版本的唯一真源 = `Cargo.toml` 的 `[workspace.package] version`。"""
    text = read_text(os.path.join(root, "Cargo.toml"))
    m = re.search(r"^\[workspace\.package\]\s*$", text, re.M)
    if m is None:
        raise CheckError("Cargo.toml 里没有 [workspace.package] 段")
    rest = text[m.end():]
    nxt = re.search(r"^\[", rest, re.M)
    body = rest[: nxt.start()] if nxt else rest
    vm = re.search(r'^version\s*=\s*"([^"]+)"', body, re.M)
    if vm is None:
        raise CheckError("读不到 Cargo.toml 的 [workspace.package] version")
    return vm.group(1)


def plan_android_artifacts(root: str) -> list[dict]:
    with open(os.path.join(root, "release-targets.json"), "r", encoding="utf-8") as fh:
        plan = json.load(fh)
    arts = [a for a in plan.get("artifacts", []) if a.get("channel") == "android"]
    if not arts:
        raise CheckError("release-targets.json 里没有 android 渠道的产物")
    return arts


def gradle_metadata(root: str) -> dict[str, str]:
    path = os.path.join(root, "core", "kotlin", "build", "ro-publish-metadata.properties")
    if not os.path.isfile(path):
        raise CheckError(f"找不到发布件元数据：{path}（先跑 scripts/build-android-artifacts.sh）")
    out: dict[str, str] = {}
    for raw in read_text(path).splitlines():
        line = raw.strip()
        if line and "=" in line and not line.startswith("#"):
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def zip_names(data: bytes) -> list[str]:
    with zipfile.ZipFile(io.BytesIO(data), "r") as zf:
        bad = zf.testzip()
        if bad is not None:
            raise CheckError(f"zip 损坏（首个坏条目 {bad}）")
        return [n for n in zf.namelist() if not n.endswith("/")]


def check_aar(report: Report, aar: bytes, android_package: str) -> dict[str, int]:
    names = sorted(zip_names(aar))
    if not report.check(
        set(names) == EXPECTED_AAR_ENTRIES,
        "AAR 的条目恰好是那 4 个",
        f"实际是 {names}",
    ):
        # 条目不对时**不再往下读** —— 读不到就是读不到，
        # 硬读会抛异常，而异常不是「点名了理由的失败」。
        return {}
    with zipfile.ZipFile(io.BytesIO(aar), "r") as zf:
        manifest = zf.read("AndroidManifest.xml").decode("utf-8")
        aar_meta = zf.read(
            "META-INF/com/android/build/gradle/aar-metadata.properties"
        ).decode("utf-8")
        classes_bytes = zf.read("classes.jar")

    pm = re.search(r'package\s*=\s*"([^"]+)"', manifest)
    report.check(
        pm is not None and pm.group(1) == android_package,
        f"AndroidManifest 的 package 是 {android_package}",
        f"实际是 {pm.group(1) if pm else None!r}",
    )
    report.check(
        "minCompileSdk" not in aar_meta and "minAgpVersion" not in aar_meta,
        "aar-metadata.properties 不给消费者设 SDK / AGP 下限",
        f"实际内容：{aar_meta!r} —— "
        "minCompileSdk / minAgpVersion 会挡掉 Unity 2021/2022（AGP 7.x）",
    )

    with zipfile.ZipFile(io.BytesIO(classes_bytes), "r") as cf:
        class_names = [n for n in cf.namelist() if n.endswith(".class")]

    report.check(
        any(n.startswith("com/ro/core/") for n in class_names),
        "classes.jar 含端上 Core 本体（com/ro/core/**）",
    )
    report.check(
        any(n.startswith("com/ro/adapter/") for n in class_names),
        "classes.jar 含适配器 SPI（com/ro/adapter/**）",
        "SPI 必须并进来 —— Unity 那种「没有依赖解析」的接法一跑就是 NoClassDefFoundError",
    )
    golden = sorted(n for n in class_names if n.startswith(EXCLUDED_PREFIXES))
    report.check(
        not golden,
        "classes.jar 不含冻结向量的 runner（com/ro/golden/**）",
        f"混进了 {len(golden)} 个（那是门禁工具，不是端上运行时）",
    )
    kotlin = sorted(n for n in class_names if n.startswith(KOTLIN_PREFIX))
    report.check(
        not kotlin,
        "classes.jar 不含 kotlin-stdlib",
        f"混进了 {len(kotlin)} 个 —— AAR 里的 jar 会被原样塞进客户 App 的 "
        "classpath，客户自己的 kotlin-stdlib 会与它重复定义 → AGP 报 Duplicate class",
    )
    spi = [n for n in class_names if n.startswith("com/ro/adapter/")]
    dupes = sorted({n for n in spi if spi.count(n) > 1})
    report.check(
        not dupes,
        "适配器 SPI 在 classpath 上只有一份定义",
        f"重复的 class：{dupes[:5]}",
    )
    # ---- 清单 ①：不许有清单外的包 -------------------------------------------
    #
    # ⚠️ **为什么要有这条**：只断言「该有的在、不该有的不在」的话，
    #    组装器将来**多塞**一个包（某个测试工具、某个第三方库），
    #    门禁照样绿 —— 而那个包会**跟着客户走**，客户既不知道它是什么，
    #    也删不掉（它被 Core 引用着）。
    #    → 清单之外的包一律判红，要加就**改清单**（一次有意识的动作）。
    #
    # ⚠️ 为什么**先过滤** golden / kotlin：不然「混进 golden」会同时触发
    #    「清单外」这条 → 一条缺陷红两条 → 判据不可用
    #    （每条负向用例都必须断言只红一条）。
    allowed = [
        n
        for n in class_names
        if not n.startswith(EXCLUDED_PREFIXES) and not n.startswith(KOTLIN_PREFIX)
    ]
    # 只取**顶层包**（`com/ro/<x>`）—— Core 内部有子包（`com/ro/core/govern` 等），
    # 那不是「多出来的包」。
    top_packages = sorted({"/".join(n.split("/")[:3]) for n in allowed})
    extra = [p for p in top_packages if p not in EXPECTED_AAR_PACKAGES]
    report.check(
        not extra,
        "classes.jar 里没有清单外的包",
        f"多出来的是 {extra} —— 清单外的包会**跟着客户走**"
        f"（客户既不知道它是什么，也删不掉）",
    )

    # ---- 清单 ②：`com/ro/json` 必须在 ----------------------------------------
    #
    # 它是 Core 的**运行时真依赖**（`TelemetryEvent` / `CrashCircuitBreaker` /
    # `RemotePolicy` 都在用），却**不在**上面那两条「含什么」的断言覆盖范围内 ——
    # 少了它，构建期**看不出来**，客户那边是**运行时** NoClassDefFoundError。
    report.check(
        "com/ro/json" in top_packages,
        "classes.jar 含 com/ro/json（Core 的运行时真依赖）",
        "少了它 → 客户那边运行时 NoClassDefFoundError（构建期看不出来）",
    )
    return {"classes": len(class_names), "spi": len(spi)}


def check_maven(
    report: Report, maven: bytes, version: str, group_id: str, artifact_id: str, stdlib: str
) -> None:
    base = f"{group_id.replace('.', '/')}/{artifact_id}/{version}"
    expected = {
        f"{base}/{artifact_id}-{version}.aar",
        f"{base}/{artifact_id}-{version}.pom",
    }
    names = set(zip_names(maven))
    if not report.check(
        names == expected,
        "Maven 布局包的路径是标准的 groupId/artifactId/version",
        f"实际是 {sorted(names)}",
    ):
        # 路径不对就别去读 POM 了 —— 读不到就是读不到，
        # 硬读会抛异常，而异常不是「点名了理由的失败」。
        return
    with zipfile.ZipFile(io.BytesIO(maven), "r") as zf:
        pom_bytes = zf.read(f"{base}/{artifact_id}-{version}.pom")
    try:
        root = ElementTree.fromstring(pom_bytes.decode("utf-8"))
    except ElementTree.ParseError as exc:
        report.fail(f"POM 不是合法 XML：{exc}")
        return
    ns = "{http://maven.apache.org/POM/4.0.0}"

    def text(tag: str) -> str:
        node = root.find(ns + tag)
        return (node.text or "").strip() if node is not None else ""

    report.check(text("groupId") == group_id, f"POM 的 groupId 是 {group_id}", text("groupId"))
    report.check(
        text("artifactId") == artifact_id, f"POM 的 artifactId 是 {artifact_id}", text("artifactId")
    )
    report.check(text("version") == version, f"POM 的 version 是 {version}", text("version"))
    report.check(text("packaging") == "aar", "POM 的 packaging 是 aar", text("packaging"))

    deps = root.findall(f"{ns}dependencies/{ns}dependency")
    report.check(
        len(deps) == 1,
        "POM 只声明一个依赖（kotlin-stdlib）",
        f"实际声明了 {len(deps)} 个",
    )
    if deps:
        dep = deps[0]
        g = (dep.findtext(ns + "groupId") or "").strip()
        a = (dep.findtext(ns + "artifactId") or "").strip()
        v = (dep.findtext(ns + "version") or "").strip()
        report.check(
            (g, a) == ("org.jetbrains.kotlin", "kotlin-stdlib"),
            "POM 的依赖是 org.jetbrains.kotlin:kotlin-stdlib",
            f"实际是 {g}:{a}",
        )
        report.check(
            v == stdlib,
            f"POM 的 kotlin-stdlib 版本 = Gradle 解析出的 {stdlib}",
            f"实际是 {v!r} —— 写死的版本会与产物里的字节对不上，"
            "失败形态是客户那边运行时 NoSuchMethodError",
        )


def find_jar(root: str, rel_dir: str, prefix: str, version: str | None = None) -> str:
    """在某个目录里找出那个 jar。

    为什么默认按前缀找而不是拼出 `前缀+版本.jar`：
    版本漂了的时候（那正是要抓的缺陷），拼出来的名字**指向一个不存在的文件** →
    报出来的是「找不到文件」，而不是「版本漂了」—— **理由被替换掉了**，
    而「因为别的原因红」不算数。

    找到多于一个 → 当场失败（歧义必须显式，不许「随便挑一个」）。

    ⚠️ **给了 `version` 就优先按版本精确挑**（2026-11-12 加）：
       构建脚本 `scripts/build-android-artifacts.sh` 是按 `ro-core-${RO_VERSION}.jar`
       **精确**查找产物的 → 核对器必须挑**同一个** jar，否则验的就不是发布出去
       那一份。

       为什么会有「多于一个」：Gradle 的 build 目录**不会**自动清掉旧版本号的
       jar（`ro-core-0.1.0.jar` 会和新的 `ro-core-0.1.1.jar` 并存）→
       一次版本提升之后，本机就永远「有多个」→ 只按前缀挑会一直报歧义，
       而 CI 是干净的检出（只有新 jar）→ 那边不撞。
       → 差异不能靠「CI 绿了」掩盖：**本机也得能跑**。

       ⚠️ 精确挑不到时**仍然回退到前缀** —— 那样报出来的还是
       「版本漂了」（由 A11 那条断言点名），而不是「找不到文件」。
       「找不到文件」会把**理由换掉**，那不算数。
    """
    directory = os.path.join(root, rel_dir)
    if not os.path.isdir(directory):
        raise CheckError(f"找不到目录：{rel_dir}")
    hits = sorted(
        n for n in os.listdir(directory)
        if n.startswith(prefix) and n.endswith(".jar")
        and not n.endswith("-sources.jar") and not n.endswith("-javadoc.jar")
    )
    if not hits:
        raise CheckError(f"{rel_dir} 里没有 {prefix}*.jar")
    if version:
        exact = f"{prefix}{version}.jar"
        if exact in hits:
            return os.path.join(directory, exact)
    if len(hits) > 1:
        raise CheckError(f"{rel_dir} 里有多个 {prefix}*.jar：{hits}")
    return os.path.join(directory, hits[0])


def check_determinism(
    report: Report,
    root: str,
    out_dir: str,
    meta_version: str,
    release_version: str,
) -> None:
    """同样输入**组装两次** → 两次的字节必须逐字相同。

    为什么重要：校验和与 SLSA provenance 都是**对字节**的承诺。
    字节不稳定 → 校验和每次都变 → 「同一个版本号对应不同字节」→
    客户无法判断手里那个包是不是被换过。

    ⚠️ 这里比的是**两次新组装**的产物，而**不是**「磁盘上的产物 vs 新组装的」——
    后者会把「磁盘上那个被人动过」与「组装器不确定」两件事混在一起，
    报错时说不清是哪一件。而「磁盘上的产物被人动过」由上面那些内容断言管。
    """
    # ⚠️ 挑 jar 用**发布版本**（构建脚本用的就是它），不用元数据里的版本 ——
    #    元数据版本正是「版本漂了」时会被改坏的那一个，用它挑就等于
    #    在漂移场景下挑一个不存在的 jar → 把理由换成「找不到文件」。
    base = [
        "--core-jar", find_jar(root, os.path.join("core", "kotlin", "build", "libs"), "ro-core-", release_version),
        "--spi-jar", find_jar(root, os.path.join("adapters", "adapter-api", "build", "libs"), "adapter-api-", release_version),
        "--metadata", os.path.join(root, "core", "kotlin", "build", "ro-publish-metadata.properties"),
        "--plan", os.path.join(root, "release-targets.json"),
    ]
    script = os.path.join(root, "tools", "build_android_artifacts.py")
    blobs: list[list[bytes]] = []
    tmp_root = tempfile.mkdtemp(prefix="ro-android-determinism-")
    try:
        for i in (1, 2):
            tmp = os.path.join(tmp_root, f"build-{i}")
            cmd = [sys.executable, script] + base + [
                "--out-dir", tmp,
                # 用**元数据里**的版本：这里要验的是「组装器确定」，
                # 版本漂移是另一条断言的活儿 —— 两者混在一起会让报错说不清。
                "--expect-version", meta_version,
            ]
            proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
            if proc.returncode != 0:
                report.fail(
                    f"确定性核对：第 {i} 次组装失败（{(proc.stderr or '').strip()[:300]}）"
                )
                return
            try:
                with open(os.path.join(tmp, AAR_NAME), "rb") as fa:
                    with open(os.path.join(tmp, MAVEN_NAME), "rb") as fm:
                        blobs.append([fa.read(), fm.read()])
            except OSError as exc:
                report.fail(f"确定性核对：读不到第 {i} 次组装的产物（{exc}）")
                return
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)

    names = (AAR_NAME, MAVEN_NAME)
    for idx, name in enumerate(names):
        report.check(
            blobs[0][idx] == blobs[1][idx],
            f"同样输入两次组装的字节逐字相同（{name} · 确定性）",
            "两次组装出来的字节不同 —— 校验和每次都变，"
            "「同一个版本号对应不同字节」，客户无法判断手里那个包是不是被换过",
        )


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="Android 端上 Core 发布件核对")
    ap.add_argument("--root", required=True, help="仓库根目录")
    ap.add_argument("--out-dir", required=True, help="产物目录")
    args = ap.parse_args(argv)

    root = os.path.abspath(args.root)
    out_dir = os.path.abspath(args.out_dir)
    report = Report()

    try:
        version = cargo_version(root)
        meta = gradle_metadata(root)
        arts = plan_android_artifacts(root)
    except (CheckError, OSError) as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1

    report.ok(f"发布版本真源（Cargo.toml）= {version}")

    # ---- A12 登记一致：发布计划里声明的归档名 == 磁盘上的文件名 -------------
    by_archive = {a.get("archive"): a for a in arts}
    for name in (AAR_NAME, MAVEN_NAME):
        art = by_archive.get(name)
        report.check(
            art is not None,
            f"发布计划里声明了产物 {name}",
            "发布计划里没有这个归档 —— 产物发出去也没人知道它是什么",
        )

    aar_art = by_archive.get(AAR_NAME)
    if aar_art is None:
        print()
        print(f"[FAIL] 核对失败：{len(report.failures)} 项", file=sys.stderr)
        return 1
    android_package = str(aar_art.get("android_package", ""))
    maven = aar_art.get("maven") or {}
    group_id = str(maven.get("group_id", ""))
    artifact_id = str(maven.get("artifact_id", ""))

    aar_path = os.path.join(out_dir, AAR_NAME)
    maven_path = os.path.join(out_dir, MAVEN_NAME)
    for p in (aar_path, maven_path):
        if not os.path.isfile(p):
            print(f"[FAIL] 找不到产物：{p}", file=sys.stderr)
            return 1
    with open(aar_path, "rb") as fh:
        aar_bytes = fh.read()
    with open(maven_path, "rb") as fh:
        maven_bytes = fh.read()

    try:
        stats = check_aar(report, aar_bytes, android_package)
        check_maven(
            report,
            maven_bytes,
            version,
            group_id,
            artifact_id,
            meta.get("kotlinStdlibVersion", ""),
        )
    except (CheckError, KeyError) as exc:
        report.fail(f"核对过程出错：{exc}")

    # ---- A11 版本一致 --------------------------------------------------------
    report.check(
        meta.get("version") == version,
        f"端上 Core 的版本 = 发布版本真源（{version}）",
        f"Gradle 元数据里是 {meta.get('version')!r} —— 两处声明漂了，"
        "而漂了的失败形态是**静默**的：产物照发，只是版本号是旧的",
    )

    # ---- A13 确定性 ----------------------------------------------------------
    try:
        check_determinism(
            report, root, out_dir, meta.get("version", version), version
        )
    except OSError as exc:
        report.fail(f"确定性核对无法进行：{exc}")

    # ---- A14 消费探针不许写死 stdlib 版本 -----------------------------------
    #
    # 为什么要这一条：探针要测的是「**客户怎么装**」——
    # 客户拿到的 stdlib 版本**写在 POM 里**（Unity 没有依赖解析，得手工放）。
    # 探针一旦写死版本号，Kotlin 一升级，探针测的就是
    # 「客户根本不会有的组合」（POM 说 2.3.0、探针仍拉 2.2.10），
    # 而门禁**照样绿** —— 那正是「静默漂移」：没有任何一处会红。
    #
    # → 版本必须由探针**从发布件自己的 POM 里读**。
    #   另一半由「探针构建本身」兜着：读不到 POM / POM 里没有 stdlib 依赖
    #   → 探针的 Gradle 配置阶段直接抛异常 → 构建失败。
    probe_gradle = os.path.join(
        root, "core", "bindings", "android-ci", "AarConsumeProbe", "app", "build.gradle.kts"
    )
    if os.path.isfile(probe_gradle):
        with open(probe_gradle, "r", encoding="utf-8") as fh:
            probe_text = fh.read()
        hardcoded = re.findall(r"kotlin-stdlib:(\d[0-9A-Za-z.\-]*)", probe_text)
        report.check(
            not hardcoded,
            "消费探针的 kotlin-stdlib 版本不是写死的（它必须从发布件的 POM 里读）",
            f"探针里写死了 {hardcoded} —— Kotlin 一升级，探针测的就是"
            "「客户根本不会有的组合」，而门禁照样绿（静默漂移）",
        )
        report.check(
            "ro-core-android-maven.zip" in probe_text,
            "消费探针确实从 Maven 布局包的 POM 里读 stdlib 版本",
            "探针里没提到 ro-core-android-maven.zip —— 没有 POM 就读不到版本，"
            "那它多半在用别的方式（很可能就是写死）",
        )
    else:
        report.fail(
            "找不到消费探针的 app/build.gradle.kts —— 探针不在了，"
            "「AAR 真能被 AGP 吃下」这一格就没人验了"
        )

    print()
    if report.failures:
        print(f"[FAIL] Android 发布件核对失败：{len(report.failures)} 项", file=sys.stderr)
        for line in report.failures:
            print(f"       - {line}", file=sys.stderr)
        return 1
    print(
        f"[PASS] Android 发布件核对通过：{len(report.passes)} 项断言全部成立"
        f"（classes {stats.get('classes', 0)} 个 / SPI {stats.get('spi', 0)} 个）"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
