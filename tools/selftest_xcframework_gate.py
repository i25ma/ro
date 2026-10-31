#!/usr/bin/env python3
# =============================================================================
# selftest_xcframework_gate.py —— `check-xcframework.sh` 新增那四条断言的**变异自检**
#
# ## 它证明什么
# ----------------
# `scripts/build-xcframework.sh` 这条打包链路**从来没在 macOS CI 上跑通过**
# （第一次真跑就炸）。修它的时候读代码发现了四处**只有真环境才会暴露**的坑：
#
#   ① `xcodebuild` 跑错目录（它从当前目录找包，仓根没有 `Package.swift`）；
#   ② 静态库 product **不可归档**（契约声明的就是 static）；
#   ③ Mach-O 的符号带一个**前导下划线**（`nm` 打印 `_ro_core_init`）；
#   ④ 契约的 slice 字段靠 dict 插入顺序读。
#
# 这四处的失败形态都是「报错离原因很远」，所以必须被**机械**钉住。
# 而机械守卫自己也要被验证过 —— 否则它可能是个**恒绿**的摆设
# （一个永远返回 0 的检查器也会全绿）。
#
# 这个自检把被测文件**逐条改回那五种形态**，要求门禁**当场报红**，
# 并**点名正确的理由**。
#
# 其中第 ⑤ 条改的是**门禁自己**（把递归哨兵摘掉）——
# 因为「自检 → 门禁 → 自检」这条回边一旦没人管，就会变成**无限递归**，
# 而递归的报错（找不到 selftest 脚本）离原因远得离谱。
#
# 用法：python tools/selftest_xcframework_gate.py [仓库根]
# 退出码：0 = 全部变异都被抓到；1 = 有变异逃过。
# =============================================================================
from __future__ import annotations

import io
import os
import shutil
import subprocess
import sys
import tempfile

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# 门禁需要的文件（复制成最小树，跑得动就行）。
NEEDED = (
    os.path.join("core", "swift", "xcframework-contract.json"),
    os.path.join("core", "swift", "Package.swift"),
    os.path.join("core", "swift", "include", "ro_core.h"),
    os.path.join("scripts", "build-xcframework.sh"),
    os.path.join("scripts", "check-xcframework.sh"),
    os.path.join("scripts", "lib", "common.sh"),
    os.path.join(".github", "workflows", "release.yml"),
)
BUILD_REL = os.path.join("scripts", "build-xcframework.sh")
GATE_REL = os.path.join("scripts", "check-xcframework.sh")
# workflow 也是被测对象之一：日志上传那条保护落在它身上。
WORKFLOW_REL = os.path.join(".github", "workflows", "release.yml")


def bash_exe() -> str:
    """定位一个**真 bash**（Windows 上 PATH 上的 `bash` 是 WSL 启动器）。"""
    if os.name == "nt":
        for cand in (
            r"C:\Program Files\Git\bin\bash.exe",
            r"C:\Program Files\Git\usr\bin\bash.exe",
        ):
            if os.path.isfile(cand):
                return cand
    found = shutil.which("bash")
    if not found:
        raise SystemExit("[FAIL] 找不到 bash —— 无法执行门禁自检")
    return found


def read(path: str) -> str:
    with io.open(path, "r", encoding="utf-8", newline="") as fh:
        return fh.read()


def write(path: str, text: str) -> None:
    with io.open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write(text)


def build_tree(repo: str, tmp: str) -> None:
    for rel in NEEDED:
        src = os.path.join(repo, rel)
        dst = os.path.join(tmp, rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy2(src, dst)


def run_gate(tmp: str) -> tuple[int, str]:
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    # ⚠️ **哨兵**：门禁自己会调用本自检（`check-xcframework.sh` 第 8 步）。
    #    本自检把门禁拷进临时树再跑一遍 → 临时树里的门禁**又**会调自检 →
    #    不设哨兵就是**无限递归**。
    #    递归的表现极具误导性：报「can't open file .../selftest_xcframework_gate.py」，
    #    看着像「路径传错了」，实际是递归把自己套进去了。
    #    → 内层门禁必须**跳过**第 8 步，递归到此为止。
    env["RO_XCF_SELFTEST"] = "0"
    proc = subprocess.run(
        [bash_exe(), os.path.join(tmp, GATE_REL), tmp],
        capture_output=True, env=env, text=True, encoding="utf-8",
        errors="replace",
    )
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


# -----------------------------------------------------------------------------
# 变异表：(标签, 目标文件, 旧片段, 新片段, 期望输出点名的理由)
#
# ⚠️ 目标文件**不能只写构建脚本**：哨兵那条守的是**门禁自己**，
#    而门禁自己就是被测对象 —— 不给它一条变异，它就可能哪天被人摘掉，
#    然后整个自检变成无限递归（而递归的报错离原因很远）。
# -----------------------------------------------------------------------------
MUTATIONS = (
    (
        "① xcodebuild 跑回了仓根（仓根没有 Package.swift）",
        BUILD_REL,
        'cd "$PKG_PATH"',
        'cd "$ROOT"',
        "必须在 SwiftPM 包目录里跑",
    ),
    (
        "② 静态分支选的动作被改回 archive（静态库不可归档）",
        BUILD_REL,
        'BUILD_ACTION="build"',
        'BUILD_ACTION="archive"',
        "静态分支选的动作不是 build",
    ),
    (
        "③ 符号比对不再剥掉 Mach-O 的前导下划线",
        BUILD_REL,
        "sed 's/^_//'",
        "sed 's/^__//'",
        "没有剥掉 Mach-O 的**前导下划线**",
    ),
    (
        "④ 契约的 slice 字段改回按 dict 插入顺序读",
        BUILD_REL,
        '("id", "destination", "platform", "label")',
        "item",
        "没有显式按键名",
    ),
    (
        "⑤ 门禁的递归哨兵被摘掉（自检内部再调用门禁 → 无限递归）",
        GATE_REL,
        'if [ "${RO_XCF_SELFTEST:-1}" = "1" ]; then',
        "if true; then",
        "找不到门禁自检脚本",
    ),
    (
        "⑥ 构建失败时不再先输出错误行（只剩一串路径，看不出为什么）",
        BUILD_REL,
        "        grep -nE 'error:|fatal error|BUILD FAILED|"
        "The following build commands failed' \\\n"
        '          "$BUILD_DIR/$sid.log" | tail -n 40 >&2 || true\n',
        "",
        "失败时输出**错误行**",
    ),
    (
        "⑦ 构建日志不再作为 artifact 上传（失败时拿不到完整日志）",
        WORKFLOW_REL,
        "      - name: 上传构建日志（失败时也能拿到真正的原因）\n"
        "        if: always()\n"
        "        uses: actions/upload-artifact@v4\n"
        "        with:\n"
        "          name: xcframework-build-logs\n"
        "          path: dist/xcframework-build/*.log\n"
        "          retention-days: 7\n"
        "          if-no-files-found: ignore\n",
        "",
        "作为 artifact 上传",
    ),
)


def main(argv: list[str]) -> int:
    repo = os.path.abspath(argv[0]) if argv else REPO_ROOT
    failures: list[str] = []

    # --- 基线：必须先绿 ------------------------------------------------------
    tmp = tempfile.mkdtemp(prefix="ro-xcf-gate-")
    try:
        build_tree(repo, tmp)
        code, out = run_gate(tmp)
        if code != 0:
            print("[FAIL] 基线就不绿 —— 变异验证的前提没了", file=sys.stderr)
            print(out[-2500:], file=sys.stderr)
            return 1
        print("[PASS] 基线绿（真实仓库的构建脚本通过门禁）")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    for label, target_rel, old, new, reason in MUTATIONS:
        tmp = tempfile.mkdtemp(prefix="ro-xcf-gate-")
        try:
            build_tree(repo, tmp)
            target_path = os.path.join(tmp, target_rel)
            text = read(target_path)
            if old not in text:
                failures.append(f"{label}：注入点不存在（{target_rel} 已经变了，这条用例过期了）")
                print(f"[FAIL] {label} → 注入点不存在")
                continue
            write(target_path, text.replace(old, new, 1))
            # 往返校验：变异真的写进去了
            if new not in read(target_path):
                failures.append(f"{label}：变异**没有真正注入**")
                print(f"[FAIL] {label} → 变异没注入")
                continue

            code, out = run_gate(tmp)
            if code == 0:
                failures.append(f"{label}：门禁**仍然全绿** —— 这条断言是假的")
                print(f"[FAIL] {label} → 门禁仍然全绿（逃过）")
                continue
            if reason not in out:
                failures.append(f"{label}：门禁报红了，但**没有点名**「{reason}」")
                print(f"[FAIL] {label} → 报红了但点名不对")
                print("      实际输出尾部：")
                print("      " + out[-1200:].replace("\n", "\n      "))
                continue
            print(f"[PASS] {label} → 门禁报红并点名「{reason}」")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    print()
    if failures:
        print(f"[FAIL] 自检失败：{len(failures)} 项", file=sys.stderr)
        for line in failures:
            print("       - " + line, file=sys.stderr)
        return 1
    print(f"[PASS] 自检通过：{len(MUTATIONS)} 个变异全部被抓到")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
