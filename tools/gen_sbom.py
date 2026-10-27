#!/usr/bin/env python3
# =============================================================================
# SBOM 生成器 —— 把 `Cargo.lock` 变成 **CycloneDX 1.5** 机器可读清单。
#
# 为什么自己写而不引第三方工具
# --------------------------
# 本仓的硬约束是「零第三方依赖」「离线可构建」（见 `core/swift/Package.swift`
# 的说明与 ADR-011）。`cargo-cyclonedx` / `cargo-sbom` 都是需要联网安装的
# 外部二进制，且它们对「路径依赖」「跨仓 pin 的 crate」这类结构的支持各不相同
# —— 而**跨仓 pin 的 crate 恰恰是本项目 SBOM 里最要紧的一条**（ADR-010 第 ⑧ 条
# 义务 ②）。所以这里自己写，且**只有这一份实现**。
#
# 关键性质
# --------
#   · **确定性**：同一份 `Cargo.lock` + 同一批来源，生成的字节**逐字节相同**。
#     时间戳固定（SBOM 是**状态快照**不是**事件**），serialNumber 由内容哈希派生。
#     没有这一条，「重生成后与入库版本一致」这条守卫就是废话。
#   · **许可证来自 crate 自己的 manifest**（vendored 副本或 registry 缓存里的
#     `.crate` 包），**不是手工维护的对照表** —— 手工表就是第二份真源。
#   · **跨仓 pin 显式入册**：被 pin 的 crate 带 `ro:pinned_commit` 属性，
#     版本、许可证、commit 三者同时出现在 SBOM 里。
#
# 用法
# ----
#   python tools/gen_sbom.py --lock Cargo.lock --workspace-root . --out sbom/cyclonedx.json
#   python tools/gen_sbom.py ... --check        # 只比对，不写文件
#
# 退出码：0 = 通过 / 一致；1 = 不一致或出错。
# =============================================================================
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import tarfile
import tomllib
import uuid

# Windows 控制台默认走本地代码页（GBK），中文输出会抛 UnicodeEncodeError ——
# **守卫脚本崩掉等于守卫不存在**，所以这里强制 UTF-8。
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):  # pragma: no cover
        pass


# SBOM 的「生成时刻」是**固定值**，不是真实时间。
# 理由：SBOM 描述的是「此刻的依赖树」这一**状态**，变化由内容体现，
# 不由时钟体现。任何随时间漂移的字段都会让「逐字节一致」这条守卫失效。
FIXED_TIMESTAMP = "2026-01-01T00:00:00Z"

# serialNumber 的 UUID 命名空间（CycloneDX 要求 urn:uuid: 前缀的确定性 UUID）。
# 用固定命名空间 + 内容哈希 → 同一份依赖树永远得到同一个 serialNumber。
UUID_NAMESPACE = uuid.UUID("6ba7b810-9dad-11d1-80b4-00c04fd430c8")

# 单个 SPDX 许可标识的形状。命中即用 `license.id`，否则用 `expression`。
# `LicenseRef-Proprietary` 这类 SPDX 自定义引用**不是** SPDX id → 走 `name`。
SPDX_ID_RE = re.compile(r"^[A-Za-z0-9.+-]+$")

# crates.io 的下载页。SBOM 里的 `externalReferences` 指向它，审计时能直接点开。
CRATES_IO_URL = "https://crates.io/crates/{name}/{version}"


class SbomError(RuntimeError):
    """生成过程中的硬错误。信息必须能直接指到「哪个文件、哪个字段」。"""


# -----------------------------------------------------------------------------
# 读取来源
# -----------------------------------------------------------------------------
def read_lock(path: str) -> dict:
    try:
        with open(path, "rb") as fh:
            data = tomllib.load(fh)
    except OSError as exc:
        raise SbomError(f"读不到锁文件 {path}: {exc}") from exc
    except tomllib.TOMLDecodeError as exc:
        raise SbomError(f"锁文件 {path} 不是合法 TOML: {exc}") from exc
    if "package" not in data:
        raise SbomError(f"锁文件 {path} 里没有 [[package]] 条目")
    return data


def read_manifest(path: str) -> dict:
    try:
        with open(path, "rb") as fh:
            return tomllib.load(fh)
    except OSError as exc:
        raise SbomError(f"读不到清单 {path}: {exc}") from exc
    except tomllib.TOMLDecodeError as exc:
        raise SbomError(f"清单 {path} 不是合法 TOML: {exc}") from exc


def workspace_member_manifests(workspace_root: str) -> dict[str, str]:
    """从工作区根清单的 `[workspace] members` 里解析出「crate 名 → 清单路径」。

    只认 `crates/<name>` 这种**直接成员**；glob 形式的成员（`crates/*`）按目录展开。
    """
    root_manifest = os.path.join(workspace_root, "Cargo.toml")
    if not os.path.isfile(root_manifest):
        raise SbomError(f"工作区根清单不存在: {root_manifest}")
    data = read_manifest(root_manifest)
    members = data.get("workspace", {}).get("members", [])
    out: dict[str, str] = {}
    for member in members:
        if "*" in member:
            base = os.path.join(workspace_root, os.path.dirname(member))
            if not os.path.isdir(base):
                continue
            for entry in sorted(os.listdir(base)):
                cand = os.path.join(base, entry, "Cargo.toml")
                if os.path.isfile(cand):
                    pkg = read_manifest(cand).get("package", {})
                    if "name" in pkg:
                        out[pkg["name"]] = cand
        else:
            cand = os.path.join(workspace_root, member, "Cargo.toml")
            if os.path.isfile(cand):
                pkg = read_manifest(cand).get("package", {})
                if "name" in pkg:
                    out[pkg["name"]] = cand
    return out


def parse_manifest_license(manifest: dict) -> str:
    """取清单里的许可证字段。

    workspace 继承的写法（`license.workspace = true`）要回到工作区根清单解析。
    """
    pkg = manifest.get("package", {})
    lic = pkg.get("license")
    if isinstance(lic, dict):
        # `license = { workspace = true }`
        if lic.get("workspace") is True:
            return ""  # 由调用方回退到工作区级许可
        return ""
    if isinstance(lic, str):
        return lic
    return ""


def parse_manifest_license_file(manifest: dict) -> str:
    """取清单里的 `license-file` 字段（没有 `license` 字段的 crate 会用它）。

    这类 crate 拿不到 SPDX 标识，只能记 NOASSERTION + 指向许可证文件本身，
    让审计的人能自己去看那个文件 —— **不能替它编一个许可证**。
    """
    value = manifest.get("package", {}).get("license-file")
    return value if isinstance(value, str) else ""


def resolve_workspace_license(workspace_root: str) -> str:
    root = read_manifest(os.path.join(workspace_root, "Cargo.toml"))
    lic = root.get("workspace", {}).get("package", {}).get("license", "")
    return lic if isinstance(lic, str) else ""


def vendor_manifest_path(vendor_dir: str, name: str, version: str) -> str | None:
    cand = os.path.join(vendor_dir, f"{name}-{version}", "Cargo.toml")
    return cand if os.path.isfile(cand) else None


def index_registry_cache(cache_root: str) -> dict[str, list[str]]:
    """索引 cargo registry 缓存：`name-version.crate` → 候选文件路径列表。

    本地可能有多套 registry（官方 + 镜像），同一个 crate 可能有多份副本。
    候选列表保留全部，由调用方用 Cargo.lock 的 checksum 挑出**逐字节一致**的那份。
    """
    index: dict[str, list[str]] = {}
    if not os.path.isdir(cache_root):
        return index
    for reg in sorted(os.listdir(cache_root)):
        reg_dir = os.path.join(cache_root, reg)
        if not os.path.isdir(reg_dir):
            continue
        for fname in os.listdir(reg_dir):
            if fname.endswith(".crate"):
                index.setdefault(fname[: -len(".crate")], []).append(
                    os.path.join(reg_dir, fname)
                )
    return index


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def license_from_crate_tarball(path: str) -> str:
    """从 `.crate` 包（gzip tar）里取出 Cargo.toml 的 license 字段。"""
    try:
        with tarfile.open(path, "r:gz") as tar:
            for member in tar.getmembers():
                # 包内路径形如 `<name>-<version>/Cargo.toml`
                if member.name.count("/") == 1 and member.name.endswith("/Cargo.toml"):
                    fh = tar.extractfile(member)
                    if fh is None:
                        return ""
                    manifest = tomllib.loads(fh.read().decode("utf-8", "replace"))
                    return parse_manifest_license(manifest)
    except (tarfile.TarError, OSError, tomllib.TOMLDecodeError):
        return ""
    return ""


def license_file_from_crate_tarball(path: str) -> str:
    """从 `.crate` 包里取出 Cargo.toml 的 license-file 字段。"""
    try:
        with tarfile.open(path, "r:gz") as tar:
            for member in tar.getmembers():
                if member.name.count("/") == 1 and member.name.endswith("/Cargo.toml"):
                    fh = tar.extractfile(member)
                    if fh is None:
                        return ""
                    manifest = tomllib.loads(fh.read().decode("utf-8", "replace"))
                    return parse_manifest_license_file(manifest)
    except (tarfile.TarError, OSError, tomllib.TOMLDecodeError):
        return ""
    return ""


# -----------------------------------------------------------------------------
# 许可证 → CycloneDX
# -----------------------------------------------------------------------------
def license_block(license_str: str) -> tuple[list[dict], str]:
    """把 SPDX 许可证字符串转成 CycloneDX 的 `licenses` 数组。

    返回 `(blocks, normalized_from)`。`normalized_from` 非空表示**做了归一化**，
    调用方必须把原始值记进属性里 —— 归一化不能悄悄吃掉事实。
    """
    raw = (license_str or "").strip()
    text = raw
    if not text:
        return [{"license": {"name": "NOASSERTION"}}], ""
    if text.upper() == "NOASSERTION":
        return [{"license": {"name": "NOASSERTION"}}], ""
    # 老式双许可写法（`MIT/Apache-2.0`）不是合法 SPDX 表达式。
    # 归一化成 `MIT OR Apache-2.0`，并保留原文供审计核对。
    if "/" in text and " OR " not in text and " AND " not in text and " WITH " not in text:
        text = text.replace("/", " OR ")
    if SPDX_ID_RE.match(text) and " " not in text:
        # 单个标识：Apache-2.0 / MIT / BSD-3-Clause
        # `LicenseRef-Proprietary` 是 SPDX 自定义引用，**不是** SPDX id，
        # 用 name 承载（`id` 会被严格校验器拒）。
        if text.startswith("LicenseRef-"):
            return [{"license": {"name": text}}], raw
        return [{"license": {"id": text}}], (raw if raw != text else "")
    # 复合表达式：MIT OR Apache-2.0 / Apache-2.0 WITH LLVM-exception
    return [{"expression": text}], (raw if raw != text else "")


# -----------------------------------------------------------------------------
# 构建 SBOM
# -----------------------------------------------------------------------------
def resolve_dep_ref(entry: str, by_name: dict[str, list[tuple[str, str]]]) -> tuple[str, str]:
    """Cargo.lock 的 `dependencies` 条目有两种形态：

        "serde"            —— 该名字在锁文件里只有一个版本
        "getrandom 0.3.4"  —— 同名多版本，必须带版本消歧

    这里把它解析成 (name, version)。
    """
    parts = entry.split(" ", 1)
    name = parts[0]
    if len(parts) == 2:
        return name, parts[1]
    candidates = by_name.get(name, [])
    if len(candidates) == 1:
        return name, candidates[0][0]
    if not candidates:
        raise SbomError(f"锁文件里的依赖 {entry!r} 找不到对应的 package")
    raise SbomError(f"锁文件里的依赖 {entry!r} 名字有歧义，需要带版本: {candidates}")


def build_sbom(args: argparse.Namespace) -> dict:
    lock = read_lock(args.lock)
    packages = lock["package"]

    # 名字 → [(version, ...)]，用于依赖消歧。
    by_name: dict[str, list[tuple[str, str]]] = {}
    for pkg in packages:
        by_name.setdefault(pkg["name"], []).append((pkg["version"], pkg["name"]))
    for versions in by_name.values():
        versions.sort()

    # 本地 crate（工作区成员 + 显式指定的跨仓 crate）→ 清单路径。
    local_manifests: dict[str, str] = workspace_member_manifests(args.workspace_root)
    pinned_root = os.path.abspath(args.pinned_root) if args.pinned_root else os.getcwd()
    for spec in args.pinned_manifest or []:
        if "=" not in spec:
            raise SbomError(f"--pinned-manifest 需要 name=path 形态，收到 {spec!r}")
        name, rel = spec.split("=", 1)
        # 路径按 pinned_root 解析（不是 cwd）—— 跨仓引用时这两者不是同一个目录。
        path = os.path.abspath(os.path.join(pinned_root, rel))
        # 既接受**清单文件**，也接受**crate 目录**。
        # 接受目录是必须的：跨仓引用的写法天然是 `../ro/crates/ro-plan-format`，
        # 而把目录当成清单文件用会让许可证静默退化成 NOASSERTION
        # —— 这条 bug 就是被闭源仓的供应链守卫当场抓出来的。
        if os.path.isdir(path):
            path = os.path.join(path, "Cargo.toml")
        local_manifests[name] = path

    workspace_license = resolve_workspace_license(args.workspace_root)
    cache_index = index_registry_cache(args.registry_cache)

    components: list[dict] = []
    bom_refs: dict[tuple[str, str], str] = {}

    for pkg in sorted(packages, key=lambda p: (p["name"], p["version"])):
        name = pkg["name"]
        version = pkg["version"]
        ref = f"pkg:cargo/{name}@{version}"
        bom_refs[(name, version)] = ref

        comp: dict = {
            "bom-ref": ref,
            "type": "library",
            "name": name,
            "version": version,
            "purl": ref,
        }
        props: list[dict] = []

        if "source" in pkg:
            # ── registry 来源 ──────────────────────────────────────────────
            checksum = pkg.get("checksum", "")
            if checksum:
                comp["hashes"] = [{"alg": "SHA-256", "content": checksum}]
            comp["externalReferences"] = [
                {"type": "distribution", "url": CRATES_IO_URL.format(name=name, version=version)},
                {"type": "vcs", "url": f"https://crates.io/crates/{name}"},
            ]
            props.append({"name": "ro:source", "value": "crates.io"})

            license_str = ""
            license_file = ""
            vendor_hit = (
                vendor_manifest_path(args.vendor_dir, name, version)
                if args.vendor_dir
                else None
            )
            if vendor_hit:
                vendor_manifest = read_manifest(vendor_hit)
                license_str = parse_manifest_license(vendor_manifest)
                license_file = parse_manifest_license_file(vendor_manifest)
                props.append({"name": "ro:license_source", "value": f"vendor:{name}-{version}/Cargo.toml"})
            else:
                # 没有 vendor 目录 → 回退到 registry 缓存里的 .crate 包。
                # 必须用 Cargo.lock 的 checksum 挑出逐字节一致的那份副本。
                for cand in cache_index.get(f"{name}-{version}", []):
                    if checksum and sha256_file(cand) != checksum:
                        continue
                    license_str = license_from_crate_tarball(cand)
                    license_file = license_file_from_crate_tarball(cand)
                    if license_str:
                        props.append({"name": "ro:license_source", "value": f"registry-cache:{os.path.basename(cand)}"})
                        break
                if not license_str:
                    props.append({"name": "ro:license_source", "value": "unresolved"})
            if license_file:
                # `license-file` 型 crate：没有 SPDX 标识，SBOM 记 NOASSERTION
                # 并指向那个文件 —— **不能替它编一个许可证**。
                props.append({"name": "ro:license_file", "value": license_file})
        else:
            # ── 本地来源（工作区成员 或 跨仓 pin 的 crate）─────────────────
            manifest_path = local_manifests.get(name)
            license_str = ""
            license_file = ""
            if manifest_path and os.path.isfile(manifest_path):
                manifest = read_manifest(manifest_path)
                license_str = parse_manifest_license(manifest)
                license_file = parse_manifest_license_file(manifest)
                if not license_str:
                    license_str = workspace_license
                props.append({"name": "ro:source", "value": os.path.relpath(manifest_path, args.workspace_root).replace(os.sep, "/")})
                repo = manifest.get("package", {}).get("repository")
                if isinstance(repo, str) and repo:
                    comp.setdefault("externalReferences", []).append({"type": "vcs", "url": repo})
            else:
                props.append({"name": "ro:source", "value": "unknown"})

            if name in (args.pinned_repo_crates or []):
                props.append({"name": "ro:pinned_repo", "value": args.pinned_repo or ""})
                if args.pinned_commit:
                    props.append({"name": "ro:pinned_commit", "value": args.pinned_commit})
                if args.pinned_url:
                    comp.setdefault("externalReferences", []).append({"type": "vcs", "url": args.pinned_url})
                props.append({"name": "ro:pin_kind", "value": "git-rev"})

        blocks, normalized_from = license_block(license_str)
        comp["licenses"] = blocks
        if normalized_from:
            props.append({"name": "ro:license_raw", "value": normalized_from})
        if props:
            comp["properties"] = props
        components.append(comp)

    # ── 依赖图 ────────────────────────────────────────────────────────────
    dependencies = []
    for pkg in sorted(packages, key=lambda p: (p["name"], p["version"])):
        ref = bom_refs[(pkg["name"], pkg["version"])]
        deps = sorted(
            bom_refs[resolve_dep_ref(entry, by_name)] for entry in pkg.get("dependencies", [])
        )
        dependencies.append({"ref": ref, "dependsOn": deps})

    metadata_props = [
        {"name": "ro:lockfile", "value": os.path.basename(args.lock)},
        {"name": "ro:lockfile_packages", "value": str(len(packages))},
        {"name": "ro:third_party_packages", "value": str(sum(1 for p in packages if "source" in p))},
    ]
    if args.pinned_repo:
        metadata_props.append({"name": "ro:pinned_repo", "value": args.pinned_repo})
    if args.pinned_commit:
        metadata_props.append({"name": "ro:pinned_commit", "value": args.pinned_commit})

    subject: dict = {
        "type": args.subject_type,
        "bom-ref": f"pkg:generic/{args.subject_name}@{args.subject_version}",
        "name": args.subject_name,
        "version": args.subject_version,
        "licenses": license_block(args.subject_license)[0],
    }

    doc: dict = {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "version": 1,
        "metadata": {
            "timestamp": FIXED_TIMESTAMP,
            "tools": {
                "components": [
                    {
                        "type": "application",
                        "name": "ro/tools/gen_sbom.py",
                        "version": args.tool_version,
                    }
                ]
            },
            "component": subject,
            "properties": metadata_props,
        },
        "components": components,
        "dependencies": dependencies,
    }

    # serialNumber 由**内容**派生（不含 timestamp 自身，否则会自指）。
    fingerprint = hashlib.sha256(
        json.dumps(
            {"components": components, "dependencies": dependencies, "subject": subject},
            sort_keys=True,
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()
    doc["serialNumber"] = f"urn:uuid:{uuid.uuid5(UUID_NAMESPACE, fingerprint)}"
    return doc


def render(doc: dict) -> str:
    return json.dumps(doc, ensure_ascii=False, indent=2, sort_keys=False) + "\n"


def describe_difference(old: dict, new: dict) -> list[str]:
    """结构化差异说明 —— 让人一眼看出「SBOM 漂到哪了」。"""
    notes: list[str] = []
    old_comp = {c["bom-ref"]: c for c in old.get("components", [])}
    new_comp = {c["bom-ref"]: c for c in new.get("components", [])}
    for ref in sorted(set(old_comp) - set(new_comp)):
        notes.append(f"少了组件: {ref}")
    for ref in sorted(set(new_comp) - set(old_comp)):
        notes.append(f"多了组件: {ref}")
    for ref in sorted(set(old_comp) & set(new_comp)):
        if old_comp[ref] != new_comp[ref]:
            for key in sorted(set(old_comp[ref]) | set(new_comp[ref])):
                if old_comp[ref].get(key) != new_comp[ref].get(key):
                    notes.append(f"组件 {ref} 的 {key} 变了")
    old_meta = old.get("metadata", {})
    new_meta = new.get("metadata", {})
    if old_meta.get("properties") != new_meta.get("properties"):
        notes.append("metadata.properties 变了")
    if old.get("serialNumber") != new.get("serialNumber"):
        notes.append("serialNumber 变了（内容指纹不同）")
    return notes


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="生成 / 校验 CycloneDX 1.5 SBOM")
    parser.add_argument("--lock", required=True, help="Cargo.lock 路径")
    parser.add_argument("--workspace-root", required=True, help="工作区根目录")
    parser.add_argument("--out", required=True, help="输出的 SBOM 文件路径")
    parser.add_argument("--vendor-dir", default="", help="cargo vendor 目录（许可证首选来源）")
    parser.add_argument(
        "--registry-cache",
        default=os.path.join(os.path.expanduser("~"), ".cargo", "registry", "cache"),
        help="cargo registry 缓存目录（许可证回退来源）",
    )
    parser.add_argument("--subject-name", required=True, help="SBOM 主体名称")
    parser.add_argument("--subject-version", required=True, help="SBOM 主体版本")
    parser.add_argument("--subject-license", default="", help="SBOM 主体许可证")
    parser.add_argument("--subject-type", default="application", help="CycloneDX component type")
    parser.add_argument("--tool-version", default="1", help="生成器版本号")
    parser.add_argument(
        "--pinned-manifest",
        action="append",
        help="跨仓 crate：name=清单路径（可重复）。路径按 --pinned-root 解析",
    )
    parser.add_argument(
        "--pinned-root",
        default="",
        help=(
            "跨仓 crate 路径的基准目录（默认：当前目录）。"
            "**必须显式指定**，否则同一个 `path` 字段会按 cwd 解析 —— "
            "闭源仓的 cwd 与公开仓的根不是同一个目录，"
            "解析错了会让许可证静默退化成 NOASSERTION。"
        ),
    )
    parser.add_argument("--pinned-repo", default="", help="被 pin 的公开仓名")
    parser.add_argument("--pinned-commit", default="", help="被 pin 的 commit")
    parser.add_argument("--pinned-url", default="", help="被 pin 的仓库 URL")
    parser.add_argument(
        "--pinned-repo-crates",
        action="append",
        help="属于被 pin 仓的 crate 名（可重复）",
    )
    parser.add_argument("--check", action="store_true", help="只比对，不写文件")
    args = parser.parse_args(argv)

    try:
        doc = build_sbom(args)
    except SbomError as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1

    rendered = render(doc)

    if args.check:
        if not os.path.isfile(args.out):
            print(f"[FAIL] SBOM 文件不存在: {args.out}", file=sys.stderr)
            return 1
        with open(args.out, "r", encoding="utf-8") as fh:
            existing = fh.read()
        if existing == rendered:
            print(f"[PASS] SBOM 与 {args.lock} 一致（逐字节相同）")
            return 0
        print(f"[FAIL] SBOM 与 {args.lock} 不一致 —— {args.out} 已漂移", file=sys.stderr)
        try:
            notes = describe_difference(json.loads(existing), doc)
        except json.JSONDecodeError:
            notes = ["已入库的 SBOM 不是合法 JSON"]
        for note in notes[:40]:
            print(f"       - {note}", file=sys.stderr)
        print(f"       重新生成：python {sys.argv[0]} --help", file=sys.stderr)
        return 1

    os.makedirs(os.path.dirname(os.path.abspath(args.out)) or ".", exist_ok=True)
    with open(args.out, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(rendered)
    props = {p["name"]: p["value"] for p in doc["metadata"]["properties"]}
    print(f"[PASS] 已生成 {args.out}：{len(doc['components'])} 个组件，serialNumber={doc['serialNumber']}")
    print(f"       第三方 crate {props.get('ro:third_party_packages', '?')} 个，"
          f"本地 crate {len(doc['components']) - int(props.get('ro:third_party_packages', '0'))} 个")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
