#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""二进制魔数与符号表检查 —— 开源边界断言 ① 的核心实现。

用途
----
1. 按**文件头字节**判定文件格式：DEX / Mach-O(32/64/fat) / ELF / Windows PE / Java class；
2. 对二进制文件抽取可打印字符串，查找「DEX / Mach-O 解析器」符号。

依据主计划 §2.7.2 断言 1：**开源仓产物中不得存在任何 DEX / Mach-O 解析符号**
（字节码级解析能力只允许存在于闭源服务端，见 ADR-006）。
因此本检查同时覆盖「树内不该出现的原生二进制」与「产物里不该出现的解析器符号」两层。

约束：仅使用 Python 3 标准库，无任何第三方依赖。

用法
----
  magic.py format  <path>...                     打印每个文件的判定格式
  magic.py scan    --root <dir> [--exclude-dir a,b] [--exclude-path x]
                               [--exclude-dir-extra a,b] [--exclude-path-extra x]
                                                   递归扫描，报告命中原生二进制的文件
  magic.py ext     --root <dir>                  递归扫描，报告禁止的打包产物扩展名
  magic.py symbols <path>...                     在给定二进制里查解析器符号

退出码：0 = 未命中；1 = 命中（调用方据此判 FAIL）；2 = 用法/IO 错误。
"""

from __future__ import annotations

import argparse
import os
import re
import sys

# 统一以 UTF-8 输出（Windows 默认走本地代码页，中文会乱码）。
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except AttributeError:  # pragma: no cover - Python < 3.7
    pass

# ---------------------------------------------------------------------------
# 1. 魔数
# ---------------------------------------------------------------------------

# DEX：`dex\n` + 3 位版本号（035..039，历史上还有 036/037/038/039）。
DEX_PREFIX = b"dex\n"

MACHO_32 = (b"\xfe\xed\xfa\xce", b"\xce\xfa\xed\xfe")
MACHO_64 = (b"\xfe\xed\xfa\xcf", b"\xcf\xfa\xed\xfe")
FAT_MAGIC = (b"\xca\xfe\xba\xbe", b"\xbe\xba\xfe\xca")
ELF_MAGIC = b"\x7fELF"
PE_MAGIC = b"MZ"

# Java class 文件同样是 0xCAFEBABE，靠其后两字节的 major version 区分。
JAVA_CLASS_MAJOR_MIN = 45
JAVA_CLASS_MAJOR_MAX = 80

# 判定为「原生二进制 / 已编译产物」——出现即视为越界。
NATIVE_FORMATS = {
    "dex",
    "macho32",
    "macho64",
    "macho-fat",
    "elf",
    "pe",
    "java-class",
}

# ---------------------------------------------------------------------------
# 2. 解析器符号
# ---------------------------------------------------------------------------

# DEX 解析器符号（开源产物里出现即说明带了字节码解析能力）。
DEX_SYMBOLS = (
    "DexFile",
    "DexBacked",
    "ClassDefItem",
    "ClassDataItem",
    "EncodedMethod",
    "DexString",
    "libdexfile",
    "androguard",
    "apktool",
    "baksmali",
    "dex2jar",
    "dexdump",
    "oatdump",
    "Landroid/dex/",
)

# Mach-O 解析器符号。
MACHO_SYMBOLS = (
    "MachoHeader",
    "MachO",
    "fat_header",
    "fat_arch",
    "LC_SEGMENT",
    "LC_LOAD_DYLIB",
    "LC_SYMTAB",
    "nlist_64",
    "nlist_32",
    "otool",
    "class-dump",
    "jtool",
)

SUSPICIOUS_SYMBOLS = DEX_SYMBOLS + MACHO_SYMBOLS

# 可打印 ASCII 串（长度 ≥ 4）。
ASCII_STR_RE = re.compile(rb"[\x20-\x7e]{4,}")
# UTF-16LE 串（Windows 目标常见）。
UTF16_STR_RE = re.compile(rb"(?:[\x20-\x7e]\x00){4,}")

DEFAULT_EXCLUDE_DIRS = (
    ".git",
    "target",
    "build",
    "node_modules",
    ".gradle",
    ".build",
    "DerivedData",
    "dist",
    "tmp",
    ".idea",
    ".vscode",
    "__pycache__",
    ".venv",
    "venv",
    ".mypy_cache",
    ".pytest_cache",
)

DEFAULT_EXCLUDE_PATHS = (
    # Gradle wrapper 是官方分发的引导 jar，属于工具链而非编译产物。
    os.path.join("gradle", "wrapper"),
    # Unity Editor 生成的目录 —— **编译产物**，不是源码。
    #
    # ⚠️ 为什么必须排除：Unity 把 C# 编译成 **PE 格式的 .dll** 放进 `Library/`，
    #    而断言 ①-A 是按 **文件头魔数** 判「原生二进制」的 → 这批 .dll 会被
    #    **误判成违规**（实测 36 处）。它们与 `target/` / `build/` / `.gradle/`
    #    同类：**构建产物，不是源码**。
    #
    # ⚠️ 这里用**路径**而不是目录名：`Library` / `Temp` / `Logs` / `UserSettings`
    #    是很常见的名字，按名字排除会误伤别处的同名目录。
    os.path.join("core", "bindings", "unity-ci", "TestProject", "Library"),
    os.path.join("core", "bindings", "unity-ci", "TestProject", "Temp"),
    os.path.join("core", "bindings", "unity-ci", "TestProject", "Logs"),
    os.path.join("core", "bindings", "unity-ci", "TestProject", "UserSettings"),
)

# 禁止出现在开源仓源码树里的「已编译 / 已打包」产物扩展名。
# 注意：`.jar` 不在此列 —— Gradle wrapper 等工具链 jar 属于工具分发而非编译产物。
FORBIDDEN_EXTS = (".so", ".aar", ".apk", ".ipa", ".dylib", ".a", ".framework", ".xcframework")
# 目录形态的产物（iOS framework bundle）。
FORBIDDEN_DIR_NAMES = (".framework", ".xcframework")


def detect_format(head: bytes) -> str:
    """按文件头判定格式；未知返回 'unknown'。"""
    if not head:
        return "empty"
    if head.startswith(DEX_PREFIX) and len(head) >= 7 and head[4:7].isdigit():
        return "dex"
    if head[:4] in MACHO_32:
        return "macho32"
    if head[:4] in MACHO_64:
        return "macho64"
    if head[:4] in FAT_MAGIC:
        # 0xCAFEBABE：fat Mach-O 或 Java class，靠 major version 区分。
        if len(head) >= 8:
            major = int.from_bytes(head[6:8], "big")
            if JAVA_CLASS_MAJOR_MIN <= major <= JAVA_CLASS_MAJOR_MAX:
                return "java-class"
        return "macho-fat"
    if head.startswith(ELF_MAGIC):
        return "elf"
    if head.startswith(PE_MAGIC):
        return "pe"
    return "unknown"


def read_head(path: str, size: int = 64) -> bytes:
    try:
        with open(path, "rb") as fh:
            return fh.read(size)
    except OSError:
        return b""


def extract_strings(data: bytes) -> set[str]:
    """抽取 ASCII / UTF-16LE 可打印串（去重）。"""
    out = set()
    for m in ASCII_STR_RE.finditer(data):
        out.add(m.group().decode("ascii", "ignore"))
    for m in UTF16_STR_RE.finditer(data):
        out.add(m.group().decode("utf-16-le", "ignore"))
    return out


# 短 token 用词边界匹配（避免 "MachO" 命中 "MachObject" 这类误报）；
# 长 token 直接子串匹配（能抓到 "androguard.core.dex" 这类嵌在长串里的写法）。
SHORT_TOKENS = ("MachO", "otool")


def _token_present(token: str, strings) -> bool:
    if token in SHORT_TOKENS:
        pattern = re.compile(r"(?<![A-Za-z0-9_])" + re.escape(token) + r"(?![A-Za-z0-9_])")
        return any(pattern.search(s) for s in strings)
    return any(token in s for s in strings)


def scan_symbols(path: str) -> list[str]:
    """返回在二进制里命中的解析器符号列表（已排序、去重）。"""
    try:
        with open(path, "rb") as fh:
            data = fh.read()
    except OSError:
        return []
    strings = extract_strings(data)
    hits = {s for s in SUSPICIOUS_SYMBOLS if _token_present(s, strings)}
    # DEX 魔数字面量本身也算解析器实现的证据。
    if any(DEX_PREFIX + v in data for v in (b"035", b"036", b"037", b"038", b"039")):
        hits.add("dex\\n03x")
    return sorted(hits)


def is_binary(path: str) -> bool:
    try:
        with open(path, "rb") as fh:
            return b"\x00" in fh.read(8192)
    except OSError:
        return False


def split_dirs(value):
    """把逗号分隔的目录名列表拆成集合。

    注意：`set("a,b")` 会得到字符集合而不是元素集合 —— 必须先 split。
    """
    if isinstance(value, (list, tuple, set)):
        items = list(value)
    else:
        items = str(value).split(",")
    return {i.strip() for i in items if i.strip()}


def walk_files(root: str, exclude_dirs, exclude_paths):
    """遍历 root，产出 (绝对路径, 相对 root 的路径)。"""
    exclude_dirs = split_dirs(exclude_dirs)
    # ⚠️ `exclude_paths` **也必须按逗号拆**。
    #    漏了这一步，它就是一个**字符串**，下面的 `for ex in exclude_paths`
    #    会**逐字符**遍历 —— 于是每一条路径规则都**永远匹配不上**，
    #    排除机制**静默失效**（2026-10-30 才被发现：`gradle/wrapper` 的排除
    #    从来没生效过，只是一直没被触发）。
    exclude_paths = split_dirs(exclude_paths)
    root = os.path.abspath(root)
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in exclude_dirs)
        for name in sorted(filenames):
            full = os.path.join(dirpath, name)
            rel = os.path.relpath(full, root).replace(os.sep, "/")
            skip = False
            for ex in exclude_paths:
                ex_norm = ex.replace("\\", "/").strip("/")
                if rel == ex_norm or rel.startswith(ex_norm + "/") or ("/" + ex_norm + "/") in ("/" + rel + "/"):
                    skip = True
                    break
            if skip:
                continue
            yield full, rel


def cmd_format(args) -> int:
    for path in args.paths:
        print("%s\t%s" % (detect_format(read_head(path)), path))
    return 0


def merge_excludes(base, extra):
    """把「额外排除项」**追加**到默认表后面。

    ⚠️ 为什么要有「追加」而不是「覆盖」：
    覆盖会丢掉默认表里**已经有的**项（`.venv` / `venv` / `.mypy_cache` /
    `.pytest_cache` / Unity 的 `Library` …）—— 那些同样是**构建产物**目录。
    → 调用方要加东西时走 `--exclude-dir-extra` / `--exclude-path-extra`，
    **不要**用 `--exclude-dir` / `--exclude-path` 去覆盖。
    """
    items = split_dirs(base)
    items |= split_dirs(extra)
    return sorted(items)


def cmd_scan(args) -> int:
    exclude_dirs = merge_excludes(args.exclude_dir, args.exclude_dir_extra)
    exclude_paths = merge_excludes(args.exclude_path, args.exclude_path_extra)
    hits = 0
    for full, rel in walk_files(args.root, exclude_dirs, exclude_paths):
        if not os.path.isfile(full):
            continue
        fmt = detect_format(read_head(full))
        if fmt in NATIVE_FORMATS:
            print("HIT\t%s\t%s" % (rel, fmt))
            hits += 1
    return 1 if hits else 0


def cmd_ext(args) -> int:
    """报告禁止的打包产物扩展名（文件）与产物形态目录（.framework / .xcframework）。"""
    exclude_dirs = merge_excludes(args.exclude_dir, args.exclude_dir_extra)
    exclude_paths = merge_excludes(args.exclude_path, args.exclude_path_extra)
    hits = 0
    for full, rel in walk_files(args.root, exclude_dirs, exclude_paths):
        low = rel.lower()
        name = os.path.basename(low)
        hit = None
        if name.endswith(FORBIDDEN_EXTS):
            hit = "forbidden-ext"
        elif any(part.endswith(FORBIDDEN_DIR_NAMES) for part in low.split("/")[:-1]):
            hit = "forbidden-bundle-dir"
        if hit:
            print("HIT\t%s\t%s" % (rel, hit))
            hits += 1
    return 1 if hits else 0


def cmd_symbols(args) -> int:
    hits = 0
    processed = 0
    unreadable = []
    for path in args.paths:
        # ⚠️ **打不开的路径必须报红，不能静默跳过** ——
        #    「扫了 0 个文件」与「扫过、没发现」在结果上长得一模一样，
        #    而静默跳过会让一道**空转**的门禁报出「通过」。
        #    这不是假想：Windows 上 bash 的 `[ -f "x/ro-cli" ]` 会**自动补 .exe**
        #    而 Python 不会 → 门禁挑中一个**Python 打不开**的路径 → 扫描全被跳过 →
        #    「断言 ①-C 通过」，实际**什么都没扫**。
        if not os.path.isfile(path):
            unreadable.append(path)
            continue
        processed += 1
        # 只扫「二进制」：已知原生格式，或含 NUL 字节（说明不是纯文本）。
        fmt = detect_format(read_head(path))
        if fmt == "unknown" and not is_binary(path):
            print("SKIP\t%s\t不是二进制（文本文件），无需扫符号" % path)
            continue
        print("SCANNED\t%s\t%s" % (path, fmt))
        symbols = scan_symbols(path)
        if symbols:
            print("SYMBOL\t%s\t%s\t%s" % (path, fmt, ",".join(symbols)))
            hits += 1
    if unreadable:
        for p in unreadable:
            sys.stderr.write("读取失败（不存在或不是普通文件）：%s\n" % p)
        sys.stderr.write(
            "⚠️ 扫描器收到一个打不开的路径 ⇒ **扫描没有发生** —— "
            "静默跳过会让「通过」变成空转。\n"
        )
        return 1
    if processed == 0:
        sys.stderr.write("⚠️ 一个文件都没扫 —— 空转不算通过\n")
        return 1
    return 1 if hits else 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="RO 二进制魔数 / 解析器符号检查")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_fmt = sub.add_parser("format", help="打印文件格式")
    p_fmt.add_argument("paths", nargs="+")
    p_fmt.set_defaults(func=cmd_format)

    p_scan = sub.add_parser("scan", help="递归扫描原生二进制")
    p_scan.add_argument("--root", required=True)
    p_scan.add_argument("--exclude-dir", default=",".join(DEFAULT_EXCLUDE_DIRS))
    p_scan.add_argument("--exclude-path", default=",".join(DEFAULT_EXCLUDE_PATHS))
    p_scan.add_argument("--exclude-dir-extra", default="", help="**追加**的排除目录名（逗号分隔）")
    p_scan.add_argument("--exclude-path-extra", default="", help="**追加**的排除路径（逗号分隔）")
    p_scan.set_defaults(func=cmd_scan)

    p_ext = sub.add_parser("ext", help="递归扫描禁止的打包产物扩展名")
    p_ext.add_argument("--root", required=True)
    p_ext.add_argument("--exclude-dir", default=",".join(DEFAULT_EXCLUDE_DIRS))
    p_ext.add_argument("--exclude-path", default=",".join(DEFAULT_EXCLUDE_PATHS))
    p_ext.add_argument("--exclude-dir-extra", default="", help="**追加**的排除目录名（逗号分隔）")
    p_ext.add_argument("--exclude-path-extra", default="", help="**追加**的排除路径（逗号分隔）")
    p_ext.set_defaults(func=cmd_ext)

    p_sym = sub.add_parser("symbols", help="查解析器符号")
    p_sym.add_argument("paths", nargs="+")
    p_sym.set_defaults(func=cmd_symbols)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except OSError as exc:
        sys.stderr.write("IO 错误: %s\n" % exc)
        return 2


if __name__ == "__main__":
    sys.exit(main())
