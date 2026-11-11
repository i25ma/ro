#!/usr/bin/env python3
# =============================================================================
# 发布计划门禁 —— 核对 `release-targets.json` 与 `release.yml` 的一致性，
# 并断言**产物之间的环境依赖是单向解耦的**。
#
# ## 它要挡住的具体事故
# ----------------------
# 曾经 `collect` job 写着 `needs: [build, xcframework]` 且**没有** `if`。
# 后果：`ro-cli` 的 **Windows** 产物要等 **macOS** 上的 iOS 构建 ——
# 而 Windows 机器上**根本没有 Xcode**。Xcode 一坏，Windows 的发布就没了。
#
# 这类耦合不会自己暴露：workflow 跑得好好的，直到某天 macOS runner 的
# Xcode 升级了。于是它必须由一道**机械守卫**盯着。
#
# ## 判定的核心：硬依赖 vs 软依赖
# --------------------------------
# GitHub Actions 里 `needs` 是一条边，但这条边**可以被 `if` 豁免**：
#
#     needs: [build, xcframework]
#     if: always() && needs.build.result == 'success'
#
# 这里 `build` 是**硬依赖**（`if` 明确要求它成功），
# 而 `xcframework` 是**软依赖**（`if` 没提它，它成败都无所谓）。
#
# 所以一条边是硬的，当且仅当：
#   · job 没有 `if`；或
#   · `if` 里不含 `always()`；或
#   · `if` 里含 `always()` **且**约束了这个依赖的结果（`needs.<name>.result`）。
#
# ## 独立性规则
# ------------
# 对产物 A（由 job P 发布），令 hard(P) = 从 P 出发沿**硬边**可达的 job 集合。
# 若另一个产物 B 的构建 job ∈ hard(P)，则要求 **A 的环境需求 ⊇ B 的环境需求**
# —— 也就是「A 的机器上顺手能做的活，才可以放在 A 的关键路径上」。
#
# 这条规则正好表达用户的要求：
#   · Windows 的 ro-cli 的 `requires` 不含 `xcode`，
#     所以 `xcframework` 绝不能出现在 hard(collect) 里；
#   · iOS 产物的 `requires` 含 `rust`（也有），所以 CLI 的 `build` 出现在
#     hard(collect) 里是允许的（macOS runner 上本来就有 rust）。
#
# ## 渠道模型与「处理逻辑一致」
# --------------------------------
# 用户的要求是：**不同平台产物的处理逻辑应该是一致的**，
# 尤其是 **Windows 与 Linux 的支持必须一致**，
# 而 **macOS 仅仅针对 Apple 渠道**。
#
# 这三句话在门禁里落成三组断言：
#
#   规则一（处理逻辑一致）
#     所有 CLI 产物的 `kind` / `requires` / `built_by` / `published_by` /
#     `verified_by` / `required` / `archive_format` 必须**逐项相同**。
#     差别只允许出现在「哪台机器、什么 target、产物叫什么」上。
#     —— 这正是「Windows 与 Linux 的支持必须一致」的机械形态。
#     早先它们并不一致，两处都真实发生过：
#       · Windows 归档走 `python shutil.make_archive`（zip），Linux 走 `tar -czf`；
#       · verify 只验 Linux 的产物 —— Windows 的产物**签了名却从不被验**。
#
#   规则二（Apple 专属工具链的边界）
#     `channels.<渠道>.exclusive_tools` 是该渠道的**特权工具**。
#     一个渠道的产物**不得**要求别的渠道的特权工具。
#     —— 这正是「macOS 仅仅针对 Apple 渠道」的机械形态：
#     Xcode / SwiftPM / ditto 是 apple 渠道的特权，不得外溢到通用渠道。
#
#   规则三（发布路径上不得有渠道倒灌）
#     通用渠道产物的发布路径（沿硬边）上，不得出现 apple 渠道产物的构建 job。
#
# 门禁还要核对 workflow 本身：
#   · build 矩阵每一项与声明逐字段相符（os / target / binary / archive）；
#   · build job 里**不得**出现按 `runner.os` 的分支 —— 归档方式不按平台分叉；
#   · verify job 必须**覆盖每一个产物** —— 签了名却没人验签，等于没签；
#   · **公开透明日志的开关必须由仓库可见性驱动** —— 私有期写死 true/false
#     迟早会被忘掉，而漏改的后果是仓库身份被永久写进公开索引。
#
# ## 发布版本：唯一真源 + tag 必须与它一致
# ---------------------------------------------
# 版本真源 = `Cargo.toml` 的 `[workspace.package] version`。
#
# 「tag 是对外的名字，版本是仓里的事实」—— 两者可能悄悄错开，
# 而错开的失败形态是**静默**的：产物照发，名字是 v0.1.0，内容却不是。
# 所以它落成三组断言：
#
#   · 断言 15：版本**格式**合法（三段式 `x.y.z`，且不是 `0.0.0`）；
#   · 断言 16：release.yml 的 build 作业必须在 checkout 之后**当场**校验
#     tag 与真源一致**并且**校验「版本大于已发布的最高版本」，
#     不一致就 `exit 1`；
#   · 断言 17：仓里**其它声明同一个版本**的地方必须与真源一致
#     （跨仓契约 crate 的清单、SBOM 门禁的 `--subject-version`）。
#
# ⚠️ **约定变更（2026-11-12）**：原先的约定是「首个 tag = v0.1.0，之后
# **只递增小版本、补丁号恒为 0**」，由断言 15 用正则 `^\d+\.\d+\.0$` 守着。
# 那条约定**已退役** —— v0.1.0 已经是公开发布过的版本，之后要发**补丁版**
# （v0.1.1），留着它会把合法的发布判红。
#
# 退役是有代价的：「只递增小版本」从此**没有机械保证**。补上的守卫是
# **单调性** —— 版本必须严格大于仓里已发布的最高版本（守在 release.yml 的
# 版本闸里，也就是**发布的那一刻**）。「版本不能倒退」原本也不在断言 15 的
# 射程内（它只看格式），但它才是那条约定真正想防的东西：**补上它比保留
# 「补丁号恒为 0」更强** —— 补丁号恒为 0 挡不住「把 0.2.0 退回 0.1.0」。
#
# 退出码：0 = 全部通过；1 = 有断言失败。
# =============================================================================
from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import subprocess
import sys

# Windows 控制台默认走本地代码页（GBK），中文输出会抛 UnicodeEncodeError ——
# **门禁脚本崩掉等于门禁不存在**，所以这里强制 UTF-8。
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):  # pragma: no cover
        pass


class PlanError(RuntimeError):
    pass


# -----------------------------------------------------------------------------
# 极简 YAML job 图解析
#
# 为什么不直接用 PyYAML：CI runner 上不一定装了，而门禁**不能**因为环境差异
# 而改变判定。这里只解析本仓库需要的那一小片结构：
# job 名 / needs / if / runs-on / strategy.matrix / upload-artifact 的 name。
# -----------------------------------------------------------------------------
JOB_RE = re.compile(r"^  ([A-Za-z0-9_.-]+):\s*(.*)$")
KEY_RE = re.compile(r"^    ([A-Za-z0-9_.-]+):\s*(.*)$")
LIST_RE = re.compile(r"^      -\s*(.+?)\s*$")
DEEP_KEY_RE = re.compile(r"^        ([A-Za-z0-9_.-]+):\s*(.*)$")
MATRIX_ENTRY_RE = re.compile(r"^          -\s*([A-Za-z0-9_.-]+):\s*(.*)$")
MATRIX_FIELD_RE = re.compile(r"^            ([A-Za-z0-9_.-]+):\s*(.*)$")


class Job:
    def __init__(self, jid: str):
        self.id = jid
        self.needs: list[str] = []
        self.if_expr: str | None = None
        self.runs_on: str | None = None
        self.upload_names: list[str] = []
        self.matrix: list[dict] = []
        self.lines: list[str] = []
        # 作业级 `env:` 的键（值另存，见 env_values）。
        #
        # 为什么需要它：断言 19 判「调用 `gh release` 的步骤能不能拿到
        # GH_TOKEN」—— 而那个 token 既可能给在**步骤级** env，也可能给在
        # **作业级** env。两个位置都得认。
        self.env_keys: set[str] = set()
        self.env_values: dict[str, str] = {}
        # 每个 `run:` 块的正 —— 用来判断「这个 job 里有没有按平台分叉」
        self.run_blocks: list[str] = []

    def __repr__(self) -> str:  # pragma: no cover
        return f"<Job {self.id} needs={self.needs} if={self.if_expr!r}>"


RUN_RE = re.compile(r"^(\s*)run:\s*[|>][-+]?\s*$")


def extract_run_blocks(lines: list[str]) -> list[str]:
    """取出 job 里所有 `run:` 块（块体的缩进比 `run:` 更深）。

    用途：断言「build job 里没有按 `runner.os` 的分支」。
    早先 Windows 归档走 `python shutil.make_archive`、其余走 `tar -czf`，
    就是这样一个 `if [ "${{ runner.os }}" = "Windows" ]` 分支造成的 ——
    而它当时没有任何守卫，于是「Windows 与 Linux 处理不一致」长期无人察觉。
    """
    blocks: list[str] = []
    i = 0
    n = len(lines)
    while i < n:
        m = RUN_RE.match(lines[i])
        if not m:
            i += 1
            continue
        indent = len(m.group(1))
        j = i + 1
        body: list[str] = []
        while j < n:
            cur = lines[j]
            if not cur.strip():
                body.append("")
                j += 1
                continue
            cur_indent = len(cur) - len(cur.lstrip())
            if cur_indent <= indent:
                break
            # 注释不是逻辑 —— 门禁要扫的是**行为**，不是散文。
            # 我们自己的注释里会写「早先这里按 `runner.os` 分叉」这种句子，
            # 那句话会让「不得出现 runner.os」这条断言误报自己。
            if cur.strip().startswith("#"):
                j += 1
                continue
            body.append(cur)
            j += 1
        blocks.append("\n".join(body))
        i = j
    return blocks


def logical_commands(text: str) -> list[str]:
    """把 `run:` 块里用**反斜杠续行**的命令拼成「逻辑命令」列表。

    为什么需要它：workflow 里的多行命令长这样 ——

        cosign sign-blob --yes --bundle
          --tlog-upload="$REPO_IS_PUBLIC"
          out.sigstore.json artifact.bin

    逐行看是三行，断言「这条命令带了 --tlog-upload」就必须先把它们拼起来，
    否则断言只能看见第一行，会**假绿**。
    """
    cmds: list[str] = []
    cur: list[str] = []
    for raw in text.splitlines():
        line = raw.rstrip()
        # 注释不是逻辑 —— 门禁要扫的是**行为**，不是散文。
        # 我们自己的注释里会写「早先这里按 `runner.os` 分叉」「这里**没有**
        # `--certificate-identity-regexp`」这类句子，把它们当命令会**误判**。
        if line.strip().startswith("#"):
            continue
        if not line.strip():
            if cur:
                cmds.append(" ".join(cur))
                cur = []
            continue
        if line.endswith("\\"):
            cur.append(line[:-1].strip())
            continue
        cur.append(line.strip())
        cmds.append(" ".join(cur))
        cur = []
    if cur:
        cmds.append(" ".join(cur))
    return cmds


class Step:
    """一个 workflow 步骤。

    为什么需要它：断言 13 / 14 要区分「公开期分支」与「私有期分支」，
    而这两者的区别落在**步骤级的 `if:`** 上 —— 只看 job 级的 `if:` 分不出来。
    """

    def __init__(self) -> None:
        self.name: str = ""
        self.uses: str = ""
        self.id: str = ""
        self.if_expr: str | None = None
        self.run_text: str = ""
        self.raw: list[str] = []
        # 步骤级 `env:` 的键与值（断言 19 要用）。
        self.env_keys: set[str] = set()
        self.env_values: dict[str, str] = {}
        # 步骤级 `with:` 的键与值（断言 16 要用：`fetch-depth`）。
        self.with_values: dict[str, str] = {}

    def __repr__(self) -> str:  # pragma: no cover
        return f"<Step {self.name!r} if={self.if_expr!r}>"


STEP_HEAD_RE = re.compile(r"^      - (.*)$")
STEP_KEY_RE = re.compile(r"^        ([A-Za-z0-9_.-]+):\s*(.*)$")


def parse_steps(lines: list[str]) -> list["Step"]:
    """把一个 job 的步骤解析出来。

    只解析本仓库需要的那一小片结构：步骤名、步骤级 `if:`、`run:` 块体。
    不用 PyYAML 的理由与 `parse_jobs` 相同 —— 门禁不能因为环境差异改变判定。
    """
    steps: list[Step] = []
    cur: Step | None = None
    i = 0
    n = len(lines)
    while i < n:
        ln = lines[i]
        m = STEP_HEAD_RE.match(ln)
        if m:
            cur = Step()
            steps.append(cur)
            cur.raw.append(ln)
            head = m.group(1)
            mh = re.match(r"^(name|uses|id):\s*(.*)$", head)
            if mh:
                setattr(cur, mh.group(1), _strip_quotes(mh.group(2)))
            i += 1
            continue
        if cur is None:
            i += 1
            continue
        cur.raw.append(ln)
        m2 = STEP_KEY_RE.match(ln)
        if m2:
            key, value = m2.group(1), m2.group(2)
            if key == "if":
                cur.if_expr = value.strip()
            elif key in ("name", "uses", "id"):
                setattr(cur, key, _strip_quotes(value))
            elif key == "run" and value.strip() in ("|", ">", "|-", ">-", "|+", ">+"):
                j = i + 1
                body: list[str] = []
                while j < n:
                    body_line = lines[j]
                    if body_line.strip() and (len(body_line) - len(body_line.lstrip())) <= 8:
                        break
                    body.append(body_line)
                    j += 1
                cur.run_text = "\n".join(body)
                i = j - 1
            elif key == "with":
                # 步骤级 with：键在 10 空格缩进。
                #
                # ⚠️ 这里只取**标量**键（`fetch-depth: 0` 这类）。嵌套的
                #    映射会在遇到更深缩进时停下 —— 本门禁只需要标量，
                #    而「解析得像 YAML」不是这道门禁的职责（它刻意不用
                #    PyYAML，好让判定不随环境变）。
                #
                # ⚠️ **块内的注释行要跳过，不能当成「块结束」** ——
                #    第一版就在这里栽了：`with:` 下面先写三行注释再写
                #    `fetch-depth: 0`，而注释行不匹配键的正则 → 循环 break
                #    → with_values 是空的 → 断言说「没设 fetch-depth」，
                #    而**文件里明明设了**。
                #    → 那不是门禁的判断，是解析器的 bug；
                #    → 症状长得跟真缺陷一模一样（都是「断言红了」），
                #       所以必须**分清是哪一种**再动手。
                j = i + 1
                while j < n:
                    wline = lines[j]
                    stripped = wline.strip()
                    if not stripped or stripped.startswith("#"):
                        # 空行 / 注释行：留在块内，跳过（但仍记进 raw）。
                        cur.raw.append(wline)
                        j += 1
                        continue
                    wm = re.match(r"^          ([A-Za-z0-9_.-]+):\s*(.*)$", wline)
                    if not wm:
                        break
                    cur.raw.append(wline)
                    cur.with_values[wm.group(1)] = wm.group(2).strip()
                    j += 1
                i = j - 1
            elif key == "env":
                # 步骤级 env：键在 10 空格缩进。
                #
                # ⚠️ **必须把 env 体留在 `raw` 里** —— 既有断言（私钥口令必须
                #    来自 Secret）扫的是 `step.raw`。把体「消费」掉却没留下，
                #    那条断言就会**看不见** `secrets.COSIGN_PASSWORD` → 假红。
                j = i + 1
                while j < n:
                    em = re.match(r"^          ([A-Za-z_][A-Za-z0-9_]*):\s*(.*)$", lines[j])
                    if not em:
                        break
                    cur.raw.append(lines[j])
                    cur.env_keys.add(em.group(1))
                    cur.env_values[em.group(1)] = em.group(2).strip()
                    j += 1
                i = j - 1
        i += 1
    return steps


def _strip_quotes(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value


def parse_jobs(text: str) -> dict[str, Job]:
    lines = text.splitlines()
    start = None
    for i, ln in enumerate(lines):
        if ln.rstrip() == "jobs:":
            start = i + 1
            break
    if start is None:
        raise PlanError("release.yml 里找不到 jobs: 顶层键")

    jobs: dict[str, Job] = {}
    current: Job | None = None
    for ln in lines[start:]:
        m = JOB_RE.match(ln)
        if m and not ln.startswith("    "):
            current = Job(m.group(1))
            jobs[current.id] = current
            continue
        if current is not None:
            current.lines.append(ln)

    for job in jobs.values():
        _parse_job(job)
    return jobs


def _parse_job(job: Job) -> None:
    lines = job.lines
    i = 0
    n = len(lines)
    while i < n:
        ln = lines[i]
        m = KEY_RE.match(ln)
        if not m:
            i += 1
            continue
        key, value = m.group(1), m.group(2)
        if key == "needs":
            inline = value.strip()
            if inline.startswith("[") and inline.endswith("]"):
                job.needs = [
                    _strip_quotes(x) for x in inline[1:-1].split(",") if x.strip()
                ]
            elif inline:
                job.needs = [_strip_quotes(inline)]
            else:
                j = i + 1
                while j < n:
                    lm = LIST_RE.match(lines[j])
                    if not lm:
                        break
                    job.needs.append(_strip_quotes(lm.group(1)))
                    j += 1
                i = j - 1
        elif key == "if":
            job.if_expr = value.strip()
        elif key == "runs-on":
            job.runs_on = _strip_quotes(value)
        elif key == "env":
            # 作业级 env：键在 6 空格缩进。
            j = i + 1
            while j < n:
                em = re.match(r"^      ([A-Za-z_][A-Za-z0-9_]*):\s*(.*)$", lines[j])
                if not em:
                    break
                job.env_keys.add(em.group(1))
                job.env_values[em.group(1)] = em.group(2).strip()
                j += 1
            i = j - 1
        i += 1

    # matrix.include 的每一项：{os, target, asset, ext}
    for k, ln in enumerate(lines):
        mm = MATRIX_ENTRY_RE.match(ln)
        if not mm:
            continue
        entry = {mm.group(1): _strip_quotes(mm.group(2))}
        j = k + 1
        while j < len(lines):
            fm = MATRIX_FIELD_RE.match(lines[j])
            if not fm:
                break
            entry[fm.group(1)] = _strip_quotes(fm.group(2))
            j += 1
        job.matrix.append(entry)

    # upload-artifact 的 name
    #
    # 缩进不固定（`uses:` 在 8 空格，`with:` 的 `name:` 在 10 空格），
    # 所以按**相对缩进**找：先定位 `uses: actions/upload-artifact` 的缩进，
    # 再往后找缩进**更深**的 `name:`，遇到同级新条目就停。
    for k, ln in enumerate(lines):
        if "actions/upload-artifact" not in ln:
            continue
        uses_indent = len(ln) - len(ln.lstrip())
        j = k + 1
        while j < len(lines):
            cur = lines[j]
            if not cur.strip():
                j += 1
                continue
            indent = len(cur) - len(cur.lstrip())
            stripped = cur.strip()
            # 下一个 step（同级列表项）→ 停
            if stripped.startswith("- ") and indent <= uses_indent:
                break
            # `with:` 与 `uses:` 同缩进，属于当前 step 的一部分 → 跳过
            m2 = re.match(r"^name:\s*(.*)$", stripped)
            if m2 and indent > uses_indent:
                job.upload_names.append(_strip_quotes(m2.group(1)))
                break
            j += 1

    job.run_blocks = extract_run_blocks(lines)


def edge_is_hard(job: Job, need: str) -> bool:
    """`needs` 边是不是**硬依赖**（即：need 失败，job 就不跑）。"""
    if not job.if_expr:
        return True
    if "always()" not in job.if_expr:
        return True
    # `always()` 豁免了整体失败，但若 `if` 明确约束了某个依赖的结果，
    # 那条依赖仍然是硬的。
    return f"needs.{need}.result" in job.if_expr


def hard_reachable(jobs: dict[str, Job], start: str) -> set[str]:
    """从 start 出发，沿**硬边**可达的 job 集合（不含 start 本身）。"""
    seen: set[str] = set()
    stack = [start]
    while stack:
        cur = stack.pop()
        job = jobs.get(cur)
        if job is None:
            continue
        for need in job.needs:
            if need in seen:
                continue
            if edge_is_hard(job, need):
                seen.add(need)
                stack.append(need)
    return seen


# -----------------------------------------------------------------------------
# 发布版本的唯一真源
# -----------------------------------------------------------------------------
# 版本真源 = `Cargo.toml` 的 `[workspace.package] version`。
# 版本格式 = 三段式 `x.y.z`（断言 15）；「只递增小版本 / 补丁号恒为 0」
# 那条约定已于 2026-11-12 退役 —— 代替它的是**单调性**（断言 16）。
#
# 下面这两个读法与 `release.yml`、`scripts/check-sbom.sh` 里那段 shell
# **必须保持一致** —— 三处各写一份解析，早晚会长歪。
# 版本闸里「单调性」那段的标记 —— 断言 16 靠它确认版本闸**确实**在做
# 单调性检查（结构判定：步骤的 run 体里必须有这句）。
# ⚠️ 标记取自**报错文案**：改了文案 → 这条断言变红 → 可见（而不是静默失效）。
MONOTONIC_MARKER = "不大于已发布的最高版本"


def read_section_version(cargo_text: str, section: str) -> str | None:
    """取 Cargo.toml 里某个段的 version（`workspace.package` / `package`）。

    为什么不用 tomllib：这个门禁要能在**任何**装了 Python 3 的机器上跑
    （CI runner / 开发机 / 自检的临时目录），而 tomllib 要 3.11+。
    这里只需要一个字符串，正则足够。
    """
    m = re.search(r"^\[" + re.escape(section) + r"\]\s*$", cargo_text, re.M)
    if m is None:
        return None
    rest = cargo_text[m.end():]
    nxt = re.search(r"^\[", rest, re.M)
    body = rest[: nxt.start()] if nxt else rest
    vm = re.search(r'^version\s*=\s*"([^"]+)"', body, re.M)
    return vm.group(1) if vm else None


# -----------------------------------------------------------------------------
# 断言
# -----------------------------------------------------------------------------
def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="发布计划门禁：环境需求声明 ↔ workflow 一致性")
    ap.add_argument("--root", required=True, help="仓库根目录")
    args = ap.parse_args(argv)

    root = os.path.abspath(args.root)
    plan_path = os.path.join(root, "release-targets.json")
    wf_path = os.path.join(root, ".github", "workflows", "release.yml")

    failures: list[str] = []
    passes: list[str] = []

    def check(ok: bool, label: str, detail: str = "") -> bool:
        if ok:
            passes.append(label)
            print(f"[PASS] {label}")
        else:
            failures.append(f"{label}{('：' + detail) if detail else ''}")
            print(f"[FAIL] {label}{('：' + detail) if detail else ''}")
        return ok

    for label, path in (("release-targets.json", plan_path), ("release.yml", wf_path)):
        if not os.path.isfile(path):
            print(f"[FAIL] 文件不存在: {path}", file=sys.stderr)
            return 1

    with open(plan_path, "r", encoding="utf-8") as fh:
        plan = json.load(fh)
    with open(wf_path, "r", encoding="utf-8") as fh:
        workflow = fh.read()

    try:
        jobs = parse_jobs(workflow)
    except PlanError as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1

    artifacts = plan.get("artifacts", [])
    if not artifacts:
        print("[FAIL] release-targets.json 里没有声明任何产物", file=sys.stderr)
        return 1

    by_id = {a["id"]: a for a in artifacts}

    # 每种 runner 上实际有哪些工具链 —— 「环境依赖」判定的依据。
    caps = plan.get("runner_capabilities", {})
    if not check(
        bool(caps),
        "release-targets.json 声明了每种 runner 的能力（runner_capabilities）",
    ):
        caps = {}

    # ---- 断言 1：声明的产物在 workflow 里都存在，且 runner / target 对得上 ----
    for art in artifacts:
        aid = art["id"]
        job = jobs.get(art["built_by"])
        if not check(job is not None, f"产物 {aid} 的构建 job「{art['built_by']}」存在"):
            continue

        matched = None
        for entry in job.matrix:
            if entry.get("asset") == aid:
                matched = entry
                break
        if matched is not None:
            check(
                matched.get("os") == art["runner"],
                f"产物 {aid} 的 runner 与声明一致（{art['runner']}）",
                f"workflow 里是 {matched.get('os')}",
            )
            check(
                matched.get("target") == art["target"],
                f"产物 {aid} 的 target 与声明一致（{art['target']}）",
                f"workflow 里是 {matched.get('target')}",
            )
            check(
                matched.get("binary") == art.get("binary"),
                f"产物 {aid} 的二进制名与声明一致（{art.get('binary')}）",
                f"workflow 里是 {matched.get('binary')}",
            )
            check(
                matched.get("archive") == art.get("archive"),
                f"产物 {aid} 的归档名与声明一致（{art.get('archive')}）",
                f"workflow 里是 {matched.get('archive')}",
            )
        else:
            check(
                job.runs_on == art["runner"],
                f"产物 {aid} 的 runner 与声明一致（{art['runner']}）",
                f"workflow 里是 {job.runs_on}",
            )

    # ---- 断言 2：workflow 里构建出来的产物都在声明里（不多不少）--------------
    #
    # 只扫**构建 job**：verify job 也有一张矩阵（每个待验签产物一项），
    # 但它不构建任何东西，把它算进来会让「构建产物集合」这个概念失真。
    declared_ids = set(by_id)
    build_job_ids = {a["built_by"] for a in artifacts}
    for jid in sorted(build_job_ids):
        job = jobs.get(jid)
        if job is None:
            continue
        for entry in job.matrix:
            asset = entry.get("asset")
            if asset:
                check(
                    asset in declared_ids,
                    f"matrix 产物 {asset} 已在 release-targets.json 里声明",
                    "声明漏了它 —— 需求就没人管",
                )
    for art in artifacts:
        job = jobs.get(art["built_by"])
        if job is None:
            continue
        if not job.matrix:
            check(
                art["artifact"] in job.upload_names
                or any(
                    art["artifact"] == name.replace("${{ matrix.asset }}", art["id"])
                    for name in job.upload_names
                ),
                f"产物 {art['id']} 的上传名与声明一致（{art['artifact']}）",
                f"workflow 上传的是 {job.upload_names}",
            )
        else:
            templated = [
                name.replace("${{ matrix.asset }}", art["id"]) for name in job.upload_names
            ]
            check(
                art["artifact"] in templated,
                f"产物 {art['id']} 的上传名与声明一致（{art['artifact']}）",
                f"workflow 上传的是 {job.upload_names}",
            )

    # ---- 断言 3：环境需求与 runner 兼容（xcode 只可能出现在 macOS 上）---------
    for art in artifacts:
        reqs = set(art.get("requires", []))
        if "xcode" in reqs:
            check(
                art["runner"].startswith("macos"),
                f"产物 {art['id']} 需要 Xcode —— runner 必须是 macOS",
                f"声明的 runner 是 {art['runner']}",
            )
        if art["runner"].startswith("windows"):
            check(
                "xcode" not in reqs and "swiftpm" not in reqs,
                f"产物 {art['id']} 跑在 Windows 上 —— 不得要求 Xcode / SwiftPM",
                f"requires = {sorted(reqs)}",
            )

    # ---- 断言 4（核心）：产物的发布不得被别的产物的环境卡住 --------------------
    #
    # 按**构建 job** 分组，而不是按产物：同一个 job 构建的产物是一组，
    # 组内的产物之间不存在「谁卡谁」。
    #
    # 规则：对产物 A（由 job P 发布），令 hard(P) = 从 P 沿**硬边**可达的 job 集。
    # 若另一个**构建 job** J ≠ A 自己的构建 job 落在 hard(P) 里，
    # 则 A 的环境需求必须**覆盖** J 那一组产物的全部环境需求。
    #
    # 这条规则正是「Windows 的 ro-cli 不需要 Xcode」的机械化：
    # 判据是「**发布 job 所在的机器**能不能满足那个构建 job 的需求」，
    # 而不是「这个产物自己需要什么」—— 两者不是一回事：
    # iOS 产物的发布路径上确实有 CLI 的 `build` job（共享发布目标的顺序），
    # 但 ubuntu runner 上本来就有 rust 和 tar，所以那不是环境耦合。
    job_requires: dict[str, set[str]] = {}
    job_members: dict[str, list[str]] = {}
    for art in artifacts:
        job_requires.setdefault(art["built_by"], set()).update(art.get("requires", []))
        job_members.setdefault(art["built_by"], []).append(art["id"])

    for art in artifacts:
        pub = art["published_by"]
        if pub not in jobs:
            check(False, f"产物 {art['id']} 的发布 job「{pub}」存在")
            continue
        hard = hard_reachable(jobs, pub)
        pub_runner = jobs[pub].runs_on or ""
        pub_caps = set(caps.get(pub_runner, []))
        own_job = art["built_by"]
        for other_job in sorted(hard):
            if other_job == own_job:
                continue  # 自己这一组
            other_reqs = job_requires.get(other_job, set())
            members = "、".join(job_members.get(other_job, []))
            # 标签只陈述**不变量**；成立与否由 [PASS]/[FAIL] 前缀与说明给出。
            # （早先把「环境覆盖了它」写进标签，导致 FAIL 时读起来自相矛盾。）
            covered = other_reqs <= pub_caps
            check(
                covered,
                f"产物 {art['id']} 的发布不被「{members}」的构建环境卡住",
                (
                    f"{other_job} 虽在硬依赖里，但发布 job「{pub}」跑在 "
                    f"{pub_runner} 上，其能力 {sorted(pub_caps)} 覆盖了 "
                    f"{other_job}.requires={sorted(other_reqs)}"
                    if covered
                    else f"发布 job「{pub}」跑在 {pub_runner} 上，能力只有 "
                    f"{sorted(pub_caps)}，未覆盖 "
                    f"{other_job}.requires={sorted(other_reqs)} —— "
                    f"也就是说 {other_job} 一失败，{art['id']} 就发不出去"
                ),
            )

    # ---- 断言 5：把「谁在挡谁」的事实打印出来 --------------------------------
    # 上面那条是判定；这条让人一眼看出发布路径上实际有哪些别的构建 job。
    for art in artifacts:
        pub = art["published_by"]
        if pub not in jobs:
            continue
        hard = hard_reachable(jobs, pub)
        own_job = art["built_by"]
        others = sorted(j for j in hard if j != own_job)
        if not others:
            print(f"[INFO] 产物 {art['id']} 的发布路径上没有别的构建 job —— 完全解耦")
        for j in others:
            members = "、".join(job_members.get(j, []))
            covered = job_requires.get(j, set()) <= set(art.get("requires", []))
            print(
                f"[INFO] 产物 {art['id']} 的发布路径上还有构建 job {j}"
                f"（{members}），环境{'覆盖' if covered else '未覆盖'}"
            )

    # =====================================================================
    # 断言 6：渠道模型自洽
    # =====================================================================
    channels = plan.get("channels", {})
    if not check(bool(channels), "release-targets.json 声明了渠道（channels）"):
        channels = {}

    for art in artifacts:
        ch = art.get("channel")
        if not check(ch in channels, f"产物 {art['id']} 声明了合法渠道", f"channel={ch!r}"):
            continue
        plats = set(channels[ch].get("platforms", []))
        check(
            art.get("platform") in plats,
            f"产物 {art['id']} 的平台 {art.get('platform')} 属于渠道 {ch}",
            f"渠道 {ch} 覆盖的平台是 {sorted(plats)}",
        )

    # ---- 断言 7：通用渠道必须同时覆盖 Windows 与 Linux ----------------------
    #
    # 「Windows 与 Linux 的支持必须一致」这句断言有个前提：**两端都在**。
    # 只剩一端时，下面那条「处理逻辑一致」就成了空转 —— 所以先卡住覆盖面。
    generic = [a for a in artifacts if a.get("channel") == "generic"]
    generic_platforms = {a.get("platform") for a in generic}
    check(
        {"windows", "linux"} <= generic_platforms,
        "通用渠道同时覆盖 Windows 与 Linux",
        f"通用渠道现在只覆盖 {sorted(generic_platforms)} —— "
        "少了任何一端，「两端一致」就成了空话",
    )
    check(
        generic_platforms <= {"windows", "linux"},
        "通用渠道里没有第三个平台",
        f"多出 {sorted(generic_platforms - {'windows', 'linux'})}",
    )

    # =====================================================================
    # 断言 8：同类产物的处理逻辑必须逐项一致
    # =====================================================================
    #
    # 用户那句「不同版本的处理逻辑应该是一致的」的机械形态。
    # 允许因平台而不同的只有「身份」类字段（哪台机器、什么 target、叫什么）；
    # 「怎么处理」类字段（kind / requires / 谁构建 / 谁发布 / 谁验签 /
    # 归档格式 / 是否必发）必须**逐项相同**。
    PROCESSING_FIELDS = (
        "kind",
        "requires",
        "built_by",
        "published_by",
        "verified_by",
        "required",
        "archive_format",
    )

    def processing_signature(art: dict) -> tuple:
        sig = []
        for field in PROCESSING_FIELDS:
            value = art.get(field)
            if isinstance(value, list):
                value = tuple(sorted(value))
            elif isinstance(value, bool):
                value = "true" if value else "false"
            sig.append((field, value))
        return tuple(sig)

    def describe_sig(sig: tuple) -> str:
        return "、".join(f"{f}={v}" for f, v in sig)

    def sig_diffs(left: tuple, right: tuple) -> list[str]:
        out = []
        for (f1, v1), (f2, v2) in zip(left, right):
            if v1 != v2:
                out.append(f"{f1}：{v1} vs {v2}")
        return out

    cli_artifacts = [a for a in artifacts if a.get("kind") == "cli"]
    if check(len(cli_artifacts) >= 2, f"至少有两个 CLI 产物可比对一致性（现在 {len(cli_artifacts)} 个）"):
        groups: dict[tuple, list[str]] = {}
        for art in cli_artifacts:
            groups.setdefault(processing_signature(art), []).append(art["id"])
        if len(groups) == 1:
            check(
                True,
                f"全部 {len(cli_artifacts)} 个 CLI 产物的处理逻辑逐项一致",
            )
        else:
            detail = "；".join(
                f"[{'/'.join(sorted(members))}] {describe_sig(sig)}"
                for sig, members in groups.items()
            )
            check(
                False,
                f"全部 {len(cli_artifacts)} 个 CLI 产物的处理逻辑逐项一致",
                detail,
            )

    # ---- 断言 8b：Windows 与 Linux 显式配对 --------------------------------
    #
    # 这是用户那句话**最直接**的形态，单独拎出来给一条独立断言：
    # 「Windows 与 Linux 的支持必须一致」。
    win = [a for a in generic if a.get("platform") == "windows"]
    lin = [a for a in generic if a.get("platform") == "linux"]
    for w in win:
        for l in lin:
            diffs = sig_diffs(processing_signature(w), processing_signature(l))
            check(
                not diffs,
                f"Windows 产物 {w['id']} 与 Linux 产物 {l['id']} 的处理逻辑逐项一致",
                "；".join(diffs),
            )

    # ---- 断言 8c：CLI 二进制名只允许 .exe 后缀差异 -------------------------
    cli_binaries = {a.get("binary") for a in cli_artifacts}
    stripped = {b[:-4] if isinstance(b, str) and b.endswith(".exe") else b for b in cli_binaries}
    check(
        len(stripped) == 1,
        "CLI 二进制名只允许 .exe 后缀差异",
        f"实际是 {sorted(str(x) for x in cli_binaries)} —— "
        "除 Windows 的 .exe 外不允许再有别的命名特例",
    )

    # ---- 断言 8d：归档格式统一 + 归档名与格式自洽 --------------------------
    cli_formats = {a.get("archive_format") for a in cli_artifacts}
    check(
        len(cli_formats) == 1,
        "所有 CLI 产物的归档格式相同",
        f"实际是 {sorted(str(x) for x in cli_formats)}",
    )
    for art in artifacts:
        archive = str(art.get("archive", ""))
        fmt = str(art.get("archive_format", ""))
        check(
            archive.endswith("." + fmt),
            f"产物 {art['id']} 的归档名与归档格式自洽",
            f"归档名 {archive} / 格式 {fmt}",
        )

    # =====================================================================
    # 断言 9：Apple 专属工具链只允许出现在 apple 渠道
    # =====================================================================
    #
    # 「macOS 仅仅针对 Apple 渠道」的机械形态。
    #
    # 工具清单在下面写死，是**刻意的**：这样「把 xcode 从声明里删掉」
    # 这种手法也会当场报红 —— 删掉声明不等于取消决策。
    APPLE_CHANNEL = "apple"
    APPLE_ONLY_TOOLS = {"xcode", "swiftpm", "ditto"}

    exclusive_by_channel = {
        name: set(spec.get("exclusive_tools", []))
        for name, spec in channels.items()
    }

    check(
        not exclusive_by_channel.get("generic", set()),
        "通用渠道没有专属工具（特权工具属于 Apple 渠道）",
        f"generic 声明了 {sorted(exclusive_by_channel.get('generic', set()))}",
    )

    for tool in sorted(APPLE_ONLY_TOOLS):
        check(
            tool in exclusive_by_channel.get(APPLE_CHANNEL, set()),
            f"Apple 专属工具 {tool} 在声明里归属于 apple 渠道",
            f"apple 渠道的 exclusive_tools = "
            f"{sorted(exclusive_by_channel.get(APPLE_CHANNEL, set()))}",
        )

    for art in artifacts:
        own = art.get("channel")
        reqs = set(art.get("requires", []))
        foreign = set()
        for cname, tools in exclusive_by_channel.items():
            if cname == own:
                continue
            foreign |= tools & reqs
        check(
            not foreign,
            f"产物 {art['id']}（渠道 {own}）没有要求别的渠道的专属工具",
            f"越界要求了 {sorted(foreign)}",
        )

    for art in artifacts:
        apple_used = set(art.get("requires", [])) & APPLE_ONLY_TOOLS
        if apple_used:
            check(
                art.get("channel") == APPLE_CHANNEL,
                f"产物 {art['id']} 用到的 Apple 专属工具 {sorted(apple_used)} 属于 apple 渠道",
                f"它的渠道是 {art.get('channel')}",
            )

    # =====================================================================
    # 断言 10：通用渠道的发布路径上不得有 apple 渠道的构建 job
    # =====================================================================
    #
    # 比断言 4 更严：断言 4 只在「环境没覆盖」时报错，这里**即使**通用渠道
    # 声明了 Xcode，也不许把 apple 渠道的构建 job 放进自己的发布关键路径。
    # 「apple 渠道的构建 job」= **只**构建 apple 渠道产物的 job。
    # 一个 job 同时构建多个渠道的产物时（CLI 的 build job 里既有 Windows / Linux
    # 也有 macOS），它不属于任何单一渠道 —— 不能据此报红。
    job_channels: dict[str, set[str]] = {}
    for art in artifacts:
        job_channels.setdefault(art["built_by"], set()).add(art.get("channel"))
    apple_only_build_jobs = {
        jid for jid, chs in job_channels.items() if chs == {APPLE_CHANNEL}
    }
    for art in artifacts:
        if art.get("channel") == APPLE_CHANNEL:
            continue
        pub = art.get("published_by")
        if pub not in jobs:
            continue
        hard = hard_reachable(jobs, pub)
        intruders = sorted(j for j in hard if j in apple_only_build_jobs)
        check(
            not intruders,
            f"产物 {art['id']}（通用渠道）的发布路径上没有 apple 渠道的构建 job",
            f"硬依赖里有 {intruders} —— 通用渠道的发布被 Apple 渠道的工具链卡住了",
        )

    # ---- 断言 10b：runner 能力与声明自洽 -----------------------------------
    #
    # 这份清单也是「macOS 仅仅针对 Apple 渠道」最直接的形态：
    # **Apple 专属工具只出现在 macos runner 的能力里**，别的 runner 一个都没有。
    for runner, tools in sorted(caps.items()):
        apple_on_runner = sorted(set(tools) & APPLE_ONLY_TOOLS)
        check(
            not apple_on_runner or runner.startswith("macos"),
            f"runner {runner} 上没有 Apple 专属工具",
            f"却声明了 {apple_on_runner}",
        )
    for art in artifacts:
        runner = art.get("runner")
        if not check(
            runner in caps,
            f"产物 {art['id']} 的 runner {runner} 已声明能力",
        ):
            continue
        need = set(art.get("requires", []))
        have = set(caps.get(runner, []))
        missing = sorted(need - have)
        check(
            not missing,
            f"产物 {art['id']} 需要的工具在 {runner} 上都有",
            f"缺 {missing}",
        )

    # =====================================================================
    # 断言 11：构建 job 不得按平台分叉
    # =====================================================================
    build_text_parts: list[str] = []
    for jid in sorted(build_job_ids):
        job = jobs.get(jid)
        if job is None:
            continue
        text = "\n".join(job.run_blocks)
        build_text_parts.append(text)
        check(
            "runner.os" not in text,
            f"构建 job「{jid}」里没有按 runner.os 的分支",
            "归档 / 签名 / 发布方式不得按平台分叉 —— "
            "Windows 与 Linux 必须走同一条路径",
        )
    build_text = "\n".join(build_text_parts)

    check(
        "tar -czf" in build_text,
        "CLI 归档统一使用 `tar -czf`",
        "改归档方式必须同时改 release-targets.json 的 archive_format，"
        "并重新过这道门禁",
    )
    check(
        "make_archive" not in build_text and "Compress-Archive" not in build_text,
        "CLI 归档不走 python / PowerShell 的平台专用打包",
        "Windows 曾经走 `python shutil.make_archive`（zip）—— 那正是两端分叉的源头",
    )

    # =====================================================================
    # 断言 12：验签覆盖每一个产物
    # =====================================================================
    #
    # 早先 verify job 只验 Linux 的 CLI 产物和 XCFramework，
    # **Windows 的产物签了名却从不被验**。这条断言把「签了名没人验」
    # 这种缺口堵死：验签矩阵必须与声明的产物集合**双向相等**。
    verify_job_ids = sorted(
        {a.get("verified_by") for a in artifacts if a.get("verified_by")}
    )
    release_uploader_jobs = [
        jid
        for jid, j in jobs.items()
        if any("gh release upload" in b for b in j.run_blocks)
    ]
    for jid in verify_job_ids:
        job = jobs.get(jid)
        if not check(job is not None, f"验签 job「{jid}」存在"):
            continue

        group = [a for a in artifacts if a.get("verified_by") == jid]
        want = {a["id"]: a for a in group}
        got: dict[str, dict] = {}
        for entry in job.matrix:
            aid = entry.get("asset")
            if aid:
                got[aid] = entry

        missing = sorted(set(want) - set(got))
        extra = sorted(set(got) - set(want))
        check(
            not missing,
            f"验签 job「{jid}」覆盖每一个产物",
            f"漏验 {missing} —— 签了名却没人验，等于没签",
        )
        check(
            not extra,
            f"验签 job「{jid}」没有多验未声明的产物",
            f"多验 {extra}",
        )

        for aid, art in want.items():
            entry = got.get(aid)
            if entry is None:
                continue
            check(
                entry.get("archive") == art.get("archive"),
                f"验签项 {aid} 的归档名与声明一致（{art.get('archive')}）",
                f"workflow 里是 {entry.get('archive')}",
            )
            entry_required = str(entry.get("required", "")).strip().lower()
            want_required = "true" if art.get("required") else "false"
            check(
                entry_required == want_required,
                f"验签项 {aid} 的「是否必发」与声明一致（{want_required}）",
                f"workflow 里是 {entry_required!r}",
            )

        text = "\n".join(job.run_blocks)
        check(
            "gh release download" in text,
            f"验签 job「{jid}」从 Release 下载产物",
            "必须验的是**发布出去的那一份**，不是中间产物",
        )
        check(
            "cosign verify-blob" in text,
            f"验签 job「{jid}」真的调用了 cosign verify-blob",
            "矩阵里列了产物但没调用验签 = 没验",
        )
        check(
            "required" in text,
            f"验签 job「{jid}」区分必发与可缺席产物",
            "矩阵里的 required 标记必须在脚本里被真正消费",
        )
        need_set = set(job.needs)
        check(
            all(r in need_set for r in release_uploader_jobs),
            f"验签 job「{jid}」在 Release 上传之后运行",
            f"它 needs {sorted(need_set)}，而上传 Release 的是 {sorted(release_uploader_jobs)}",
        )

    # =====================================================================
    # 断言 13：公开透明日志的开关必须由「仓库可见性」驱动
    #
    # 为什么要有这一组：
    #   私有期（仓库还没开放）向公开透明日志写入 = 把仓库身份**永久**留在
    #   公开索引里 —— Rekor 的条目里带着 Fulcio 签发的证书，证书里有仓库 URI
    #   （仓库名 / workflow 路径 / tag），任何人按仓库名就能检索到，撤不回来。
    #
    #   而「等仓库开放后记得把开关改回来」这种约定**靠人记必然失效**。
    #   所以开关必须由可见性驱动：改仓库可见性这一个动作就够了。
    #
    #   这一组守五件事：
    #     ① REPO_IS_PUBLIC 由 `github.event.repository.visibility` 推导；
    #     ② provenance 只在公开仓跑（私有期整个 job 跳过）；
    #     ③ release job 容忍 provenance 被跳过（否则产物跟着不发）；
    #     ④ 每一处 cosign 签名都带 `--tlog-upload`，且值取自 REPO_IS_PUBLIC；
    #     ⑤ 验签侧带 `--insecure-ignore-tlog`，且同样取自 REPO_IS_PUBLIC ——
    #        **签名侧与验签侧必须同源**：签的时候没写 tlog，验的时候却去
    #        tlog 查条目，必然以 "signature not found in transparency log"
    #        失败（这一点本机用 cosign v2.4.1 受控实测过）。
    # =====================================================================
    visibility_env_re = re.compile(
        r"^\s*REPO_IS_PUBLIC:\s*\$\{\{\s*github\.event\.repository\.visibility\s*==\s*'public'\s*\}\}\s*$",
        re.M,
    )
    check(
        visibility_env_re.search(workflow) is not None,
        "公开透明日志开关由仓库可见性驱动（REPO_IS_PUBLIC）",
        "release.yml 里没有 `REPO_IS_PUBLIC: ${{ github.event.repository.visibility == 'public' }}` —— "
        "开关必须可见性驱动，写死 true/false 迟早会被忘掉",
    )

    prov_job = jobs.get("provenance")
    if check(prov_job is not None, "存在 provenance job"):
        prov_if = prov_job.if_expr or ""
        check(
            "github.event.repository.visibility" in prov_if and "'public'" in prov_if,
            "provenance 只在公开仓跑",
            f"provenance 的 if 是 {prov_if!r} —— 私有期必须整个 job 跳过，"
            "否则 generator 会把 attestation 写进公开 Rekor",
        )

    rel_job = jobs.get("release")
    if check(rel_job is not None, "存在 release job"):
        rel_if = rel_job.if_expr or ""
        check(
            "always()" in rel_if and "needs.collect.result" in rel_if,
            "release job 容忍 provenance 被跳过",
            f"release 的 if 是 {rel_if!r} —— 需要 `always()` + 只约束 collect 的结果，"
            "否则 provenance 一跳过，整个发布就跟着跳过",
        )
        check(
            "needs.provenance.result" not in rel_if,
            "provenance 是 release 的软依赖（不被其结果约束）",
            f"release 的 if 是 {rel_if!r} —— 它把 provenance 约束成了硬依赖，"
            "私有期 provenance 被跳过时发布会一起被跳过",
        )

    all_cmds: list[str] = []
    for job in jobs.values():
        for block in job.run_blocks:
            all_cmds.extend(logical_commands(block))
    sign_cmds = [c for c in all_cmds if "cosign sign-blob" in c]
    verify_cmds = [c for c in all_cmds if "cosign verify-blob" in c]

    check(
        bool(sign_cmds),
        "workflow 里有 cosign 签名步骤",
        "没找到 `cosign sign-blob` —— 签名路径不见了",
    )
    for idx, cmd in enumerate(sign_cmds, start=1):
        check(
            '--tlog-upload="$REPO_IS_PUBLIC"' in cmd,
            f"第 {idx} 处 cosign 签名的 tlog 开关由可见性驱动",
            f"命令是 {cmd!r} —— 缺少 `--tlog-upload` 且取自 REPO_IS_PUBLIC，"
            "私有期会照常写公开透明日志",
        )

    check(
        bool(verify_cmds),
        "workflow 里有 cosign 验签步骤",
        "没找到 `cosign verify-blob` —— 验签路径不见了",
    )
    for idx, cmd in enumerate(verify_cmds, start=1):
        check(
            '--insecure-ignore-tlog="$REPO_IS_PUBLIC"' in cmd,
            f"第 {idx} 处 cosign 验签与签名口径一致",
            f"命令是 {cmd!r} —— 缺少 `--insecure-ignore-tlog` 且取自 REPO_IS_PUBLIC，"
            "私有期签名侧没写 tlog、验签侧却去查条目，必然失败",
        )

    # =====================================================================
    # 断言 14：两期的签名模型不许混
    #
    # 私有期用**仓库自有密钥**，公开期用 **keyless** —— 两者性质完全不同，
    # 混起来会**静默**丢掉最关键的那部分保证：
    #   · 私有期若用 keyless → 证书带公开 CT 日志的 SCT → 证书里的仓库 URI
    #     进公开的**证书**透明日志（crt.sh 之类可检索）→
    #     **关掉 Rekor 并不能关掉这一条**；
    #   · 公开期若改用自有密钥 → 丢掉「产物确实由本仓 CI 从本仓源码构建」的
    #     keyless 身份绑定（ADR-007 硬规则 3 的核心）；
    #   · 私有期若仍带证书 → 没有 tlog 条目做时间锚，证书过期后签名验不过
    #     （**签名不是永久可验的**）。
    #
    # 这一组把「哪一期用哪把钥匙」钉死，并要求私钥**只**来自 GitHub Secret、
    # 公钥**只**来自仓内那把可审阅的信任锚。
    # =====================================================================
    all_steps: list[Step] = []
    for job in jobs.values():
        all_steps.extend(parse_steps(job.lines))

    private_steps = [
        s for s in all_steps if s.if_expr and "REPO_IS_PUBLIC !=" in s.if_expr
    ]
    public_steps = [
        s for s in all_steps if s.if_expr and "REPO_IS_PUBLIC ==" in s.if_expr
    ]

    check(
        bool(private_steps),
        "workflow 里有「私有期」分支",
        "没有任何步骤按 `REPO_IS_PUBLIC != 'true'` 分流 —— "
        "私有期与公开期走同一条签名路径，两种模型必然混起来",
    )
    check(
        bool(public_steps),
        "workflow 里有「公开期」分支",
        "没有任何步骤按 `REPO_IS_PUBLIC == 'true'` 分流",
    )

    def step_cmds(step: Step) -> list[str]:
        return logical_commands(step.run_text)

    def step_text(step: Step) -> str:
        return "\n".join(step_cmds(step))

    def step_raw(step: Step) -> str:
        return "\n".join(step.raw)

    private_sign = [s for s in private_steps if "cosign sign-blob" in step_text(s)]
    private_verify = [s for s in private_steps if "cosign verify-blob" in step_text(s)]
    public_sign = [s for s in public_steps if "cosign sign-blob" in step_text(s)]
    public_verify = [s for s in public_steps if "cosign verify-blob" in step_text(s)]

    check(
        bool(private_sign),
        "私有期有独立的签名步骤",
        "私有期分支里没有 `cosign sign-blob`",
    )
    check(
        bool(private_verify),
        "私有期有独立的验签步骤",
        "私有期分支里没有 `cosign verify-blob`",
    )
    check(
        bool(public_sign),
        "公开期有独立的签名步骤",
        "公开期分支里没有 `cosign sign-blob`",
    )
    check(
        bool(public_verify),
        "公开期有独立的验签步骤",
        "公开期分支里没有 `cosign verify-blob`",
    )

    for step in private_sign:
        text = step_text(step)
        check(
            "--key" in text,
            f"私有期签名步骤「{step.name}」用仓库自有密钥",
            f"命令是 {text!r} —— 缺少 `--key`，私有期会退回 keyless，"
            "仓库 URI 就进公开 CT 日志了",
        )
        check(
            "--certificate-identity" not in text and "--certificate-oidc-issuer" not in text,
            f"私有期签名步骤「{step.name}」不用 keyless",
            f"命令是 {text!r} —— 私有期不允许出现任何证书身份参数",
        )
        check(
            "secrets.COSIGN_PASSWORD" in step_raw(step),
            f"私有期签名步骤「{step.name}」从 GitHub Secret 取私钥口令",
            "步骤里没有 `secrets.COSIGN_PASSWORD` —— 私钥的口令会走交互提示，"
            "在 CI 里会直接挂住",
        )

    for step in private_verify:
        text = step_text(step)
        check(
            "--key" in text,
            f"私有期验签步骤「{step.name}」用仓库自有公钥",
            f"命令是 {text!r} —— 缺少 `--key`",
        )
        check(
            "$RELEASE_SIGNING_PUBKEY" in text,
            f"私有期验签步骤「{step.name}」用仓内那把可审阅的公钥",
            f"命令是 {text!r} —— 验签用的公钥必须来自仓库（信任锚），"
            "不能来自 Release 附件（能同时换掉附件和签名等于没签）",
        )
        check(
            "--certificate-identity" not in text and "--certificate-oidc-issuer" not in text,
            f"私有期验签步骤「{step.name}」不校验证书身份",
            f"命令是 {text!r} —— 私有期不产生证书，证书身份参数没有意义",
        )

    for step in public_sign + public_verify:
        text = step_text(step)
        check(
            "--key" not in text,
            f"公开期步骤「{step.name}」不用仓库自有密钥",
            f"命令是 {text!r} —— 公开期必须走 keyless（OIDC 身份绑定）",
        )

    for step in public_verify:
        text = step_text(step)
        check(
            "--certificate-identity-regexp" in text and "--certificate-oidc-issuer" in text,
            f"公开期验签步骤「{step.name}」保留 keyless 身份绑定",
            f"命令是 {text!r} —— 公开期必须核对证书身份，否则验签只剩「签名对」"
            "而没有「谁签的」",
        )

    key_prep = [s for s in private_steps if "secrets.COSIGN_PRIVATE_KEY" in step_raw(s)]
    check(
        bool(key_prep),
        "私钥只从 GitHub Secret 取",
        "没有任何步骤引用 `secrets.COSIGN_PRIVATE_KEY` —— 私钥从哪来？",
    )
    for step in key_prep:
        run = step.run_text
        check(
            "cat cosign.key" not in run and 'echo "$COSIGN_PRIVATE_KEY"' not in run,
            f"准备密钥的步骤「{step.name}」不把私钥打印出来",
            "步骤里有打印私钥的命令 —— CI 日志是公开的",
        )

    pubkey_m = re.search(r"^\s*RELEASE_SIGNING_PUBKEY:\s*(\S+)\s*$", workflow, re.M)
    if check(
        pubkey_m is not None,
        "workflow 声明了私有期签名公钥的仓库相对路径",
        "release.yml 里没有 `RELEASE_SIGNING_PUBKEY` —— "
        "私有期验签时公钥从哪来？",
    ):
        pubrel = pubkey_m.group(1).strip().strip("'\"")
        pubabs = os.path.join(root, pubrel.replace("/", os.sep))
        check(
            os.path.isfile(pubabs),
            f"私有期签名公钥 {pubrel} 在仓库里真实存在",
            f"文件不存在：{pubabs} —— 私有期的 verify 步骤会找不到它",
        )
        # 「是否被版本控制」这条只在**当前目录确实是 git 工作树**时才有意义。
        # 门禁的自检把文件暂存到临时目录，那里不是工作树 —— 那时这条判不了，
        # 必须**明说判不了**，而不是报一个假的失败。
        in_work_tree: bool | None = None
        tracked: bool | None = None
        try:
            proc = subprocess.run(
                ["git", "rev-parse", "--is-inside-work-tree"],
                cwd=root,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            in_work_tree = proc.returncode == 0 and proc.stdout.strip() == "true"
            if in_work_tree:
                proc2 = subprocess.run(
                    ["git", "ls-files", "--error-unmatch", "--", pubrel],
                    cwd=root,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                )
                tracked = proc2.returncode == 0
        except (OSError, ValueError):
            in_work_tree = None
        if in_work_tree is None:
            print(
                f"[INFO] 无法确认 {pubrel} 是否被版本控制（git 不可用）—— "
                "CI 的 checkout 里若缺它，私有期验签会失败"
            )
        elif not in_work_tree:
            print(
                f"[INFO] {pubrel} 是否被版本控制**判不了**"
                f"（{root} 不是 git 工作树）—— CI 的 checkout 里若缺它，私有期验签会失败"
            )
        else:
            check(
                bool(tracked),
                f"私有期签名公钥 {pubrel} 被版本控制",
                "它没被 git 跟踪 → CI 的 checkout 里没有它 → 私有期验签必失败",
            )

    # =====================================================================
    # 断言 15：发布版本的**格式** —— 合法的三段式版本号
    # =====================================================================
    #
    # ⚠️ 这里原先守的是「补丁号恒为 0」（正则 `^\d+\.\d+\.0$`）——
    #    那条约定已于 2026-11-12 **退役**（v0.1.0 已公开发布，之后要发补丁版）。
    #    退役的代价与补上的守卫见文件头的说明。
    #
    # 现在这条断言只管**格式**：版本号必须是三段式 `x.y.z`，且不是 `0.0.0`。
    # 「版本必须大于已发布的最高版本」由断言 16 的单调性检查守
    # （守在发布的那一刻 —— 那里才有历史 tag 可比）。
    #
    # 版本真源 = `Cargo.toml` 的 `[workspace.package] version`。
    # =====================================================================
    cargo_path = os.path.join(root, "Cargo.toml")
    declared_version: str | None = None
    # 断言 15 的判定结果 —— 断言 17 要用它做**前置守卫**（见那里的说明）。
    version_format_ok = False
    if check(
        os.path.isfile(cargo_path),
        "仓库里有 Cargo.toml（发布版本的唯一真源所在处）",
        f"文件不存在：{cargo_path}",
    ):
        with open(cargo_path, "r", encoding="utf-8") as fh:
            cargo_text = fh.read()
        declared_version = read_section_version(cargo_text, "workspace.package")
        check(
            declared_version is not None,
            "Cargo.toml 声明了 [workspace.package] version",
            "读不到 [workspace.package] 段里的 version —— 版本真源坏了",
        )
        if declared_version is not None:
            version_format_ok = (
                re.fullmatch(r"\d+\.\d+\.\d+", declared_version) is not None
                and declared_version != "0.0.0"
            )
            check(
                version_format_ok,
                "发布版本是合法的三段式版本号",
                f"Cargo.toml 的 [workspace.package] version 是 {declared_version} —— "
                "必须形如 x.y.z（三段），且不是 0.0.0",
            )

    # =====================================================================
    # 断言 16：release.yml 必须在 build 作业里**当场**校验 tag 与版本一致
    # =====================================================================
    #
    # 「tag 是对外的名字，版本是仓里的事实」—— 两者可能悄悄错开，
    # 而错开的失败形态是**静默**的：产物照发，名字是 v0.1.0，内容却不是。
    # 所以校验必须发生在**流水线里**，而不是靠人记得改 tag。
    #
    # 位置也很要紧：
    #   · 必须在 checkout 之后 —— 要读仓里的 Cargo.toml；
    #   · 必须在任何构建 / 签名 / 上传之前 —— 不然已经签完名了才说不一致。
    # =====================================================================
    build_job = jobs.get("build")
    if check(build_job is not None, "存在 build job"):
        build_steps = parse_steps(build_job.lines)
        check(
            bool(build_steps) and "actions/checkout" in build_steps[0].uses,
            "build job 的第一个步骤是 checkout",
            "版本校验要读仓里的 Cargo.toml —— checkout 之前没有文件可读",
        )
        # ---- 单调性检查的**前提**：checkout 必须取到全部历史 tag ------------
        # ⚠️ 少了这一句，单调性检查会**静默失效**：浅克隆里只有当前这个 tag
        #    → 版本闸拿不到历史版本可比 → 它会走「仓里没有其它 tag」那条分支
        #    → 打印「跳过」→ 放行 → 守卫成了摆设，而门禁**照样全绿**。
        #    → 所以「fetch-depth: 0」本身必须被断言盯着。
        if build_steps and "actions/checkout" in build_steps[0].uses:
            check(
                build_steps[0].with_values.get("fetch-depth", "").strip() == "0",
                "build job 的 checkout 取全部历史 tag（`fetch-depth: 0`）",
                "浅克隆里只有当前这个 tag → 版本闸拿不到历史版本可比 → "
                "单调性守卫**静默失效**（红不了）",
            )
        version_steps = [
            s
            for s in build_steps
            if "GITHUB_REF_NAME" in s.run_text and "Cargo.toml" in s.run_text
        ]
        if check(
            bool(version_steps),
            "build job 里有校验 tag 与仓库声明的版本的步骤",
            "没有任何步骤拿 GITHUB_REF_NAME 与 Cargo.toml 的版本比对 —— "
            "tag 与版本可能悄悄错开，而错开的失败形态是静默的",
        ):
            idx = build_steps.index(version_steps[0])
            check(
                idx == 1,
                "build job 在 checkout 之后立刻校验 tag 与仓库声明的版本一致",
                f"它在第 {idx + 1} 个步骤（期望第 2 个，即 checkout 之后）—— "
                "校验必须发生在任何构建 / 签名 / 上传之前",
            )
            step = version_steps[0]
            check(
                MONOTONIC_MARKER in step.run_text,
                "版本校验步骤同时校验了**单调性**（版本必须大于已发布的最高版本）",
                "版本闸只比对了 tag 与版本 —— 「版本不能倒退」就没有机械守卫了"
                "（补丁号恒为 0 退役后，这一条是它的替代品）",
            )
            check(
                "exit 1" in step.run_text,
                f"版本校验步骤「{step.name}」在不一致时让流水线失败",
                "步骤体里没有 `exit 1` —— 不一致时它会**静默通过**，"
                "而这道校验存在的意义恰恰是让不一致变红",
            )

    # =====================================================================
    # 断言 17：发布版本的**其它声明点**必须与真源一致
    # =====================================================================
    #
    # 「唯一真源」这句话只有被机械核对才成立。
    # 仓里还有几处**声明同一个版本**的地方，它们一旦漂移，
    # 门禁**照样全绿** —— 因为它们各自比对的也是自己那份写死的副本。
    #
    #   ① `crates/ro-plan-format/Cargo.toml` 的 version
    #      —— 它**不继承** workspace（要能被另一个仓单独引用），
    #      所以自己声明了一份；它自己的注释就写着「CI 会比对两处」，
    #      而在此之前**没有任何东西在比对** —— 注释说有、实际没有。
    #      这条断言把那句话变成真的。
    #
    #   ② `scripts/check-sbom.sh` 的 `--subject-version`
    #      —— 写死它 = 版本一改，SBOM 里的 subject 版本就悄悄过期，
    #      而 SBOM 门禁拿旧值去比对同样写着旧值的文件，**照样全绿**。
    #      所以必须**从真源推导**，不许写死。
    # =====================================================================
    if declared_version is not None:
        pf_rel = os.path.join("crates", "ro-plan-format", "Cargo.toml")
        pf_path = os.path.join(root, pf_rel)
        if check(
            os.path.isfile(pf_path),
            "跨仓契约 crate 的清单在仓里",
            f"文件不存在：{pf_path}",
        ):
            with open(pf_path, "r", encoding="utf-8") as fh:
                pf_text = fh.read()
            pf_version = read_section_version(pf_text, "package")
            check(
                pf_version is not None,
                "跨仓契约 crate ro-plan-format 声明了 version",
                "读不到 [package] 段里的 version",
            )
            # ⚠️ **前置守卫**：版本格式本身非法时，**跳过**这一条比对。
            #
            # 为什么要有这个条件：版本写成 `0.1` 时，这一条**必然**跟着红 ——
            # 而那是**级联**（同一个缺陷的第二个回声），不是第二个独立信号。
            # 「一条缺陷红两三条检查 → 判据就不可用了」→ 所以给它加条件：
            # 前置不可信（格式就不合法）就跳过，让红只有**一个理由**。
            #
            # ⚠️ 不是**删掉**它：契约 crate 与真源漂移（M16）这条保护本身
            #    依然有效 —— 它只是不在「格式已经错了」这个前提下重复报警。
            if version_format_ok:
                check(
                    pf_version == declared_version,
                    "跨仓契约 crate ro-plan-format 的版本与发布版本真源一致",
                    f"ro-plan-format 声明 {pf_version}，真源是 {declared_version} —— "
                    "它不继承 workspace（要能被另一个仓单独引用），所以自己声明了一份；"
                    "两份必须一致，否则闭源仓 pin 到的版本与实际构建的版本会错开",
                )
            else:
                print(
                    "[INFO] 版本格式不合法 —— 跳过「契约 crate 的版本与真源一致」"
                    "这条比对（否则同一个缺陷会红两条，判据就不可用了）"
                )

        sbom_rel = os.path.join("scripts", "check-sbom.sh")
        sbom_path = os.path.join(root, sbom_rel)
        if check(
            os.path.isfile(sbom_path),
            "SBOM 门禁脚本在仓里",
            f"文件不存在：{sbom_path}",
        ):
            with open(sbom_path, "r", encoding="utf-8") as fh:
                sbom_script = fh.read()
            argm = re.search(r"--subject-version\s+(\S+)", sbom_script)
            if check(
                argm is not None,
                "SBOM 门禁传了 --subject-version",
                "找不到 `--subject-version` —— SBOM 的 subject 版本没有来源",
            ):
                arg = argm.group(1)
                check(
                    re.fullmatch(r"\d+\.\d+\.\d+", arg) is None,
                    "SBOM 门禁的发布版本不许写死（必须从 Cargo.toml 推导）",
                    f"写死的是 {arg} —— 版本一改，SBOM 里的 subject 版本就悄悄过期，"
                    "而门禁拿旧值去比对同样写着旧值的文件，**照样全绿**",
                )
            check(
                "Cargo.toml" in sbom_script,
                "SBOM 门禁从 Cargo.toml 推导发布版本",
                "脚本里没有 Cargo.toml —— 它没有版本真源",
            )

        # ---- ③ Gradle 模块版本（2026-11-12 加）------------------------------
        #
        # 为什么它也在「声明同一个版本」的射程内：
        # `scripts/build-android-artifacts.sh` 按 `ro-core-${RO_VERSION}.jar` /
        # `adapter-api-${RO_VERSION}.jar` **精确**查找产物（不是「随便哪个 jar」），
        # 而 RO_VERSION 来自 Cargo.toml → **Gradle 模块版本事实上就是发布版本**。
        #
        # 而「事实上」不等于「被守着」：这次的版本提升就顶出过一处 ——
        # 全量门禁里 `check-android-artifact.sh` 报「找不到端上 Core 的 jar：
        # core/kotlin/build/libs/ro-core-0.1.1.jar」。
        # → 那个报错是**构建时**才发现的（而且它出现在 37 项门禁的最后几项，
        #   等于把一次版本提升的成本变成了一整轮全量跑批）。
        # → 所以在这儿**提前**钉住：版本一改就能立刻看见，而不是等构建炸。
        for kts_rel, kts_label in (
            ("core/kotlin/build.gradle.kts", "端上 Core 模块"),
            ("adapters/build.gradle.kts", "适配器 SPI 模块"),
        ):
            kts_path = os.path.join(root, kts_rel.replace("/", os.sep))
            if check(
                os.path.isfile(kts_path),
                f"{kts_label}的 Gradle 构建文件在仓里",
                f"文件不存在：{kts_path}",
            ):
                with open(kts_path, "r", encoding="utf-8") as fh:
                    kts_text = fh.read()
                found = re.findall(r'^\s*version\s*=\s*"([^"]+)"', kts_text, re.M)
                if check(
                    len(found) == 1,
                    f"{kts_label}的 Gradle 版本号读得出且唯一",
                    f"找到 {len(found)} 处 `version = ...`（期望 1 处）—— "
                    "读不准就别猜：解析器有歧义时判红，比判出一个错的版本强",
                ):
                    # ⚠️ **前置守卫**：版本格式本身非法时跳过这条比对。
                    #    格式错 → 这一条**必然**跟着红 —— 那是级联，不是第二个
                    #    独立信号 → 跳过，让红只有**一个理由**。
                    if version_format_ok:
                        check(
                            found[0] == declared_version,
                            f"{kts_label}的 Gradle 版本与发布版本真源一致",
                            f"{kts_rel} 声明 {found[0]}，真源是 {declared_version} —— "
                            "构建脚本按 `*-${RO_VERSION}.jar` 精确查找产物，"
                            "两边不一致就「找不到端上 Core 的 jar」",
                        )
                    else:
                        print(
                            "[INFO] 版本格式不合法 —— 跳过「Gradle 模块版本与真源一致」"
                            "这条比对（否则同一个缺陷会红两条，判据就不可用了）"
                        )

        # core/kotlin 依赖的适配器 SPI 坐标 —— 它带的是**模块版本**，
        # 所以也必须跟着真源走（否则 Gradle 解析的是另一个版本的模块）。
        core_kts_path = os.path.join(root, "core", "kotlin", "build.gradle.kts")
        if os.path.isfile(core_kts_path):
            with open(core_kts_path, "r", encoding="utf-8") as fh:
                core_kts = fh.read()
            depm = re.search(r'com\.ro\.adapters:adapter-api:([^"\s)]+)', core_kts)
            if check(
                depm is not None,
                "core/kotlin 依赖的适配器 SPI 坐标读得出",
                "build.gradle.kts 里找不到 `com.ro.adapters:adapter-api:<版本>` 依赖",
            ):
                if version_format_ok:
                    check(
                        depm.group(1) == declared_version,
                        "core/kotlin 依赖的适配器 SPI 坐标版本与发布版本真源一致",
                        f"依赖的是 adapter-api:{depm.group(1)}，真源是 {declared_version} —— "
                        "它带的是**模块版本**，与 Gradle 模块版本同源，必须一起走",
                    )
                else:
                    print(
                        "[INFO] 版本格式不合法 —— 跳过「适配器 SPI 坐标版本与真源一致」"
                        "这条比对（否则同一个缺陷会红两条，判据就不可用了）"
                    )

    # =====================================================================
    # 断言 18：cosign 签名命令的**形态**（不是「有没有某个 flag」）
    # =====================================================================
    #
    # 2026-10-31 第一次真跑 release 流水线就炸在这里，根因是**参数顺序**：
    #
    #     cosign sign-blob --yes --bundle --key ../cosign.key ...
    #
    # `--bundle` 是「要吃一个值」的 flag，而 pflag 取值时
    # **不看下一个 token 是不是另一个 flag** → `--bundle` 把 `--key`
    # 当成了自己的值！后果是**三重**的：
    #   · `--key` 根本没传进去 → cosign 退回 **keyless**
    #     （私有期于是去 Fulcio 申请带仓库 URI 的证书
    #      → 仓库身份进了公开 CT 日志，**撤不回来**）；
    #   · 真正的私钥路径变成了**位置参数** → cosign 去签**私钥文件**；
    #   · bundle 被写到一个名为 `--key` 的文件里
    #     → 产物里根本没有 `.sigstore.json`。
    #
    # 之前的断言只看「命令里有没有 `--key` / `--tlog-upload`」——
    # 那只证明**字符串出现过**，证不了**参数没被吃掉**。
    # 这次事故里那些断言**全绿放行**了。
    #
    # 这一组判的是**参数结构**：
    #   ① `--bundle` 后面必须跟着一个**值**（不能是另一个 flag）；
    #   ② 位置参数**恰好一个** —— 那个被签名的文件；
    #   ③ bundle 的路径必须**逐字**等于 `<被签名的文件>.sigstore.json`。
    # =====================================================================

    # cosign 里「要吃一个值」的 flag（其余都是布尔开关）。
    #
    # ⚠️ 这份清单**必须**准：pflag 对这些 flag **无条件**取下一个 token，
    #    哪怕那个 token 看起来像另一个 flag —— 那正是本次事故的机制。
    #    清单缺一个 flag，解析出来的位置参数就会**少一个**，缺陷就看不见了。
    COSIGN_STRING_FLAGS = {
        "bundle",
        "key",
        "certificate",
        "certificate-chain",
        "identity-token",
        "signing-config",
        "trusted-root",
        "oidc-client-id",
        "oidc-client-secret-file",
        "oidc-provider",
        "oidc-redirect-url",
        "slot",
        "signing-algorithm",
    }

    def parse_sign_blob(cmd: str) -> tuple[dict, list]:
        """把一条 `cosign sign-blob` 命令解析成 (flag 值表, 位置参数列表)。

        取值规则**故意与 pflag 一致**：对「要吃值」的 flag **无条件**取下一个
        token —— 这正是 `--bundle` 会把 `--key` 吃掉的那条规则。
        """
        tokens = shlex.split(cmd)
        # 剥掉「cosign sign-blob」这段前缀 —— 程序名与子命令**也是**位置参数，
        # 但它们不是「待签名的对象」。不剥掉的话，位置参数恒为 3
        # （cosign / sign-blob / 文件），「恰好有一个位置参数」这条断言
        # 就会**永远红** —— 而永远红的断言比没有断言更坏：
        # 它看起来像在守，实际把门禁钉死了。
        for i in range(len(tokens) - 1):
            if tokens[i] == "cosign" and tokens[i + 1] == "sign-blob":
                tokens = tokens[i + 2:]
                break
        flags: dict = {}
        positionals: list[str] = []
        i = 0
        while i < len(tokens):
            tok = tokens[i]
            if tok.startswith("--"):
                if "=" in tok:
                    key, val = tok[2:].split("=", 1)
                    flags[key] = val
                    i += 1
                    continue
                key = tok[2:]
                if key in COSIGN_STRING_FLAGS and i + 1 < len(tokens):
                    flags[key] = tokens[i + 1]
                    i += 2
                    continue
                flags[key] = True
                i += 1
                continue
            positionals.append(tok)
            i += 1
        return flags, positionals

    # `sign_cmds` 已在上面算好（同一作用域），这里**直接复用** ——
    # 不重新绑定，也不重复「workflow 里有 cosign 签名步骤」那条断言：
    # 重复的标签会让汇总里的断言条数虚高，读起来像门禁在骗人。
    for idx, cmd in enumerate(sign_cmds, start=1):
        try:
            flags, positionals = parse_sign_blob(cmd)
        except ValueError as exc:
            check(
                False,
                f"第 {idx} 处 cosign 签名的命令形态可解析",
                f"引号不配对：{exc}",
            )
            continue
        bundle = flags.get("bundle")
        check(
            isinstance(bundle, str) and not bundle.startswith("-"),
            f"第 {idx} 处 cosign 签名的 --bundle 有明确的值",
            f"命令是 {cmd!r} —— `--bundle` 会把下一个 token 吃掉，"
            "**哪怕那个 token 看起来像另一个 flag**（pflag 就是这么取的）；"
            "于是 `--key` 根本没传进去，cosign 退回 keyless，"
            "而私钥路径会变成位置参数被当成待签名的对象",
        )
        check(
            len(positionals) == 1,
            f"第 {idx} 处 cosign 签名恰好有一个位置参数",
            f"位置参数是 {positionals} —— 多了就说明某个 flag 的**值**"
            "被当成了参数（`--bundle` 吃掉 `--key` 时，私钥路径就会变成位置参数，"
            "cosign 会去签私钥而不是产物）",
        )
        if isinstance(bundle, str) and len(positionals) == 1:
            check(
                bundle == positionals[0] + ".sigstore.json",
                f"第 {idx} 处 cosign 签名的 bundle 名与签名对象逐字对应",
                f"bundle 写的是 {bundle!r}，签名对象是 {positionals[0]!r} —— "
                "两者必须逐字对应，否则验签侧在 Release 上找不到 bundle",
            )

    # =====================================================================
    # 断言 19：调用 `gh release` 的步骤必须能拿到 GH_TOKEN
    # =====================================================================
    #
    # 2026-10-31 第二次真跑：release 作业**第一次真正执行**到「创建或更新 Release」，
    # gh 直接报：
    #
    #     gh: To use GitHub CLI in a GitHub Actions workflow, set the GH_TOKEN
    #         environment variable.
    #     Error: Process completed with exit code 4.
    #
    # 机制：`gh` 只认 `GH_TOKEN` / `GITHUB_TOKEN` **环境变量**
    # （或 ~/.config/gh/hosts.yml），而 GitHub Actions **不会**把 `github.token`
    # 自动放进环境变量 → 不显式给，`gh` 就以退出码 4 失败 →
    # **发布作业红，产物一个都发不出去**。
    #
    # 为什么第一次真跑没暴露：这个作业**从没执行到那一步**
    # （4 个 CLI 作业先红了 → collect 不成立 → release 被跳过）。
    # → 「**从没跑过的代码路径**」里藏着只有真跑才能发现的缺陷 ——
    #   而门禁判的是 `if:` 表达式与产物处理逻辑，**不判 gh 的认证**。
    #
    # 判据：凡是 `run:` 里出现 `gh release` 的步骤，
    #      该步骤的 `env:` 或**所属作业的** `env:` 里必须有 token，
    #      且它的值必须来自 secret / 内置 token（**不许**写字面量）。
    gh_steps: list[tuple[str, Step]] = []
    for job in jobs.values():
        for step in parse_steps(job.lines):
            if re.search(r"\bgh\s+release\b", step.run_text):
                gh_steps.append((job.id, step))

    check(
        bool(gh_steps),
        "workflow 里确实有 gh release 调用（否则这条断言是空转）",
        "一条 `gh release` 都没找到 —— 这条断言会永远绿，"
        "而它看起来像在守着 gh 的认证",
    )

    TOKEN_ENV_NAMES = ("GH_TOKEN", "GITHUB_TOKEN")
    for job_id, step in gh_steps:
        owner = jobs[job_id]
        token_name: str | None = None
        token_value = ""
        for name in TOKEN_ENV_NAMES:
            if name in step.env_keys:
                token_name = name
                token_value = step.env_values.get(name, "")
                break
            if name in owner.env_keys:
                token_name = name
                token_value = owner.env_values.get(name, "")
                break
        check(
            token_name is not None,
            f"{job_id} 作业里调用 gh release 的步骤能拿到 GH_TOKEN",
            f"步骤「{step.name}」跑了 `gh release`，但 GH_TOKEN 既不在该步骤的 env 里，"
            f"也不在 {job_id} 作业的 env 里 —— gh **不会**自动使用 github.token，"
            f"它只认 GH_TOKEN / GITHUB_TOKEN 环境变量；"
            f"而 Actions **不会**把 github.token 放进环境变量 → "
            f"gh 以退出码 4 失败（发布作业红，产物发不出去）",
        )
        if token_name is not None:
            check(
                "secrets." in token_value or "github.token" in token_value,
                f"{job_id} 作业里 {token_name} 的值来自 secret / 内置 token",
                f"值写的是 {token_value!r} —— 它必须是 "
                "${{ secrets.GITHUB_TOKEN }} 或 ${{ github.token }}；"
                "写字面量等于把 token 写进仓里",
            )

    print()
    if failures:
        print(f"[FAIL] 发布计划门禁失败：{len(failures)} 项断言未通过", file=sys.stderr)
        for line in failures:
            print(f"       - {line}", file=sys.stderr)
        return 1
    print(f"[PASS] 发布计划门禁通过：{len(passes)} 项断言全部成立")
    print("       · 每个产物声明自己的环境需求；Windows 的 ro-cli 不需要 Xcode。")
    print("       · 同类产物的处理逻辑逐项一致 —— Windows 与 Linux 走同一条路径。")
    print("       · Apple 专属工具链只出现在 apple 渠道；每一个产物都被验签。")
    print("       · cosign 的参数**结构**是对的：--bundle 有明确的值，只有一个位置参数。")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
