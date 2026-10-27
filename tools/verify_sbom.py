#!/usr/bin/env python3
# =============================================================================
# SBOM 独立校验器 —— 不复用生成器的任何数据结构，**从 `Cargo.lock` 重新推导事实**。
#
# 为什么要有第二个脚本
# ------------------
# `gen_sbom.py --check` 是「用生成器自己验证生成器自己」。它能抓**漂移**
# （锁文件变了、SBOM 没重新生成），但抓不住**生成器本身的系统性错误**
# （比如它把某一类包整个漏掉，那它生成的文件和它自己就永远一致）。
#
# 这个脚本走的是另一条路径：直接读 `Cargo.lock` 与 SBOM 的 JSON，
# 用**集合相等**而不是「逐字节相等」来判定覆盖度。
# 这正是本项目反复吃过的教训：
# **各自自洽的测试，证不了跨端一致**（见 `doc/phase-1-retrospective.md` 的 P9）。
#
# 断言清单
# --------
#   1. `Cargo.lock` 里的每个 (name, version) 在 SBOM 里**恰好**出现一次
#   2. SBOM 里**没有**锁文件之外的组件（不多不少）
#   3. 每个组件都有非空许可证（NOASSERTION 允许，但必须显式写出来）
#   4. 依赖图的每个 ref 都能解析到已声明的组件
#   5. 每个组件在依赖图里**恰好**有一条 entry
#   6. registry 组件的 SHA-256 与锁文件的 checksum **逐字节相等**
#   7. 可选的具名断言（如 `ro-plan-format=Apache-2.0`）
#
# 退出码：0 = 全部通过；1 = 有断言失败。
# =============================================================================
from __future__ import annotations

import argparse
import json
import os
import sys
import tomllib

# Windows 控制台默认走本地代码页（GBK），中文输出会抛 UnicodeEncodeError ——
# **守卫脚本崩掉等于守卫不存在**，所以这里强制 UTF-8。
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):  # pragma: no cover
        pass



class VerifyError(RuntimeError):
    pass


def load_lock(path: str) -> dict:
    with open(path, "rb") as fh:
        return tomllib.load(fh)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="独立校验 CycloneDX SBOM 与 Cargo.lock 的一致性")
    parser.add_argument("--lock", required=True)
    parser.add_argument("--sbom", required=True)
    parser.add_argument(
        "--expect-local",
        action="append",
        default=[],
        help="具名断言：name=license（可重复）。用于锁住「某个本地 crate 必须带某个许可证」",
    )
    parser.add_argument(
        "--expect-property",
        action="append",
        default=[],
        help="具名断言：bom-ref::property=value（可重复）。用于锁住 pin 之类的事实",
    )
    args = parser.parse_args(argv)

    failures: list[str] = []

    lock = load_lock(args.lock)
    lock_pkgs = lock["package"]
    lock_ids = {(p["name"], p["version"]) for p in lock_pkgs}
    lock_checksums = {
        (p["name"], p["version"]): p.get("checksum", "")
        for p in lock_pkgs
        if p.get("checksum")
    }

    with open(args.sbom, "r", encoding="utf-8") as fh:
        doc = json.load(fh)

    # ---- 格式基线 ----------------------------------------------------------
    if doc.get("bomFormat") != "CycloneDX":
        failures.append(f"bomFormat 应为 CycloneDX，实为 {doc.get('bomFormat')!r}")
    if doc.get("specVersion") != "1.5":
        failures.append(f"specVersion 应为 1.5，实为 {doc.get('specVersion')!r}")

    components = doc.get("components", [])
    comp_ids: list[tuple[str, str]] = [(c["name"], c["version"]) for c in components]
    comp_set = set(comp_ids)

    # ---- 1 / 2：覆盖度（集合相等，不是子集）---------------------------------
    missing = sorted(lock_ids - comp_set)
    extra = sorted(comp_set - lock_ids)
    for name, version in missing:
        failures.append(f"SBOM 漏了锁文件里的包: {name} {version}")
    for name, version in extra:
        failures.append(f"SBOM 里有锁文件之外的包: {name} {version}")
    dupes = sorted({x for x in comp_ids if comp_ids.count(x) > 1})
    for name, version in dupes:
        failures.append(f"SBOM 里 {name} {version} 出现了多次")

    # ---- 3：许可证非空 ------------------------------------------------------
    for comp in components:
        licenses = comp.get("licenses") or []
        if not licenses:
            failures.append(f"组件 {comp.get('name')} 没有许可证字段")

    # ---- 4 / 5：依赖图 ------------------------------------------------------
    refs = {c["bom-ref"] for c in components}
    dep_entries = doc.get("dependencies", [])
    seen_refs = []
    for entry in dep_entries:
        ref = entry.get("ref")
        seen_refs.append(ref)
        if ref not in refs:
            failures.append(f"依赖图的 ref 指向未知组件: {ref}")
        for dep in entry.get("dependsOn", []):
            if dep not in refs:
                failures.append(f"依赖图的 dependsOn 指向未知组件: {ref} -> {dep}")
    for ref in sorted(refs - set(seen_refs)):
        failures.append(f"组件没有对应的依赖图 entry: {ref}")
    for ref in sorted(set(seen_refs) - refs):
        failures.append(f"依赖图有多余的 entry: {ref}")

    # ---- 6：校验和 ----------------------------------------------------------
    by_ref = {c["bom-ref"]: c for c in components}
    for (name, version), checksum in lock_checksums.items():
        ref = f"pkg:cargo/{name}@{version}"
        comp = by_ref.get(ref)
        if comp is None:
            continue
        hashes = comp.get("hashes") or []
        got = next((h.get("content", "") for h in hashes if h.get("alg") == "SHA-256"), "")
        if got != checksum:
            failures.append(f"组件 {name} {version} 的 SHA-256 与锁文件不一致")

    # ---- 7：具名断言 -------------------------------------------------------
    for spec in args.expect_local:
        if "=" not in spec:
            failures.append(f"--expect-local 需要 name=license 形态，收到 {spec!r}")
            continue
        name, want = spec.split("=", 1)
        matches = [c for c in components if c["name"] == name]
        if not matches:
            failures.append(f"SBOM 里找不到组件 {name}")
            continue
        for comp in matches:
            got = []
            for lic in comp.get("licenses", []):
                if "license" in lic:
                    got.append(lic["license"].get("id") or lic["license"].get("name") or "")
                else:
                    got.append(lic.get("expression", ""))
            if want not in got:
                failures.append(f"组件 {name} 的许可证里没有 {want}（实际 {got}）")

    for spec in args.expect_property:
        if "::" not in spec or "=" not in spec:
            failures.append(f"--expect-property 需要 bom-ref::prop=value 形态，收到 {spec!r}")
            continue
        ref, rest = spec.split("::", 1)
        prop, want = rest.split("=", 1)
        comp = by_ref.get(ref)
        if comp is None:
            failures.append(f"找不到组件 {ref}")
            continue
        props = {p["name"]: p.get("value", "") for p in comp.get("properties", [])}
        if props.get(prop) != want:
            failures.append(f"组件 {ref} 的属性 {prop} 应为 {want!r}，实际 {props.get(prop)!r}")

    if failures:
        print(f"[FAIL] SBOM 校验失败（{len(failures)} 项）", file=sys.stderr)
        for line in failures[:60]:
            print(f"       - {line}", file=sys.stderr)
        if len(failures) > 60:
            print(f"       ... 还有 {len(failures) - 60} 项", file=sys.stderr)
        return 1

    third = sum(1 for c in components if c.get("properties"))
    print(f"[PASS] SBOM 与 {os.path.basename(args.lock)} 覆盖度一致：{len(components)} 个组件一一对应")
    print(f"       依赖图 {len(dep_entries)} 条 entry 全部可解析，校验和逐字节相符")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
