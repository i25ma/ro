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
# 退出码：0 = 全部通过；1 = 有断言失败。
# =============================================================================
from __future__ import annotations

import argparse
import json
import os
import re
import sys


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

    def __repr__(self) -> str:  # pragma: no cover
        return f"<Job {self.id} needs={self.needs} if={self.if_expr!r}>"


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
        else:
            check(
                job.runs_on == art["runner"],
                f"产物 {aid} 的 runner 与声明一致（{art['runner']}）",
                f"workflow 里是 {job.runs_on}",
            )

    # ---- 断言 2：workflow 里构建出来的产物都在声明里（不多不少）--------------
    declared_ids = set(by_id)
    for job in jobs.values():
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
    # CLI 组的 requires 不含 xcode，所以 `xcframework` 绝不能是 hard(collect) 的一员；
    # 而 iOS 组的 requires 含 rust，覆盖了 CLI 组的 rust，
    # 所以 CLI 的 `build` 出现在 iOS 的发布路径上是允许的。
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
        own_reqs = set(art.get("requires", []))
        own_job = art["built_by"]
        for other_job in sorted(hard):
            if other_job == own_job:
                continue  # 自己这一组
            other_reqs = job_requires.get(other_job, set())
            members = "、".join(job_members.get(other_job, []))
            # 标签只陈述**不变量**；成立与否由 [PASS]/[FAIL] 前缀与说明给出。
            # （早先把「环境覆盖了它」写进标签，导致 FAIL 时读起来自相矛盾。）
            covered = other_reqs <= own_reqs
            check(
                covered,
                f"产物 {art['id']} 的发布不被「{members}」的构建环境卡住",
                (
                    f"{other_job} 虽在硬依赖里，但 {art['id']} 的环境覆盖了它"
                    if covered
                    else f"{art['id']}.requires={sorted(own_reqs)} 未覆盖 "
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

    print()
    if failures:
        print(f"[FAIL] 发布计划门禁失败：{len(failures)} 项断言未通过", file=sys.stderr)
        for line in failures:
            print(f"       - {line}", file=sys.stderr)
        return 1
    print(f"[PASS] 发布计划门禁通过：{len(passes)} 项断言全部成立")
    print("       每个产物声明自己的环境需求；Windows 的 ro-cli 不需要 Xcode。")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
