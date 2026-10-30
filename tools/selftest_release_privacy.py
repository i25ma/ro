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

import os
import shutil
import subprocess
import sys
import tempfile

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GUARD_REL = os.path.join("tools", "check_release_plan.py")
WORKFLOW_REL = os.path.join(".github", "workflows", "release.yml")
PLAN_REL = "release-targets.json"


# -----------------------------------------------------------------------------
# 变异清单
# -----------------------------------------------------------------------------
# (变异名, 对 release.yml 的替换, 期望被点名的断言理由)
MUTATIONS: list[tuple[str, tuple[tuple[str, str], ...], str]] = [
    (
        "M1 删掉 provenance 的可见性守卫",
        (
            (
                "    if: github.event.repository.visibility == 'public'\n",
                "",
            ),
        ),
        "provenance 只在公开仓跑",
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
    ),
    (
        "M12 公开期签名混入仓库自有密钥",
        (
            (
                "          cosign sign-blob --yes --bundle \\\n"
                '            --tlog-upload="$REPO_IS_PUBLIC" \\\n'
                '            "${{ matrix.archive }}.sigstore.json" "${{ matrix.archive }}"\n',
                "          cosign sign-blob --yes --bundle \\\n"
                '            --key ../cosign.key \\\n'
                '            --tlog-upload="$REPO_IS_PUBLIC" \\\n'
                '            "${{ matrix.archive }}.sigstore.json" "${{ matrix.archive }}"\n',
            ),
        ),
        "不用仓库自有密钥",
    ),
]

# 需要额外动 staging 的变异（删掉公钥文件）
STAGE_DROP_PUBKEY = "M13 私有期验签的信任锚（公钥文件）不在仓里"


# M13 不改 workflow 文本，而是动**暂存出来的文件**（公钥不在仓里）——
# 它的失败点在「信任锚不存在」这条断言上。
MUTATIONS.append(
    (
        STAGE_DROP_PUBKEY,
        (),
        "在仓库里真实存在",
    )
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


PUBKEY_REL = os.path.join("release", "cosign.pub")


def _stage(repo: str, tmp: str, workflow_text: str) -> None:
    os.makedirs(os.path.join(tmp, ".github", "workflows"), exist_ok=True)
    os.makedirs(os.path.join(tmp, "tools"), exist_ok=True)
    shutil.copy2(
        os.path.join(repo, PLAN_REL), os.path.join(tmp, PLAN_REL)
    )
    shutil.copy2(
        os.path.join(repo, GUARD_REL), os.path.join(tmp, GUARD_REL)
    )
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
    for name, edits, expect_reason in MUTATIONS:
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
            if name == STAGE_DROP_PUBKEY:
                pub = os.path.join(tmp, PUBKEY_REL)
                if os.path.isfile(pub):
                    os.remove(pub)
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
