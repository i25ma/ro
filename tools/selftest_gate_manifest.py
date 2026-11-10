#!/usr/bin/env python3
# =============================================================================
# selftest_gate_manifest.py —— 门禁清单守卫的**失败路径自检**
#
# ## 它证明什么
# ----------------
# 门禁自己全绿**不等于**它真的会红。
# 一条从没被触发过的断言，和一条根本没有的断言，在结果上长得一模一样 ——
# 所以「守卫写完了」这句话本身没有任何证据价值。
#
# 这个自检把每条保护**亲手拆掉一次**，然后要求：
#   ① 守卫当场报红（退出码非 0）；
#   ② **恰好一条** `[FAIL]` 行 —— 一条缺陷红两三条 → 判据不可用
#      （久了就会有人把断言调宽到全绿）；
#   ③ 报红的那一行**点名了正确的理由**。
#
# 第 ③ 条尤其重要：如果变异只是「让守卫变红」，但红的原因与被拆掉的那条
# 保护无关，那么这条保护就**没有被真正验证过** —— 守卫仍然可能是假的。
#
# ## 暂存树里放的是**真文件**
# ------------------------------
# 变异不是玩具树：守卫的判定依赖真实文件的形状（清单块的标记、缩进、
# 文档的行结构），玩具文件证明不了它在真仓库里也成立。
#
# 用法：python tools/selftest_gate_manifest.py [仓库根]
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
GUARD_REL = os.path.join("tools", "check_gate_manifest.py")
RUN_ALL_REL = os.path.join("scripts", "run-all.sh")
MATRIX_REL = os.path.join("docs", "plan", "phase-1-task-matrix.md")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import check_gate_manifest as cgm  # noqa: E402

SKIP_DIRS = {
    ".git", ".gradle", ".idea", "Library", "Temp", "build", "dist",
    "node_modules", "obj", "target", "vendor",
}


def read(path: str) -> str:
    with io.open(path, "r", encoding="utf-8", newline="") as fh:
        return fh.read()


def write(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with io.open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write(text)


def run_guard(root: str, py: str) -> tuple[int, str]:
    proc = subprocess.run(
        [py, os.path.join(root, GUARD_REL), "--root", root],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def fail_lines(out: str) -> list[str]:
    return [ln for ln in out.splitlines() if ln.startswith("[FAIL]")]


def build_tree(repo: str, tmp: str) -> None:
    """把仓里真实的内容拷进暂存目录。

    放进去的是：
      · `scripts/` 全部（守卫要读清单，也要核对每个门禁脚本是否存在）；
      · 全仓的 `*.md`（守卫要扫文档里的写死编号）。
    """
    shutil.copytree(
        os.path.join(repo, "scripts"),
        os.path.join(tmp, "scripts"),
        dirs_exist_ok=True,
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    # 守卫本身也要在暂存树里 —— 自检跑的是**暂存树里那一份**，
    # 免得「验的是仓里的代码、跑的是别处的代码」。
    os.makedirs(os.path.join(tmp, "tools"), exist_ok=True)
    shutil.copy2(
        os.path.join(repo, GUARD_REL),
        os.path.join(tmp, GUARD_REL),
    )
    for dirpath, dirnames, filenames in os.walk(repo):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for fn in filenames:
            if not fn.endswith(".md"):
                continue
            src = os.path.join(dirpath, fn)
            rel = os.path.relpath(src, repo)
            dst = os.path.join(tmp, rel)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(src, dst)


# -----------------------------------------------------------------------------
# 对 run-all.sh 的清单做变异的工具
# -----------------------------------------------------------------------------
def split_blocks(text: str) -> tuple[list[str], list[str], list[str], list[str]]:
    """把 run-all.sh 切成 (前置, 无条件清单行, 条件清单行, 后置)。"""
    lines = text.splitlines(keepends=True)
    pre: list[str] = []
    uncond: list[str] = []
    cond: list[str] = []
    post: list[str] = []
    state = "pre"
    for ln in lines:
        s = ln.strip()
        if s == cgm.BEGIN:
            state = "uncond"
            continue
        if s == cgm.END:
            state = "post"
            continue
        if s == cgm.COND_BEGIN:
            state = "cond"
            continue
        if s == cgm.COND_END:
            state = "post2"
            continue
        if state == "pre":
            pre.append(ln)
        elif state == "uncond":
            uncond.append(ln)
        elif state == "cond":
            cond.append(ln)
        else:
            post.append(ln)
    return pre, uncond, cond, post


def join_blocks(pre, uncond, cond, post) -> str:
    out = list(pre)
    out.append(cgm.BEGIN + "\n")
    out.extend(uncond)
    out.append(cgm.END + "\n")
    out.append(cgm.COND_BEGIN + "\n")
    out.extend(cond)
    out.append(cgm.COND_END + "\n")
    out.extend(post)
    return "".join(out)


def entry_name(line: str) -> str:
    m = cgm.ENTRY_RE.match(line.strip())
    if not m:
        raise ValueError(f"不是一条清单项：{line!r}")
    return m.group("name")


def renumber(uncond: list[str], cond: list[str]) -> tuple[list[str], list[str]]:
    """按位置重排序号（无条件段在前，条件段在后）。"""
    out_u: list[str] = []
    out_c: list[str] = []
    n = 0
    for ln in uncond:
        if not ln.strip():
            out_u.append(ln)
            continue
        m = cgm.ENTRY_RE.match(ln.strip())
        if not m:
            out_u.append(ln)
            continue
        n += 1
        out_u.append(ln.replace(f"{m.group('num')}. {m.group('name')}",
                                 f"{n}. {m.group('name')}", 1))
    for ln in cond:
        if not ln.strip():
            out_c.append(ln)
            continue
        m = cgm.ENTRY_RE.match(ln.strip())
        if not m:
            out_c.append(ln)
            continue
        n += 1
        out_c.append(ln.replace(f"{m.group('num')}. {m.group('name')}",
                                 f"{n}. {m.group('name')}", 1))
    return out_u, out_c


def mutate_swap_two_entries(tmp: str) -> None:
    """M1：清单里相邻两项的**脚本名**对调（序号留在原位）。"""
    path = os.path.join(tmp, RUN_ALL_REL)
    pre, uncond, cond, post = split_blocks(read(path))
    idx = [i for i, ln in enumerate(uncond) if cgm.ENTRY_RE.match(ln.strip())]
    i, j = idx[1], idx[2]
    name_i, name_j = entry_name(uncond[i]), entry_name(uncond[j])
    uncond[i] = uncond[i].replace(name_i, "@@TMP@@", 1)
    uncond[j] = uncond[j].replace(name_j, name_i, 1)
    uncond[i] = uncond[i].replace("@@TMP@@", name_j, 1)
    write(path, join_blocks(pre, uncond, cond, post))


def mutate_drop_last_entry(tmp: str) -> None:
    """M2：清单里**少登记一项**（新增门禁忘了登记进清单）。"""
    path = os.path.join(tmp, RUN_ALL_REL)
    pre, uncond, cond, post = split_blocks(read(path))
    idx = [i for i, ln in enumerate(uncond) if cgm.ENTRY_RE.match(ln.strip())]
    del uncond[idx[-1]]
    uncond, cond = renumber(uncond, cond)
    write(path, join_blocks(pre, uncond, cond, post))


def mutate_extra_run_one(tmp: str) -> None:
    """M3：实际多跑了一项（清单里没有）。"""
    path = os.path.join(tmp, RUN_ALL_REL)
    text = read(path)
    anchor = 'run_one "check-adapters-conformance.sh"'
    if anchor not in text:
        raise ValueError("找不到注入锚点")
    text = text.replace(
        anchor,
        anchor + '\nrun_one "check-golden.sh" "探测用的一次多余调用"',
        1,
    )
    write(path, text)


def mutate_wrong_number(tmp: str) -> None:
    """M4：清单里某一项的**序号**写错了。"""
    path = os.path.join(tmp, RUN_ALL_REL)
    pre, uncond, cond, post = split_blocks(read(path))
    idx = [i for i, ln in enumerate(uncond) if cgm.ENTRY_RE.match(ln.strip())]
    target = idx[2]
    m = cgm.ENTRY_RE.match(uncond[target].strip())
    assert m
    uncond[target] = uncond[target].replace(
        f"{m.group('num')}. {m.group('name')}", f"99. {m.group('name')}", 1
    )
    write(path, join_blocks(pre, uncond, cond, post))


def mutate_missing_script(tmp: str) -> None:
    """M5：清单与实际**都**多出一个**不存在的**门禁（只该红「不存在」一条）。

    ⚠️ 为什么不是「把某一项改名」：改名会让**原来的那道门禁变成没登记**，
       于是「不存在」与「没登记」两条一起红 —— 一条缺陷红两条 = 判据不可用。
       这里改成「**追加**一个不存在的门禁」：清单与实际照样逐条对得上，
       唯一的缺陷就是「这个脚本不存在」。
    """
    path = os.path.join(tmp, RUN_ALL_REL)
    pre, uncond, cond, post = split_blocks(read(path))
    uncond.append("#   0. check-does-not-exist.sh   探测用的假门禁\n")
    uncond, cond = renumber(uncond, cond)
    text = join_blocks(pre, uncond, cond, post)
    anchor = 'if [ -n "${RO_DETERMINISM_DIR:-}" ]; then'
    if anchor not in text:
        raise ValueError("找不到条件块锚点")
    text = text.replace(
        anchor,
        'run_one "check-does-not-exist.sh" "探测用的假门禁"\n' + anchor,
        1,
    )
    write(path, text)


def mutate_duplicate_entry(tmp: str) -> None:
    """M6：同一道门禁在清单与实际里**各登记两次**（序号保持连续）。"""
    path = os.path.join(tmp, RUN_ALL_REL)
    pre, uncond, cond, post = split_blocks(read(path))
    idx = [i for i, ln in enumerate(uncond) if cgm.ENTRY_RE.match(ln.strip())]
    dup = uncond[idx[1]]
    name = entry_name(dup)
    uncond.insert(idx[1] + 1, dup)
    uncond, cond = renumber(uncond, cond)
    text = join_blocks(pre, uncond, cond, post)
    anchor = f'run_one "{name}"'
    if anchor not in text:
        raise ValueError("找不到注入锚点")
    # 在**第一处**同名调用后面插一次重复调用
    text = text.replace(
        anchor,
        anchor + f'\nrun_one "{name}" "重复登记的同一道门禁"',
        1,
    )
    write(path, text)


def mutate_unregistered_gate(tmp: str) -> None:
    """M7：仓里多了一个门禁脚本，但它**没登记**进清单。"""
    write(
        os.path.join(tmp, "scripts", "check-probe-unregistered.sh"),
        "#!/usr/bin/env bash\nexit 0\n",
    )


def mutate_conditional_to_unconditional(tmp: str) -> None:
    """M8：条件项被挪进**无条件**段。"""
    path = os.path.join(tmp, RUN_ALL_REL)
    pre, uncond, cond, post = split_blocks(read(path))
    moved = [ln for ln in cond if cgm.ENTRY_RE.match(ln.strip())]
    if not moved:
        raise ValueError("条件段是空的")
    uncond.extend(moved)
    cond = [ln for ln in cond if not cgm.ENTRY_RE.match(ln.strip())]
    uncond, cond = renumber(uncond, cond)
    write(path, join_blocks(pre, uncond, cond, post))


def mutate_broken_entry_line(tmp: str) -> None:
    """M9：清单里有一行**格式坏了**。"""
    path = os.path.join(tmp, RUN_ALL_REL)
    pre, uncond, cond, post = split_blocks(read(path))
    idx = [i for i, ln in enumerate(uncond) if cgm.ENTRY_RE.match(ln.strip())]
    uncond[idx[1]] = "#   这一行不是清单项\n"
    write(path, join_blocks(pre, uncond, cond, post))


def mutate_missing_marker(tmp: str) -> None:
    """M10：清单块的 BEGIN 标记被删了。"""
    path = os.path.join(tmp, RUN_ALL_REL)
    text = read(path)
    if cgm.BEGIN + "\n" not in text:
        raise ValueError("找不到 BEGIN 标记")
    text = text.replace(cgm.BEGIN + "\n", "", 1)
    write(path, text)


def mutate_doc_hardcoded_ordinal(tmp: str) -> None:
    """M11：文档里把门禁编号**写死**了。"""
    path = os.path.join(tmp, MATRIX_REL)
    lines = read(path).splitlines(keepends=True)
    for i, ln in enumerate(lines):
        if "scripts/check-" in ln:
            lines[i] = ln.rstrip("\n") + "（第 99 项）\n"
            break
    else:
        raise ValueError("台账里找不到含门禁脚本名的行")
    write(path, "".join(lines))


def mutate_doc_ordinal_without_gate(tmp: str) -> None:
    """M12（对照）：文档里合法的「第 N 项」（指文档自己的条目）必须放行。"""
    path = os.path.join(tmp, MATRIX_REL)
    text = read(path)
    text += "\n> 第 6 项的阈值（冷启动 p95 增量 ≤8ms / 包体 ≤120KB）\n"
    write(path, text)


def mutate_run_one_into_conditional(tmp: str) -> None:
    """M13：一道无条件门禁被挪进了条件块（缩进变了）。"""
    path = os.path.join(tmp, RUN_ALL_REL)
    text = read(path)
    anchor = 'run_one "check-adapters-conformance.sh"'
    if anchor not in text:
        raise ValueError("找不到注入锚点")
    text = text.replace(anchor, "  " + anchor, 1)
    write(path, text)


# -----------------------------------------------------------------------------
# 变异清单：(名字, 施动, 期望报红, 期望输出里必须出现的字符串)
# -----------------------------------------------------------------------------
MUTATIONS = [
    (
        "M1 清单里两项的顺序对调（序号留在原位）",
        mutate_swap_two_entries,
        True,
        ["顺序", "assert-no-dex-symbols.sh"],
    ),
    (
        "M2 清单少登记一项（新增门禁忘了登记）",
        mutate_drop_last_entry,
        True,
        ["顺序", "清单里没有"],
    ),
    (
        "M3 实际多跑了一项（清单里没有）",
        mutate_extra_run_one,
        True,
        ["顺序", "清单里没有"],
    ),
    (
        "M4 清单里某一项的序号写错了",
        mutate_wrong_number,
        True,
        ["序号"],
    ),
    (
        "M5 清单与实际都指向一个不存在的脚本",
        mutate_missing_script,
        True,
        ["不存在"],
    ),
    (
        "M6 同一道门禁被登记了两次",
        mutate_duplicate_entry,
        True,
        ["重复"],
    ),
    (
        "M7 仓里多了一个没登记的门禁脚本",
        mutate_unregistered_gate,
        True,
        ["没有登记", "check-probe-unregistered.sh"],
    ),
    (
        "M8 条件项被挪进无条件段",
        mutate_conditional_to_unconditional,
        True,
        ["顺序"],
    ),
    (
        "M9 清单里有一行格式坏了",
        mutate_broken_entry_line,
        True,
        ["格式"],
    ),
    (
        "M10 清单块的标记被删了",
        mutate_missing_marker,
        True,
        ["缺失"],
    ),
    (
        "M11 文档里把门禁编号写死了",
        mutate_doc_hardcoded_ordinal,
        True,
        ["写死", "第 99 项"],
    ),
    (
        "M12 对照：文档里合法的「第 N 项」必须放行",
        mutate_doc_ordinal_without_gate,
        False,
        [],
    ),
    (
        "M13 一道无条件门禁被挪进了条件块",
        mutate_run_one_into_conditional,
        True,
        ["顺序"],
    ),
]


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
    print("[PASS] 基线绿（真仓库的清单与实际执行顺序一致，文档里也没写死编号）")

    # --- 基线 2：暂存树（真文件）也必须先绿 ----------------------------------
    tmp = tempfile.mkdtemp(prefix="ro-gate-manifest-")
    try:
        build_tree(repo, tmp)
        code, out = run_guard(tmp, py)
        if code != 0:
            print("[FAIL] 暂存树基线就不绿 —— 变异验证的前提没了", file=sys.stderr)
            print(out[-3000:], file=sys.stderr)
            return 1
        print("[PASS] 暂存树基线绿（真仓库的 scripts/ 与全部 .md 拷贝）")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    for name, apply_mutation, expect_red, expect_in in MUTATIONS:
        tmp = tempfile.mkdtemp(prefix="ro-gate-manifest-")
        try:
            build_tree(repo, tmp)
            try:
                apply_mutation(tmp)
            except Exception as exc:  # noqa: BLE001 —— 变异没生效必须报出来
                failures.append(f"{name}：变异没生效 → {exc}")
                print(f"[FAIL] {name} → 变异没生效")
                continue

            code, out = run_guard(tmp, py)
            reds = fail_lines(out)
            if expect_red:
                if code == 0:
                    failures.append(f"{name}：守卫**仍然全绿** —— 这条守卫是假的")
                    print(f"[FAIL] {name} → 守卫仍然全绿（逃过）")
                    continue
                if len(reds) != 1:
                    failures.append(
                        f"{name}：守卫报了 {len(reds)} 条 [FAIL] —— "
                        f"一条缺陷只该红一条（红了多条 → 判据不可用）"
                    )
                    print(f"[FAIL] {name} → 红了 {len(reds)} 条")
                    print("      实际输出尾部：")
                    print("      " + out[-1200:].replace("\n", "\n      "))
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
                print(f"[PASS] {name} → 守卫报红且只红一条，并点名 {expect_in}")
            else:
                if code != 0 or reds:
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
