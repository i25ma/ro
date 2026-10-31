#!/usr/bin/env python3
# =============================================================================
# selftest_release_privacy.py —— 发布计划门禁「私有期可见性开关」的**失败路径自检**
#
# ## 它证明什么
# ----------------
# 门禁自己全绿**不等于**它真的会红。
# 一条从没被触发过的断言，和一条根本没有的断言，在结果上长得一模一样 ——
# 所以「断言 13 写完了」这句话本身没有任何证据价值。
#
# 这个自检把每条保护**亲手拆掉一次**，然后要求：
#   ① 门禁当场报红（退出码非 0）；
#   ② 报红的那一行**点名了正确的理由**（不是碰巧因为别的断言红了）。
#
# 第 ② 条尤其重要：如果变异只是「让门禁变红」，但红的原因与被拆掉的那条保护
# 无关，那么这条保护就**没有被真正验证过** —— 门禁仍然可能是假的。
#
# ## 为什么这些保护值得验证
# --------------------------
# 私有期（仓库还没开放）向公开透明日志写入 = 把仓库身份**永久**留在公开索引里
# —— Rekor 的条目里带着 Fulcio 证书，证书里有仓库 URI（仓库名 / workflow 路径 /
# tag），任何人按仓库名就能检索到，撤不回来。
#
# 而「等仓库开放后记得把开关改回来」靠人记必然失效 → 开关必须由可见性驱动。
# 这套东西一旦被误改，后果是**不可撤销**的对外暴露，所以必须被门禁钉死。
#
# ## 顺带钉住的一个反直觉事实
# --------------------------
# 验签侧必须带 `--insecure-ignore-tlog`（M5）。这一点本机用 cosign v2.4.1
# 受控实测过：bundle 里没有 Rekor 条目时，不带该开关的 `cosign verify-blob`
# 会以 `signature not found in transparency log` 失败。
# → **签名侧与验签侧必须同源**，否则私有期的发布必然红。
#
# 用法：python tools/selftest_release_privacy.py [仓库根]
# 退出码：0 = 全部变异都被抓到；1 = 有变异逃过（门禁是假的）。
# =============================================================================
from __future__ import annotations

import io
import os
import re
import shutil
import subprocess
import sys
import tempfile

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GUARD_REL = os.path.join("tools", "check_release_plan.py")
WORKFLOW_REL = os.path.join(".github", "workflows", "release.yml")
PLAN_REL = "release-targets.json"
# 版本约定的真源与相关声明点 —— 断言 15 / 17 会读它们，
# 所以自检的暂存目录里**必须**带上，否则基线不绿（基线不绿 = 每个变异都
# 「被抓住」= 自检失去意义）。
CARGO_REL = "Cargo.toml"
PLAN_FORMAT_REL = os.path.join("crates", "ro-plan-format", "Cargo.toml")
SBOM_SCRIPT_REL = os.path.join("scripts", "check-sbom.sh")
# 信任锚（私有期验签用）。它原本定义在文件后部 —— 而 M13 的变异表要引用它，
# 所以必须提前；否则模块加载时就是 NameError。
PUBKEY_REL = os.path.join("release", "cosign.pub")


# -----------------------------------------------------------------------------
# 变异清单
# -----------------------------------------------------------------------------
# (变异名, 对 release.yml 的替换, 期望被点名的断言理由, 对**暂存文件**的操作)
#
# 第四项是「暂存文件上的变异」—— 有些保护不在 workflow 文本里，而在别的文件里
# （例如 Cargo.toml 的版本号、SBOM 门禁里写死的版本）。
# 早先 M13（信任锚不在仓里）是靠**比对变异名**来特殊处理的，
# 那种写法正是「变异的名字与它实际注入的那一处对不上」的温床
# —— 名字错了、理由对了 = 保护没被验证过，而自检照样全绿。
# 所以改成统一的操作表：每个变异都明确写出它动的是哪个文件。
#
# 暂存文件上的操作有三种：
#   ("replace",  相对路径, 旧片段, 新片段) —— 替换；片段不在就当场失败
#   ("drop",     相对路径)                   —— 删掉那个文件
#   ("delete_step", 相对路径, 步骤名)         —— 删掉 workflow 里那个具名步骤
#
# 步骤按**名字**删而不是按手抄的片段替换：手抄的片段迟早与源文件对不上，
# 而对不上时变异会**静默不生效** —— 那正是本项目吃过亏的地方。
MUTATIONS: list[tuple[str, tuple[tuple[str, str], ...], str, tuple]] = [
    (
        "M1 删掉 provenance 的可见性守卫",
        (
            (
                "    if: github.event.repository.visibility == 'public'\n",
                "",
            ),
        ),
        "provenance 只在公开仓跑",
        (),
    ),
    (
        "M2 release job 去掉 always()（provenance 一跳过，发布就跟着跳过）",
        (
            (
                "    if: always() && needs.collect.result == 'success'\n",
                "    if: needs.collect.result == 'success'\n",
            ),
        ),
        "release job 容忍 provenance 被跳过",
        (),
    ),
    (
        "M3 release job 把 provenance 约束成硬依赖",
        (
            (
                "    if: always() && needs.collect.result == 'success'\n",
                "    if: always() && needs.collect.result == 'success'"
                " && needs.provenance.result == 'success'\n",
            ),
        ),
        "provenance 是 release 的软依赖",
        (),
    ),
    (
        "M4 签名侧把 tlog 开关写死成 true",
        (
            (
                '            --tlog-upload="$REPO_IS_PUBLIC" \\\n',
                "            --tlog-upload=true \\\n",
            ),
        ),
        "cosign 签名的 tlog 开关由可见性驱动",
        (),
    ),
    (
        "M5 验签侧删掉 --insecure-ignore-tlog",
        (
            (
                '            --insecure-ignore-tlog="$REPO_IS_PUBLIC" \\\n',
                "",
            ),
        ),
        "cosign 验签与签名口径一致",
        (),
    ),
    (
        "M6 可见性变量被写死成 true",
        (
            (
                "  REPO_IS_PUBLIC: ${{ github.event.repository.visibility == 'public' }}\n",
                "  REPO_IS_PUBLIC: true\n",
            ),
        ),
        "公开透明日志开关由仓库可见性驱动",
        (),
    ),
    (
        "M7 私有期签名不用仓库自有密钥（退回 keyless）",
        (
            (
                "            --key ../cosign.key \\\n",
                "",
            ),
        ),
        "用仓库自有密钥",
        (),
    ),
    (
        "M8 私有期签名混入证书身份参数（退回 keyless）",
        (
            (
                "            --key ../cosign.key \\\n",
                "            --key ../cosign.key "
                "--certificate-identity-regexp \"$COSIGN_CERT_IDENTITY\" \\\n",
            ),
        ),
        "不用 keyless",
        (),
    ),
    (
        "M9 私有期验签不用仓库公钥",
        (
            (
                '            --key "$GITHUB_WORKSPACE/$RELEASE_SIGNING_PUBKEY" \\\n',
                "",
            ),
        ),
        "用仓库自有公钥",
        (),
    ),
    (
        "M10 私有期验签改用仓外的公钥（信任锚不可审阅）",
        (
            (
                '            --key "$GITHUB_WORKSPACE/$RELEASE_SIGNING_PUBKEY" \\\n',
                '            --key "$GITHUB_WORKSPACE/dist/cosign.pub" \\\n',
            ),
        ),
        "用仓内那把可审阅的公钥",
        (),
    ),
    (
        "M11 公开期验签去掉 keyless 身份绑定",
        (
            (
                '            --certificate-identity-regexp "$COSIGN_CERT_IDENTITY" \\\n',
                "",
            ),
        ),
        "保留 keyless 身份绑定",
        (),
    ),
    (
        "M12 公开期签名混入仓库自有密钥",
        (
            (
                '          cosign sign-blob --yes \\\n'
                '            --tlog-upload="$REPO_IS_PUBLIC" \\\n'
                '            --bundle "${{ matrix.archive }}.sigstore.json" \\\n'
                '            "${{ matrix.archive }}"\n',
                '          cosign sign-blob --yes \\\n'
                '            --key ../cosign.key \\\n'
                '            --tlog-upload="$REPO_IS_PUBLIC" \\\n'
                '            --bundle "${{ matrix.archive }}.sigstore.json" \\\n'
                '            "${{ matrix.archive }}"\n',
            ),
        ),
        "不用仓库自有密钥",
        (),
    ),
]

# M13 不改 workflow 文本，而是动**暂存出来的文件**（公钥不在仓里）——
# 它的失败点在「信任锚不存在」这条断言上。
#
# ⚠️ 早先这里是「按变异名特殊处理」的（`if name == STAGE_DROP_PUBKEY`）——
# 那种写法把「注入点」藏在**名字**里：名字一改，注入点就悄悄对不上，
# 而自检照样显示「全绿」。现在改成统一的操作表。
MUTATIONS.append(
    (
        "M13 私有期验签的信任锚（公钥文件）不在仓里",
        (),
        "在仓库里真实存在",
        (("drop", PUBKEY_REL),),
    )
)

# ---- 版本约定的四条新变异 --------------------------------------------------
# 它们分别拆掉断言 15 / 16 / 17 的四块保护：格式、运行时校验、跨仓契约
# crate 的版本、SBOM 门禁里写死的版本。
MUTATIONS.extend(
    [
        (
            "M14 发布版本被改成带补丁号（违反「补丁号恒为 0」）",
            (),
            "补丁号恒为 0",
            (("replace", CARGO_REL, 'version = "0.1.0"', 'version = "0.1.1"'),),
        ),
        (
            "M15 build job 删掉「校验 tag 与版本一致」步骤",
            (),
            "校验 tag 与仓库声明的版本",
            (("delete_step", WORKFLOW_REL, "校验 tag 与仓库声明的版本一致"),),
        ),
        (
            "M16 跨仓契约 crate 的版本与版本真源漂移",
            (),
            "跨仓契约 crate",
            (
                (
                    "replace",
                    PLAN_FORMAT_REL,
                    'version = "0.1.0"',
                    'version = "0.9.9"',
                ),
            ),
        ),
        (
            "M17 SBOM 门禁把发布版本写死（版本一改就悄悄过期）",
            (),
            "不许写死",
            (
                (
                    "replace",
                    SBOM_SCRIPT_REL,
                    '--subject-version "$RO_VERSION"',
                    "--subject-version 0.1.0",
                ),
            ),
        ),
    # M18 复现 2026-10-31 那次事故的**参数形态**：
    # `--bundle` 不给值 → 它把 `--key` 当成自己的值 → `--key` 没传进去
    # （cosign 退回 keyless）、私钥路径变成位置参数（去签私钥）、
    # bundle 被写到一个名为 `--key` 的文件里。
    #
    # ⚠️ 这条用例的存在理由：**当时的断言只看「命令里有没有 `--key`」**，
    # 而那**全绿放行**了这次事故 —— 字符串出现过，参数却被吃掉了。
    (
        "M18 cosign 签名的 --bundle 不给值（2026-10-31 事故形态）",
        (
            (
                '          cosign sign-blob --yes \\\n'
                '            --key ../cosign.key \\\n'
                '            --tlog-upload="$REPO_IS_PUBLIC" \\\n'
                '            --bundle "${{ matrix.archive }}.sigstore.json" \\\n'
                '            "${{ matrix.archive }}"\n',
                '          cosign sign-blob --yes  --bundle \\\n'
                '            --key ../cosign.key \\\n'
                '            --tlog-upload="$REPO_IS_PUBLIC" \\\n'
                '            "${{ matrix.archive }}.sigstore.json" "${{ matrix.archive }}"\n',
            ),
        ),
        "恰好有一个位置参数",
        (),
    ),
    # M19 复现 2026-10-31 第二次真跑的事故形态：
    # release 作业**第一次真正执行**到「创建或更新 Release」→ gh 报
    #     gh: To use GitHub CLI in a GitHub Actions workflow, set the GH_TOKEN
    #         environment variable.
    #     Error: Process completed with exit code 4.
    # 机制：gh 只认 GH_TOKEN / GITHUB_TOKEN **环境变量**，而 Actions 不会把
    # github.token 自动放进环境变量 → 不显式给，发布作业就红、产物发不出去。
    #
    # ⚠️ 这条用例的存在理由：这个作业在第一次真跑里**从没执行到那一步**
    #    （4 个 CLI 作业先红了 → collect 不成立 → release 被跳过）——
    #    「**从没跑过的代码路径**」里藏着只有真跑才能发现的缺陷。
    (
        "M19 release 作业没有给 gh 的 GH_TOKEN（2026-10-31 第二次真跑事故形态）",
        (
            (
                "    env:\n      GH_TOKEN: ${{ secrets.GITHUB_TOKEN }}\n",
                "",
            ),
        ),
        "gh **不会**自动使用 github.token",
        (),
    ),
    ]
)


def run_gate(root: str, py: str) -> tuple[int, str]:
    proc = subprocess.run(
        [py, os.path.join(root, GUARD_REL), "--root", root],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def _stage(repo: str, tmp: str, workflow_text: str) -> None:
    os.makedirs(os.path.join(tmp, ".github", "workflows"), exist_ok=True)
    os.makedirs(os.path.join(tmp, "tools"), exist_ok=True)
    shutil.copy2(
        os.path.join(repo, PLAN_REL), os.path.join(tmp, PLAN_REL)
    )
    shutil.copy2(
        os.path.join(repo, GUARD_REL), os.path.join(tmp, GUARD_REL)
    )
    # 版本真源与它的「其它声明点」—— 断言 15 / 17 要读它们，
    # 少带一个基线就不绿。
    for rel in (CARGO_REL, PLAN_FORMAT_REL, SBOM_SCRIPT_REL):
        dst = os.path.join(tmp, rel)
        # 目标可能带子目录（crates/…/Cargo.toml、scripts/…）—— 必须先建出来，
        # 否则 copy2 直接抛 FileNotFoundError，而那会把「基线不绿」伪装成
        # 一个看不懂的崩溃。
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy2(os.path.join(repo, rel), dst)
    # 私有期验签的信任锚 —— staging 必须带上它，否则基线就不绿，
    # 而「基线不绿」会让每个变异都「被抓住」，自检就失去意义了。
    pub_src = os.path.join(repo, PUBKEY_REL)
    if os.path.isfile(pub_src):
        pub_dst = os.path.join(tmp, PUBKEY_REL)
        os.makedirs(os.path.dirname(pub_dst), exist_ok=True)
        shutil.copy2(pub_src, pub_dst)
    with open(
        os.path.join(tmp, WORKFLOW_REL), "w", encoding="utf-8", newline="\n"
    ) as fh:
        fh.write(workflow_text)


def delete_step(text: str, step_name: str) -> str:
    """从 workflow 文本里删掉一个具名步骤（含它的 run 体）。

    按**名字**删，而不是按一段手抄的片段替换 —— 手抄的片段迟早与源文件
    对不上，而对不上时变异会**静默不生效**（自检却会显示「通过」）。
    """
    lines = text.splitlines(keepends=True)
    out: list[str] = []
    i = 0
    n = len(lines)
    removed = False
    while i < n:
        line = lines[i]
        m = re.match(r"^(\s*)- name:\s*(.+?)\s*$", line)
        if m and not removed:
            name = m.group(2).strip().strip("'\"")
            if name == step_name:
                removed = True
                indent = len(m.group(1))
                i += 1
                # 删到下一个同级条目为止（下一个步骤、或下一个 job）。
                while i < n:
                    nxt = lines[i]
                    if nxt.strip():
                        cur = len(nxt) - len(nxt.lstrip())
                        if cur <= indent:
                            break
                    i += 1
                continue
        out.append(line)
        i += 1
    if not removed:
        raise ValueError(f"workflow 里找不到名为「{step_name}」的步骤")
    return "".join(out)


def _apply_stage_op(tmp: str, op: tuple) -> None:
    """把一个「暂存文件上的变异」落到暂存目录里。

    片段对不上时**当场抛错** —— 静默不生效的变异会让自检显示「通过」，
    而那条保护其实一次都没被验证过。
    """
    kind = op[0]
    if kind == "drop":
        path = os.path.join(tmp, op[1])
        if os.path.isfile(path):
            os.remove(path)
        return
    if kind == "replace":
        _, rel, old, new = op
        path = os.path.join(tmp, rel)
        with io.open(path, "r", encoding="utf-8", newline="") as fh:
            text = fh.read()
        if old not in text:
            raise ValueError(f"{rel} 里找不到待替换的片段：{old!r}")
        with io.open(path, "w", encoding="utf-8", newline="") as fh:
            fh.write(text.replace(old, new, 1))
        return
    if kind == "delete_step":
        _, rel, step_name = op
        path = os.path.join(tmp, rel)
        with io.open(path, "r", encoding="utf-8", newline="") as fh:
            text = fh.read()
        with io.open(path, "w", encoding="utf-8", newline="") as fh:
            fh.write(delete_step(text, step_name))
        return
    raise ValueError(f"未知的暂存操作：{kind!r}")


def main(argv: list[str]) -> int:
    repo = os.path.abspath(argv[0]) if argv else REPO_ROOT
    py = sys.executable

    guard = os.path.join(repo, GUARD_REL)
    workflow = os.path.join(repo, WORKFLOW_REL)
    for path in (guard, workflow, os.path.join(repo, PLAN_REL)):
        if not os.path.isfile(path):
            print(f"[FAIL] 找不到文件: {path}", file=sys.stderr)
            return 1

    # --- 基线：必须先绿，否则后面全是噪音 -----------------------------------
    code, out = run_gate(repo, py)
    if code != 0:
        print("[FAIL] 基线就不绿 —— 变异验证的前提没了", file=sys.stderr)
        print(out[-3000:], file=sys.stderr)
        return 1
    # 断言条数**取门禁自己报的数字**，不要数 `[PASS]` 行 ——
    # `[PASS]` 行数里还包含一行汇总，数出来会多 1，读起来像门禁在骗人。
    baseline_n = "?"
    for line in out.splitlines():
        if "项断言全部成立" in line:
            digits = "".join(ch for ch in line if ch.isdigit())
            if digits:
                baseline_n = digits
            break
    print(f"[PASS] 基线绿（门禁自报 {baseline_n} 项断言）")

    original = open(workflow, "r", encoding="utf-8").read()
    failures: list[str] = []
    for name, edits, expect_reason, stage_ops in MUTATIONS:
        text = original
        applied = True
        for old, new in edits:
            if old not in text:
                failures.append(f"{name}：待替换的片段在 release.yml 里不存在 → 变异没生效")
                applied = False
                break
            text = text.replace(old, new, 1)
        if not applied:
            print(f"[FAIL] {name} → 变异没生效")
            continue

        tmp = tempfile.mkdtemp(prefix="ro-release-privacy-")
        try:
            _stage(repo, tmp, text)
            op_failed = False
            for op in stage_ops:
                try:
                    _apply_stage_op(tmp, op)
                except Exception as exc:  # noqa: BLE001 —— 变异没生效必须报出来
                    failures.append(f"{name}：暂存文件上的变异没生效 → {exc}")
                    op_failed = True
                    break
            if op_failed:
                print(f"[FAIL] {name} → 变异没生效")
                continue
            code, out = run_gate(tmp, py)
            if code == 0:
                failures.append(f"{name}：门禁**仍然全绿** —— 这条断言是假的")
                print(f"[FAIL] {name} → 门禁仍然全绿（逃过）")
                continue
            # 「点名了正确的理由」= 存在一行以 [FAIL] 开头且**包含**期望理由。
            # 不能用前缀相等 —— 门禁的标签带序号（「第 1 处 …」），
            # 那是标签的一部分，但断言要认的是**理由**。
            hit = any(
                line.startswith("[FAIL]") and expect_reason in line
                for line in out.splitlines()
            )
            if not hit:
                failures.append(
                    f"{name}：门禁报红了，但**没有点名**「{expect_reason}」"
                )
                print(f"[FAIL] {name} → 报红了但点名不对")
                print(f"      期望理由包含：{expect_reason}")
                print("      实际输出尾部：")
                print("      " + out[-1200:].replace("\n", "\n      "))
                continue
            print(f"[PASS] {name} → 门禁报红并点名「{expect_reason}」")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    print()
    if failures:
        print(f"[FAIL] 变异验证失败：{len(failures)} 项", file=sys.stderr)
        for line in failures:
            print("       - " + line, file=sys.stderr)
        return 1
    print(f"[PASS] 变异验证通过：{len(MUTATIONS)} 个变异全部被抓到")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
