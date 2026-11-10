#!/usr/bin/env python3
"""组装 Android 端上 Core 的发布件（AAR + Maven 布局包）。

为什么是「自组装」而不是用 AGP 出一个 AAR
----------------------------------------
`core/kotlin` 是**纯 JVM** 工程（Core 层零平台依赖，「没有 Android SDK 也能编译」
是既定设计，见 `core/kotlin/build.gradle.kts` 的注释）。要让它变成 AAR，最直观的
做法是加一个 `com.android.library` 模块 —— 但那会把 Android SDK 变成端上 Core 的
**构建前提**，而那份设计正是为了避开它。

于是走**自组装**：把「Kotlin 编译产物 → AAR」这一步写成纯 Python 的 zip 拼装
（与 `scripts/assemble-static-lib.sh` 同一套路：确定性的归档 + 逐项自检）。

它产出什么
----------
1. `ro-core-android.aar` —— 端上 Core 的 AAR（**Unity 直接放进
   `Assets/Plugins/Android/`**，或给 Gradle 工程用）。
2. `ro-core-android-maven.zip` —— **Maven 布局**的本地仓库（`com/ro/core/...`），
   客户解压后 `maven { url = uri("file://...") }` 即可用，**不需要任何凭据**。

为什么不发布到 GitHub Packages
-------------------------------
GitHub Packages 的 Maven 仓库**不支持匿名拉取**（公开包也要 PAT / GITHUB_TOKEN）。
Maven Central 需要 Sonatype 账号 + 域名验证（= 商务动作）。
→ 本仓能自己闭环的、**匿名可拉**的渠道只有 GitHub Release 附件
（与既有 `install.sh` / `ro-cli` 同一套形状：附件 + SHA256SUMS + cosign 签名）。

AAR 里放什么、不放什么
----------------------
* **放** `com/ro/core/**`（端上 Core 本体）与 `com/ro/json/**`（MiniJson，Core 在用）。
* **放** `com/ro/adapter/**`（适配器 SPI）—— 理由见下。
* **不放** `com/ro/golden/**` —— 那是冻结向量的 runner（门禁用），**不是端上运行时**，
  而且它把 76KB 的测试工具带进了客户包体。
* **不放** kotlin-stdlib —— 理由见下。

为什么 SPI（`com.ro.adapter`）要**并进** AAR
-------------------------------------------
Core 的公开 API 直接暴露 SPI 类型（`HostExecutor` 的构造参数就是
`RoAdapterFactory`）→ SPI 必须在客户 classpath 上。
而**主渠道（Unity 丢进 `Assets/Plugins/Android/`）没有任何依赖解析** ——
Gradle/Maven 那套「声明依赖 → 自动拉取」在 Unity 里不存在。
→ SPI 只能**并进 AAR**，否则 Unity 客户一跑就是 `NoClassDefFoundError`。
并进去之后，classpath 上 `com.ro.adapter` 仍然**只有一份定义**
（`core/kotlin` 自己的 jar 里没有它 —— 这条由本脚本断言）。

为什么**不**把 kotlin-stdlib 也塞进 AAR
-------------------------------------
Kotlin 字节码依赖 stdlib。但 AAR 里的 `libs/*.jar` 会被**原样**塞进客户 App 的
classpath —— 客户只要自己用了 Kotlin（绝大多数原生 Android 工程都会），
就会与 App 自己的 kotlin-stdlib **重复** → AGP 直接报
`Duplicate class kotlin.jvm.internal.Intrinsics found in modules ...` → **构建失败**。
→ 所以 stdlib **不进 AAR**，而是写进 Maven POM 的依赖声明（由 Gradle 解析得到，
版本不许写死）。Unity 侧需要额外放一份 stdlib jar，接入文档里写清楚。

确定性
------
所有 zip 条目的时间戳固定、顺序固定 → **同样的输入产出同样的字节** →
SHA256 稳定 → 校验和与 provenance 有意义。

用法
----
    python tools/build_android_artifacts.py \
        --core-jar  core/kotlin/build/libs/ro-core-0.1.0.jar \
        --spi-jar   adapters/adapter-api/build/libs/adapter-api-0.1.0.jar \
        --metadata  core/kotlin/build/ro-publish-metadata.properties \
        --out-dir   dist/android
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import sys
import zipfile
from xml.etree import ElementTree

# zip 条目的固定时间戳（1980-01-01 是 zip 格式能表示的最早时间）。
# 固定它 → 同样的输入产出同样的字节（确定性）。
FIXED_DATE_TIME = (1980, 1, 1, 0, 0, 0)

# 端上运行时不包含的包前缀（测试工具）。
EXCLUDED_PREFIXES = ("com/ro/golden/",)

# 必须出现在 AAR 里的包前缀（端上运行时本体）。
REQUIRED_PREFIXES = ("com/ro/core/",)

# 必须出现在 AAR 里的包前缀（适配器 SPI —— 并进来，见模块文档）。
REQUIRED_SPI_PREFIXES = ("com/ro/adapter/",)

# 发布计划里 **AAR 类产物**的 kind 值 —— 组装器靠它认出「自己要产的那个产物」。
AAR_KIND = "aar"

POM_TEMPLATE = """<?xml version="1.0" encoding="UTF-8"?>
<project xmlns="http://maven.apache.org/POM/4.0.0"
         xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
         xsi:schemaLocation="http://maven.apache.org/POM/4.0.0 http://maven.apache.org/xsd/maven-4.0.0.xsd">
  <modelVersion>4.0.0</modelVersion>
  <groupId>{group_id}</groupId>
  <artifactId>{artifact_id}</artifactId>
  <version>{version}</version>
  <packaging>aar</packaging>
  <name>RO runtime orchestrator - Android core</name>
  <description>RO 端上 Core（Kotlin）。适配器 SPI 已并入本 AAR，无需额外依赖。</description>
  <dependencies>
    <dependency>
      <groupId>org.jetbrains.kotlin</groupId>
      <artifactId>kotlin-stdlib</artifactId>
      <version>{stdlib_version}</version>
      <scope>compile</scope>
    </dependency>
  </dependencies>
</project>
"""

ANDROID_MANIFEST = """<?xml version="1.0" encoding="utf-8"?>
<manifest xmlns:android="http://schemas.android.com/apk/res/android"
    package="{package}" />
"""

# AGP 7.3+ 会在 AAR 里写这个文件说明「AAR 格式版本」。
#
# ⚠️ **只写最小内容**：AGP 写出来的完整版本还带 `minCompileSdk` / `minAgpVersion`，
#    而那两项是**对消费者的下限要求**：
#      · `minAgpVersion=8.0.0` 会把 Unity 2021/2022（用 AGP 7.x）挡在门外；
#      · `minCompileSdk=34` 会把 compileSdk 低于 34 的宿主挡在门外。
#    本 AAR 是**自组装**的（没有 AGP 参与编译），所以没有「编译期 SDK 下限」这回事
#    → 不写这两个键 = 不给消费者设限。
AAR_METADATA = """aarFormatVersion=1
aarMetadataVersion=1.0
"""


class BuildError(RuntimeError):
    """组装失败 —— 一律致命，不留「半成品」。"""


def _fail(msg: str) -> "BuildError":
    return BuildError(msg)


def read_metadata(path: str) -> dict[str, str]:
    """读 `ro-publish-metadata.properties`（`key=value`，UTF-8）。"""
    if not os.path.isfile(path):
        raise _fail(f"找不到发布件元数据文件：{path}")
    out: dict[str, str] = {}
    with open(path, "r", encoding="utf-8") as fh:
        for raw in fh:
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            if "=" not in line:
                raise _fail(f"元数据文件有一行不是 key=value：{raw!r}（{path}）")
            key, value = line.split("=", 1)
            out[key.strip()] = value.strip()
    for key in ("version", "kotlinStdlibVersion"):
        if not out.get(key):
            raise _fail(f"元数据文件缺少 {key}（{path}）")
    return out


def jar_classes(path: str) -> dict[str, int]:
    """jar 里的 class 条目 → {类名: 原始大小}。"""
    if not os.path.isfile(path):
        raise _fail(f"找不到 jar：{path}")
    if os.path.getsize(path) == 0:
        raise _fail(f"jar 是空文件：{path}")
    out: dict[str, int] = {}
    with zipfile.ZipFile(path, "r") as zf:
        bad = zf.testzip()
        if bad is not None:
            raise _fail(f"jar 损坏（首个坏条目 {bad}）：{path}")
        for info in zf.infolist():
            if info.is_dir():
                continue
            if info.filename.endswith(".class"):
                out[info.filename] = info.file_size
    if not out:
        raise _fail(f"jar 里一个 class 都没有：{path}")
    return out


def jar_entries(path: str) -> list[tuple[str, bytes]]:
    """jar 里全部非目录条目 → [(名字, 字节)]（保持原顺序）。"""
    out: list[tuple[str, bytes]] = []
    with zipfile.ZipFile(path, "r") as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            out.append((info.filename, zf.read(info.filename)))
    return out


def build_classes_jar(
    core_jar: str, spi_jar: str
) -> tuple[bytes, dict[str, int]]:
    """把 Core 与 SPI 合成一个 `classes.jar`。

    返回 `(jar 字节, 统计)`。统计里带着**判定用的数字**，供调用方回读核对。

    三条硬规则：
      ① **SPI 只有一份**：Core 的 jar 里不许已经含 `com/ro/adapter/`；
         两边都含同名类 = classpath 上重复定义（`NoSuchMethodError` 的经典来源）。
      ② **golden 不进产物**：它是门禁用的向量 runner，不是端上运行时。
      ③ **Core 本体必须在**：否则 AAR 是空的 —— 这种错必须当场红。
    """
    core = jar_classes(core_jar)
    spi = jar_classes(spi_jar)

    dup = sorted(set(core) & set(spi))
    if dup:
        raise _fail(
            "Core 与 SPI 里有同名 class —— 并进同一个 AAR 会造成重复定义："
            + ", ".join(dup[:10])
        )

    core_in_spi = sorted(n for n in core if n.startswith(REQUIRED_SPI_PREFIXES))
    if core_in_spi:
        raise _fail(
            "Core 的 jar 里已经含适配器 SPI —— 说明 SPI 已经被打进 Core，"
            "再并一次就是两份定义：" + ", ".join(core_in_spi[:10])
        )

    merged: dict[str, int] = {}
    for name in core:
        if name.startswith(EXCLUDED_PREFIXES):
            continue
        merged[name] = core[name]
    for name in spi:
        if name.startswith(EXCLUDED_PREFIXES):
            continue
        merged[name] = spi[name]

    if not any(n.startswith(REQUIRED_PREFIXES) for n in merged):
        raise _fail("合成的 classes.jar 里没有 com/ro/core/ 的任何 class —— AAR 是空的")

    # ---- 逐字节写 jar（确定性：固定时间戳 + 固定顺序 + 固定权限位）---------
    import io

    # 先把两个 jar 的条目**各读一遍**（而不是每个 class 重新打开一次 zip）——
    # 后者在几百个 class 上会退化成几百次 zip 打开。
    core_data = dict(jar_entries(core_jar))
    spi_data = dict(jar_entries(spi_jar))

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name in sorted(merged):
            if name in core_data:
                data = core_data[name]
            elif name in spi_data:
                data = spi_data[name]
            else:
                raise _fail(f"内部不一致：class {name} 既不在 Core 也不在 SPI 的 jar 里")
            info = zipfile.ZipInfo(name, date_time=FIXED_DATE_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            zf.writestr(info, data)

    stats = {
        "core_classes": len(core),
        "spi_classes": len(spi),
        "merged_classes": len(merged),
        "excluded_classes": len(core) + len(spi) - len(merged),
        "uncompressed_bytes": sum(merged.values()),
    }
    return buf.getvalue(), stats


def build_aar(classes_jar: bytes, android_package: str) -> bytes:
    """把 `classes.jar` 装进 AAR。"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in sorted(
            [
                ("AndroidManifest.xml", ANDROID_MANIFEST.format(package=android_package).encode("utf-8")),
                ("R.txt", b""),
                ("META-INF/com/android/build/gradle/aar-metadata.properties", AAR_METADATA.encode("utf-8")),
                ("classes.jar", classes_jar),
            ]
        ):
            info = zipfile.ZipInfo(name, date_time=FIXED_DATE_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            zf.writestr(info, data)
    return buf.getvalue()


def build_pom(version: str, stdlib_version: str, group_id: str, artifact_id: str) -> bytes:
    return POM_TEMPLATE.format(
        group_id=group_id,
        artifact_id=artifact_id,
        version=version,
        stdlib_version=stdlib_version,
    ).encode("utf-8")


def maven_base(group_id: str, artifact_id: str, version: str) -> str:
    """Maven 仓库布局里的目录前缀（`groupId` 的点换成斜杠）。"""
    return f"{group_id.replace('.', '/')}/{artifact_id}/{version}"


def build_maven_zip(
    aar_bytes: bytes, pom_bytes: bytes, version: str, group_id: str, artifact_id: str
) -> bytes:
    """Maven 布局的本地仓库（标准 `groupId/artifactId/version/` 结构）。"""
    base = maven_base(group_id, artifact_id, version)
    entries: list[tuple[str, bytes]] = [
        (f"{base}/{artifact_id}-{version}.aar", aar_bytes),
        (f"{base}/{artifact_id}-{version}.pom", pom_bytes),
    ]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in sorted(entries):
            info = zipfile.ZipInfo(name, date_time=FIXED_DATE_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            zf.writestr(info, data)
    return buf.getvalue()


def verify_aar(aar_bytes: bytes) -> dict[str, int]:
    """**回读**刚组装的 AAR 并逐项核对（不信任组装过程的自述）。"""
    import io

    expected = {
        "AndroidManifest.xml",
        "R.txt",
        "META-INF/com/android/build/gradle/aar-metadata.properties",
        "classes.jar",
    }
    with zipfile.ZipFile(io.BytesIO(aar_bytes), "r") as zf:
        bad = zf.testzip()
        if bad is not None:
            raise _fail(f"组装出的 AAR 损坏（首个坏条目 {bad}）")
        names = {n for n in zf.namelist() if not n.endswith("/")}
        missing = sorted(expected - names)
        if missing:
            raise _fail(f"组装出的 AAR 缺这些条目：{missing}")
        extra = sorted(names - expected)
        if extra:
            raise _fail(f"组装出的 AAR 多了这些条目：{extra}")
        classes_bytes = zf.read("classes.jar")

    with zipfile.ZipFile(io.BytesIO(classes_bytes), "r") as cf:
        class_names = [n for n in cf.namelist() if n.endswith(".class")]
    if not any(n.startswith(REQUIRED_PREFIXES) for n in class_names):
        raise _fail("AAR 里的 classes.jar 没有 com/ro/core/ 的 class")
    if not any(n.startswith(REQUIRED_SPI_PREFIXES) for n in class_names):
        raise _fail("AAR 里的 classes.jar 没有 com/ro/adapter/ 的 SPI class")
    leaked = [n for n in class_names if n.startswith(EXCLUDED_PREFIXES)]
    if leaked:
        raise _fail(
            "AAR 里混进了不该有的测试工具 class：" + ", ".join(sorted(leaked)[:10])
        )
    return {"aar_entries": len(expected), "classes": len(class_names)}


def verify_pom(
    pom_bytes: bytes, version: str, stdlib_version: str, group_id: str, artifact_id: str
) -> int:
    """核对 POM：坐标对、依赖只有一个 kotlin-stdlib、版本对。"""
    try:
        root = ElementTree.fromstring(pom_bytes.decode("utf-8"))
    except ElementTree.ParseError as exc:
        raise _fail(f"POM 不是合法 XML：{exc}") from exc

    ns = "{http://maven.apache.org/POM/4.0.0}"

    def text(tag: str) -> str:
        node = root.find(ns + tag)
        return (node.text or "").strip() if node is not None else ""

    if text("groupId") != group_id:
        raise _fail(f"POM 的 groupId 是 {text('groupId')!r}，应为 {group_id!r}")
    if text("artifactId") != artifact_id:
        raise _fail(f"POM 的 artifactId 是 {text('artifactId')!r}，应为 {artifact_id!r}")
    if text("version") != version:
        raise _fail(f"POM 的 version 是 {text('version')!r}，应为 {version!r}")
    if text("packaging") != "aar":
        raise _fail(f"POM 的 packaging 是 {text('packaging')!r}，应为 'aar'")

    deps = root.findall(f"{ns}dependencies/{ns}dependency")
    if len(deps) != 1:
        raise _fail(f"POM 声明了 {len(deps)} 个依赖，应恰好 1 个（kotlin-stdlib）")
    dep = deps[0]
    g = (dep.findtext(ns + "groupId") or "").strip()
    a = (dep.findtext(ns + "artifactId") or "").strip()
    v = (dep.findtext(ns + "version") or "").strip()
    if (g, a) != ("org.jetbrains.kotlin", "kotlin-stdlib"):
        raise _fail(f"POM 的依赖是 {g}:{a}，应为 org.jetbrains.kotlin:kotlin-stdlib")
    if v != stdlib_version:
        raise _fail(
            f"POM 里的 kotlin-stdlib 版本是 {v!r}，与 Gradle 解析出的 {stdlib_version!r} 不符"
        )
    return len(deps)


def verify_maven_zip(zip_bytes: bytes, version: str, group_id: str, artifact_id: str) -> int:
    """核对 Maven 布局包的路径结构。"""
    base = maven_base(group_id, artifact_id, version)
    expected = {
        f"{base}/{artifact_id}-{version}.aar",
        f"{base}/{artifact_id}-{version}.pom",
    }
    with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
        bad = zf.testzip()
        if bad is not None:
            raise _fail(f"Maven 布局包损坏（首个坏条目 {bad}）")
        names = {n for n in zf.namelist() if not n.endswith("/")}
    missing = sorted(expected - names)
    if missing:
        raise _fail(f"Maven 布局包缺这些条目：{missing}")
    extra = sorted(names - expected)
    if extra:
        raise _fail(f"Maven 布局包多了这些条目：{extra}")
    return len(names)


def read_plan_coordinate(plan_path: str) -> tuple[str, str, str]:
    """从发布计划里读出 AAR 的 Maven 坐标与 Android 包名。

    为什么坐标写在**发布计划**里，而不是写死在组装器里：
    坐标会出现在**四个地方** —— 发布计划、POM、接入文档、门禁的自检。
    写死一处 = 迟早有第二处对不上，而对不上的失败形态是
    「客户按坐标拉不到东西」，而**发布流水线全程绿灯**。

    → 坐标的**唯一真源** = `release-targets.json` 里那个 AAR 产物的条目；
      版本不在这里写 —— 版本的真源是 `Cargo.toml`（见 `--expect-version`）。

    返回 `(group_id, artifact_id, android_package)`。
    """
    if not os.path.isfile(plan_path):
        raise _fail(f"找不到发布计划：{plan_path}")
    with open(plan_path, "r", encoding="utf-8") as fh:
        try:
            plan = json.load(fh)
        except json.JSONDecodeError as exc:
            raise _fail(f"发布计划不是合法 JSON：{exc}") from exc

    candidates = [
        a for a in plan.get("artifacts", []) if a.get("kind") == AAR_KIND
    ]
    if not candidates:
        raise _fail(
            f"发布计划里没有 kind == {AAR_KIND!r} 的产物 —— "
            "端上 AAR 的坐标没有真源（空集合必须判红）"
        )
    if len(candidates) > 1:
        raise _fail(
            f"发布计划里有 {len(candidates)} 个 kind == {AAR_KIND!r} 的产物 —— "
            "组装器分不清该用哪个坐标（请给组装器加上 --artifact-id）"
        )
    art = candidates[0]
    maven = art.get("maven") or {}
    group_id = str(maven.get("group_id", "")).strip()
    artifact_id = str(maven.get("artifact_id", "")).strip()
    android_package = str(art.get("android_package", "")).strip()
    if not group_id or not artifact_id:
        raise _fail(
            "发布计划里的 AAR 产物缺 maven.group_id / maven.artifact_id —— "
            "坐标没有真源"
        )
    if not android_package:
        raise _fail(
            "发布计划里的 AAR 产物缺 android_package —— "
            "AGP 消费 AAR 时靠 AndroidManifest 的 package 取 namespace"
        )
    return group_id, artifact_id, android_package


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(
        description="组装 Android 端上 Core 的发布件（AAR + Maven 布局包）"
    )
    ap.add_argument("--core-jar", required=True, help="core/kotlin 编译出的 jar")
    ap.add_argument("--spi-jar", required=True, help="adapters/adapter-api 编译出的 jar")
    ap.add_argument("--metadata", required=True, help="ro-publish-metadata.properties")
    ap.add_argument("--out-dir", required=True, help="产物输出目录")
    ap.add_argument(
        "--plan",
        required=True,
        help="release-targets.json（Maven 坐标与 Android 包名的唯一真源）",
    )
    ap.add_argument(
        "--expect-version",
        default="",
        help="期望的版本号；与元数据里的不一致就失败（发布版本真源的机械核对）",
    )
    args = ap.parse_args(argv)

    try:
        meta = read_metadata(args.metadata)
        version = meta["version"]
        stdlib_version = meta["kotlinStdlibVersion"]

        if args.expect_version and args.expect_version != version:
            raise _fail(
                f"元数据里的版本是 {version!r}，但期望 {args.expect_version!r} —— "
                "发布件版本必须与发布版本真源一致"
            )

        group_id, artifact_id, android_package = read_plan_coordinate(args.plan)

        classes_bytes, stats = build_classes_jar(args.core_jar, args.spi_jar)
        aar_bytes = build_aar(classes_bytes, android_package)
        pom_bytes = build_pom(version, stdlib_version, group_id, artifact_id)
        maven_bytes = build_maven_zip(aar_bytes, pom_bytes, version, group_id, artifact_id)

        aar_stats = verify_aar(aar_bytes)
        verify_pom(pom_bytes, version, stdlib_version, group_id, artifact_id)
        verify_maven_zip(maven_bytes, version, group_id, artifact_id)

        os.makedirs(args.out_dir, exist_ok=True)
        aar_path = os.path.join(args.out_dir, "ro-core-android.aar")
        maven_path = os.path.join(args.out_dir, "ro-core-android-maven.zip")
        with open(aar_path, "wb") as fh:
            fh.write(aar_bytes)
        with open(maven_path, "wb") as fh:
            fh.write(maven_bytes)
    except BuildError as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1

    print(f"[PASS] AAR 组装完成：{aar_path}")
    print(f"[PASS] Maven 布局包组装完成：{maven_path}")
    print(f"       · 坐标 {group_id}:{artifact_id}:{version}（kotlin-stdlib {stdlib_version}）")
    print(
        "       · class：Core {core_classes} + SPI {spi_classes} → 合成 {merged_classes}"
        "（排除测试工具 {excluded_classes}）".format(**stats)
    )
    print(f"       · AAR 条目 {aar_stats['aar_entries']} 个 / classes.jar {aar_stats['classes']} 个 class")
    print(f"       · sha256(aar)  = {sha256(aar_bytes)}")
    print(f"       · sha256(maven)= {sha256(maven_bytes)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
