#!/usr/bin/env python3
"""Android 发布件核对器的**变异自检**：证明那些断言真的会红。

为什么必须做
------------
`tools/check_android_artifacts.py` 有 20 多条断言。断言写完了**不等于**它会红 ——
一个永远返回 0 的检查器也会全绿，而报告看上去还是绿的。
唯一能证明「它真的会红」的办法是**亲手把产物弄坏**，然后看它报红。

判据（三条同时成立才算数）
--------------------------
1. 注入缺陷后核对器必须**失败**（退出码非 0）；
2. 报红时必须**点名正确的理由**（否则「因为别的原因红」不算数）；
3. **只红一条** —— 红两三条说明这条判据不可用（一条缺陷红一片 = 判据分不清）。

⚠️ **第 3 条是本仓反复吃亏的地方**：一条缺陷红两三条检查 → 判据不可用。
   所以每条变异都必须**恰好**让一条断言失败。

用法：python tools/selftest_android_artifacts.py [仓库根] [产物目录]
退出码：0 = 全部符合预期；1 = 有不符合。
"""

from __future__ import annotations

import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AAR_NAME = "ro-core-android.aar"
MAVEN_NAME = "ro-core-android-maven.zip"

# 变异 → 期望被点名的理由（必须是失败信息里出现的**片段**）
MUTATIONS: list[tuple[str, str, str]] = [
    ("M1", "AAR 里混进冻结向量的 runner", "不含冻结向量的 runner"),
    ("M2", "AAR 里塞进 kotlin-stdlib", "不含 kotlin-stdlib"),
    ("M3", "AAR 里删掉适配器 SPI", "含适配器 SPI"),
    ("M4", "AndroidManifest 的 package 被改掉", "AndroidManifest 的 package"),
    ("M5", "aar-metadata 给消费者设了 AGP 下限", "不给消费者设 SDK / AGP 下限"),
    ("M6", "POM 的 kotlin-stdlib 版本被写死成别的", "kotlin-stdlib 版本"),
    ("M7", "Maven 布局包的路径不是标准结构", "Maven 布局包的路径"),
    ("M8", "发布计划里删掉了 Android 产物的登记", "发布计划里声明了产物"),
    ("M9", "端上 Core 的版本与发布版本真源漂了", "端上 Core 的版本"),
    ("M10", "AAR 多了不该有的条目", "恰好是那 4 个"),
    ("M11", "适配器 SPI 在 classpath 上出现了两份", "只有一份定义"),
    ("M12", "发布计划里没有 android 渠道的产物", "没有 android 渠道的产物"),
    ("M13", "消费探针把 kotlin-stdlib 版本写死了", "不是写死的"),
    ("M14", "AAR 里混进一个清单外的包", "没有清单外的包"),
    ("M15", "AAR 里少了 com/ro/json（运行时真依赖）", "含 com/ro/json"),
]


def read_bytes(path: str) -> bytes:
    with open(path, "rb") as fh:
        return fh.read()


def write_bytes(path: str, data: bytes) -> None:
    with open(path, "wb") as fh:
        fh.write(data)


def rewrite_zip(data: bytes, changes: dict[str, bytes | None]) -> bytes:
    """重写一个 zip：把 `changes` 里的条目替换掉（值为 None = 删除），其余原样保留。

    ⚠️ 保留**原顺序**与**原压缩方式** —— 否则「重写」本身就改变了字节，
    变异就变成了「换了个产物」而不是「注入了一个缺陷」。

    ⚠️ 读条目必须传 **ZipInfo**（`src.read(info)`）而不是传名字 ——
    名字在 zip 里**不保证唯一**（M11 就是要造一个重名条目），
    传名字时 `zipfile` 只会拿到**最后一个**同名条目 → 读出来的字节对不上。
    """
    buf = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data), "r") as src:
        entries = [(info, src.read(info)) for info in src.infolist()]
        with zipfile.ZipFile(buf, "w") as dst:
            for info, payload in entries:
                if info.filename in changes:
                    new_payload = changes[info.filename]
                    if new_payload is None:
                        continue
                    dst.writestr(info, new_payload)
                else:
                    dst.writestr(info, payload)
    return buf.getvalue()


def rewrite_zip_add(data: bytes, name: str, payload: bytes) -> bytes:
    """往 zip 里加一个条目（保留原有条目）。"""
    buf = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data), "r") as src:
        with zipfile.ZipFile(buf, "w") as dst:
            for info in src.infolist():
                dst.writestr(info, src.read(info.filename))
            dst.writestr(name, payload)
    return buf.getvalue()


def classes_of(aar: bytes) -> tuple[bytes, zipfile.ZipFile]:
    with zipfile.ZipFile(io.BytesIO(aar), "r") as zf:
        return zf.read("classes.jar"), zf


def build_temp_tree(repo: str, out_dir: str, tmp: str) -> str:
    """搭一个「仓 + 产物」的临时副本 —— 变异在副本上做，真仓不动。"""
    tree = os.path.join(tmp, "repo")
    os.makedirs(tree, exist_ok=True)
    for rel in ("Cargo.toml", "release-targets.json"):
        shutil.copy2(os.path.join(repo, rel), os.path.join(tree, rel))
    for rel in (
        os.path.join("core", "kotlin", "build", "ro-publish-metadata.properties"),
        os.path.join("core", "kotlin", "build", "libs"),
        os.path.join("adapters", "adapter-api", "build", "libs"),
        os.path.join("tools", "build_android_artifacts.py"),
        os.path.join("tools", "check_android_artifacts.py"),
        # 消费探针的构建脚本 —— M13 要在它上面注入「写死版本号」的缺陷。
        # 不复制它的话，副本里就没有这个文件 → 核对器会因「找不到探针」而红，
        # 那红的是**另一条**理由 → 「只红一条」这条判据就废了。
        os.path.join(
            "core", "bindings", "android-ci", "AarConsumeProbe", "app", "build.gradle.kts"
        ),
    ):
        src = os.path.join(repo, rel)
        dst = os.path.join(tree, rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        if os.path.isdir(src):
            shutil.copytree(src, dst, dirs_exist_ok=True)
        else:
            shutil.copy2(src, dst)
    shutil.copytree(out_dir, os.path.join(tmp, "out"), dirs_exist_ok=True)
    # ---- 故意放一个**旧版本**的 jar（见下面的说明）-------------------------
    #
    # 真实的 Gradle build 目录里就是这样：版本一提升，旧版本号的 jar 不会被
    # 清掉（`ro-core-0.1.0.jar` 与 `ro-core-0.1.1.jar` 并存）。
    # → 夹具必须**复现**它，否则这条路径从来没被测过；
    # → 而**基线必须保持绿**：绿 = 核对器没有被旧 jar 带偏
    #    （它挑的仍然是版本对的那个）。这是一条**负向用例**：
    #    它证明的是「不会误伤」。
    stale_dir = os.path.join(tree, "core", "kotlin", "build", "libs")
    if os.path.isdir(stale_dir):
        for name in sorted(os.listdir(stale_dir)):
            if name.startswith("ro-core-") and name.endswith(".jar"):
                shutil.copy2(
                    os.path.join(stale_dir, name),
                    os.path.join(stale_dir, "ro-core-0.0.9.jar"),
                )
                break
    return tree


def run_checker(tree: str, out: str) -> tuple[int, str, str]:
    """跑核对器，返回 (退出码, stdout, stderr)。

    ⚠️ stdout 与 stderr **必须分开** —— 汇总行（"核对失败：N 项"）走 stderr，
    逐条断言走 stdout。混在一起数的话，**每条变异都会多算一条**汇总，
    于是「只红一条」这条判据永远不成立。
    """
    proc = subprocess.run(
        [
            sys.executable,
            os.path.join(tree, "tools", "check_android_artifacts.py"),
            "--root", tree,
            "--out-dir", out,
        ],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    return proc.returncode, proc.stdout or "", proc.stderr or ""


def apply_mutation(mid: str, tree: str, out: str) -> None:
    """把缺陷注入到副本里（真仓不动）。"""
    aar_path = os.path.join(out, AAR_NAME)
    maven_path = os.path.join(out, MAVEN_NAME)
    aar = read_bytes(aar_path)

    if mid == "M1":
        # 往 classes.jar 里塞一个 golden class（模拟「测试工具混进产物」）
        classes, _ = classes_of(aar)
        buf = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(classes), "r") as src:
            with zipfile.ZipFile(buf, "w") as dst:
                for info in src.infolist():
                    dst.writestr(info, src.read(info.filename))
                dst.writestr("com/ro/golden/GoldenRunner.class", b"\xca\xfe\xba\xbe")
        write_bytes(aar_path, rewrite_zip(aar, {"classes.jar": buf.getvalue()}))

    elif mid == "M2":
        classes, _ = classes_of(aar)
        buf = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(classes), "r") as src:
            with zipfile.ZipFile(buf, "w") as dst:
                for info in src.infolist():
                    dst.writestr(info, src.read(info.filename))
                dst.writestr("kotlin/jvm/internal/Intrinsics.class", b"\xca\xfe\xba\xbe")
        write_bytes(aar_path, rewrite_zip(aar, {"classes.jar": buf.getvalue()}))

    elif mid == "M3":
        classes, _ = classes_of(aar)
        buf = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(classes), "r") as src:
            with zipfile.ZipFile(buf, "w") as dst:
                for info in src.infolist():
                    if info.filename.startswith("com/ro/adapter/"):
                        continue
                    dst.writestr(info, src.read(info.filename))
        write_bytes(aar_path, rewrite_zip(aar, {"classes.jar": buf.getvalue()}))

    elif mid == "M4":
        with zipfile.ZipFile(io.BytesIO(aar), "r") as zf:
            manifest = zf.read("AndroidManifest.xml").decode("utf-8")
        broken = manifest.replace('package="com.ro.core"', 'package="com.ro.wrong"')
        write_bytes(aar_path, rewrite_zip(aar, {"AndroidManifest.xml": broken.encode("utf-8")}))

    elif mid == "M5":
        meta = (
            "aarFormatVersion=1\n"
            "aarMetadataVersion=1.0\n"
            "minCompileSdk=34\n"
            "minAgpVersion=8.0.0\n"
        )
        write_bytes(
            aar_path,
            rewrite_zip(
                aar,
                {"META-INF/com/android/build/gradle/aar-metadata.properties": meta.encode("utf-8")},
            ),
        )

    elif mid == "M6":
        maven = read_bytes(maven_path)
        with zipfile.ZipFile(io.BytesIO(maven), "r") as zf:
            pom_name = [n for n in zf.namelist() if n.endswith(".pom")][0]
            pom = zf.read(pom_name).decode("utf-8")
        broken = pom.replace("<version>2.2.10</version>", "<version>1.9.0</version>")
        write_bytes(maven_path, rewrite_zip(maven, {pom_name: broken.encode("utf-8")}))

    elif mid == "M7":
        maven = read_bytes(maven_path)
        with zipfile.ZipFile(io.BytesIO(maven), "r") as zf:
            pom_name = [n for n in zf.namelist() if n.endswith(".pom")][0]
            aar_name = [n for n in zf.namelist() if n.endswith(".aar")][0]
            pom = zf.read(pom_name)
            inner = zf.read(aar_name)
        # ⚠️ 版本**从发布元数据里读**，不写死。
        #    写死的版本号必然漂：版本一提升，夹具的名字就与产物对不上 ——
        #    而看的人会以为那个版本号有用（M7 测的是**布局**，版本号纯属附带）。
        meta_path = os.path.join(
            tree, "core", "kotlin", "build", "ro-publish-metadata.properties"
        )
        ver = ""
        for line in read_bytes(meta_path).decode("utf-8").splitlines():
            if line.startswith("version="):
                ver = line.split("=", 1)[1].strip()
                break
        if not ver:
            raise ValueError("读不到发布版本（ro-publish-metadata.properties）")
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as dst:
            dst.writestr("wrong-layout/ro-core-android-%s.pom" % ver, pom)
            dst.writestr("wrong-layout/ro-core-android-%s.aar" % ver, inner)
        write_bytes(maven_path, buf.getvalue())

    elif mid == "M8":
        # 只删掉 **AAR 那一条**登记（另一个 android 产物还在）——
        # 这样红的是「产物没被登记」，而不是「整个 android 渠道没了」。
        plan_path = os.path.join(tree, "release-targets.json")
        with open(plan_path, "r", encoding="utf-8") as fh:
            plan = json.load(fh)
        plan["artifacts"] = [
            a for a in plan["artifacts"] if a.get("archive") != AAR_NAME
        ]
        with open(plan_path, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(plan, fh, ensure_ascii=False, indent=2)

    elif mid == "M9":
        meta_path = os.path.join(tree, "core", "kotlin", "build", "ro-publish-metadata.properties")
        text = read_bytes(meta_path).decode("utf-8")
        broken = re.sub(r"^version=.*$", "version=0.9.0", text, count=1, flags=re.M)
        write_bytes(meta_path, broken.encode("utf-8"))

    elif mid == "M10":
        write_bytes(aar_path, rewrite_zip_add(aar, "extra.txt", b"junk"))

    elif mid == "M11":
        classes, _ = classes_of(aar)
        buf = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(classes), "r") as src:
            entries = [(info, src.read(info)) for info in src.infolist()]
            with zipfile.ZipFile(buf, "w") as dst:
                for info, payload in entries:
                    dst.writestr(info, payload)
                    if info.filename.startswith("com/ro/adapter/"):
                        # 同一个 class **再放一份** —— SPI 在 classpath 上重复定义
                        dst.writestr(info, payload)
        write_bytes(aar_path, rewrite_zip(aar, {"classes.jar": buf.getvalue()}))

    elif mid == "M12":
        plan_path = os.path.join(tree, "release-targets.json")
        with open(plan_path, "r", encoding="utf-8") as fh:
            plan = json.load(fh)
        plan["artifacts"] = [
            a for a in plan["artifacts"] if a.get("channel") != "android"
        ]
        with open(plan_path, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(plan, fh, ensure_ascii=False, indent=2)
    elif mid == "M13":
        # 把探针里「从 POM 读版本」改成**写死版本号** ——
        # 只改依赖那一行，读 POM 那段留着 →
        # 红的应该是「版本不是写死的」这**一条**，
        # 而不是「探针没提到 Maven 包」那条（否则一条缺陷红两条 = 判据不可用）。
        probe_rel = os.path.join(
            "core", "bindings", "android-ci", "AarConsumeProbe", "app", "build.gradle.kts"
        )
        probe_path = os.path.join(tree, probe_rel)
        text = read_bytes(probe_path).decode("utf-8")
        broken = text.replace(
            'implementation("org.jetbrains.kotlin:kotlin-stdlib:$stdlibVersion")',
            'implementation("org.jetbrains.kotlin:kotlin-stdlib:2.2.10")',
        )
        if broken == text:
            raise SystemExit("[FAIL] M13：探针里找不到要替换的依赖声明 —— 变异没注入进去")
        write_bytes(probe_path, broken.encode("utf-8"))

    elif mid == "M14":
        # 混进一个**清单外**的包 —— 只断言「该有的在」的话，门禁会漏过去，
        # 而那个包会**跟着客户走**（客户既不知道它是什么，也删不掉）。
        classes, _ = classes_of(aar)
        buf = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(classes), "r") as src:
            with zipfile.ZipFile(buf, "w") as dst:
                for info in src.infolist():
                    dst.writestr(info, src.read(info))
                dst.writestr("com/ro/extra/Extra.class", b"\xca\xfe\xba\xbe")
        write_bytes(aar_path, rewrite_zip(aar, {"classes.jar": buf.getvalue()}))

    elif mid == "M15":
        # 少了 `com/ro/json/**`（Core 的运行时真依赖）——
        # 「含端上 Core 本体」「含适配器 SPI」这两条**照样绿**，
        # 只有「清单穷尽」那条会红 → 一条缺陷红一条。
        classes, _ = classes_of(aar)
        buf = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(classes), "r") as src:
            with zipfile.ZipFile(buf, "w") as dst:
                for info in src.infolist():
                    if info.filename.startswith("com/ro/json/"):
                        continue
                    dst.writestr(info, src.read(info))
        write_bytes(aar_path, rewrite_zip(aar, {"classes.jar": buf.getvalue()}))

    else:
        raise SystemExit(f"[FAIL] 未知变异：{mid}")


def main(argv: list[str]) -> int:
    repo = os.path.abspath(argv[0]) if argv else REPO_ROOT
    out_dir = os.path.abspath(argv[1]) if len(argv) > 1 else os.path.join(repo, "dist", "android")

    if not os.path.isfile(os.path.join(out_dir, AAR_NAME)):
        print(f"[FAIL] 找不到产物：{os.path.join(out_dir, AAR_NAME)}", file=sys.stderr)
        print("       先跑 scripts/build-android-artifacts.sh", file=sys.stderr)
        return 1

    failures: list[str] = []

    # ---- 基线：不注入缺陷时必须**全绿** ------------------------------------
    code, out, err = run_checker(repo, out_dir)
    if code != 0:
        failures.append("基线就红了 —— 核对器对正常产物也判不合格")
        print("[FAIL] 基线 → 核对器失败")
        print("      " + (out + err)[-1500:].replace("\n", "\n      "))
    else:
        print("[PASS] 基线 → 核对器通过（正常产物全绿）")

    # ---- 逐条变异 -----------------------------------------------------------
    for mid, desc, must_say in MUTATIONS:
        tmp = tempfile.mkdtemp(prefix="ro-android-selftest-")
        try:
            tree = build_temp_tree(repo, out_dir, tmp)
            out_copy = os.path.join(tmp, "out")
            apply_mutation(mid, tree, out_copy)
            code, out, err = run_checker(tree, out_copy)
            # 逐条断言行：stdout 的 `[FAIL]` + stderr 的 `[FAIL]`（硬错误也走那里）。
            # ⚠️ **汇总行要排除** —— 它写着「核对失败：N 项」，混进来会多算一条，
            # 于是「只红一条」这条判据永远不成立。
            fails = [
                ln
                for ln in (out + "\n" + err).splitlines()
                if ln.startswith("[FAIL]") and "核对失败：" not in ln
            ]
            if code == 0:
                failures.append(f"{mid}（{desc}）**没有报红** —— 这道检查不会红")
                print(f"[FAIL] {mid} → 仍然通过（逃过）")
                continue
            if not any(must_say in ln for ln in fails):
                failures.append(
                    f"{mid}（{desc}）报红了，但没有点名正确的理由 —— "
                    f"期望出现「{must_say}」，实际报的是：{fails[:3]}"
                )
                print(f"[FAIL] {mid} → 报红了但理由不对：{fails[:3]}")
                continue
            if len(fails) != 1:
                failures.append(
                    f"{mid}（{desc}）红了 {len(fails)} 条 —— 一条缺陷红一片 = 判据不可用"
                )
                print(f"[FAIL] {mid} → 红了 {len(fails)} 条：{fails[:4]}")
                continue
            print(f"[PASS] {mid} → 报红且只红一条，并点名了「{must_say}」")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    print()
    if failures:
        print(f"[FAIL] 自检失败：{len(failures)} 项", file=sys.stderr)
        for line in failures:
            print("       - " + line, file=sys.stderr)
        return 1
    print(f"[PASS] 自检通过：{len(MUTATIONS)} 条变异全部被抓到，且每条只红一条")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
