#!/usr/bin/env python3
# =============================================================================
# selftest_xcframework_gate.py —— `check-xcframework.sh` 那组断言的**变异自检**
#
# ## 它证明什么
# ----------------
# `scripts/build-xcframework.sh` 这条打包链路**从来没在 macOS CI 上跑通过**
# （第一次真跑就炸）。修它的时候读代码发现了若干**只有真环境才会暴露**的坑；
# 后来两次真跑又各挖出一处（诊断链、首因）。
#
# ⚠️ **两套编号不要混**：
#   · **缺陷编号 ①–⑦**（见 `build-xcframework.sh` 文件头）= 打包链路本身的坑；
#   · **变异编号 ①–⑰**（本文件的 `MUTATIONS`）= 自检把被测文件改坏的形态。
#   两个 ⑤ 指的是**不同的事**（缺陷⑤ = 静态库不许开 library evolution；
#   变异⑤ = 把门禁的递归哨兵摘掉）。
#
# ## 变异表覆盖的东西
# --------------------
#   · 打包链路的形态（缺陷 ①–⑦）：跑错目录 / 静态库不可归档 / Mach-O 下划线 /
#     契约键序 / **静态库不许开 library evolution** /
#     **product 必须显式声明 `type:`** / **静态库得自己组装且自包含**；
#   · 失败**看得见**（诊断链）：失败时先输出 `error:` 行、构建日志作为 artifact 上传；
#   · **三方对账**（契约 ↔ Package.swift ↔ 构建脚本）：product 的 `type:` /
#     slice 的 `sdk` / 产物定位不许只搜 `Build/Products`；
#   · **自包含与不漂移**：模块集合 = Package.swift 的依赖闭包（两边独立算、对账）、
#     每个 slice 写自己的目录、对象只从 `Products/` 取、归档成员逐模块核对；
#   · 门禁**自己**：递归哨兵。
#
# 这些坑的失败形态都是「报错离原因很远」，所以必须被**机械**钉住。
# 而机械守卫自己也要被验证过 —— 否则它可能是个**恒绿**的摆设
# （一个永远返回 0 的检查器也会全绿）。
#
# 这个自检把被测文件**逐条改回那些形态**，要求门禁**当场报红**，
# 并**点名正确的理由**。
#
# 其中变异 ⑤ 改的是**门禁自己**（把递归哨兵摘掉）——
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
    os.path.join("scripts", "assemble-static-lib.sh"),
    os.path.join("scripts", "check-xcframework.sh"),
    os.path.join("scripts", "lib", "common.sh"),
    os.path.join("tools", "swift_module_closure.py"),
    os.path.join(".github", "workflows", "release.yml"),
)
BUILD_REL = os.path.join("scripts", "build-xcframework.sh")
# ⚠️ 静态库的**组装逻辑**在单独一个脚本里（它必须能真跑）——
#    5f 段的断言落在它身上，所以它**也要进临时树**。
#    （漏了它 → 门禁在临时树里报「找不到组装脚本」→ 基线红 →
#      而「基线红」会让整套变异验证失去意义。）
ASSEMBLE_REL = os.path.join("scripts", "assemble-static-lib.sh")
GATE_REL = os.path.join("scripts", "check-xcframework.sh")
# 模块闭包的推导实现（构建脚本与门禁**共用**它，门禁再独立算一遍做对账）。
CLOSURE_REL = os.path.join("tools", "swift_module_closure.py")
# Package.swift 与打包契约也是被测对象：契约 ↔ Package.swift ↔ 构建脚本的
# **三方对账**落在它们身上（product 的 type、slice 的 sdk）。
PKG_REL = os.path.join("core", "swift", "Package.swift")
CONTRACT_REL = os.path.join("core", "swift", "xcframework-contract.json")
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
    # ⚠️ **Swift 源码也要进临时树** ——
    #    门禁的 5d 段有一条诊断要扫「模块名 == 顶层类型名」的冲突，
    #    模块名是从 Package.swift 推导的，源码却不在树里 →
    #    诊断会永远说「没冲突」→ 那条诊断在临时树里**从未真跑过**。
    #    （诊断不影响成败，但一份「在临时树里恒为假」的诊断就是摆设。）
    src_src = os.path.join(repo, "core", "swift", "Sources")
    if os.path.isdir(src_src):
        shutil.copytree(
            src_src,
            os.path.join(tmp, "core", "swift", "Sources"),
            dirs_exist_ok=True,
        )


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
        '("id", "destination", "platform", "label", "sdk")',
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
    (
        "⑧ 静态分支又把 BUILD_LIBRARY_FOR_DISTRIBUTION 塞回去了"
        "（静态库开了会生成 .swiftinterface，模块名与顶层类型名同名 → 编译失败）",
        BUILD_REL,
        '        -sdk "$sdk" \\\n        -derivedDataPath "$dd" \\\n',
        '        -sdk "$sdk" \\\n'
        '        BUILD_LIBRARY_FOR_DISTRIBUTION=YES \\\n'
        '        -derivedDataPath "$dd" \\\n',
        "BUILD_LIBRARY_FOR_DISTRIBUTION",
    ),
    (
        "⑨ product 的 type 被改成 .dynamic（契约写的是 static）"
        "（xcodebuild 对 automatic 的 product 不产出静态库 → 构建成功却没有产物）",
        PKG_REL,
        '.library(name: "RoCoreC", type: .static, targets: ["RoCoreC"])',
        '.library(name: "RoCoreC", type: .dynamic, targets: ["RoCoreC"])',
        "type 是 .dynamic",
    ),
    (
        "⑩ 契约里 slice 的 sdk 被写错（platform=iOS 却写 macosx）",
        CONTRACT_REL,
        '"sdk": "iphoneos"',
        '"sdk": "macosx"',
        "sdk 与 platform 不一致",
    ),
    (
        "⑪ 对象文件的来源不再限制在 Products/ 下"
        "（Intermediates 里是未合并的原始对象 → 重复符号 → 客户链接期炸）",
        ASSEMBLE_REL,
        '    | grep -F "$PRODUCTS_DIR/" | sort -u >> "$raw" || true',
        '    | sort -u >> "$raw" || true',
        "重复符号",
    ),
    (
        "⑫ 静态库不再逐模块核对归档成员"
        "（少一个模块的对象 = 客户那边链接期缺符号）",
        ASSEMBLE_REL,
        '  members="$(ar -t "$LIB_BASE-$a.a" 2>/dev/null || true)"',
        '  members=""',
        "归档成员",
    ),
    (
        "⑬ 静态库不用 libtool -static 组装"
        "（xcodebuild 不产出 .a，这一步得自己做）",
        ASSEMBLE_REL,
        '  if ! libtool -static -o "$LIB_BASE-$a.a" $objs; then',
        '  if ! libtool -dynamic -o "$LIB_BASE-$a.a" $objs; then',
        "libtool -static",
    ),
    (
        "⑭ 两个 slice 的静态库写回同一个目录"
        "（后一个 slice 的「先删旧产物」会把前一个的库删掉）",
        BUILD_REL,
        '  SLICE_OUT="$BUILD_DIR/lib-$sid"',
        '  SLICE_OUT="$BUILD_DIR"',
        "没有 slice 变量",
    ),
    (
        "⑮ 模块闭包推导不走依赖边（静态库少装依赖模块 → 客户端链接期缺符号，"
        "现场在客户的链接器里）",
        CLOSURE_REL,
        "        for dep in deps.get(name, []):",
        "        for dep in []:",
        "MISMATCH",
    ),
    (
        "⑯ 构建脚本改用写死的模块清单，不再推导依赖闭包",
        BUILD_REL,
        'EXPECTED_MODULES="$(python3 "$ROOT/tools/swift_module_closure.py" \\\n'
        '    "$PKG_PATH/Package.swift" "$PRODUCT")" || {',
        'EXPECTED_MODULES="RoCoreKit RoCoreC" || {',
        "没有调用 tools/swift_module_closure.py",
    ),
    (
        "⑰ 失败诊断不再真的去搜 derived data 里的 target 目录"
        "（只剩下注释里提到它 → 静态守卫对着自己的说明报绿）",
        BUILD_REL,
        '    find "$SEARCH_ROOT/Build/Intermediates.noindex" -maxdepth 1 -type d 2>/dev/null | head -n 40 >&2 || true\n',
        "",
        "没有列出 derived data 里的 target 目录",
    ),
    (
        "⑱ 组装脚本被**直接执行**（仓里的 .sh 一律是 100644，没有可执行位）"
        "→ macOS / Linux runner 上直接执行就是一句 Permission denied",
        BUILD_REL,
        'bash "$SCRIPT_DIR/assemble-static-lib.sh"',
        '"$SCRIPT_DIR/assemble-static-lib.sh"',
        "没有用 bash 调用组装脚本",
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
