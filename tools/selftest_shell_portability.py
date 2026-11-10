#!/usr/bin/env python3
# =============================================================================
# selftest_shell_portability.py —— Shell 可移植性守卫的**失败路径自检**
#
# ## 它证明什么
# ----------------
# 门禁自己全绿**不等于**它真的会红。
# 一条从没被触发过的断言，和一条根本没有的断言，在结果上长得一模一样 ——
# 所以「守卫写完了」这句话本身没有任何证据价值。
#
# 这个自检把每条保护**亲手拆掉一次**，然后要求：
#   ① 守卫当场报红（退出码非 0）；
#   ② 报红的那一行**点名了正确的理由**（点名文件与命中的片段）。
#
# 第 ② 条尤其重要：如果变异只是「让守卫变红」，但红的原因与被拆掉的那条
# 保护无关，那么这条保护就**没有被真正验证过** —— 守卫仍然可能是假的。
#
# ## 为什么还有一串「必须保持绿」的对照
# --------------------------------------
# 这道守卫的杀伤面很大（扫整个仓的 shell 代码），所以**误报**和**漏报**
# 一样有害。对照组逐条钉住「哪些写法是安全的」：
#   · `${VAR}` —— 唯一稳的写法；
#   · `\$VAR`  —— 转义的美元号，不是变量引用；
#   · `$VAR/`  —— ASCII 后缀，bash 会正常终止变量名；
#   · 注释行 —— 不会被执行；
#   · 带引号的 heredoc —— 体内容是字面量，不展开；
#   · Kotlin 字符串模板 / PowerShell 变量 —— 变量名规则与 bash 不同，不在作用域内。
#
# 少了这些对照，守卫很容易被「调宽正则」调到全绿 —— 那样它就等于没有。
#
# 用法：python tools/selftest_shell_portability.py [仓库根]
# 退出码：0 = 全部变异都符合预期；1 = 有变异逃过或误报。
# =============================================================================
from __future__ import annotations

import io
import os
import shutil
import subprocess
import sys
import tempfile

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GUARD_REL = os.path.join("tools", "check_shell_portability.py")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import check_shell_portability as gsp  # noqa: E402

# 事故那行的**修好形态** —— M1 把它改回事故形态。
FIXED_LINE = (
    'echo "[INFO] 开始构建 XCFramework'
    '（product=${PRODUCT}，类型=${LIB_TYPE}）"'
)
ACCIDENT_LINE = (
    'echo "[INFO] 开始构建 XCFramework'
    '（product=$PRODUCT，类型=$LIB_TYPE）"'
)
SHELL_TARGET = os.path.join("scripts", "build-xcframework.sh")
WORKFLOW_TARGET = os.path.join(".github", "workflows", "release.yml")


def run_guard(root: str, py: str) -> tuple[int, str]:
    proc = subprocess.run(
        [py, os.path.join(root, GUARD_REL), "--root", root],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def build_tree(repo: str, tmp: str) -> None:
    """把仓里真实的两块内容拷进暂存目录。

    用**真实的** `scripts/` 与 `.github/workflows/`（而不是造几个玩具文件）：
    守卫的判定依赖真实文件的形状（缩进、heredoc、注释风格），
    玩具文件证明不了它在真仓库里也成立。
    """
    for rel in ("scripts", ".github/workflows"):
        src = os.path.join(repo, rel)
        dst = os.path.join(tmp, rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copytree(src, dst, dirs_exist_ok=True)
    os.makedirs(os.path.join(tmp, "tools"), exist_ok=True)
    shutil.copy2(
        os.path.join(repo, GUARD_REL), os.path.join(tmp, GUARD_REL)
    )


def read(path: str) -> str:
    with io.open(path, "r", encoding="utf-8", newline="") as fh:
        return fh.read()


def write(path: str, text: str) -> None:
    with io.open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write(text)


def replace_in_file(path: str, old: str, new: str) -> None:
    text = read(path)
    if old not in text:
        raise ValueError(f"文件里找不到待替换的片段：{old!r}")
    write(path, text.replace(old, new, 1))


def append_to_file(path: str, block: str) -> None:
    text = read(path)
    newline = "\r\n" if "\r\n" in text else "\n"
    body = newline.join(block.splitlines()) + newline
    write(path, text + body)


def inject_into_run_block(path: str, bad_line: str) -> None:
    """往 workflow 的**第一个** `run:` 块里插一行。

    插入点是从文件自身推出来的（用守卫自己的块提取器），
    不手抄任何片段 —— 手抄迟早与源文件对不上，而对不上时
    变异会**静默不生效**，自检却会显示「通过」。
    """
    text = read(path)
    newline = "\r\n" if "\r\n" in text else "\n"
    blocks = gsp.extract_run_blocks(text)
    for start, block in blocks:
        lines = block.splitlines()
        if not lines:
            continue
        idx = max(i for i, ln in enumerate(lines) if ln.strip())
        indent = len(lines[idx]) - len(lines[idx].lstrip())
        if indent == 0:
            continue
        file_lines = text.splitlines(keepends=True)
        pos = start - 1 + idx + 1
        file_lines[pos:pos] = [(" " * indent) + bad_line + newline]
        write(path, "".join(file_lines))
        return
    raise ValueError("workflow 里找不到可注入的 run 块")


# -----------------------------------------------------------------------------
# 变异清单
# -----------------------------------------------------------------------------
# (名字, 施动, 期望报红, 期望输出里必须出现的字符串)
#
# 施动是一个 (kind, 参数字典)。每个变异都在**全新的**暂存目录上跑，
# 所以它们之间不会互相污染。
# -----------------------------------------------------------------------------
MUTATIONS = [
    (
        "M1 shell 代码里的 `$VAR` 紧跟多字节字符（2026-10-31 事故形态）",
        ("replace", {"path": SHELL_TARGET, "old": FIXED_LINE, "new": ACCIDENT_LINE}),
        True,
        [SHELL_TARGET.replace(os.sep, "/"), "$PRODUCT，"],
    ),
    (
        "M2 workflow 的 run 块里出现 `$VAR` 紧跟多字节字符",
        ("inject_run", {"path": WORKFLOW_TARGET, "line": 'echo "probe $PRODUCT，"'}),
        True,
        [WORKFLOW_TARGET.replace(os.sep, "/"), "$PRODUCT，"],
    ),
    (
        "M3 对照：`${VAR}` 写法必须放行",
        ("replace", {"path": SHELL_TARGET, "old": FIXED_LINE,
                     "new": FIXED_LINE.replace("${PRODUCT}", "${PRODUCT}")}),
        False,
        [],
    ),
    (
        "M4 对照：`\\$VAR`（转义的美元号）必须放行",
        # ⚠️ 两个变量**都要**转义 —— 只转义一个的话，另一个仍然是缺陷形态，
        #    守卫会（正确地）报红。这条用例第一次写的时候只转义了 `$PRODUCT`，
        #    结果 `$LIB_TYPE）` 被抓出来 —— 是**用例**错了，不是守卫错了。
        ("replace", {"path": SHELL_TARGET, "old": FIXED_LINE,
                     "new": 'echo "[INFO] 开始构建（product=\\$PRODUCT，类型=\\$LIB_TYPE）"'}),
        False,
        [],
    ),
    (
        "M5 对照：`$VAR` 紧跟 ASCII 字符必须放行",
        ("replace", {"path": SHELL_TARGET, "old": FIXED_LINE,
                     "new": 'echo "[INFO] 开始构建 product=$PRODUCT/类型=$LIB_TYPE"'}),
        False,
        [],
    ),
    (
        "M6 对照：注释行里的 `$VAR` 紧跟多字节字符必须放行（注释不是代码）",
        ("append", {"path": SHELL_TARGET,
                    "block": "# 说明：如果这里写成 $PRODUCT，bash 会把逗号吃进变量名"}),
        False,
        [],
    ),
    (
        "M7 对照：带引号的 heredoc 体（字面量，不展开）必须放行",
        ("append", {"path": SHELL_TARGET,
                    "block": "cat <<'PROBE_EOF'\nprobe $PRODUCT，\nPROBE_EOF"}),
        False,
        [],
    ),
    (
        "M8 对照：无引号的 heredoc 体（会被展开）必须报红",
        ("append", {"path": SHELL_TARGET,
                    "block": "cat <<PROBE_EOF\nprobe $PRODUCT，\nPROBE_EOF"}),
        True,
        [SHELL_TARGET.replace(os.sep, "/"), "$PRODUCT，"],
    ),
    (
        "M9 对照：Kotlin 字符串模板不在作用域内，必须放行",
        ("write", {"path": os.path.join("src", "Probe.kt"),
                   "content": 'fun probe(id: String) = "结果：$id）"\n'}),
        False,
        [],
    ),
    (
        "M10 对照：PowerShell 变量不在作用域内，必须放行",
        ("write", {"path": os.path.join("tools", "Probe.ps1"),
                   "content": 'Write-Host "结果：$Var）"\n'}),
        False,
        [],
    ),
    (
        "M11 对照：workflow 里非 run 块的位置（env:）必须放行",
        ("inject_env", {"path": WORKFLOW_TARGET, "line": "  PROBE: $PRODUCT，"}),
        False,
        [],
    ),
    (
        "M12 直接执行 `.sh`（2026-10-31 第六次真跑的事故形态：Permission denied）",
        # ⚠️ 仓里的 `.sh` 一律是 **100644**（没有可执行位）——
        #    直接执行在 macOS / Linux runner 上就是一句 `Permission denied`。
        ("replace", {"path": SHELL_TARGET,
                     "old": 'bash "$SCRIPT_DIR/assemble-static-lib.sh"',
                     "new": '"$SCRIPT_DIR/assemble-static-lib.sh"'}),
        True,
        [SHELL_TARGET.replace(os.sep, "/"), "assemble-static-lib.sh"],
    ),
    (
        "M13 对照：经 `bash` 调用 `.sh` 必须放行",
        ("append", {"path": SHELL_TARGET,
                    "block": 'bash "$SCRIPT_DIR/assemble-static-lib.sh" --probe'}),
        False,
        [],
    ),
    (
        "M14 变量间接执行 `.sh`（2026-11-10 实踩：字面量判据从门禁底下穿过去）",
        # ⚠️ 这就是本轮真踩的那一类：`GRADLE_WRAPPER="...gradlew.sh"` + `"$GRADLE_WRAPPER" ...`
        #    —— 命令词是**变量**，只看字面量的门禁**看不见它** →
        #    ubuntu runner 上直接 `Permission denied`（.sh 是 100644，没有可执行位），
        #    而门禁**全绿**。
        ("append", {"path": SHELL_TARGET,
                    "block": 'PROBE_WRAPPER="$SCRIPT_DIR/assemble-static-lib.sh"\n'
                             '"$PROBE_WRAPPER" --probe'}),
        True,
        [SHELL_TARGET.replace(os.sep, "/"), "assemble-static-lib.sh"],
    ),
    (
        "M15 对照：变量间接但经 `sh` 调用必须放行",
        ("append", {"path": SHELL_TARGET,
                    "block": 'PROBE_WRAPPER="$SCRIPT_DIR/assemble-static-lib.sh"\n'
                             'sh "$PROBE_WRAPPER" --probe'}),
        False,
        [],
    ),
]


def apply_mutation(tmp: str, kind: str, args: dict) -> None:
    path = os.path.join(tmp, args["path"])
    if kind == "replace":
        replace_in_file(path, args["old"], args["new"])
    elif kind == "append":
        append_to_file(path, args["block"])
    elif kind == "inject_run":
        inject_into_run_block(path, args["line"])
    elif kind == "inject_env":
        # 插到 workflow 顶部的 `env:` 段里 —— 那里**不是** shell 代码。
        text = read(path)
        newline = "\r\n" if "\r\n" in text else "\n"
        lines = text.splitlines(keepends=True)
        pos = 0
        for i, ln in enumerate(lines):
            if ln.rstrip().endswith("env:"):
                pos = i + 1
                break
        lines[pos:pos] = [args["line"] + newline]
        write(path, "".join(lines))
    elif kind == "write":
        os.makedirs(os.path.dirname(path), exist_ok=True)
        write(path, args["content"])
    else:
        raise ValueError(f"未知的变异种类：{kind!r}")


def mutation_marker_present(tmp: str, kind: str, args: dict) -> bool:
    """变异**真的生效**了吗？

    「变异没红」有两种可能：守卫没抓到，或变异根本没注入。
    必须先分清这两种，否则会把「守卫坏了」误判成「守卫没问题」。
    """
    path = os.path.join(tmp, args["path"])
    if kind == "replace":
        return args["new"] in read(path)
    if kind == "append":
        return args["block"].splitlines()[0] in read(path)
    if kind == "inject_run":
        return args["line"].strip() in read(path)
    if kind == "inject_env":
        return args["line"].strip() in read(path)
    if kind == "write":
        return os.path.isfile(path)
    return False


def main(argv: list[str]) -> int:
    repo = os.path.abspath(argv[0]) if argv else REPO_ROOT
    py = sys.executable

    guard = os.path.join(repo, GUARD_REL)
    if not os.path.isfile(guard):
        print(f"[FAIL] 找不到守卫：{guard}", file=sys.stderr)
        return 1

    failures: list[str] = []

    # --- 基线 1：真仓库必须先绿 -----------------------------------------------
    code, out = run_guard(repo, py)
    if code != 0:
        print("[FAIL] 真仓库基线就不绿 —— 守卫的前提没了", file=sys.stderr)
        print(out[-3000:], file=sys.stderr)
        return 1
    print("[PASS] 基线绿（真仓库没有 `$VAR` + 多字节字符的写法）")

    # --- 基线 2：暂存树（真文件）也必须先绿 ----------------------------------
    tmp = tempfile.mkdtemp(prefix="ro-shell-port-")
    try:
        build_tree(repo, tmp)
        code, out = run_guard(tmp, py)
        if code != 0:
            print("[FAIL] 暂存树基线就不绿 —— 变异验证的前提没了", file=sys.stderr)
            print(out[-3000:], file=sys.stderr)
            return 1
        print("[PASS] 暂存树基线绿（真仓库的 scripts/ 与 workflows/ 拷贝）")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    for name, (kind, args), expect_red, expect_in in MUTATIONS:
        tmp = tempfile.mkdtemp(prefix="ro-shell-port-")
        try:
            build_tree(repo, tmp)
            try:
                apply_mutation(tmp, kind, args)
            except Exception as exc:  # noqa: BLE001 —— 变异没生效必须报出来
                failures.append(f"{name}：变异没生效 → {exc}")
                print(f"[FAIL] {name} → 变异没生效")
                continue

            if not mutation_marker_present(tmp, kind, args):
                failures.append(f"{name}：变异**没有真正注入**（内容对不上）")
                print(f"[FAIL] {name} → 变异没注入")
                continue

            code, out = run_guard(tmp, py)
            if expect_red:
                if code == 0:
                    failures.append(f"{name}：守卫**仍然全绿** —— 这条守卫是假的")
                    print(f"[FAIL] {name} → 守卫仍然全绿（逃过）")
                    continue
                missing = [s for s in expect_in if s not in out]
                if missing:
                    failures.append(
                        f"{name}：守卫报红了，但**没有点名** {missing}"
                    )
                    print(f"[FAIL] {name} → 报红了但点名不对")
                    print("      实际输出尾部：")
                    print("      " + out[-1200:].replace("\n", "\n      "))
                    continue
                print(f"[PASS] {name} → 守卫报红并点名 {expect_in}")
            else:
                if code != 0:
                    failures.append(f"{name}：守卫**误报**了（应当放行）")
                    print(f"[FAIL] {name} → 误报")
                    print("      实际输出尾部：")
                    print("      " + out[-1200:].replace("\n", "\n      "))
                    continue
                print(f"[PASS] {name} → 守卫放行（不误报）")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    print()
    if failures:
        print(f"[FAIL] 自检失败：{len(failures)} 项", file=sys.stderr)
        for line in failures:
            print("       - " + line, file=sys.stderr)
        return 1
    print(f"[PASS] 自检通过：{len(MUTATIONS)} 个变异全部符合预期")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
