#!/usr/bin/env python3
# =============================================================================
# selftest_byte_hygiene.py —— 字节卫生守卫的**失败路径自检**
#
# ## 它证明什么
# ----------------
# 守卫自己全绿**不等于**它真的会红。
# 一条从没被触发过的断言，和一条根本没有的断言，在结果上长得一模一样 ——
# 所以「守卫写完了」这句话本身没有任何证据价值。
#
# 这个自检对每条规则各造一个**假仓库树**，然后要求：
#   ① 守卫当场报红（退出码非 0）；
#   ② 报红的那一行**点名了正确的理由**（点名文件与命中的问题）。
#
# 第 ② 条尤其重要：如果守卫只是「变红」，但红的原因与被造的那条缺陷
# 无关，那么这条规则就**没有被真正验证过** —— 守卫仍然可能是假的。
#
# ## 为什么还要一串「必须保持绿」的对照
# --------------------------------------
# 这道守卫的杀伤面覆盖**整个仓的每一个文件**，所以**误报**和**漏报**
# 一样有害。对照组逐条钉住「哪些是合法的」：
#   · `.cmd` / `.bat` 的 CRLF —— `.gitattributes` **明确声明**了
#     `eol=crlf`（cmd.exe 按字节读 .cmd，LF-only 会被解析成乱码）；
#   · 二进制文件（`text=auto` + 含 NUL）—— git 自己判定它是二进制，
#     不该被文本规则扫；
#   · 空文件 —— 没有行尾可言；
#   · `install.ps1` 的**一个** BOM —— PowerShell 5.1 的硬性要求。
#
# 少了这些对照，守卫很容易被「调宽」调到全绿 —— 那样它就等于没有。
#
# ## 最关键的一条：空转必须报红
# ------------------------------
# 「仓库里一个文件都没有」时，守卫**必须失败**，而不是安静地返回 0。
# 一个永远返回 0 的守卫和「全部检查通过」在结果上完全一样。
# （本机真的踩过：只扫 `git status --porcelain` 的卫生脚本，在两仓都
#  提交之后打印 `checked files: 0` + `byte hygiene: OK`。）
#
# 用法：python tools/selftest_byte_hygiene.py [仓库根]
# 退出码：0 = 全部用例符合预期；1 = 有用例逃过或误报。
# =============================================================================
from __future__ import annotations

import io
import os
import shutil
import subprocess
import sys
import tempfile

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GUARD_REL = os.path.join("tools", "check_byte_hygiene.py")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import check_byte_hygiene as cbh  # noqa: E402

BOM = b"\xef\xbb\xbf"

DEFAULT_GITATTRIBUTES = b"""* text=auto eol=lf
*.cmd text eol=crlf
*.bat text eol=crlf
*.jar binary
*.png binary
"""


# ---------------------------------------------------------------------------
# 假仓库的搭建
# ---------------------------------------------------------------------------

def git(repo: str, *args: str, stdin: bytes | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", repo] + list(args),
        input=stdin,
        capture_output=True,
    )


def init_repo(path: str) -> str:
    os.makedirs(path, exist_ok=True)
    git(path, "init", "-q")
    # ⚠️ 显式关掉 `core.autocrlf` —— 否则本机的全局配置会决定
    #    「CRLF 写进去会不会被归一化成 LF」，自检就变得**依赖机器**了。
    git(path, "config", "core.autocrlf", "false")
    git(path, "config", "core.eol", "lf")
    return path


def write_file(repo: str, rel: str, data: bytes) -> None:
    full = os.path.join(repo, rel)
    os.makedirs(os.path.dirname(full) or repo, exist_ok=True)
    with io.open(full, "wb") as fh:
        fh.write(data)


def build_repo(tmp: str, name: str, files: dict[str, bytes],
               gitignore: bytes | None = None,
               gitattributes: bytes | None = DEFAULT_GITATTRIBUTES,
               add: bool = True) -> str:
    repo = init_repo(os.path.join(tmp, name))
    if gitattributes is not None:
        write_file(repo, ".gitattributes", gitattributes)
    if gitignore is not None:
        write_file(repo, ".gitignore", gitignore)
    for rel, data in files.items():
        write_file(repo, rel, data)
    if add:
        git(repo, "add", "-A")
    return repo


def run_guard(repo: str) -> tuple[int, str]:
    # ⚠️ 必须强制子进程用 **UTF-8** 输出 ——
    #    否则 Windows 上子进程的 stdout 走本地代码页（GBK）→ 父进程按
    #    UTF-8 解码 → 中文全成乱码 → 「输出里找不到某个词」这种断言
    #    会**假失败**（而且失败原因长得跟真缺陷一模一样）。
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    proc = subprocess.run(
        [sys.executable, "-X", "utf8", os.path.join(REPO_ROOT, GUARD_REL),
         "--root", repo],
        capture_output=True,
        env=env,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def inject_raw_blob(repo: str, rel: str, data: bytes) -> None:
    """把一份**未经归一化**的 blob 直接塞进索引。

    `git add` 会按 `text=auto eol=lf` 把 CRLF **归一化成 LF** → 索引里
    永远是 LF → R2（索引行尾必须是 LF）在正常流程下**永远不会触发**。
    而它**应该**能触发：历史上在 `.gitattributes` 生效之前提交过的文件，
    索引里就留着 CRLF。`hash-object --no-filters` + `update-index`
    是唯一能造出这种状态的入口。
    """
    sha = subprocess.run(
        ["git", "-C", repo, "hash-object", "-w", "--no-filters", "--stdin"],
        input=data, capture_output=True,
    ).stdout.decode("ascii").strip()
    if not sha:
        raise RuntimeError("hash-object 失败")
    git(repo, "update-index", "--add", "--cacheinfo",
        "100644,%s,%s" % (sha, rel))


# ---------------------------------------------------------------------------
# 用例
# ---------------------------------------------------------------------------

CLEAN_FILES = {
    "README.md": b"# hello\n",
    "scripts/run.sh": b"#!/usr/bin/env bash\necho hi\n",
    "install.ps1": BOM + b"# installer\n",
    "adapters/gradlew.cmd": b"@echo off\r\nrem ok\r\n",
    "empty.txt": b"",
}

CASES = [
    {
        "id": "B1",
        "name": "干净仓库 → 必须绿（基线；不绿的话后面全都不可信）",
        "files": CLEAN_FILES,
        "rc": 0,
        "must": ["[PASS]"],
        "must_not": ["[FAIL]"],
    },
    {
        "id": "B2",
        "name": "普通文本文件带 BOM → 必须报红并点名",
        "files": dict(CLEAN_FILES, **{"README.md": BOM + b"# hello\n"}),
        "rc": 1,
        "must": ["README.md", "BOM 数量"],
        "must_not": [],
    },
    {
        "id": "B3",
        "name": "install.ps1 带**两个** BOM → 必须报红"
                "（「有 BOM」分不清一个和两个，这就是本条存在的理由）",
        "files": dict(CLEAN_FILES, **{"install.ps1": BOM + BOM + b"# installer\n"}),
        "rc": 1,
        "must": ["install.ps1", "BOM 数量"],
        "must_not": [],
    },
    {
        "id": "B4",
        "name": "索引里是 CRLF 的文本文件 → 必须报红",
        "files": CLEAN_FILES,
        "setup": lambda repo: inject_raw_blob(
            repo, "scripts/run.sh", b"#!/usr/bin/env bash\r\necho hi\r\n"),
        "rc": 1,
        "must": ["scripts/run.sh", "行尾"],
        "must_not": [],
    },
    {
        "id": "B5",
        "name": "含 U+FFFD → 必须报红并点名",
        # ⚠️ 字节串里**不能**写 `\ufffd` —— bytes 字面量不认 `\u` 转义，
        #    它会原样留下 6 个字符 `\ufffd`（Python 还会发 SyntaxWarning）。
        #    U+FFFD 的 UTF-8 编码是 EF BF BD。
        "files": dict(CLEAN_FILES, **{"README.md": b"# hello \xef\xbf\xbd world\n"}),
        "rc": 1,
        "must": ["README.md", "U+FFFD"],
        "must_not": [],
    },
    {
        "id": "B6",
        "name": "末尾没有换行 → 必须报红",
        "files": dict(CLEAN_FILES, **{"scripts/run.sh": b"#!/usr/bin/env bash\necho hi"}),
        "rc": 1,
        "must": ["scripts/run.sh", "末尾没有换行"],
        "must_not": [],
    },
    {
        "id": "B7",
        "name": "已跟踪却被 .gitignore 忽略 → 必须报红"
                "（索引与忽略规则漂移）",
        "files": dict(CLEAN_FILES, **{"tools/__pycache__/x.cpython-314.pyc":
                                     b"\x00\x01binary"}),
        "gitignore": b"__pycache__/\n",
        # ⚠️ 必须用 `git add -f` —— 被忽略的文件**不会**被 `git add -A` 收进去。
        #    而这条缺陷的本质就是「明明被忽略，却还是在索引里」，
        #    所以只能**强行**塞进索引才造得出这个状态。
        "setup": lambda repo: git(repo, "add", "-f",
                                  "tools/__pycache__/x.cpython-314.pyc"),
        "rc": 1,
        "must": ["__pycache__", ".gitignore"],
        "must_not": [],
    },
    {
        "id": "B8",
        "name": "空仓库（一个文件都没有）→ **必须报红**（空转不算通过）",
        "files": {},
        # 连 `.gitattributes` 都不放 —— 否则索引里至少有一个文件，
        # 「空转」这个状态就**造不出来**了。
        "gitattributes": None,
        "add": False,
        "rc": 1,
        "must": ["空转"],
        "must_not": ["[PASS]"],
    },
    {
        "id": "B9",
        "name": "对照：.cmd 的 CRLF 是 .gitattributes 声明的 → 必须绿",
        "files": CLEAN_FILES,
        "rc": 0,
        "must": ["[PASS]"],
        "must_not": ["[FAIL]"],
    },
    {
        "id": "B10",
        "name": "对照：二进制文件（含 NUL）→ 必须绿（不该被文本规则扫）",
        "files": dict(CLEAN_FILES, **{"assets/logo.png": b"\x89PNG\r\n\x1a\n\x00\x00"}),
        "rc": 0,
        "must": ["[PASS]"],
        "must_not": ["[FAIL]"],
    },
    {
        "id": "B11",
        "name": "未跟踪的新文件带 BOM → 必须报红"
                "（还没进仓就得拦住，否则等 CI 报红时它已经是仓库的一部分了）",
        "files": dict(CLEAN_FILES, **{"tools/new_tool.py": BOM + b"# new\n"}),
        # `git rm --cached` 把它从索引里摘掉，但文件还留在工作区
        # → 就是「未跟踪、且没被忽略」的状态。
        "setup": lambda repo: git(repo, "rm", "--cached", "--quiet",
                                  "tools/new_tool.py"),
        "rc": 1,
        "must": ["tools/new_tool.py", "未跟踪"],
        "must_not": [],
    },
    {
        "id": "B13",
        "name": "golden/ 下的语料被 .gitignore 忽略 → 必须报红"
                "（它不会进仓，依赖它的测试在 CI 上根本跑不起来，"
                "而 git status 看不见被忽略的文件 → 静默地缺一块）",
        "files": dict(CLEAN_FILES, **{"golden/build/manifest.json": b"[]\n"}),
        # ⚠️ 这里**不能**用 `git add -f` ——
        #    本条要守的状态正是「文件在、却被忽略、因而没进索引」。
        #    `git add -A` 本来就不会收它 → 保持默认的 add 即可。
        "gitignore": b"build/\n",
        "rc": 1,
        "must": ["golden/build/manifest.json", "语料"],
        "must_not": [],
    },
    {
        "id": "B14",
        "name": "对照：golden/ 下的语料被**显式放行** → 必须绿",
        "files": dict(CLEAN_FILES, **{"golden/build/manifest.json": b"[]\n"}),
        "gitignore": b"build/\n!golden/build/\n",
        "rc": 0,
        "must": ["[PASS]"],
        "must_not": ["[FAIL]"],
    },
]


def run_case(case: dict, tmp: str) -> tuple[bool, str, str]:
    repo = build_repo(
        tmp, "case-" + case["id"], case.get("files", {}),
        gitignore=case.get("gitignore"),
        gitattributes=case.get("gitattributes", DEFAULT_GITATTRIBUTES),
        add=case.get("add", True),
    )
    setup = case.get("setup")
    if setup:
        setup(repo)

    rc, out = run_guard(repo)

    problems = []
    if rc != case["rc"]:
        problems.append("退出码是 %d，期望 %d" % (rc, case["rc"]))
    for frag in case.get("must", []):
        if frag not in out:
            problems.append("输出里找不到 %r" % frag)
    for frag in case.get("must_not", []):
        if frag in out:
            problems.append("输出里不该出现 %r，但它出现了" % frag)
    if problems:
        return False, "；".join(problems), out
    return True, "", out


def check_exception_map() -> tuple[bool, str]:
    """BOM 例外清单不许悄悄变大。

    例外是**必要的**（install.ps1 必须要 BOM），但每多一个例外，
    就多一处「这里的脏字节是故意的」的盲区 → 清单必须**钉死**。
    """
    if cbh.BOM_EXPECTED != {"install.ps1": 1}:
        return False, ("BOM 例外清单变成了 %r —— 例外只允许增加前先想清楚，"
                       "而且必须同步更新本自检" % (cbh.BOM_EXPECTED,))
    return True, ""


def main(argv: list[str]) -> int:
    root = os.path.abspath(argv[0]) if argv else REPO_ROOT
    if not os.path.isfile(os.path.join(root, GUARD_REL)):
        print("[FAIL] 找不到守卫：%s" % GUARD_REL)
        return 1

    tmp = tempfile.mkdtemp(prefix="ro-byte-hygiene-selftest-")
    passed = 0
    failed = 0
    try:
        for case in CASES:
            ok, why, out = run_case(case, tmp)
            if ok:
                passed += 1
                print("[PASS] %s %s" % (case["id"], case["name"]))
            else:
                failed += 1
                print("[FAIL] %s %s —— %s" % (case["id"], case["name"], why))
                print("       输出：")
                for line in out.splitlines():
                    print("         " + line)

        ok, why = check_exception_map()
        if ok:
            passed += 1
            print("[PASS] B12 BOM 例外清单是钉死的（只有 install.ps1 = 1 个）")
        else:
            failed += 1
            print("[FAIL] B12 BOM 例外清单 —— %s" % why)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print("")
    print("总计: %d 项 · 通过 %d · 失败 %d" % (passed + failed, passed, failed))
    if failed:
        print("[FAIL] 字节卫生守卫自检未通过 —— 守卫的「全绿」不可信")
        return 1
    print("[PASS] 字节卫生守卫自检通过（每条规则都验证过会红，且不误报）")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
