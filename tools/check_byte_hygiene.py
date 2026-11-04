#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""字节卫生守卫 —— **内容**判工作区，**行尾与跟踪状态**判索引。

为什么要有这道守卫
------------------
本仓的「跨平台确定性」硬要求是：同一份输入在 Linux / macOS / Windows
三个 runner 上产出**逐字节相同**的 `plan.bin`。字节级的脏东西（编码符号、
行尾、末尾换行）会**静默地**破坏这条要求：

  · **BOM** → `sh` 把 BOM 当命令的一部分 → `syntax error near unexpected
    token`；PowerShell 无 BOM 时按本地代码页读 → 中文乱码 → 语法错误。
  · **CRLF** → `set -eu\\r` 这种「看起来对」的写法在某些实现下变成
    「命令名带 \\r」→ 找不到命令。
  · **U+FFFD** → 编码已经被破坏过一轮，只是坏在了**看不见**的地方。
  · **末尾无换行** → `cat a b > c` 这类拼接会少一个换行。

## 「工作区」还是「索引」？—— 分开判
------------------------------------
  · **内容规则**（BOM / UTF-8 / U+FFFD / NUL / 末尾换行）判**工作区文件** ——
    这些规则与行尾无关，与平台无关；而判工作区才有**提交前**的语义：
    文件还没 `git add`，守卫就该报红，而不是等它进了提交再由 CI 报红。
    （CI 上工作区 == HEAD，两者等价。）
  · **行尾规则**（R2）与**跟踪状态**（R1）判**索引** ——
    工作区的行尾是「属性 + 平台」推导出来的（`.gitattributes` 的
    `eol=crlf` 会让 Windows 上检出成 CRLF），它**不是仓库的属性**；
    **索引 blob 才是入库的内容**。

真源是 `.gitattributes`
---------------------
「哪些文件是文本、它们的行尾该是什么」不在本文件里写死，而是**问 git**：
`git ls-files --eol` 直接给出每个文件在索引 / 工作区的实际行尾与生效属性。
→ 判定范围不会和 `.gitattributes` 漂移。

规则
----
  R1  已跟踪、却被 `.gitignore` 忽略的文件 → **索引与忽略规则漂移**
      （忽略规则形同虚设，而且下一个 `git add -A` 的人会一脸莫名其妙）
  R2  文本文件的索引行尾必须是 LF（不得 CRLF / mixed）
  R3  文本文件的 BOM 数量必须等于期望值（默认 0；`install.ps1` 为 1）
  R4  文本文件必须是合法 UTF-8
  R5  文本文件不得含 U+FFFD
  R6  文本文件不得含 NUL 字节
  R7  文本文件末尾必须有换行
  R8  `golden/` 下**不得有被 `.gitignore` 忽略的路径**
      （语料被忽略 → 它**不会进仓** → 依赖它的测试在 CI 上根本跑不起来；
        而 `git status` **看不见**被忽略的文件、`git add -A` 也**不添加**它们
        → 整块语料**静默**地缺了一块，没有任何一处会报红。
        本仓真的踩过：`.gitignore` 里给 Gradle 输出目录写的 `build/`
        把 `golden/build/`（plan 构建器的冻结字节契约语料）一并吞掉 →
        `crates/ro-build/tests/golden_build.rs` 与
        `crates/ro-cli/tests/process_determinism.rs` 在 CI 上直接 panic
        「cannot read .../golden/build/manifest.json」。）

守卫自保
--------
  `checked > 0` —— **空转不算通过**。
  一个「扫了 0 个文件」的守卫返回 0，看起来和「全部检查通过」一模一样。
  （本机真的踩过：只扫 `git status --porcelain` 的卫生脚本，在两仓都提交
  之后打印 `checked files: 0` + `byte hygiene: OK`。）

用法
----
  python3 tools/check_byte_hygiene.py --root <仓库根目录>
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys

# ---------------------------------------------------------------------------
# BOM 期望值
#
# **数量也写死**，不是「有就行」。
#
#   install.ps1 → 恰好 1 个
#       PowerShell 5.1（Windows 自带的那个）只在文件带 UTF-8 BOM 时才按
#       UTF-8 解码，否则按**本地代码页**（中文 Windows 是 GBK）→ 中文全乱码
#       → 直接语法错误。这不是风格偏好，是运行时的硬性事实。
#       真源：`tools/check_install_script.py` 的断言 11（也要求「恰好一个」）。
#
# ⚠️ 为什么必须判「恰好」：只判「有 BOM」的话，**两个** BOM 一样放行。
#    实测 `install.ps1` 确实曾经是**双 BOM**（EF BB BF EF BB BF），
#    而门禁一路报绿 —— 因为「startswith(BOM)」对两个 BOM 同样成立。
#    PowerShell 5.1 会**容忍**前导 U+FEFF（实测 `ScriptBlock::Create`
#    与 `Parser::ParseFile` 都通过），所以它当时**没炸** ——
#    但那是运气，不是设计。
# ---------------------------------------------------------------------------
BOM_EXPECTED = {
    "install.ps1": 1,
}

# `git ls-files --eol -z` 的一行：
#     i/lf    w/lf    attr/text eol=lf       <TAB>README.md<NUL>
# 前三个字段用空白分隔，`attr/` 之后的整段是**生效属性列表**（空白分隔）。
EOL_RECORD_RE = re.compile(r"^(?P<i>\S+)\s+(?P<w>\S+)\s+attr/(?P<attrs>.*)$")


class GitError(RuntimeError):
    pass


def run_git(root: str, args: list[str], stdin: bytes | None = None) -> bytes:
    proc = subprocess.run(
        ["git", "-C", root] + args,
        input=stdin,
        capture_output=True,
    )
    if proc.returncode != 0:
        raise GitError(
            "git %s 失败（%d）：%s"
            % (" ".join(args), proc.returncode,
               proc.stderr.decode("utf-8", "replace").strip())
        )
    return proc.stdout


def list_tracked(root: str) -> list[str]:
    out = run_git(root, ["ls-files", "-z"])
    return [p for p in out.decode("utf-8", "surrogateescape").split("\0") if p]


def list_untracked(root: str) -> list[str]:
    """未跟踪、且**没被忽略**的文件 —— 也就是「下一批要进仓的东西」。

    `--exclude-standard` 把 `.gitignore` 命中的排除掉（它们根本不会被提交）。
    这些文件**必须**一起查：否则一个带 BOM 的新脚本能一路躲到提交里，
    等 CI 报红时它已经是仓库的一部分了。
    """
    out = run_git(root, ["ls-files", "--others", "--exclude-standard", "-z"])
    return [p for p in out.decode("utf-8", "surrogateescape").split("\0") if p]


def eol_info(root: str) -> dict[str, tuple[str, str, list[str]]]:
    """每个已跟踪文件的 (索引行尾, 工作区行尾, 生效属性列表)。"""
    out = run_git(root, ["ls-files", "--eol", "-z"])
    info: dict[str, tuple[str, str, list[str]]] = {}
    # 记录之间用 NUL 分隔；每条记录内部，路径前是 TAB。
    for rec in out.split(b"\0"):
        if not rec:
            continue
        left, _, path_b = rec.partition(b"\t")
        if not path_b:
            # 没有 TAB —— 说明这不是一条 `--eol` 记录（正常不会发生）。
            continue
        left_s = left.decode("utf-8", "replace")
        path = path_b.decode("utf-8", "surrogateescape")
        m = EOL_RECORD_RE.match(left_s)
        if not m:
            continue
        i_eol = m.group("i")[2:] if m.group("i").startswith("i/") else m.group("i")
        w_eol = m.group("w")[2:] if m.group("w").startswith("w/") else m.group("w")
        attrs = m.group("attrs").split()
        info[path] = (i_eol, w_eol, attrs)
    return info


def ignored_tracked(root: str, tracked: list[str]) -> list[str]:
    """既被跟踪、又被 .gitignore 规则命中的文件。

    `--no-index` 让 git **无视跟踪状态**去套忽略规则 —— 否则已跟踪的文件
    根本不会被规则命中，这条漂移就永远看不见。

    ⚠️ **`-z` 同时切换输入和输出**：加了 `-z` 之后，`--stdin` 读的路径
       也必须是 **NUL 分隔**的。传换行分隔的话，git 会把**整份清单当成
       一个路径** → 输出看起来「所有文件都被忽略了」。
       （这个坑真踩过：守卫第一次跑出来是一份几百行的假阳性清单。）
    """
    if not tracked:
        return []
    stdin = ("\0".join(tracked) + "\0").encode("utf-8", "surrogateescape")
    proc = subprocess.run(
        ["git", "-C", root, "check-ignore", "--no-index", "--stdin", "-z"],
        input=stdin,
        capture_output=True,
    )
    # check-ignore 的退出码：0 = 至少有一个被忽略；1 = 一个都没有。
    # 「一个都没有」是**正常结果**，不是错误 → 不能当成失败抛出去。
    if proc.returncode not in (0, 1):
        raise GitError(
            "git check-ignore 失败（%d）：%s"
            % (proc.returncode,
               proc.stderr.decode("utf-8", "replace").strip())
        )
    return [p for p in proc.stdout.decode("utf-8", "surrogateescape").split("\0") if p]


def ignored_under(root: str, prefix: str) -> list[str]:
    """工作区里存在、却被 `.gitignore` 忽略的路径（限定在 `prefix` 之下）。

    用 `git ls-files --others --ignored --exclude-standard` 列**未跟踪且被忽略**的
    文件 —— 正是「它不会被 `git add -A` 收进去、也不会被 `git status` 显示」的那一批。

    ⚠️ **必须把范围收窄到 `prefix`**：
       全仓的忽略文件有八千多个（Gradle / Swift / node 的构建产物），
       全列出来既慢又吵；而本规则要守的是「**语料**被吞掉」，
       范围就是 `golden/`。
    """
    out = run_git(
        root,
        ["ls-files", "--others", "--ignored", "--exclude-standard", "-z", "--", prefix],
    )
    return [p for p in out.decode("utf-8", "surrogateescape").split("\0") if p]


def read_blobs(root: str, paths: list[str]) -> dict[str, bytes | None]:
    """读索引里的 blob 内容（`:路径` 语法 = 取 stage 0 的版本）。"""
    if not paths:
        return {}
    stdin = ("\n".join(":" + p for p in paths) + "\n").encode("utf-8", "surrogateescape")
    out = run_git(root, ["cat-file", "--batch"], stdin=stdin)

    blobs: dict[str, bytes | None] = {}
    pos = 0
    for path in paths:
        nl = out.find(b"\n", pos)
        if nl < 0:
            blobs[path] = None
            break
        header = out[pos:nl].decode("utf-8", "replace")
        pos = nl + 1
        parts = header.split()
        if len(parts) < 3 or parts[1] != "blob":
            # `missing` / `ambiguous` 之类 —— 没有可读内容。
            blobs[path] = None
            continue
        size = int(parts[2])
        blobs[path] = out[pos:pos + size]
        pos += size + 1  # 内容后面还有一个换行
    return blobs


def is_text_file(i_eol: str, attrs: list[str]) -> bool:
    """这个文件在 git 眼里是文本吗？"""
    if "binary" in attrs:
        return False
    if "-text" in attrs:
        return False
    if i_eol == "-text":
        # git 自己判定它是二进制（`text=auto` + 含 NUL 字节）。
        return False
    return True


def count_bom(data: bytes) -> int:
    n = 0
    while data.startswith(b"\xef\xbb\xbf"):
        n += 1
        data = data[3:]
    return n


def check(root: str) -> tuple[list[str], list[str], int]:
    """返回 (失败列表, 说明列表, 检查到的文本文件数)。"""
    failures: list[str] = []
    notes: list[str] = []
    untracked_text = 0

    tracked = list_tracked(root)
    if not tracked:
        return (["仓库里没有已跟踪的文件 —— 守卫空转，不算通过"],
                ["守卫空转：一个文件都没检查"], 0)

    # R1 —— 索引与忽略规则漂移
    drifted = ignored_tracked(root, tracked)
    for path in sorted(drifted):
        failures.append("%s：已跟踪，却被 .gitignore 忽略"
                        "（忽略规则对它形同虚设；`git rm --cached` 掉它）" % path)

    # R8 —— 语料被忽略规则吞掉（因而不会进仓）
    for path in sorted(ignored_under(root, "golden/")):
        failures.append(
            "%s：golden/ 下的**语料**被 .gitignore 忽略了 —— "
            "它不会进仓，依赖它的测试在 CI 上根本跑不起来"
            "（在 .gitignore 里显式放行，例如 `!golden/<dir>/`）" % path)

    eol = eol_info(root)
    text_paths = []
    for path in tracked:
        i_eol, _w_eol, attrs = eol.get(path, ("?", "?", []))
        if is_text_file(i_eol, attrs):
            text_paths.append(path)

    # R2 —— 索引行尾必须是 LF
    for path in text_paths:
        i_eol = eol[path][0]
        # `none` = 空文件（没有行尾可言）；`?` = 拿不到信息（不猜）。
        if i_eol in ("lf", "none", "?"):
            continue
        failures.append(
            "%s：索引里的行尾是 %s（文本文件必须是 LF）" % (path, i_eol))

    blobs = read_blobs(root, text_paths)

    for path in text_paths:
        # 内容判**工作区**（提交前语义）；工作区没有这个文件时才退回索引 blob。
        data = None
        src = None
        full = os.path.join(root, path)
        if os.path.isfile(full):
            try:
                with open(full, "rb") as fh:
                    data = fh.read()
                src = "工作区"
            except OSError:
                data = None
        if data is None:
            data = blobs.get(path)
            src = "索引"
        if data is None:
            failures.append("%s：读不到内容（工作区与索引都没有）" % path)
            continue
        if not data:
            continue

        # R3 —— BOM 数量
        want = BOM_EXPECTED.get(path, 0)
        got = count_bom(data)
        if got != want:
            failures.append(
                "%s：UTF-8 BOM 数量是 %d（期望 %d）" % (path, got, want))

        # R4 —— 合法 UTF-8
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError as exc:
            failures.append("%s：不是合法 UTF-8（%s）" % (path, exc))
            continue

        # R5 —— U+FFFD
        if "\ufffd" in text:
            idx = text.index("\ufffd")
            failures.append(
                "%s：含 U+FFFD，位置 %d：%r"
                % (path, idx, text[max(0, idx - 30):idx + 30]))

        # R6 —— NUL 字节
        if b"\x00" in data:
            failures.append("%s：文本文件里出现了 NUL 字节" % path)

        # R7 —— 末尾换行
        if not data.endswith(b"\n"):
            failures.append("%s：文件末尾没有换行（来源：%s）" % (path, src))

    # ---- 未跟踪但没被忽略的文件（= 下一批要进仓的东西）----------------------
    #
    # 同样只判**内容**规则：它们还不在索引里，没有「索引行尾」可言
    # （`git add` 会按 `text=auto eol=lf` 归一化，行尾天然是 LF）。
    # 二进制判定沿用 git 的启发式：含 NUL 字节 → 不按文本扫。
    untracked = list_untracked(root)
    for path in untracked:
        full = os.path.join(root, path)
        if not os.path.isfile(full):
            continue
        try:
            with open(full, "rb") as fh:
                data = fh.read()
        except OSError:
            continue
        if not data:
            continue
        if b"\x00" in data:
            continue  # 二进制 —— 不该被文本规则扫

        want = BOM_EXPECTED.get(path, 0)
        got = count_bom(data)
        if got != want:
            failures.append(
                "%s（未跟踪）：UTF-8 BOM 数量是 %d（期望 %d）"
                % (path, got, want))
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError as exc:
            failures.append("%s（未跟踪）：不是合法 UTF-8（%s）" % (path, exc))
            continue
        if "\ufffd" in text:
            idx = text.index("\ufffd")
            failures.append(
                "%s（未跟踪）：含 U+FFFD，位置 %d：%r"
                % (path, idx, text[max(0, idx - 30):idx + 30]))
        if not data.endswith(b"\n"):
            failures.append("%s（未跟踪）：文件末尾没有换行" % path)
        untracked_text += 1

    if not failures:
        notes.append("已跟踪文件 %d 个（文本 %d 个 / 二进制 %d 个）"
                     % (len(tracked), len(text_paths),
                        len(tracked) - len(text_paths)))
        if untracked_text:
            notes.append("另有 %d 个未跟踪（未被忽略）的文件也一并检查了"
                         % untracked_text)
    return failures, notes, len(text_paths) + untracked_text


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="字节卫生守卫")
    ap.add_argument("--root", required=True, help="仓库根目录")
    args = ap.parse_args(argv)

    root = os.path.abspath(args.root)
    print("[INFO] 扫描仓库：%s" % root)

    failures, notes, checked = check(root)

    for note in notes:
        print("[INFO] %s" % note)

    # 守卫自保 —— 空转不算通过。
    if checked <= 0 and not failures:
        print("[FAIL] 守卫空转：检查到的文本文件数为 0 —— 这不算通过",
              file=sys.stderr)
        return 1

    if failures:
        print("[FAIL] 字节卫生检查发现 %d 处问题：" % len(failures),
              file=sys.stderr)
        for f in failures:
            print("       - %s" % f, file=sys.stderr)
        print(
            "[FAIL] 字节卫生是真源级要求：编码符号 / 行尾 / 末尾换行会静默地"
            "破坏「跨平台确定性」。修法见 tools/check_byte_hygiene.py 的规则说明。",
            file=sys.stderr,
        )
        return 1

    print("[PASS] 字节卫生检查通过（编码 / 行尾 / 末尾换行 / 索引一致性）")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
