#!/usr/bin/env python3
# =============================================================================
# Shell 可移植性守卫 —— 「`$VAR` 紧跟一个多字节字符」这一类缺陷。
#
# ## 它要挡住的具体事故
# ----------------------
# 2026-10-31，release 流水线的 XCFramework 作业在 macOS runner 上红：
#
#     [NOTE] 头文件声明了 10 个 C ABI 符号
#     scripts/build-xcframework.sh: line 117: PRODUCT?: unbound variable
#
# 根因：`scripts/build-xcframework.sh` 第 117 行写的是
#
#     echo "[INFO] 开始构建 XCFramework（product=$PRODUCT，类型=$LIB_TYPE）"
#
# `$PRODUCT` 后面紧跟一个**全角逗号**。bash 解析 `$PRODUCT，` 时，
# 变量名的扫描会把 `，` 的字节**吃进变量名** → 变量名变成 `PRODUCT，` →
# 在 `set -u` 下就是一个**未绑定变量** → 整条脚本当场退出。
#
# ## 为什么本机门禁抓不到它
# ----------------------
# 因为它是**平台相关**的：本机是 Git Bash（bash 5.x + MSYS2），
# 那里**不会**把多字节字符吃进变量名 —— 同一行代码本机跑**全绿**
# （本机实测：C / POSIX / en_US.UTF-8 / C.UTF-8 四种 locale 全都正常）。
# 只有 macOS runner 上的 bash 会。
#
# → 所以这道守卫**只能**是**静态**的：扫文本，而不是跑脚本。
# 任何「靠本机跑一遍来发现」的检查，在本机都会返回「没问题」。
#
# ## 判据
# ----
# shell 源码与 workflow 的 `run:` 块里，不许出现
# 「`$` + 合法变量名 + 紧跟一个非 ASCII 字符」。
# 唯一稳的写法是 `${VAR}` —— 花括号显式界定了名字的边界。
#
# ## 扫哪些行（这一节是判据的一部分，不是实现细节）
# ---------------------------------------------------------
# 本守卫判的是**代码**，不是散文。三类行分别处理：
#
#   · **普通代码行** → 扫。
#   · **注释行**（首个非空白字符是 `#`）→ **不扫**。
#     「代码里有没有」和「文档里有没有提到」是两件事 ——
#     注释不会被执行，它里面的 `$VAR，` 不可能炸。
#     （这条也是本项目吃过亏才定下的：早先有守卫把注释里的散文
#      当成了「保护存在」的证据，于是门禁恒绿。）
#   · **heredoc 体** → 看分隔符有没有引号：
#       `cat <<EOF`   （**无引号**）→ 体内容**会被展开** → 扫；
#       `cat <<'EOF'` （**有引号**）→ 体内容是字面量 → 不扫。
#     `install.sh` 的 usage 正是**无引号**的 heredoc，
#     里面的 `$BINARY_NAME）` 是**真的**同类缺陷 → 必须扫到。
#
# ⚠️ 作用域：**只管 shell**。
#    · Kotlin 的字符串模板（`"$adapterId）"`）是 Kotlin 的语法，
#      它的变量名规则与 bash 完全不同 —— 扫进去只会产生大量假阳性；
#    · PowerShell 的 `$Var）` 同样是安全的（`）` 不是 PowerShell 变量名的合法字符）。
#    所以这里只扫 `.sh` 文件与 workflow 的 `run:` 块。
#
# 退出码：0 = 全部通过；1 = 有断言失败。
# =============================================================================
from __future__ import annotations

import argparse
import os
import re
import sys

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):  # pragma: no cover
        pass


# 「`$` + 变量名 + 紧跟一个非 ASCII 字符」
# ⚠️ 负向断言 `(?<!\\)`：`\$HOME` 是**转义**的美元号，不是变量引用。
BAD_RE = re.compile(r"(?<!\\)\$[A-Za-z_][A-Za-z0-9_]*[\u0080-\uffff]")

# heredoc 起始：`cat <<EOF` / `cat <<-EOF` / `cat <<'EOF'` / `cat <<"EOF"`
# ⚠️ `<<<'EOF'`（here-string）不匹配 —— `<<<` 后面不是分隔符。
HEREDOC_RE = re.compile(
    r"<<(?P<dash>-?)\s*(?P<q>['\"]?)(?P<word>[A-Za-z_][A-Za-z0-9_]*)(?P=q)"
)

# ---- 「直接执行 `.sh`」 -------------------------------------------------------
#
# 2026-10-31 第六次真跑：新增的组装脚本被**直接执行**，
# 而仓里的 `.sh` 一律是 **100644**（**没有可执行位**）——
# 从 Windows 提交的新脚本默认就是 644（`git add` 不会补 +x），
# macOS / Linux runner 上直接执行它就是一句：
#
#     /Users/runner/work/ro/ro/scripts/assemble-static-lib.sh: Permission denied
#
# → 约定落在**调用方式**上（一律 `bash <脚本>`），而不是文件模式上：
#    权限位在**不同平台的 checkout 上并不一致**（Windows 提交 / tar 归档 /
#    制品同步都可能丢 +x），只有调用方式是稳定的。
#
# 判据：每个**命令位置**上的命令词（去掉引号后）若以 `.sh` 结尾 → 报红。
#   · `bash foo.sh` / `sh foo.sh` → 命令词是 `bash` / `sh` → 放行；
#   · `. foo.sh`（source）→ 命令词是 `.` → 放行；
#   · `"$DIR/foo.sh"`（直接执行）→ 命令词就是那个路径 → 报红。
CMD_SEP_RE = re.compile(
    r"(?:^|[;&|(){}]|\b(?:then|do|else|elif|if|while|until)\b)"
)
TOKEN_RE = re.compile(r"(\"[^\"]*\"|'[^']*'|\S+)")
ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
# 变量引用（`$VAR` / `${VAR}`）—— 用于「**变量间接**执行 `.sh`」的判定
VAR_REF_RE = re.compile(r"^\$\{?([A-Za-z_][A-Za-z0-9_]*)\}?$")
# 赋值（用来记「哪个变量被赋成了 `.sh` 路径」）
SH_ASSIGN_RE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)=(.*)$")
# 命令位置上的**前缀词** —— 它们自己不是命令，真正被跑的是后面的那个词。
PREFIX_WORDS = (
    "then", "do", "else", "elif", "if", "while", "until", "!", "exec",
    "command", "env", "nohup", "sudo", "time",
)


def _split_commands(line: str) -> list[str]:
    """按命令分隔符切分一行，**引号内**的分隔符不算。

    ⚠️ shell 的引号规则不是「引号里什么都不算」：
      · **单引号**里什么都不算（连 `$(` 都是字面量）；
      · **双引号**里 `;` `|` `&` 是字面量，但 **`$(` 仍然开启命令替换**。
    → 漏掉后一条，`"$("` 里的 `(` 就切不开 → 命令替换里的直接执行会**漏报**。
    """
    parts: list[str] = []
    cur: list[str] = []
    i = 0
    n = len(line)
    while i < n:
        ch = line[i]
        if ch == "'":
            j = line.find("'", i + 1)
            if j < 0:
                cur.append(line[i:])
                i = n
                break
            cur.append(line[i:j + 1])
            i = j + 1
            continue
        if ch == '"':
            j = i + 1
            while j < n:
                if line[j] == "\\":
                    j += 2
                    continue
                if line[j] == '"':
                    break
                if line.startswith("$(", j):
                    break
                j += 1
            if j < n and line[j] == '"':
                cur.append(line[i:j + 1])
                i = j + 1
                continue
            if j < n and line.startswith("$(", j):
                cur.append(line[i:j])
                i = j
                continue
            cur.append(line[i:])
            i = n
            break
        if ch in ";&|(){}":
            parts.append("".join(cur))
            cur = []
            i += 1
            continue
        cur.append(ch)
        i += 1
    parts.append("".join(cur))
    return parts


def direct_exec_commands(line: str, sh_vars: set[str] | None = None) -> list[str]:
    """返回该行里「被直接执行」的 `.sh` 命令词。

    `sh_vars` = 本文件里**被赋成 `.sh` 路径**的变量名集合。
    """
    hits: list[str] = []
    for part in _split_commands(line):
        s = part.strip()
        # 剥掉命令位置上的前缀词（`then` / `exec` / `env` …）
        while True:
            m = re.match(r"^(%s)\b\s*" % "|".join(re.escape(w) for w in PREFIX_WORDS), s)
            if not m:
                break
            s = s[m.end():].lstrip()
        # 剥掉前置的环境变量赋值（`FOO=1 cmd`）
        while True:
            m = ASSIGN_RE.match(s)
            if not m:
                break
            vm = re.match(r"=(\"[^\"]*\"|'[^']*'|\S*)", s[m.end() - 1:])
            if not vm:
                break
            s = s[m.end() - 1 + vm.end():].lstrip()
        if not s:
            continue
        wm = TOKEN_RE.match(s)
        if not wm:
            continue
        word = wm.group(1)
        bare = word.strip("\"'")
        if bare.endswith(".sh"):
            hits.append(word)
            continue
        # ---- 变量间接执行 `.sh` -------------------------------------------
        # ⚠️ **这一段是 2026-11-10 实踩出来的**：
        #    `GRADLE_WRAPPER="$ROOT/adapters/gradlew.sh"` + `"$GRADLE_WRAPPER" --project-dir ...`
        #    —— 命令词是**变量**，字面量判据**看不见它** →
        #    ubuntu runner 上直接 `Permission denied`（.sh 是 100644，没有可执行位），
        #    而门禁**全绿**。
        #    → 所以先把「被赋成 `.sh` 路径的变量」记下来，
        #      再看命令位置上的词是不是它们。
        if sh_vars:
            vm = VAR_REF_RE.match(bare)
            if vm and vm.group(1) in sh_vars:
                # 把**指向哪个脚本**一起报出来 —— 否则读者只看到一个变量名，
                # 还得自己去翻赋值才知道它是什么。
                hits.append("%s → %s" % (word, sh_vars[vm.group(1)]))
    return hits



# workflow 里 `run:` 块的起始行（`| ` / `>` / `|-` / `>-` …）
RUN_BLOCK_RE = re.compile(r"^(\s*)run:\s*[|>][-+]?\s*$")
RUN_INLINE_RE = re.compile(r"^\s*run:\s*(.+?)\s*$")

SKIP_DIRS = {
    ".git",
    "target",
    "vendor",
    "node_modules",
    "build",
    ".gradle",
    ".idea",
    "Library",
}


def shell_code_lines(text: str) -> list[tuple[int, str]]:
    """返回 [(行号, 行文本)]，只含**会被 shell 展开**的行。

    行号是相对于 `text` 的 1 基下标。

    三类行的取舍见文件头的「扫哪些行」一节 —— 这里同时是**判据**，
    所以「哪些行算代码」与「哪些行算散文」必须只有这一处定义：
    改造脚本（把 `$VAR` 改成 `${VAR}`）直接复用本函数，
    两边各写一套 → 迟早漂移 → 漂移的方向就是「以为改了，其实没改」。
    """
    out: list[tuple[int, str]] = []
    # 待消费的 heredoc：(分隔符, 允许前导 TAB, 体内容是否会被展开)
    pending: list[tuple[str, bool, bool]] = []

    for n, line in enumerate(text.splitlines(), 1):
        if pending:
            word, allow_tabs, expanded = pending[0]
            candidate = line.lstrip("\t") if allow_tabs else line
            if candidate.strip() == word:
                pending.pop(0)
                continue  # 终止行本身不是内容
            if expanded:
                out.append((n, line))
            continue

        if line.strip().startswith("#"):
            continue  # 注释不是代码

        out.append((n, line))

        for m in HEREDOC_RE.finditer(line):
            pending.append(
                (m.group("word"), bool(m.group("dash")), m.group("q") == "")
            )

    return out


def extract_run_blocks(text: str) -> list[tuple[int, str]]:
    """从 workflow YAML 里取出所有 `run:` 块的内容（带块首行号）。

    判定规则（够用即可，不追求完整 YAML 解析）：
      · `run: |` / `run: >` 及其带 chomping 指示的变体 → **块**，
        块体是其后**缩进更深**的那些行；
      · `run: <单行>` → **单行**。

    返回 [(块首行号, 块内容)]；块首行号是块体第一行在原文件里的 1 基行号。
    """
    lines = text.splitlines()
    out: list[tuple[int, str]] = []
    i = 0
    n = len(lines)
    while i < n:
        line = lines[i]
        m = RUN_BLOCK_RE.match(line)
        if m:
            indent = len(m.group(1))
            i += 1
            start = i + 1  # 块体首行（1 基）
            body: list[str] = []
            while i < n:
                cur = lines[i]
                if cur.strip() and (len(cur) - len(cur.lstrip())) <= indent:
                    break
                body.append(cur)
                i += 1
            out.append((start, "\n".join(body)))
            continue
        m2 = RUN_INLINE_RE.match(line)
        if m2 and not m2.group(1).startswith("|"):
            out.append((i + 1, m2.group(1)))
        i += 1
    return out


def shell_code_lines_in_workflow(text: str) -> list[tuple[int, str]]:
    """workflow 文件里所有「会被 shell 展开」的行（**绝对**行号）。"""
    out: list[tuple[int, str]] = []
    for start, block in extract_run_blocks(text):
        for rel_no, line in shell_code_lines(block):
            out.append((start + rel_no - 1, line))
    return out


def scan_line(line: str, where: str, lineno: int) -> list[tuple[str, int, str, str]]:
    hits = []
    for m in BAD_RE.finditer(line):
        hits.append((where, lineno, m.group(0), line.strip()))
    return hits


def iter_code_lines(root: str):
    """遍历全仓「会被 shell 展开」的代码行，产出 (位置, 行号, 行文本)。

    ⚠️ **判定范围只在这里定义一次** —— 两条检查（`$VAR` + 多字节字符、
    直接执行 `.sh`）必须扫**完全相同**的行集；两处各写一套 →
    迟早漂移 → 漂移的方向就是「以为都守住了，其实有一条没扫到」。
    """
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for fn in sorted(filenames):
            fp = os.path.join(dirpath, fn)
            rel = os.path.relpath(fp, root).replace(os.sep, "/")
            if fn.endswith(".sh"):
                try:
                    with open(fp, "r", encoding="utf-8") as fh:
                        text = fh.read()
                except (OSError, UnicodeDecodeError):
                    continue
                for lineno, line in shell_code_lines(text):
                    yield rel, lineno, line
            elif rel.startswith(".github/workflows/") and fn.endswith((".yml", ".yaml")):
                try:
                    with open(fp, "r", encoding="utf-8") as fh:
                        text = fh.read()
                except (OSError, UnicodeDecodeError):
                    continue
                for lineno, line in shell_code_lines_in_workflow(text):
                    yield f"{rel} (run 块)", lineno, line


def collect(root: str) -> list[tuple[str, int, str, str]]:
    hits: list[tuple[str, int, str, str]] = []
    for where, lineno, line in iter_code_lines(root):
        hits.extend(scan_line(line, where, lineno))
    return hits


def note_sh_assignment(line: str, sh_vars: dict[str, str]) -> None:
    """记下「被赋成 `.sh` 路径」的变量名 → 它指向的那个路径。

    为什么要记：命令词写成 `"$GRADLE_WRAPPER"` 时，字面量判据看不见 `.sh` ——
    而它**确实**是在直接执行一个 100644 的脚本（Linux runner 上 = Permission denied）。
    """
    m = SH_ASSIGN_RE.match(line)
    if not m:
        return
    value = m.group(2).strip()
    value = value.rstrip("\\").strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        value = value[1:-1]
    if value.endswith(".sh"):
        sh_vars[m.group(1)] = value


def collect_direct_exec(root: str) -> list[tuple[str, int, str, str]]:
    """「直接执行 `.sh`」的命中点。

    ⚠️ **变量间接也算**（2026-11-10 实踩）：只认字面量 `.sh` 时，
       `GRADLE_WRAPPER="...gradlew.sh"` + `"$GRADLE_WRAPPER" ...` 能从门禁底下穿过去，
       而它在 ubuntu runner 上就是 `Permission denied`。
    """
    hits: list[tuple[str, int, str, str]] = []
    sh_vars: dict[str, str] = {}
    current_where: str | None = None
    for where, lineno, line in iter_code_lines(root):
        if where != current_where:
            # 换文件了 → 变量作用域重置
            current_where = where
            sh_vars = {}
        note_sh_assignment(line, sh_vars)
        for word in direct_exec_commands(line, sh_vars):
            hits.append((where, lineno, word, line.strip()))
    return hits


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(
        description="Shell 可移植性守卫：$VAR 不许紧跟非 ASCII 字符"
    )
    ap.add_argument("--root", required=True, help="仓库根目录")
    args = ap.parse_args(argv)

    root = os.path.abspath(args.root)
    hits = collect(root)
    exec_hits = collect_direct_exec(root)

    print(f"[INFO] 扫描仓库：{root}")
    if not hits:
        print("[PASS] Shell 代码里没有「$VAR + 多字节字符」的写法")
        print("       · `$VAR` 紧跟非 ASCII 字符时，bash 会把那个字符吃进变量名")
        print("       · 症状：macOS runner 上 `set -u` 报「unbound variable」，本机却全绿")
        print("       · 唯一稳的写法是 `${VAR}`")
        print("       · 注释不参与判定；无引号的 heredoc 体参与判定（它会被展开）")
    else:
        print(f"[FAIL] 发现 {len(hits)} 处「$VAR 紧跟多字节字符」的写法：", file=sys.stderr)
        for where, lineno, frag, line in hits:
            print(f"       - {where}:{lineno}", file=sys.stderr)
            print(f"         命中 {frag!r}", file=sys.stderr)
            print(f"         {line}", file=sys.stderr)
        print(
            "[FAIL] 这些写法在本机（Git Bash）不炸，但在 macOS runner 上会炸"
            "（bash 会把多字节字符吃进变量名 → set -u 报 unbound variable）。"
            "改成 `${VAR}` 即可。",
            file=sys.stderr,
        )

    if not exec_hits:
        print("[PASS] Shell 代码里没有「直接执行 .sh」的写法")
        print("       · 仓里的 `.sh` 一律是 100644（**没有可执行位**）")
        print("       · 直接执行在 macOS / Linux runner 上会报 `Permission denied`")
        print("       · 一律用 `bash <脚本>` 调用（调用方式才是稳定的那个）")
    else:
        print(
            f"[FAIL] 发现 {len(exec_hits)} 处「直接执行 .sh」的写法：",
            file=sys.stderr,
        )
        for where, lineno, frag, line in exec_hits:
            print(f"       - {where}:{lineno}", file=sys.stderr)
            print(f"         命中 {frag!r}", file=sys.stderr)
            print(f"         {line}", file=sys.stderr)
        print(
            "[FAIL] 这些写法在本机（Git Bash / Windows）看不出来 —— "
            "仓里的 `.sh` 一律是 100644（没有可执行位，从 Windows 提交的新脚本"
            "默认就是 644），而 macOS / Linux runner 上**直接执行**它会报 "
            "`Permission denied`（2026-10-31 第六次真跑）。"
            "改成 `bash <脚本>` 即可。",
            file=sys.stderr,
        )

    return 1 if (hits or exec_hits) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
