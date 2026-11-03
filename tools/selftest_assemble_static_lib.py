#!/usr/bin/env python3
# =============================================================================
# selftest_assemble_static_lib.py —— `assemble-static-lib.sh` 的**运行时**自检
#
# ## 它证明什么
# ----------------
# `scripts/check-xcframework.sh` 那套断言是**静态**的：它判「脚本里有没有
# `libtool -static`」「有没有 `ar -t`」这类**形态**。
#
# 但静态守卫判不了**运行时行为**：
#   · 对象到底收集对了没有？Intermediates 里的原始对象混进来了没有？
#   · 多架构有没有被正确拆开、合并？
#   · 归档里少了模块时，脚本**会不会**报错？
#
# → 这个自检造一棵**假的产物树** + 三个**假的 macOS 工具**
#   （`lipo` / `libtool` / `ar`），把组装脚本**真的跑一遍**，
#   然后断言它的**行为**。
#
# ## 它**不**证明什么（必须写清楚）
# ------------------------------------
# ⚠️ 假的 `lipo` / `libtool` / `ar` 只**模拟命令行契约**，
#    **不模拟** macOS 上这些工具的真实行为。
#    → 本自检闭合的是**脚本的 shell 逻辑**（收集 / 分组 / 组装 / 核对）；
#      「真实的 lipo/libtool/ar 是不是这么用」只能由 **macOS CI 的真跑**闭合。
#    （这正是为什么组装逻辑要单独成脚本：它至少**能被真跑**。）
#
# ## 用法
# ----------------
#   python3 tools/selftest_assemble_static_lib.py [仓库根]
# 退出码：0 = 全部用例通过；1 = 有用例失败。
# =============================================================================
from __future__ import annotations

import io
import os
import shutil
import subprocess
import sys
import tempfile

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSEMBLE_REL = os.path.join("scripts", "assemble-static-lib.sh")
CLOSURE_REL = os.path.join("tools", "swift_module_closure.py")

# product 的依赖闭包。
#
# ⚠️ **从 `Package.swift` 推导，不手抄** ——
#    手抄的那份在 2026-11-05 改名（Swift 模块 `RoCore`→`RoCoreKit`、
#    `RoAdapter`→`RoAdapterKit`）时就当场漂了一次：
#    旧清单 `["RoAdapter", "RoCore", ...]` 与新真相差了两个名字，
#    而自检照样「全绿」——因为它验证的是**假工具的行为**，
#    不是「模块清单对不对」。→ 改成推导，这类漂移就不可能再发生。
def _derive_modules() -> list[str]:
    """用**真源**（`tools/swift_module_closure.py`）算 product 的依赖闭包。"""
    sys.path.insert(0, os.path.join(REPO_ROOT, "tools"))
    import swift_module_closure  # noqa: E402  （路径要在 insert 之后才能 import）

    manifest = os.path.join(REPO_ROOT, "core", "swift", "Package.swift")
    with io.open(manifest, encoding="utf-8") as fh:
        deps = swift_module_closure.parse_targets(fh.read())
    modules = swift_module_closure.closure(deps, "RoCoreC")
    if not modules:
        raise RuntimeError("依赖闭包是空的 —— 自检没法在空集合上验证")
    return modules


MODULES = _derive_modules()

# ---- 假的 macOS 工具 --------------------------------------------------------
# 约定：
#   · 假的 `.o` 文件第一行写 `ARCHS=arm64`（胖文件写 `ARCHS=arm64 x86_64`）；
#   · 假的 `.a` 文件第一行写 `ARCHS=...`，之后是 `MEMBERS` 行与成员名。
FAKE_LIPO = r"""#!/usr/bin/env bash
# 假的 lipo：只按第一行的 ARCHS= 说话
set -euo pipefail
case "${1:-}" in
  -archs)
    sed -n 's/^ARCHS=//p' "$2" | head -n 1
    ;;
  -thin)
    arch="$2"; src="$3"; shift 3; out=""
    while [ $# -gt 0 ]; do
      if [ "$1" = "-output" ]; then out="$2"; shift 2; else shift; fi
    done
    printf 'ARCHS=%s\n' "$arch" > "$out"
    ;;
  -create)
    shift; out=""; files=""
    while [ $# -gt 0 ]; do
      if [ "$1" = "-output" ]; then out="$2"; shift 2; else files="$files $1"; shift; fi
    done
    archs=""; members=""
    for f in $files; do
      for a in $(sed -n 's/^ARCHS=//p' "$f" | head -n 1); do archs="$archs $a"; done
      for m in $(sed -n '/^MEMBERS$/,$p' "$f" | tail -n +2); do members="$members $m"; done
    done
    # ⚠️ 真实的 lipo -create 会**保留归档成员**（胖归档里每个成员是胖对象），
    #    所以这里也得保留 —— 否则「胖库里模块齐不齐」这道题就没法答了。
    {
      printf 'ARCHS=%s\n' "$(printf '%s\n' $archs | sort -u | tr '\n' ' ' | sed 's/ $//')"
      printf 'MEMBERS\n'
      for m in $(printf '%s\n' $members | sort -u); do printf '%s\n' "$m"; done
    } > "$out"
    ;;
  *)
    echo "fake lipo: 不会用" >&2; exit 2 ;;
esac
"""

FAKE_LIBTOOL = r"""#!/usr/bin/env bash
# 假的 libtool：只支持 -static -o <out> <objs...>
set -euo pipefail
mode=""; out=""; objs=""
while [ $# -gt 0 ]; do
  case "$1" in
    -static) mode="static"; shift ;;
    -dynamic) mode="dynamic"; shift ;;
    -o) out="$2"; shift 2 ;;
    *) objs="$objs $1"; shift ;;
  esac
done
if [ "$mode" != "static" ]; then
  echo "fake libtool: 只支持 -static（收到 ${mode}）" >&2
  exit 2
fi
arch=""; members=""
for o in $objs; do
  if [ -z "$arch" ]; then arch="$(sed -n 's/^ARCHS=//p' "$o" | head -n 1)"; fi
  b="$(basename "$o")"
  # FAKE_LIBTOOL_DROP 用来模拟「归档里少了某个模块的对象」
  if [ -n "${FAKE_LIBTOOL_DROP:-}" ]; then
    case "$b" in *"$FAKE_LIBTOOL_DROP"*) continue ;; esac
  fi
  members="$members $b"
done
{
  printf 'ARCHS=%s\n' "$arch"
  printf 'MEMBERS\n'
  for m in $members; do printf '%s\n' "$m"; done
} > "$out"
"""

FAKE_AR = r"""#!/usr/bin/env bash
# 假的 ar：只支持 -t <archive>
set -euo pipefail
if [ "${1:-}" != "-t" ]; then
  echo "fake ar: 只支持 -t" >&2
  exit 2
fi
sed -n '/^MEMBERS$/,$p' "$2" | tail -n +2
"""


def bash_exe() -> str:
    """定位一个**真 bash**（Windows 上 PATH 上的 `bash` 是 WSL 启动器）。"""
    if os.name == "nt":
        for cand in (
            r"C:\Program Files\Git\bin\bash.exe",
            r"C:\Program Files\Git\usr\bin\bash.exe",
        ):
            if os.path.isfile(cand):
                return cand
    found = shutil.which("bash")
    if not found:
        raise SystemExit("[FAIL] 找不到 bash —— 无法执行组装脚本自检")
    return found


def posix(path: str) -> str:
    """把路径转成 bash 认得的形态（Windows 上 /c/...）。"""
    path = path.replace("\\", "/")
    if os.name == "nt" and len(path) > 1 and path[1] == ":":
        return "/" + path[0].lower() + path[2:]
    return path


def write(path: str, text: str, executable: bool = False) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with io.open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    if executable:
        os.chmod(path, 0o755)


def make_fake_tools(bin_dir: str) -> None:
    write(os.path.join(bin_dir, "lipo"), FAKE_LIPO, executable=True)
    write(os.path.join(bin_dir, "libtool"), FAKE_LIBTOOL, executable=True)
    write(os.path.join(bin_dir, "ar"), FAKE_AR, executable=True)


def make_product_tree(tmp: str, archs: str, poison: bool = True) -> tuple[str, str]:
    """造一棵假的产物树 + 一份假的构建日志。

    返回 `(Products 目录, 构建日志路径)`。
    `poison=True` 时，日志里还会有一行指向 `Intermediates.noindex` 的原始对象 ——
    那是 `ld -r` 的**输入**，绝不能被当成产物收进来（重复符号）。
    """
    dd = os.path.join(tmp, "dd")
    products = os.path.join(dd, "Build", "Products", "Release-iphoneos")
    os.makedirs(products, exist_ok=True)

    log_lines = []
    for m in MODULES:
        obj = os.path.join(products, "%s.o" % m)
        write(obj, "ARCHS=%s\n" % archs)
        log_lines.append("Ld %s normal" % obj)

    if poison:
        # ⚠️ **污染对象必须用真实模块名** ——
        #    它的作用是「Intermediates 里躺着一个**同名**的原始对象」，
        #    被测脚本必须靠 `grep -F "$PRODUCTS_DIR/"` 把它挑出去。
        #    ⚠️ 2026-11-05：这里原来写死 `RoCore.o` —— 模块改名后它跟**任何**
        #    模块都对不上号 → `grep` 根本不会命中它 →
        #    「不许从 Intermediates 取」这条断言就**空转**了（还照样全绿）。
        #    → 名字从 `MODULES` 里取，**跟着真源走**。
        m0 = MODULES[0]
        inter = os.path.join(
            dd, "Build", "Intermediates.noindex", "%s.build" % m0,
            "Objects-normal", "arm64",
        )
        write(os.path.join(inter, "%s.o" % m0), "ARCHS=%s\n" % archs)
        log_lines.append(
            "Ld %s normal" % os.path.join(inter, "%s.o" % m0)
        )
        log_lines.append(
            "ld -r %s -o %s"
            % (os.path.join(inter, "%s.o" % m0), os.path.join(products, "%s.o" % m0))
        )

    log_path = os.path.join(tmp, "build.log")
    write(log_path, "\n".join(log_lines) + "\n")
    return products, log_path


def run_assemble(
    repo: str,
    tmp: str,
    products: str,
    log: str,
    out_dir: str,
    name: str,
    modules: str,
    drop: str = "",
) -> tuple[int, str, str]:
    """真的跑一次 `scripts/assemble-static-lib.sh`。"""
    runner = os.path.join(tmp, "run.sh")
    lines = [
        "#!/usr/bin/env bash",
        "set -euo pipefail",
        'export PATH="%s:$PATH"' % posix(os.path.join(tmp, "bin")),
    ]
    if drop:
        lines.append('export FAKE_LIBTOOL_DROP="%s"' % drop)
    # ⚠️ **必须经 `bash` 调用被测脚本** ——
    #    仓里的 `.sh` 一律是 100644（**没有可执行位**）：从 Windows 提交的新脚本
    #    默认就是 644，而 macOS / Linux runner 上直接执行它会报 `Permission denied`。
    #    → 本自检**不依赖文件权限位**（它验的是脚本的**逻辑**，不是它的权限）。
    lines.append(
        'exec bash "%s" --products "%s" --log "%s" --out "%s" --name "%s" --modules "%s"'
        % (
            posix(os.path.join(repo, ASSEMBLE_REL)),
            posix(products),
            posix(log),
            posix(out_dir),
            name,
            modules,
        )
    )
    write(runner, "\n".join(lines) + "\n")
    proc = subprocess.run(
        [bash_exe(), posix(runner)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    return proc.returncode, proc.stdout or "", proc.stderr or ""


def archive_members(path: str) -> list[str]:
    """读假归档里的成员名。"""
    if not os.path.isfile(path):
        return []
    out = []
    with io.open(path, "r", encoding="utf-8") as fh:
        for line in fh.read().split("\n"):
            if line.startswith("ARCHS=") or line.strip() in ("MEMBERS", ""):
                continue
            out.append(line.strip())
    return out


def archive_archs(path: str) -> str:
    if not os.path.isfile(path):
        return ""
    with io.open(path, "r", encoding="utf-8") as fh:
        for line in fh.read().split("\n"):
            if line.startswith("ARCHS="):
                return line[len("ARCHS="):].strip()
    return ""


class Report:
    """收集失败项 —— 负向用例必须**点名正确的理由**。"""

    def __init__(self) -> None:
        self.failures: list[str] = []

    def check(self, ok: bool, label: str, detail: str = "") -> bool:
        if ok:
            print("[PASS] %s" % label)
        else:
            self.failures.append("%s%s" % (label, ("：" + detail) if detail else ""))
            print("[FAIL] %s" % label)
            if detail:
                print("       " + detail.replace("\n", "\n       "))
        return ok


def case_single_arch(repo: str, rep: Report) -> None:
    """单架构：组装成功，静态库**自包含**，且没混进 Intermediates 的原始对象。"""
    tmp = tempfile.mkdtemp(prefix="ro-asm-")
    try:
        make_fake_tools(os.path.join(tmp, "bin"))
        products, log = make_product_tree(tmp, "arm64")
        out_dir = os.path.join(tmp, "out")
        rc, out, err = run_assemble(
            repo, tmp, products, log, out_dir, "RoCoreC", " ".join(MODULES)
        )
        lib = os.path.join(out_dir, "libRoCoreC.a")
        rep.check(rc == 0, "单架构：组装成功", "退出码 %d\n%s" % (rc, err[-800:]))
        rep.check(
            out.strip().endswith("libRoCoreC.a") and len(out.strip().split("\n")) == 1,
            "单架构：标准输出**只有一行**（静态库路径）",
            "实际输出：%r" % out,
        )
        rep.check(os.path.isfile(lib), "单架构：静态库真的落在磁盘上", lib)
        members = archive_members(lib)
        missing = [m for m in MODULES if ("%s.o" % m) not in members]
        rep.check(not missing, "单架构：归档里**每个期望模块**都有对象", "缺：%s" % missing)
        # 毒丸：Intermediates 里的原始对象**不能**进来（进来就是重复符号）
        dup = [m for m in members if members.count(m) > 1]
        rep.check(
            not dup,
            "单架构：Intermediates 里的原始对象**没有**混进来（重复符号）",
            "重复成员：%s" % dup,
        )
        rep.check(
            "自包含" in err,
            "单架构：脚本自己确认了自包含",
            "stderr 尾部：%s" % err[-400:],
        )
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def case_multi_arch(repo: str, rep: Report) -> None:
    """多架构：胖对象被按架构拆开，再合并成一个胖静态库。"""
    tmp = tempfile.mkdtemp(prefix="ro-asm-")
    try:
        make_fake_tools(os.path.join(tmp, "bin"))
        products, log = make_product_tree(tmp, "arm64 x86_64")
        out_dir = os.path.join(tmp, "out")
        rc, out, err = run_assemble(
            repo, tmp, products, log, out_dir, "RoCoreC", " ".join(MODULES)
        )
        rep.check(rc == 0, "多架构：组装成功", "退出码 %d\n%s" % (rc, err[-800:]))
        lib = os.path.join(out_dir, "libRoCoreC.a")
        archs = archive_archs(lib)
        rep.check(
            archs == "arm64 x86_64",
            "多架构：胖静态库含两个架构",
            "实际 ARCHS=%r" % archs,
        )
        thin = os.path.join(out_dir, "libRoCoreC-arm64.a")
        rep.check(os.path.isfile(thin), "多架构：按架构拆出的瘦归档也在", thin)
        members = archive_members(lib)
        missing = [m for m in MODULES if ("%s.o" % m) not in members]
        rep.check(not missing, "多架构：胖库里每个期望模块都有对象", "缺：%s" % missing)
        # ⚠️ **两个架构的归档成员名必须一致** ——
        #    归档成员名 = 目标文件的 basename。若拆架构时把架构写进文件名
        #    （arm64-RoCoreKit.o / x86_64-RoCoreKit.o），`lipo -create` 合出来的
        #    胖归档里会躺着**两份同名符号** → 客户端链接期 duplicate symbol。
        a_members = archive_members(os.path.join(out_dir, "libRoCoreC-arm64.a"))
        b_members = archive_members(os.path.join(out_dir, "libRoCoreC-x86_64.a"))
        rep.check(
            bool(a_members) and a_members == b_members,
            "多架构：两个架构的归档**成员名一致**（否则胖库里会有两份同名符号）",
            "arm64=%s / x86_64=%s" % (a_members, b_members),
        )
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def case_missing_module(repo: str, rep: Report) -> None:
    """少一个模块 → 必须**报错并点名那个模块**（不能静默产出一个缺符号的库）。"""
    tmp = tempfile.mkdtemp(prefix="ro-asm-")
    try:
        make_fake_tools(os.path.join(tmp, "bin"))
        products, log = make_product_tree(tmp, "arm64")
        out_dir = os.path.join(tmp, "out")
        rc, out, err = run_assemble(
            repo, tmp, products, log, out_dir, "RoCoreC", " ".join(MODULES + ["RoGhost"])
        )
        rep.check(rc != 0, "少模块：必须失败", "退出码 %d" % rc)
        rep.check("没找到" in err, "少模块：报错点名「没找到」", err[-600:])
        rep.check("RoGhost" in err, "少模块：报错点名**具体模块名**", err[-600:])
        rep.check(
            not os.path.isfile(os.path.join(out_dir, "libRoCoreC.a")),
            "少模块：**不产出**静态库（半个库比没有库更危险）",
        )
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def case_incomplete_archive(repo: str, rep: Report) -> None:
    """归档里少一个模块的对象 → 自包含核对必须**报红并点名**。"""
    tmp = tempfile.mkdtemp(prefix="ro-asm-")
    try:
        make_fake_tools(os.path.join(tmp, "bin"))
        products, log = make_product_tree(tmp, "arm64")
        out_dir = os.path.join(tmp, "out")
        rc, out, err = run_assemble(
            repo, tmp, products, log, out_dir, "RoCoreC", " ".join(MODULES), drop="RoDigest"
        )
        rep.check(rc != 0, "归档不全：必须失败", "退出码 %d" % rc)
        rep.check("缺少" in err, "归档不全：报错点名「缺少」", err[-600:])
        rep.check("RoDigest" in err, "归档不全：报错点名**具体模块名**", err[-600:])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def case_bad_args(repo: str, rep: Report) -> None:
    """参数不全 → 必须**报红**（而不是拿一个空模块集合去组装）。"""
    tmp = tempfile.mkdtemp(prefix="ro-asm-")
    try:
        make_fake_tools(os.path.join(tmp, "bin"))
        products, log = make_product_tree(tmp, "arm64")
        rc, out, err = run_assemble(repo, tmp, products, log, os.path.join(tmp, "out"), "RoCoreC", "")
        rep.check(rc != 0, "参数不全：必须失败", "退出码 %d" % rc)
        rep.check("参数不全" in err, "参数不全：报错点名「参数不全」", err[-400:])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


CASES = (
    ("单架构组装", case_single_arch),
    ("多架构组装", case_multi_arch),
    ("少了模块", case_missing_module),
    ("归档成员不全", case_incomplete_archive),
    ("参数不全", case_bad_args),
)


def main(argv: list[str]) -> int:
    repo = os.path.abspath(argv[0]) if argv else REPO_ROOT
    script = os.path.join(repo, ASSEMBLE_REL)
    if not os.path.isfile(script):
        print("[FAIL] 找不到被测脚本：%s" % script, file=sys.stderr)
        return 1
    rep = Report()
    for label, fn in CASES:
        print("—— 用例：%s ——" % label)
        fn(repo, rep)
    print()
    if rep.failures:
        print("[FAIL] 组装脚本自检失败：%d 项" % len(rep.failures), file=sys.stderr)
        for line in rep.failures:
            print("       - " + line, file=sys.stderr)
        return 1
    print("[PASS] 组装脚本自检通过：%d 个用例" % len(CASES))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
