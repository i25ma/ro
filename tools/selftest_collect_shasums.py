#!/usr/bin/env python3
# =============================================================================
# selftest_collect_shasums.py —— `collect` 作业「生成 SHA256SUMS」步骤的**行为自检**
#
# ## 它证明什么
# ----------------
# `release-targets.json` 声明 `ro-core-ios-xcframework` 是 **`required: false`** ——
# 「Xcode 出问题时 CLI 照发，它只是缺席而不是失败」。
#
# 而 2026-10-31 第一次真跑，这个约定**当场被打破**了：
#
#     sha256sum: '*.zip': No such file or directory
#     Error: Process completed with exit code 1.
#
# 机制：bash 把**不匹配**的 glob **原样**交给 sha256sum → 它去找一个真叫 `*.zip`
# 的文件 → 报错 → 退出码 1 → `collect` 红 → `release` 的
# `needs.collect.result == 'success'` 不成立 → **一个产物都发不出去**。
#
# 也就是说：**xcframework 缺席，把「软依赖」又变回了「硬依赖」** ——
# 而那正是 release-targets.json 开头记着的那起真实事故
# （`needs: [build, xcframework]` 且没有 `if` → Windows 的产物被 Xcode 卡住）。
#
# ⚠️ **静态断言抓不到它**：那起耦合是靠 `if:` 表达式暴露的，
# 而这一次是**步骤体里的一个 glob**。门禁判的是「`if:` 是不是软依赖」，
# 它**看不见**步骤体 —— 所以这里必须做**行为**验证：把那段 `run:` 抠出来真跑。
#
# ## 判定
# ------
#   ① 缺 `.zip`（可选产物缺席）→ 必须**仍然成功**，且清单里仍有全部必发归档；
#   ② 有 `.zip` → 成功，且清单里有它（正对照，防「永远只算 tar.gz」）；
#   ③ **变异**：把 `shopt -s nullglob` 删掉 → 必须**失败**
#      （证明这个自检真的抓得住那次事故的形态）；
#   ④ **变异**：把 `sha256sum "${files[@]}"` 改回事故形态
#      `sha256sum *.tar.gz *.zip sbom.cdx.json` → 必须**失败**。
#
# 用法：python tools/selftest_collect_shasums.py [仓库根]
# 退出码：0 = 全部符合预期；1 = 有不符合。
# =============================================================================
from __future__ import annotations

import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WORKFLOW_REL = os.path.join(".github", "workflows", "release.yml")
PLAN_REL = "release-targets.json"
STEP_NAME = "生成 SHA256SUMS"


# -----------------------------------------------------------------------------
# 环境：bash 必须是**真 bash**，不是 WSL 启动器
# -----------------------------------------------------------------------------
def bash_exe() -> str:
    """定位一个**真 bash**。

    ⚠️ Windows 上 PATH 上的 `bash` 解析到 `C:\\Windows\\System32\\bash.exe`
    —— 那是 **WSL 的启动器**，不是 Git Bash。它对多行脚本与 cwd 的处理与真 bash
    不同，退出码与输出都会莫名其妙。→ Windows 上**优先用 Git Bash 的显式路径**。
    """
    if os.name == "nt":
        for cand in (
            r"C:\Program Files\Git\bin\bash.exe",
            r"C:\Program Files\Git\usr\bin\bash.exe",
        ):
            if os.path.isfile(cand):
                return cand
    found = shutil.which("bash")
    if not found:
        raise SystemExit("[FAIL] 找不到 bash —— 无法执行行为自检")
    return found


def ensure_python3(env: dict, tmp: str) -> None:
    """保证被测脚本里的 `python3` 能跑。

    被测的是 **workflow 里的原文**（它调 `python3`）—— 那台机器是 ubuntu runner，
    `python3` 一定有。但**本机**不一定（Windows 的 Python 安装器通常只给
    `python.exe`）。→ 找不到时造一个 shim 放进 PATH，让同一段脚本在本机也能跑。
    """
    if shutil.which("python3"):
        return
    bindir = os.path.join(tmp, "_bin")
    os.makedirs(bindir, exist_ok=True)
    shim = os.path.join(bindir, "python3")
    with io.open(shim, "w", encoding="utf-8", newline="\n") as fh:
        fh.write('#!/bin/sh\nexec "%s" "$@"\n' % sys.executable.replace("\\", "/"))
    os.chmod(shim, 0o755)
    env["PATH"] = bindir + os.pathsep + env.get("PATH", "")


# -----------------------------------------------------------------------------
# 抠取：把那个步骤的 `run:` 体抠出来
# -----------------------------------------------------------------------------
NAME_RE = re.compile(r"^(\s*)- name:\s*(.+?)\s*$")
RUN_KEY_RE = re.compile(r"^(\s*)run:\s*\|[-+]?\s*$")


def extract_step_run(text: str, step_name: str) -> str:
    """把 workflow 里具名步骤的 `run:` 体抠出来（按**块**缩进去除）。

    抠不到 / 抠成空 → 当场失败 —— 「抠出来的脚本体是空的」会让自检变成
    「跑一个空脚本然后宣布通过」，那是最容易骗过自己的失败形态。
    """
    lines = text.splitlines()
    for i, ln in enumerate(lines):
        m = NAME_RE.match(ln)
        if not m or m.group(2).strip().strip("'\"") != step_name:
            continue
        j = i + 1
        while j < len(lines):
            if NAME_RE.match(lines[j]):
                break
            m2 = RUN_KEY_RE.match(lines[j])
            if m2:
                indent = len(m2.group(1))
                body: list[str] = []
                k = j + 1
                while k < len(lines):
                    cur = lines[k]
                    if cur.strip() and (len(cur) - len(cur.lstrip())) <= indent:
                        break
                    body.append(cur)
                    k += 1
                if not any(b.strip() for b in body):
                    raise SystemExit(
                        f"[FAIL] 步骤「{step_name}」的 run 体是空的 —— 提取逻辑坏了"
                    )
                dedent = min(
                    len(b) - len(b.lstrip()) for b in body if b.strip()
                )
                return "\n".join(
                    b[dedent:] if b.strip() else "" for b in body
                )
            j += 1
    raise SystemExit(f"[FAIL] workflow 里找不到步骤「{step_name}」")


# -----------------------------------------------------------------------------
# 搭暂存目录
# -----------------------------------------------------------------------------
def build_tree(
    repo: str, tmp: str, archives: list[str], optional: list[str] | None = None
) -> None:
    """搭一个暂存目录：`dist` 里放给定的归档（外加可选产物，若给了）。

    ⚠️ 归档**名字**来自 `release-targets.json`（真源）—— 不在测试里写死，
    否则改了产物名，这个自检就会「因为名字对不上而假绿/假红」。
    """
    os.makedirs(os.path.join(tmp, "dist"), exist_ok=True)
    os.makedirs(os.path.join(tmp, "sbom"), exist_ok=True)
    shutil.copy2(
        os.path.join(repo, PLAN_REL), os.path.join(tmp, PLAN_REL)
    )
    with io.open(
        os.path.join(tmp, "sbom", "cyclonedx.json"), "w", encoding="utf-8", newline="\n"
    ) as fh:
        fh.write("{}\n")
    for name in archives:
        with io.open(
            os.path.join(tmp, "dist", name), "w", encoding="utf-8", newline="\n"
        ) as fh:
            fh.write("placeholder\n")
    for name in optional or []:
        path = os.path.join(tmp, "dist", name)
        if os.path.isfile(path):
            continue
        with io.open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write("placeholder\n")


def run_script(script: str, cwd: str, tmp: str) -> tuple[int, str]:
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    ensure_python3(env, tmp)
    path = os.path.join(tmp, "step.sh")
    with io.open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(script)
    proc = subprocess.run(
        [bash_exe(), path], cwd=cwd, env=env, capture_output=True, text=True,
        encoding="utf-8", errors="replace",
    )
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def read_manifest(tmp: str) -> str:
    path = os.path.join(tmp, "dist", "SHA256SUMS")
    if not os.path.isfile(path):
        return ""
    with io.open(path, "r", encoding="utf-8", newline="") as fh:
        return fh.read()


# -----------------------------------------------------------------------------
# 主流程
# -----------------------------------------------------------------------------
def main(argv: list[str]) -> int:
    repo = os.path.abspath(argv[0]) if argv else REPO_ROOT
    wf_path = os.path.join(repo, WORKFLOW_REL)
    plan_path = os.path.join(repo, PLAN_REL)
    for p in (wf_path, plan_path):
        if not os.path.isfile(p):
            print(f"[FAIL] 找不到文件：{p}", file=sys.stderr)
            return 1

    with io.open(plan_path, "r", encoding="utf-8") as fh:
        plan = json.load(fh)
    required = [
        a["archive"] for a in plan.get("artifacts", []) if a.get("required")
    ]
    optional = [
        a["archive"] for a in plan.get("artifacts", []) if not a.get("required")
    ]
    if not required:
        print("[FAIL] release-targets.json 里没有 required: true 的产物", file=sys.stderr)
        return 1
    print(f"[INFO] 必发归档 {len(required)} 个，可选归档 {len(optional)} 个")

    with io.open(wf_path, "r", encoding="utf-8") as fh:
        script = extract_step_run(fh.read(), STEP_NAME)
    if "sha256sum" not in script:
        print("[FAIL] 抠出来的步骤体里没有 sha256sum —— 提取逻辑坏了", file=sys.stderr)
        return 1
    print(f"[PASS] 已抠出步骤「{STEP_NAME}」的 run 体（{len(script.splitlines())} 行）")

    failures: list[str] = []

    # --- 场景 1：可选产物缺席 → 必须仍然成功 ------------------------------
    tmp = tempfile.mkdtemp(prefix="ro-collect-")
    try:
        build_tree(repo, tmp, required)
        code, out = run_script(script, tmp, tmp)
        if code != 0:
            failures.append(
                "可选产物（%s）缺席时，生成 SHA256SUMS 的步骤**失败**了 —— "
                "这会把「软依赖」变回「硬依赖」" % "、".join(optional)
            )
            print("[FAIL] 场景 1（缺可选产物）→ 步骤失败")
            print("      " + out[-1500:].replace("\n", "\n      "))
        else:
            manifest = read_manifest(tmp)
            missing = [n for n in required if n not in manifest]
            if missing:
                failures.append(f"清单里少了必发归档：{missing}")
                print(f"[FAIL] 场景 1 → 清单里少了 {missing}")
            elif "sbom.cdx.json" not in manifest:
                failures.append("清单里少了 sbom.cdx.json")
                print("[FAIL] 场景 1 → 清单里少了 sbom.cdx.json")
            else:
                print(f"[PASS] 场景 1（缺可选产物）→ 步骤成功，清单含 "
                      f"{len(required)} 个必发归档 + sbom")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    # --- 场景 2：可选产物在场（正对照）→ 必须成功且清单里有它 --------------
    tmp = tempfile.mkdtemp(prefix="ro-collect-")
    try:
        build_tree(repo, tmp, required, optional=optional)
        code, out = run_script(script, tmp, tmp)
        manifest = read_manifest(tmp)
        if code != 0:
            failures.append("全部产物都在场时，生成 SHA256SUMS 的步骤却失败了")
            print("[FAIL] 场景 2（产物齐全）→ 步骤失败")
            print("      " + out[-1500:].replace("\n", "\n      "))
        elif optional and not all(o in manifest for o in optional):
            # 每个可选归档都必须在清单里 —— 少一个就是
            # 「产物发了出去，却没有任何完整性凭据」。
            missing_optional = [o for o in optional if o not in manifest]
            failures.append(f"产物齐全时清单里却没有可选归档：{missing_optional}")
            print(f"[FAIL] 场景 2 → 清单里没有可选归档：{missing_optional}")
        else:
            print("[PASS] 场景 2（产物齐全）→ 步骤成功，清单含全部归档")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    # --- 变异 1：删掉 `shopt -s nullglob` → 必须失败 ------------------------
    if "shopt -s nullglob" not in script:
        failures.append(
            "抠出来的步骤体里没有 `shopt -s nullglob` —— "
            "本自检针对的正是「glob 不容错」那个形态，脚本已经变了，自检得跟着变"
        )
        print("[FAIL] 变异 1 → 找不到 `shopt -s nullglob`")
    else:
        mutated = script.replace("shopt -s nullglob\n", "")
        tmp = tempfile.mkdtemp(prefix="ro-collect-")
        try:
            build_tree(repo, tmp, required)
            code, out = run_script(mutated, tmp, tmp)
            if code == 0:
                failures.append(
                    "变异 1（删掉 `shopt -s nullglob`）**仍然成功** —— "
                    "这个自检抓不住 2026-10-31 那次事故的形态"
                )
                print("[FAIL] 变异 1 → 仍然成功（逃过）")
            else:
                print("[PASS] 变异 1（删掉 nullglob）→ 步骤失败，自检抓得住")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    # --- 变异 2：改回事故形态的 sha256sum → 必须失败 -----------------------
    #
    # ⚠️ 变异 2 **必须连 `nullglob` 一起去掉**才是事故形态：
    #    只把 sha256sum 换回裸 glob 而留着 `nullglob` → glob 不匹配时变成空 →
    #    **照样成功**。那次变异抓不住任何东西 —— 「变异没红」的第一嫌疑是
    #    **变异本身没造成缺陷**，不是守卫坏了。
    old_line = 'sha256sum "${files[@]}" > SHA256SUMS'
    if old_line not in script:
        failures.append(
            f"抠出来的步骤体里没有 `{old_line}` —— 自检针对的形态变了"
        )
        print("[FAIL] 变异 2 → 找不到那行 sha256sum")
    else:
        mutated = script.replace("shopt -s nullglob\n", "")
        mutated = mutated.replace(
            old_line, "sha256sum *.tar.gz *.zip sbom.cdx.json > SHA256SUMS"
        )
        tmp = tempfile.mkdtemp(prefix="ro-collect-")
        try:
            build_tree(repo, tmp, required)
            code, out = run_script(mutated, tmp, tmp)
            if code == 0:
                failures.append(
                    "变异 2（完整的事故形态）**仍然成功** —— "
                    "这个自检抓不住 2026-10-31 那次事故的形态"
                )
                print("[FAIL] 变异 2 → 仍然成功（逃过）")
            else:
                print("[PASS] 变异 2（完整的事故形态）→ 步骤失败，自检抓得住")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    print()
    if failures:
        print(f"[FAIL] 自检失败：{len(failures)} 项", file=sys.stderr)
        for line in failures:
            print("       - " + line, file=sys.stderr)
        return 1
    print("[PASS] 自检通过：缺可选产物时步骤仍然成功，且两处变异都被抓到")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
