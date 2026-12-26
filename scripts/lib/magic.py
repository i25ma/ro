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
  magic.py excludes --root <dir>                 检查排除表是否盖住了各 .gitignore 声明的产物目录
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
    # SwiftPM 的包级元数据（`Package.resolved` 之外的解析缓存等）。
    # 与 `.gitignore` 的 `.swiftpm/` 条目一一对应 —— 由 `excludes` 子命令守住。
    ".swiftpm",
    # 本地工具链（JDK / SDK 等）—— `.gitignore` 里明确「不进仓库」。
    # 里面会有 `.exe` / `.dll`（PE 魔数）→ 不排除会让 ①-A 假红。
    ".toolchain",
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
    # ---- Unity CI 测试工程的其余产物目录 -------------------------------
    # ⚠️ 这几个目录的**存在形式**是 `.gitignore` 里用字符类写死的
    #    （`TestProject/[Oo]bj/` / `[Bb]uild/` / `[Bb]uilds/` …），
    #    说明作者知道它们会被扫到 → 这里按**实际生成名**精确排除。
    #
    # ⚠️ 为什么按**路径**而不是目录名：`Obj` / `Build` / `Recordings` 这些名字
    #    在别处也可能是源码目录 → 按名排除会误伤（沿用上面 Library 那条的同样理由）。
    os.path.join("core", "bindings", "unity-ci", "TestProject", "Obj"),
    os.path.join("core", "bindings", "unity-ci", "TestProject", "Build"),
    os.path.join("core", "bindings", "unity-ci", "TestProject", "Builds"),
    os.path.join("core", "bindings", "unity-ci", "TestProject", "MemoryCaptures"),
    os.path.join("core", "bindings", "unity-ci", "TestProject", "Recordings"),
    # ---- .NET / MSBuild 产物（`dotnet test` 生成） ----------------------
    # ⚠️ 这两条是**真实踩到过的假红**：`Tests/Standalone/` 是仓内唯一的
    #    .NET 工程（`RoUnity.Standalone.Tests.csproj`），跑一次 `dotnet test`
    #    就会在 `bin/` / `obj/` 下产出**几十个 PE 格式的 .dll**（nunit、testhost…）
    #    → 断言 ①-A 按文件头魔数判「原生二进制」→ **必然报红**。
    #    而这两个目录已被 `.gitignore` 忽略（不入仓）→ 它们是**构建产物**，
    #    与 `target/` / `build/` 同类。
    #
    # ⚠️ 为什么按**路径**而不是目录名 `bin` / `obj`：
    #    `obj` 是极通用的名字（任何 .NET / Node / Java 工程都可能叫它），
    #    按名排除会误伤别处的源码目录。
    os.path.join("core", "bindings", "unity", "Tests", "Standalone", "bin"),
    os.path.join("core", "bindings", "unity", "Tests", "Standalone", "obj"),
    # ---- iOS 宿主 App 的 Xcode 工程（xcodegen 生成物）---------------------
    # ⚠️ `harness/ios/HostApp/project.yml` 是**真源**，`HostApp.xcodeproj` 由
    #    `xcodegen generate` 生成 → 与 `target/` / `build/` 同类：**构建产物**。
    #    `.gitignore` 已经把它排除（不入仓），所以这里也必须排除，
    #    否则断言 ①-D 会报「排除表没跟上」（它比对的是各 `.gitignore` 声明的产物目录）。
    os.path.join("harness", "ios", "HostApp", "HostApp.xcodeproj"),
)

# 显式豁免：`.gitignore` 里声明了、但**故意不**进排除表的目录。
#
# ⚠️ 豁免必须写明理由 ——「不排除」本身也是**一个决定**；
#    没有理由的豁免表 = 谁都能偷偷把源码目录挪进去，门禁就此被削弱。
# ⚠️ 豁免的键必须是**仓库根相对路径**（归一化后小写比较）；
#    `excludes` 子命令会检查它**是否仍然对得上**某个 `.gitignore` 条目
#    ——对不上就报「豁免已失效」，防止这张表自己漂移。
EXCLUDE_EXEMPT = {
    "core/bindings/unity-ci/testproject/packages/com.ro.unity":
        "这是 Unity 包目录的 **junction**（指向真包 core/bindings/unity），"
        "**不是构建产物** —— 排除它等于排除**源码**（反而削弱门禁）；"
        "`.gitignore` 排除它是为了避免 git 把 junction 当普通目录提交（内容重复），"
        "与扫描无关。os.walk 默认不跟进 junction → 扫描不会重复扫到真包。",
}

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


def _norm_rel(path: str) -> str:
    """归一化相对路径：统一分隔符、去掉首尾斜杠。"""
    return path.replace("\\", "/").strip("/")


def _path_excluded(rel: str, exclude_paths) -> bool:
    """判断相对路径是否落在某条排除路径之内。

    ⚠️ **必须与 `walk_files` 用同一套判定语义** ——
    排除表守卫（`excludes` 子命令）要回答的正是
    「扫描时会不会跳过它」；
    两套语义 = 守卫说「已覆盖」但扫描其实没跳过 → **假覆盖**，
    于是门禁在「排除表看起来齐了」的假象下持续假红。

    ⚠️ **大小写不敏感**：`.gitignore` 用字符类（`[Ll]ibrary` / `[Bb]uild`）
       正是为了让 **git** 在大小写敏感与不敏感的平台上都忽略同一个目录；
       排除表若区分大小写，就会与 `.gitignore` 的语义**分叉**
       （`gitignore` 忽略了、扫描却照样扫 → 假红）。
       → 排除表按**并集语义**处理：`.gitignore` 说要忽略的，扫描就该忽略。
    """
    rel_n = "/" + _norm_rel(rel).lower() + "/"
    for ex in exclude_paths:
        ex_norm = _norm_rel(ex).lower()
        if not ex_norm:
            continue
        ex_n = "/" + ex_norm + "/"
        if rel_n == ex_n or rel_n.startswith(ex_n) or ex_n in rel_n:
            return True
    return False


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
    exclude_dirs_lower = {d.lower() for d in exclude_dirs}
    for dirpath, dirnames, filenames in os.walk(root):
        # ⚠️ 目录名排除**大小写不敏感** —— 与 `_path_excluded` 的语义一致，
        #    也与 `.gitignore` 的字符类写法（`[Bb]uild`）对齐。
        dirnames[:] = sorted(d for d in dirnames if d.lower() not in exclude_dirs_lower)
        for name in sorted(filenames):
            full = os.path.join(dirpath, name)
            rel = os.path.relpath(full, root).replace(os.sep, "/")
            if _path_excluded(rel, exclude_paths):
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


# ---------------------------------------------------------------------------
# 4. 排除表一致性检查（`excludes` 子命令）
# ---------------------------------------------------------------------------
#
# 为什么需要它
# ------------
# 排除表（`DEFAULT_EXCLUDE_DIRS` / `DEFAULT_EXCLUDE_PATHS`）是**手写**的，
# 而「哪些目录是构建产物」的**真源**是各 `.gitignore`。
# 两者一漂移，后果不是「漏扫」，而是**假红**：
# 任何人在本机跑一次构建（`dotnet test` / `gradle build` / Unity 批处理…）
# 都会让断言 ①-A 报红 —— 而那个红指向的其实是**构建产物**，不是源码违规。
# 这种红最坏：它会让人去「修一个不存在的缺陷」。
#
# 所以这里把「排除表是否盖住了 `.gitignore` 声明的全部产物目录」变成**机械判定**：
# 新增一类工具链 → `.gitignore` 加一条 → 门禁立刻指出「排除表没跟上」。
#
# ⚠️ 判定必须复用 `walk_files` 的**同一套路径语义**（`_path_excluded`），
#    否则会出现「守卫说覆盖了、扫描其实没跳过」的假覆盖。


def _expand_charclass(token: str) -> list[str]:
    """把 .gitignore 条目里的**字符类**展开成候选列表。

    `[Ll]ibrary`         -> ['Library', 'library']
    `[Uu]ser[Ss]ettings` -> ['UserSettings', 'Usersettings', ...]（笛卡尔积）

    为什么要展开：`.gitignore` 用字符类是为了让 **git** 在大小写敏感/不敏感的
    平台上都忽略同一个目录；而**扫描排除表**是精确匹配（与 `walk_files` 一致），
    所以守卫必须把字符类的所有写法都算成候选。
    """
    parts = re.split(r"(\[[^\]]+\])", token)
    results = [""]
    for part in parts:
        if not part:
            continue
        m = re.fullmatch(r"\[([^\]]+)\]", part)
        if m:
            results = [r + ch for r in results for ch in m.group(1)]
        else:
            results = [r + part for r in results]
    # 去重但保序
    out = []
    for r in results:
        if r not in out:
            out.append(r)
    return out


def _collect_gitignore_dirs(root: str):
    """扫描仓内所有 `.gitignore`，产出**目录型**条目。

    产出 (gitignore 相对路径, 原始行, 目录名候选列表, 仓库根相对路径候选列表)：

    一个 `.gitignore` 条目描述的目录，可能有**多种说法**，每种说法的
    覆盖方式不一样：

    | 条目写法 | 含义 | 目录名候选 | 路径候选 |
    |----------|------|-----------|---------|
    | `x/`     | **任意**层级下名为 x 的目录 | `x` | （无 —— 路径表达不了「任意层级」）|
    | `/x/`    | **仓库根**下的 x 目录 | `x` | `x`（根相对）|
    | `a/b/`   | 相对该 .gitignore 所在目录的 a/b | （无）| `a/b`（仓库根相对）|

    ⚠️ 「任一候选被覆盖」即算覆盖 —— 因为这些候选描述的是**同一个目录的
       不同写法**（大小写 / 锚定方式），不是**不同目录**。

    跳过的条目：
      - 注释 / 空行 / 否定规则（`!…` 是「取消忽略」，不是产物）；
      - **文件**模式（不以 `/` 结尾）；
      - 含通配符（`*` / `?`）的行 —— 无法静态判定成某个具体目录。
    """
    rows = []
    root = os.path.abspath(root)
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d != ".git"]
        if ".gitignore" not in filenames:
            continue
        gi_abs = os.path.join(dirpath, ".gitignore")
        gi_rel = _norm_rel(os.path.relpath(gi_abs, root))
        gi_dir = _norm_rel(os.path.relpath(dirpath, root))
        if gi_dir == ".":
            gi_dir = ""
        with open(gi_abs, "r", encoding="utf-8", errors="replace") as fh:
            for raw in fh:
                line = raw.strip()
                if not line or line.startswith("#") or line.startswith("!"):
                    continue
                if not line.endswith("/"):
                    continue
                if "*" in line or "?" in line:
                    continue
                entry = line.rstrip("/")
                rooted = entry.startswith("/")
                if rooted:
                    entry = entry.lstrip("/")
                cands = _expand_charclass(entry)
                if "/" in entry:
                    # 相对该 .gitignore 所在目录的路径 -> 拼成仓库根相对路径
                    prefix = (gi_dir + "/") if gi_dir else ""
                    rows.append((gi_rel, line, [], [prefix + c for c in cands]))
                else:
                    names = list(cands)
                    # 根锚定（`/x/`）既能用「名字」也能用「根相对路径」表达
                    paths = list(cands) if rooted else []
                    rows.append((gi_rel, line, names, paths))
    return rows


def cmd_excludes(args) -> int:
    """断言「排除表盖住了各 `.gitignore` 声明的全部产物目录」。

    退出码：0 = 全部覆盖；1 = 有未覆盖项 / 豁免已失效 / 没找到任何 `.gitignore`
    （空转不算通过）。
    """
    exclude_dirs = merge_excludes(args.exclude_dir, args.exclude_dir_extra)
    exclude_paths = merge_excludes(args.exclude_path, args.exclude_path_extra)
    exclude_dirs_lower = {d.lower() for d in exclude_dirs}
    exempt = {k.lower(): v for k, v in EXCLUDE_EXEMPT.items()}
    rows = _collect_gitignore_dirs(args.root)
    if not rows:
        sys.stderr.write("⚠️ 没找到任何 .gitignore —— 空转不算通过\n")
        return 1
    missing = []
    used_exempt = set()
    for gi_rel, raw, name_cands, path_cands in rows:
        covered = False
        for c in name_cands:
            if c.lower() in exclude_dirs_lower:
                covered = True
                break
        if not covered:
            for p in path_cands:
                if _path_excluded(p, exclude_paths):
                    covered = True
                    break
                key = p.lower()
                if key in exempt:
                    used_exempt.add(key)
                    covered = True
                    break
        if not covered:
            missing.append((gi_rel, raw, name_cands, path_cands))
    for gi_rel, raw, name_cands, path_cands in missing:
        if name_cands:
            hint = "加入 DEFAULT_EXCLUDE_DIRS（按目录名）：%s" % " / ".join(name_cands)
        else:
            hint = "加入 DEFAULT_EXCLUDE_PATHS（按仓库根相对路径）：%s" % " / ".join(path_cands)
        print("MISSING\t%s\t%s\t%s" % (gi_rel, raw, hint))
    # ⚠️ 反向检查：豁免表里若有条目**对不上任何 .gitignore 条目**，
    #    说明那张表自己漂移了（`.gitignore` 改了 / 条目被删了）→
    #    必须报出来，否则它会变成一张「永远生效但没人看的」暗牌。
    stale = sorted(set(exempt) - used_exempt)
    for key in stale:
        print("STALE-EXEMPT\t%s\t%s" % (key, exempt[key].splitlines()[0]))
    if missing or stale:
        return 1
    print(
        "OK\texclude-dirs=%d\texclude-paths=%d\tgitignore-dir-entries=%d\texempt=%d"
        % (len(exclude_dirs), len(exclude_paths), len(rows), len(exempt))
    )
    return 0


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

    p_exc = sub.add_parser("excludes", help="检查排除表是否盖住了各 .gitignore 声明的产物目录")
    p_exc.add_argument("--root", required=True)
    p_exc.add_argument("--exclude-dir", default=",".join(DEFAULT_EXCLUDE_DIRS))
    p_exc.add_argument("--exclude-path", default=",".join(DEFAULT_EXCLUDE_PATHS))
    p_exc.add_argument("--exclude-dir-extra", default="", help="**追加**的排除目录名（逗号分隔）")
    p_exc.add_argument("--exclude-path-extra", default="", help="**追加**的排除路径（逗号分隔）")
    p_exc.set_defaults(func=cmd_excludes)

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
