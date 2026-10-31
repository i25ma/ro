#!/usr/bin/env python3
# =============================================================================
# 在线安装器门禁 —— 核对 `install.sh` / `install.ps1` 与 `release-targets.json` 一致。
#
# ## 它要挡住什么
# ----------------
# 1. **两份入口漂移**：POSIX 入口与 Windows 入口各写一张平台表，
#    改一份忘另一份 → Windows 用户下到不存在的包。
#    本门禁要求：**脚本内嵌的表 ≡ 声明派生的表**，三方**双向集合相等**。
#
# 2. **校验被悄悄降级**：安装器最危险的退化不是「装不上」，
#    而是「装上了但没校验」。SHA256SUMS 拿不到时若改成「靠 TLS 蒙混过关」，
#    用户拿到的是**没验过来源的二进制**，而且没有任何提示。
#    本门禁要求：**sha256 校验是硬失败**，且**不得存在降级路径**。
#
# 3. **平台处理分叉**：归档格式、下载规则、校验规则在两个入口里必须一致。
#    这正是发布计划那轮刚消灭掉的毛病（Windows 走 zip、Linux 走 tar）。
#    本门禁要求：脚本里**只允许一种归档格式**。
#
# 4. **隐式依赖**：安装器跑在**客户的机器**上。
#    依赖 jq、或依赖 `read`（管道执行时 stdin 不是 tty）→ 用户会看到「脚本卡住了」。
#
# 5. **边界越界**：安装器是**公开仓的产物**，脚本里不得出现私有仓名。
#
# 退出码：0 = 全部通过；1 = 有断言失败。
# =============================================================================
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):  # pragma: no cover
        pass


TABLE_BEGIN = "PLATFORM_TABLE BEGIN"
TABLE_END = "<<< PLATFORM_TABLE END"


class PlanError(RuntimeError):
    pass


def extract_platform_table(text: str) -> list[tuple[str, str, str, str]] | None:
    """取出脚本内嵌的平台表。

    格式：`<key>|<target-triple>|<archive-file>|<binary-inside-archive>`
    注释行与空行忽略。返回 None = 找不到标记块（脚本结构变了）。
    """
    begin = text.find(TABLE_BEGIN)
    end = text.find(TABLE_END)
    if begin < 0 or end < 0 or end < begin:
        return None
    block = text[begin + len(TABLE_BEGIN): end]
    rows: list[tuple[str, str, str, str]] = []
    for line in block.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        # 赋值行不是表内容：sh 用 `PLATFORM_TABLE='` … `'` 包住整张表，
        # 这两行必须被跳过 —— 但**不能**因此放松对表数据行的列数要求。
        if re.match(r"^[A-Za-z_][A-Za-z0-9_]*='?$", line) or line == "'":
            continue
        parts = line.split("|")
        if len(parts) != 4:
            raise PlanError(
                f"平台表的行不是 4 列（key|target|archive|binary）：{line!r}"
            )
        rows.append((parts[0], parts[1], parts[2], parts[3]))
    return rows


def strip_ps_comments(text: str) -> str:
    """剥掉 `#` 行注释（保留内容）。

    门禁要扫的是**行为**，不是散文 —— 我们自己的注释里会写
    「早先这里按 runner.os 分叉」这种句子，那句话不该让门禁误报自己。
    """
    out = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("#"):
            continue
        out.append(line)
    return "\n".join(out)


def find_posix_shell() -> str | None:
    """找一个**真的能执行 POSIX shell** 的解释器。

    Windows 上 `shutil.which("bash")` 很可能找到的是
    `C:\\Windows\\System32\\bash.exe` —— 那是 **WSL 启动器**。
    没装发行版时它会直接报错退出，而那个报错**不是**语法错误。
    拿它去判「脚本语法对不对」会得到一个**假红**。

    所以这里显式排除 System32 / SysNative 下的 bash，并补上
    Git Bash 的已知安装位置（它常常不在 PATH 里）。
    """
    candidates: list[str] = []
    for name in ("sh", "bash"):
        found = shutil.which(name)
        if found:
            candidates.append(found)
    for known in (
        r"C:\Program Files\Git\bin\bash.exe",
        r"C:\Program Files\Git\usr\bin\bash.exe",
    ):
        if os.path.isfile(known):
            candidates.append(known)

    seen: set[str] = set()
    for path in candidates:
        norm = path.replace("/", "\\").lower()
        if norm in seen:
            continue
        seen.add(norm)
        if "\\system32\\" in norm or "\\sysnative\\" in norm:
            continue  # WSL 启动器，不是 POSIX shell
        return path
    return None


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="在线安装器门禁")
    ap.add_argument("--root", required=True, help="仓库根目录")
    args = ap.parse_args(argv)

    root = os.path.abspath(args.root)
    sh_path = os.path.join(root, "install.sh")
    ps_path = os.path.join(root, "install.ps1")
    plan_path = os.path.join(root, "release-targets.json")

    failures: list[str] = []
    passes: list[str] = []
    skipped: list[str] = []

    def check(ok: bool, label: str, detail: str = "") -> bool:
        if ok:
            passes.append(label)
            print(f"[PASS] {label}")
        else:
            failures.append(f"{label}{('：' + detail) if detail else ''}")
            print(f"[FAIL] {label}{('：' + detail) if detail else ''}")
        return ok

    def skip(label: str, why: str) -> None:
        skipped.append(label)
        print(f"[SKIP] {label}：{why}")

    for label, path in (
        ("install.sh", sh_path),
        ("install.ps1", ps_path),
        ("release-targets.json", plan_path),
    ):
        if not os.path.isfile(path):
            print(f"[FAIL] 文件不存在: {path}", file=sys.stderr)
            return 1

    sh_text = open(sh_path, "r", encoding="utf-8").read()
    ps_text = open(ps_path, "r", encoding="utf-8").read()
    plan = json.load(open(plan_path, "r", encoding="utf-8"))

    install = plan.get("install", {})
    # platform_map 里带一个 `_comment` 说明块 —— 它不是一张平台
    platform_map = {
        k: v for k, v in plan.get("platform_map", {}).items()
        if not k.startswith("_")
    }
    artifacts = plan.get("artifacts", [])
    cli_artifacts = [a for a in artifacts if a.get("kind") == "cli"]

    # =====================================================================
    # 断言 1：声明自洽 —— platform_map 与 cli 产物的 target 双向相等
    # =====================================================================
    map_targets = {spec["target"] for spec in platform_map.values()}
    cli_targets = {a["target"] for a in cli_artifacts}
    check(
        map_targets == cli_targets,
        "platform_map 的 target 集合与 cli 产物的 target 集合双向相等",
        f"platform_map={sorted(map_targets)} / cli={sorted(cli_targets)}",
    )

    # =====================================================================
    # 断言 2：期望的平台表（从声明派生）
    # =====================================================================
    by_target = {a["target"]: a for a in cli_artifacts}
    expected_rows: list[tuple[str, str, str, str]] = []
    derived_ok = True
    for key, spec in platform_map.items():
        art = by_target.get(spec["target"])
        if art is None:
            derived_ok = False
            check(False, f"platform_map 的 {key} 能找到对应产物", f"target={spec['target']}")
            continue
        expected_rows.append((key, spec["target"], art["archive"], art["binary"]))
    expected_rows.sort()
    if derived_ok:
        check(True, f"platform_map 的每个键都能找到对应产物（{len(expected_rows)} 个）")

    # =====================================================================
    # 断言 3：两份脚本的平台表 ≡ 声明派生的表（**双向**集合相等）
    # =====================================================================
    sh_rows = None
    ps_rows = None
    try:
        sh_rows = extract_platform_table(sh_text)
        ps_rows = extract_platform_table(ps_text)
    except PlanError as exc:
        check(False, "两份脚本的平台表格式正确（4 列）", str(exc))

    for name, rows in (("install.sh", sh_rows), ("install.ps1", ps_rows)):
        if rows is None:
            check(False, f"{name} 里能定位到平台表标记块", "找不到 PLATFORM_TABLE BEGIN/END")
            continue
        check(True, f"{name} 里能定位到平台表标记块（{len(rows)} 行）")
        got = sorted(rows)
        check(
            got == expected_rows,
            f"{name} 的平台表与 release-targets.json 双向集合相等",
            f"脚本={got} / 声明={expected_rows}",
        )
        check(
            len({r[0] for r in rows}) == len(rows),
            f"{name} 的平台表没有重复键",
        )

    # 平台表必须**被赋值**给一个变量。
    #
    # 这条是踩过坑才有的：`sh -n` **抓不到**「表行没被引号包起来」这种错 ——
    # 裸行是合法的 shell 语法，只是**运行**时每一行都被当成命令，报
    # `linux-x86_64: command not found`。所以语法检查通过 ≠ 脚本能跑。
    # 真正抓住它的是端到端测试；而这条结构断言让「忘了赋值」当场可见。
    check(
        re.search(r"^PLATFORM_TABLE\s*=", sh_text, re.M) is not None,
        "install.sh 的平台表被赋值给 PLATFORM_TABLE 变量",
        "表行必须被引号包起来并赋值 —— 否则每一行都会被当成命令执行",
    )
    check(
        re.search(r"\$PlatformTableText\s*=\s*@'", ps_text) is not None,
        "install.ps1 的平台表被赋值给 $PlatformTableText 变量",
    )

    # 平台键的**分隔符**必须与表里的键一致。
    #
    # 这条也是踩过坑才有的：实现里拼键用了 `printf '%s_%s'`（下划线），
    # 而表里的键是 `windows-x86_64`（连字符）→ 查表永远查不到 →
    # 每个平台都落到「没有预编译包」那条分支。
    # 门禁只比对表的内容，比不出「键是怎么拼出来的」，所以要单列一条。
    check(
        re.search(r"printf\s+'%s-%s'", sh_text) is not None,
        "install.sh 用连字符拼平台键（与 platform_map 的键名一致）",
        "键用下划线拼 → 永远查不到表里的键",
    )
    check(
        re.search(r'\$platformKey\s*=\s*"windows-\$archKey"', ps_text) is not None,
        "install.ps1 用连字符拼平台键（与 platform_map 的键名一致）",
    )

    if sh_rows is not None and ps_rows is not None:
        check(
            sorted(sh_rows) == sorted(ps_rows),
            "install.sh 与 install.ps1 的平台表彼此一致",
            f"sh={sorted(sh_rows)} / ps={sorted(ps_rows)}",
        )

    # =====================================================================
    # 断言 4：部署事实与声明一致（两份脚本）
    # =====================================================================
    facts = [
        ("repo", "Repo", install.get("repo", "")),
        ("base_url", "BaseUrl", install.get("base_url", "")),
        ("shasums_file", "ShasumsFile", install.get("shasums_file", "")),
        ("binary_name", "BinaryName", install.get("binary_name", "")),
    ]
    for key, ps_name, want in facts:
        if not want:
            check(False, f"release-targets.json 的 install.{key} 有值")
            continue
        # sh 与 ps 都把值写在 `KEY="value"` / `$Key = 'value'` 里
        sh_pat = re.compile(rf'^{re.escape(key.upper())}="([^"]*)"$', re.M)
        ps_pat = re.compile(rf"^\${re.escape(ps_name)}\s*=\s*'([^']*)'$", re.M)
        m_sh = sh_pat.search(sh_text)
        m_ps = ps_pat.search(ps_text)
        check(
            m_sh is not None and m_sh.group(1) == want,
            f"install.sh 的 {key} 与声明一致（{want}）",
            f"脚本里是 {m_sh.group(1) if m_sh else '未找到'}",
        )
        check(
            m_ps is not None and m_ps.group(1) == want,
            f"install.ps1 的 {key} 与声明一致（{want}）",
            f"脚本里是 {m_ps.group(1) if m_ps else '未找到'}",
        )

    # =====================================================================
    # 断言 5：sha256 校验是**硬失败**，且没有降级路径
    # =====================================================================
    for name, text, pat in (
        ("install.sh", sh_text, r"\$SHASUMS_FILE|\bSHA256SUMS\b"),
        ("install.ps1", ps_text, r"\$ShasumsFile|\bSHA256SUMS\b"),
    ):
        check(
            re.search(pat, text) is not None,
            f"{name} 会下载 SHA256SUMS",
        )
        check(
            re.search(r"(sha256sum|shasum -a 256|Get-FileHash)", text) is not None,
            f"{name} 会计算 SHA-256",
        )
        # 硬失败：清单里查不到条目 → 必须 die，而不是 warn
        body = strip_ps_comments(text)
        has_die_on_missing = (
            re.search(r"die[^\n]*SHA256SUMS", body, re.I) is not None
            or re.search(r"Die[^\n]*SHA256SUMS", body) is not None
            or re.search(r"die[^\n]*\$EXPECTED", body) is not None
            or re.search(r"Die[^\n]*\$expected", body) is not None
        )
        check(
            has_die_on_missing,
            f"{name} 在拿不到校验和时**直接失败**（不降级）",
            "找不到 die/ Die 分支 —— 校验可能被悄悄降级成了「靠 TLS 蒙混过关」",
        )
        # 不得出现「靠 TLS 蒙混过关」这类降级措辞
        check(
            re.search(r"relying on TLS|靠 TLS|仅靠 TLS|跳过校验", body) is None,
            f"{name} 没有「校验失败就跳过」的降级路径",
        )

    # =====================================================================
    # 断言 5b：**摘要必须被比对** —— 「算了 hash」不等于「校验了 hash」
    #
    # 这一组是**变异验证逼出来的**。原断言只查两件事：
    #   · 脚本里出现了 sha256sum / Get-FileHash（「会算」）；
    #   · 拿不到清单时会 die（「拿不到就死」）。
    # 于是把
    #     [ "$GOT" = "$EXPECTED" ] || die ...
    # 整段换成 `say "SHA-256: $GOT"` —— 门禁**照样全绿**：
    # 「会算」成立，「拿不到就死」也成立，唯独「算了之后比了没有」没人查。
    #
    # 后果是安装器最危险的退化形态：用户拿到**没验过来源的二进制**，
    # 而且没有任何提示。它不是「装不上」，是「装上了但没校验」。
    #
    # 所以这里断言的是**完整链条**，而不是某个字符串：
    #     清单 ──→ 期望摘要变量
    #     文件 ──→ 实算摘要变量
    #     两者比较 ──→ 不等则 die
    # 少任何一环，门禁都必须当场报红。
    # =====================================================================
    sh_calc = set(re.findall(r'^\s*([A-Za-z_]\w*)=["\']?\$\(\s*sha256_of\b', sh_text, re.M))
    sh_expected = re.search(r'([A-Za-z_]\w*)=["\']?\$\(\s*shasums_lookup\b', sh_text)
    sh_cmp = re.findall(
        r'\[\s*"?\$\{?([A-Za-z_]\w*)\}?"?\s*=\s*"?\$\{?([A-Za-z_]\w*)\}?"?\s*\]'
        r'\s*\|\|\s*(?:die|exit)\b',
        sh_text,
    )
    check(
        bool(sh_calc) and sh_expected is not None,
        "install.sh 把实算摘要与清单期望摘要分别存进变量",
        f"实算变量={sorted(sh_calc)} / 期望变量="
        f"{sh_expected.group(1) if sh_expected else None}",
    )
    sh_chain_ok = (
        sh_expected is not None
        and any(
            a in sh_calc and b == sh_expected.group(1) and a != b
            for a, b in sh_cmp
        )
    )
    check(
        sh_chain_ok,
        "install.sh 比对实算摘要与期望摘要，不等即失败",
        "只算不比 = 装上了但没校验 —— 需要形如 [ \"$GOT\" = \"$EXPECTED\" ] || die 的比较",
    )

    ps_calc = set(re.findall(r'\$([A-Za-z_]\w*)\s*=\s*\(\s*Get-FileHash', ps_text))
    ps_expected = re.search(r'\$([A-Za-z_]\w*)\s*=\s*\$parts\[0\]', ps_text)
    ps_cmp = re.findall(r'if\s*\(\s*\$([A-Za-z_]\w*)\s*-ne\s*\$([A-Za-z_]\w*)', ps_text)
    check(
        bool(ps_calc) and ps_expected is not None,
        "install.ps1 把实算摘要与清单期望摘要分别存进变量",
        f"实算变量={sorted(ps_calc)} / 期望变量="
        f"{ps_expected.group(1) if ps_expected else None}",
    )
    ps_chain_ok = (
        ps_expected is not None
        and any(
            a in ps_calc and b == ps_expected.group(1) and a != b
            for a, b in ps_cmp
        )
    )
    check(
        ps_chain_ok,
        "install.ps1 比对实算摘要与期望摘要，不等即失败",
        "只算不比 = 装上了但没校验 —— 需要形如 if ($got -ne $expected) 的比较",
    )
    # 比较的那一支必须真的 die（不能只打印一条警告）
    ps_die_in_branch = False
    m_ps_branch = re.search(
        r'if\s*\(\s*\$[A-Za-z_]\w*\s*-ne\s*\$[A-Za-z_]\w*[^\n]*\)\s*\{', ps_text
    )
    if m_ps_branch:
        ps_die_in_branch = re.search(
            r'\bDie\b', ps_text[m_ps_branch.end():m_ps_branch.end() + 400]
        ) is not None
    check(
        ps_die_in_branch,
        "install.ps1 在摘要不等的分支里直接 Die",
        "只警告不终止 = 用户照样拿到没校验的二进制",
    )

    # =====================================================================
    # 断言 6：不得依赖客户机器上不一定有的东西
    # =====================================================================
    for name, text in (("install.sh", sh_text), ("install.ps1", ps_text)):
        body = strip_ps_comments(text)
        check(
            re.search(r"\bjq\b", body) is None,
            f"{name} 不依赖 jq",
            "安装器跑在客户机器上，jq 不是所有系统都装了",
        )
        # 不得读 stdin：`curl | sh` 时 stdin 是管道，read 会挂住
        check(
            re.search(r"^\s*read\s", body, re.M) is None
            and re.search(r"Read-Host", body) is None,
            f"{name} 不读 stdin",
            "管道执行时 stdin 不是 tty，read 会让脚本挂住",
        )
        check(
            re.search(r"\bsudo\b", body) is None,
            f"{name} 不要求 sudo",
            "默认装到用户目录，不该索要管理员权限",
        )

    # =====================================================================
    # 断言 7：平台处理不分叉
    # =====================================================================
    for name, text in (("install.sh", sh_text), ("install.ps1", ps_text)):
        body = strip_ps_comments(text)
        check(
            ".zip" not in body,
            f"{name} 只用一种归档格式（无 .zip 分支）",
            "Windows 走 zip、其余走 tar 就是「按平台分叉处理逻辑」的老毛病",
        )
        check(
            re.search(r"tar\s+-xzf|tar\.exe", body) is not None,
            f"{name} 用 tar 解压（与归档格式一致）",
        )

    # =====================================================================
    # 断言 7b：解压**只有一种工具**，且**只有一处调用**
    #
    # 原断言查的是「有没有 `.zip` 字面量」。但按平台分叉**不一定**写成 zip：
    # 也可能改成 `unzip`、`7z`、`Expand-Archive`。只查扩展名 = 漏网
    # （变异验证实测：把 sh 的解压换成 unzip 分支，门禁全绿）。
    #
    # 所以改成查**解压器**与**调用点数**：
    #   · 只允许 tar，出现第二个解压器就红；
    #   · 解压调用**恰好一处** —— 多于一处就意味着存在平台分支。
    # =====================================================================
    OTHER_EXTRACTORS = (
        r"\bunzip\b",
        r"\bgunzip\b",
        r"\b7z(?:a|r)?\b",
        r"Expand-Archive",
        r"\bjar\s+xf\b",
        r"\bbusybox\s+unzip\b",
    )
    for name, text in (("install.sh", sh_text), ("install.ps1", ps_text)):
        body = strip_ps_comments(text)
        hits = [p for p in OTHER_EXTRACTORS if re.search(p, body, re.I)]
        check(
            not hits,
            f"{name} 没有第二个解压器（只允许 tar）",
            f"出现了 {hits} —— 换解压器就是「按平台分叉处理逻辑」",
        )
        tar_calls = re.findall(r"\btar(?:\.exe)?\s+-xzf\b", body)
        check(
            len(tar_calls) == 1,
            f"{name} 只有一处解压调用",
            f"找到 {len(tar_calls)} 处 —— 多于一处就意味着存在平台分支",
        )

    # =====================================================================
    # 断言 8：必备能力（内网镜像 / 指定版本 / 安装目录 / 双下载器 / 原子安装 / 幂等）
    # =====================================================================
    for name, text in (("install.sh", sh_text), ("install.ps1", ps_text)):
        body = strip_ps_comments(text)
        check(
            "--base-url" in body and "RO_INSTALL_BASE_URL" in body,
            f"{name} 支持覆盖下载源（内网镜像 / 私有化部署）",
        )
        check(
            "--version" in body and "RO_INSTALL_VERSION" in body,
            f"{name} 支持指定版本",
        )
        check(
            "--bin-dir" in body and "RO_INSTALL_BIN_DIR" in body,
            f"{name} 支持指定安装目录",
        )
        check(
            ".new" in body,
            f"{name} 原子安装（先写 .new 再替换）",
        )
        check(
            re.search(r"--version|RO_INSTALL_VERSION", body) is not None
            and re.search(r"already|已安装|跳过|skip", body, re.I) is not None,
            f"{name} 幂等（已装同版本时跳过）",
        )
    check(
        re.search(r"command -v curl", sh_text) is not None
        and re.search(r"command -v wget", sh_text) is not None,
        "install.sh 支持 curl / wget 双下载器",
        "有些精简镜像只有 wget",
    )
    check(
        "Invoke-WebRequest" in ps_text,
        "install.ps1 用 Invoke-WebRequest 下载",
    )

    # =====================================================================
    # 断言 8b：**承诺过的选项必须真的可解析**
    #
    # 原断言查的是「`--base-url` 这个字符串出现过」。但它同时出现在
    # usage 文本里 —— 于是把 case 分支那一行删掉，字符串还在，门禁全绿，
    # 而用户敲 `--base-url http://内网镜像` 会得到「未知选项」。
    #
    # 判据是**解析器里真的有这个分支**，不是帮助文本里提过它。
    # =====================================================================
    PROMISED_OPTIONS = (
        "--version", "--bin-dir", "--repo", "--base-url",
        "--require-signature", "--check", "--force", "--quiet", "--help",
    )
    sh_opts = set(re.findall(
        r'^\s*(?:-\w\|)?(--[a-z][a-z0-9-]*)(?:=\*)?\)', sh_text, re.M
    ))
    ps_opts = set(re.findall(r"\$arg\s*-eq\s*'(--[a-z][a-z0-9-]*)'", ps_text)) | set(
        re.findall(r"\$arg\.StartsWith\('(--[a-z][a-z0-9-]*)[=']", ps_text)
    )
    for name, opts in (("install.sh", sh_opts), ("install.ps1", ps_opts)):
        missing = [o for o in PROMISED_OPTIONS if o not in opts]
        check(
            not missing,
            f"{name} 承诺过的选项都真的可解析",
            f"解析器里没有 {missing} —— 帮助文本里写了，但敲进去会报「未知选项」",
        )

    # =====================================================================
    # 断言 9：可选的 cosign 验签分支存在
    # =====================================================================
    for name, text in (("install.sh", sh_text), ("install.ps1", ps_text)):
        check(
            "--require-signature" in text and "cosign verify-blob" in text,
            f"{name} 支持 --require-signature（cosign 离线验签）",
        )

    # =====================================================================
    # 断言 9b：--require-signature 必须**真的控制验签**
    #
    # 原断言查的是「`--require-signature` 与 `cosign verify-blob` 这两个
    # 字符串出现过」。但 `--require-signature` 也写在 usage 文本里 ——
    # 把 case 分支删掉，字符串还在 → 门禁全绿，而 `--require-signature`
    # 变成一个**被忽略的参数**：用户以为验了签，其实没验。
    #
    # 这里断言三件事，缺一不可：
    #   1. 解析器里有这个分支；
    #   2. 分支把标志位打开；
    #   3. 验签调用点**受这个标志位守卫**。
    # =====================================================================
    check(
        re.search(r'--require-signature\)\s*REQUIRE_SIGNATURE=true', sh_text) is not None,
        "install.sh 的 --require-signature 分支会把标志位打开",
        "只有帮助文本里提到它 = 这个参数被忽略 = 用户以为验了签其实没验",
    )
    m_sig = re.search(
        r'if\s*\[\s*"?\$\{?REQUIRE_SIGNATURE\}?"?\s*=\s*true\s*\];\s*then(.*?)\nfi',
        sh_text,
        re.S,
    )
    check(
        m_sig is not None and "verify_signature" in m_sig.group(1),
        "install.sh 的验签调用受 REQUIRE_SIGNATURE 守卫",
        "标志位打开了但没人用它 —— 严格模式形同虚设",
    )
    check(
        re.search(
            r"'--require-signature'\)\s*\{\s*\$RequireSignature\s*=\s*\$true", ps_text
        ) is not None,
        "install.ps1 的 --require-signature 分支会把标志位打开",
        "只有帮助文本里提到它 = 这个参数被忽略 = 用户以为验了签其实没验",
    )
    m_sig_ps = re.search(
        r'if\s*\(\s*\$RequireSignature\s*\)\s*\{(.*?)\n\}', ps_text, re.S
    )
    check(
        m_sig_ps is not None and "cosign verify-blob" in m_sig_ps.group(1),
        "install.ps1 的验签调用受 RequireSignature 守卫",
        "标志位打开了但没人用它 —— 严格模式形同虚设",
    )

    # =====================================================================
    # 断言 10：边界纪律 —— 安装器不得引用私有仓
    #
    # **这一条不在这里实现**，是刻意的。
    #
    # 私有仓名的「多种写法」清单只存在于**一处**：`scripts/lib/cloudscan.py`
    # 的 `build_variants()`。断言 ③（`scripts/assert-no-cloud-reference.sh`）
    # 用它扫**整个源码树**，`.sh` / `.ps1` 都在硬失败范围内 ——
    # 所以 install.sh 与 install.ps1 已经被断言 ③ 守着了。
    #
    # 在这里再写一份清单 = **第二份真源** = 迟早漂移。
    # 而且它会立刻把**本门禁自己**判红（检查器里含被禁词）——
    # 这正是断言 ③ 用运行时拼接 `"ro""-cloud"` 规避掉的那个坑。
    #
    # 所以这里只断言一件**不重复**的事：安装器必须指向**公开仓**。
    # =====================================================================
    for name, text in (("install.sh", sh_text), ("install.ps1", ps_text)):
        public_repo = install.get("repo", "")
        check(
            bool(public_repo) and public_repo in text,
            f"{name} 指向公开仓（{public_repo}）",
        )

    # =====================================================================
    # 断言 11：编码约定 —— 两个入口的 BOM 要求**相反**，而且都是硬性的
    #
    #   install.sh  → 必须**无** BOM：sh 会把 BOM 当成命令的一部分，
    #                  第一个字节不是 '#' → `syntax error near unexpected token`。
    #
    #   install.ps1 → 必须**有** BOM：PowerShell 5.1（Windows 自带的那个）
    #                  只在文件带 UTF-8 BOM 时才按 UTF-8 解码，否则按**本地代码页**
    #                  （中文 Windows 是 GBK）→ 中文全乱码 → 直接语法错误。
    #
    # 这不是风格偏好，是两个运行时的硬性事实。所以它必须被断言守住 ——
    # 否则「谁在编辑器里存了一次」就能让 Windows 的安装器当场崩掉，
    # 而本机跑 `sh -n` 的人永远不会发现。
    #
    # ⚠️ **BOM 的数量也必须断言**（恰好一个），不是「有就行」：
    #    `startswith(BOM)` 对**两个** BOM 同样成立 —— 实测 `install.ps1`
    #    确实曾经是**双 BOM**（EF BB BF EF BB BF），而这条断言一路报绿。
    #    PowerShell 5.1 恰好会**容忍**前导 U+FEFF（实测 `ScriptBlock::Create`
    #    与 `Parser::ParseFile` 都通过）→ 所以它当时**没炸**，
    #    但那是**运气**，不是设计：换一个严格一点的解析器就炸。
    # =====================================================================
    def count_bom(data: bytes) -> int:
        n = 0
        while data.startswith(b"\xef\xbb\xbf"):
            n += 1
            data = data[3:]
        return n

    sh_bytes = open(sh_path, "rb").read()
    ps_bytes = open(ps_path, "rb").read()
    sh_bom = count_bom(sh_bytes)
    ps_bom = count_bom(ps_bytes)
    check(
        sh_bom == 0,
        "install.sh 没有 UTF-8 BOM",
        "sh 会把 BOM 当成命令的一部分（当前 %d 个）" % sh_bom,
    )
    check(
        ps_bom == 1,
        "install.ps1 带**恰好一个** UTF-8 BOM",
        "PowerShell 5.1 只在有 BOM 时按 UTF-8 解码，否则按本地代码页读 → "
        "中文乱码 → 语法错误（当前 %d 个 —— 判「有」分不清一个和两个）"
        % ps_bom,
    )
    check(
        b"\r\n" not in sh_bytes,
        "install.sh 用 LF 行尾",
        "CRLF 会让 sh 在某些实现下把 `set -eu\\r` 当成命令",
    )

    # =====================================================================
    # 断言 12：shell 语法
    # =====================================================================
    shell = find_posix_shell()
    if shell:
        # 用**相对路径 + cwd**：Windows 上把 `D:\...` 这种路径交给 bash，
        # 反斜杠会被当成转义 → bash 打开的是另一个文件 → 报「文件不存在」
        # 而不是真正的语法错误。
        proc = subprocess.run(
            [shell, "-n", "install.sh"],
            cwd=root,
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        check(
            proc.returncode == 0,
            "install.sh 通过 shell 语法检查（sh -n）",
            f"（{shell}）" + (proc.stderr or "").strip()[:400],
        )
    else:
        skip(
            "install.sh 的 shell 语法检查",
            "本机没有可用的 POSIX shell（WSL 启动器不算）—— 由 CI（ubuntu-latest）闭合",
        )

    # PowerShell 语法：优先用 **Windows 自带的 powershell.exe（5.1）**，
    # 因为 5.1 才是「按本地代码页读无 BOM 文件」那个坑的真实环境，
    # 用 7+ 去验等于验了个假的。
    ps_exe = shutil.which("powershell") or shutil.which("pwsh")
    if ps_exe:
        quoted = ps_path.replace("'", "''")
        script = (
            "$t=$null; $e=$null; "
            "[System.Management.Automation.Language.Parser]::ParseFile("
            f"'{quoted}', [ref]$t, [ref]$e) | Out-Null; "
            "if ($e -and $e.Count) { "
            "$e | ForEach-Object { "
            "Write-Host ('LINE ' + $_.Extent.StartLineNumber + ': ' + $_.Message) "
            "}; exit 1 }"
        )
        proc = subprocess.run(
            [ps_exe, "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        check(
            proc.returncode == 0,
            "install.ps1 通过 PowerShell 语法检查",
            ((proc.stdout or "") + (proc.stderr or ""))[:600],
        )
    else:
        skip(
            "install.ps1 的 PowerShell 语法检查",
            "本机没有 powershell / pwsh —— 由 CI（windows-latest）闭合",
        )

    print()
    if failures:
        print(f"[FAIL] 安装器门禁失败：{len(failures)} 项断言未通过", file=sys.stderr)
        for line in failures:
            print(f"       - {line}", file=sys.stderr)
        return 1
    print(f"[PASS] 安装器门禁通过：{len(passes)} 项断言全部成立" + (
        f"，{len(skipped)} 项跳过" if skipped else ""
    ))
    print("       · 两份入口的平台表 ≡ release-targets.json 派生的表（三方双向相等）")
    print("       · sha256 校验是硬失败，没有降级路径")
    print("       · 归档格式不分叉；不依赖 jq / stdin / sudo")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
