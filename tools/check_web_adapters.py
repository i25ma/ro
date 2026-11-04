#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Web 端适配器（TypeScript）的门禁检查器（主计划 T7.5）。

它判四件事
----------

1. `wiring`   —— **CI 接线**：`ci.yml` 里**恰好一处**调用这道门禁，
   且 `scripts/run-all.sh` 里也**恰好一处**。
2. `tables`   —— **枚举表**：`spec/sdk-enum.json` / `spec/adapter-enum.json`
   的自洽性 + **web 平台**这一族必须真的存在。
3. `impl`     —— **三方对账**：目录名 ↔ `adapter-enum.json` ↔ 源码里的常量；
   以及 **SPI 唯一真源**（`RoAdapter` 全仓只允许有一处定义）。
4. `redlines` —— **适配器红线**（`spec/adapter-interface.md` §5.1）的静态扫描。

为什么「红线」要单独一轮
------------------------
红线是**规范里写死的硬约束**，而规范不会自己报警：

| 红线 | 违反的后果 |
|---|---|
| 不得自行判断同意状态 | 出现**第二个门闩** —— 它不会有统一的撤销 / 重试语义 |
| 不得读取系统时钟 | 适配器与 Core 的时间基准分叉，跨端行为不再可比 |
| 不得自己发网络请求 | 「未同意时零请求」这条验收直接失效 |
| 不得调用别的 SDK | SDK 之间的顺序由 `dependsOn` 表达，不由适配器决定 |

⚠️ **扫描前必须剥掉注释** ——
   注释里出现 `consent` / `Date.now` 是**合法的说明文字**，
   而「源码里真的用了」才是缺陷。
   不剥就会误报 —— 而**会误报的门禁比没有门禁更坏**。

输出契约
--------
退出码 0 = 通过；1 = 失败（问题写 stderr，逐条点名）。
"""

from __future__ import annotations

import argparse
import io
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

sys.path.insert(0, HERE)
try:
    import tsscan
except ImportError as exc:  # pragma: no cover
    print("[FAIL] 导入 tools/tsscan.py 失败：%s" % exc, file=sys.stderr)
    raise

# ---------------------------------------------------------------------------
# 路径与常量
# ---------------------------------------------------------------------------

SDK_ENUM = "spec/sdk-enum.json"
ADAPTER_ENUM = "spec/adapter-enum.json"
WEB_DIR = "adapters/adapters-web"
SPI_DIR = "adapters/adapter-api-ts"
CI_WORKFLOW = ".github/workflows/ci.yml"
RUN_ALL = "scripts/run-all.sh"

#: Web 平台的标识（与 `spec/adapter-enum.json` 的 `platform` 字段取值一致）。
WEB_PLATFORM = "web"

#: T7.5 的验收标准：**≥2 个** Web SDK 适配器。
MIN_WEB_ADAPTERS = 2

#: `max_sdk_id` / `max_adapter_id` 的上限（掩码宽度）。
MAX_SDK_ID = 31
MAX_ADAPTER_ID = 31

#: 适配器**从 SPI 引入**的两种合法形态：
#:   · 相对路径直指 SPI 的入口文件（仓内开发的形态）
#:   · 包名 `@ro/adapter-api`（发布后的形态）
#:
#: ⚠️ **不接受「其它任何来源」** —— 允许任意路径的话，
#:    「适配器引用了某份拷贝的 SPI」也会被判成合规。
SPI_IMPORT_RE = re.compile(
    r"from\s+[\"'][^\"']*adapter-api-ts/src/index\.ts[\"']"
    r"|from\s+[\"']@ro/adapter-api[\"']"
)


def read_json(root: str, relative: str):
    with io.open(os.path.join(root, relative), "r", encoding="utf-8") as fh:
        return json.load(fh)


def read_text(root: str, relative: str) -> str:
    with io.open(os.path.join(root, relative), "r", encoding="utf-8") as fh:
        return fh.read()


def rel(root: str, path: str) -> str:
    """把路径显示成「相对仓库根」的仓内写法。

    ⚠️ **相对路径必须按 `root` 解析，不能按 CWD** ——
    `os.path.relpath` 会把相对路径**按当前工作目录**转成绝对路径，
    而临时树（`C:`）与仓库（`D:`）**不同盘**时它直接抛
    `ValueError: path is on mount 'D:', start on mount 'C:'`，
    把一条本该报红的断言变成**崩溃**（崩溃也是红，但理由是错的，
    而崩溃会掩盖后面所有问题）。
    （本仓在 C ABI 那道门禁的自检里**已经踩过一次**同样的坑。）
    """
    if not os.path.isabs(path):
        path = os.path.join(root, path)
    return os.path.relpath(os.path.abspath(path), os.path.abspath(root)).replace("\\", "/")


def _norm_dir(path: str) -> str:
    """规范化一个路径，供**前缀比较**用（Windows 上大小写不敏感）。"""
    return os.path.normcase(os.path.abspath(path))


# ---------------------------------------------------------------------------
# 轮 1：CI 接线
# ---------------------------------------------------------------------------

def check_wiring(root: str) -> list[str]:
    problems: list[str] = []
    ci_path = os.path.join(root, CI_WORKFLOW)
    if not os.path.isfile(ci_path):
        return ["找不到 CI 工作流文件：%s" % CI_WORKFLOW]
    text = read_text(root, CI_WORKFLOW)
    hits = [
        i + 1
        for i, line in enumerate(text.split("\n"))
        # ⚠️ **注释行不算接线** —— 否则「在注释里解释这道门禁」会被判成「接了两次」。
        if "check-web-adapters.sh" in line and not line.strip().startswith("#")
    ]
    if len(hits) == 0:
        problems.append(
            "CI 里**没有**调用 check-web-adapters.sh —— 这道门禁没接进流水线"
        )
    elif len(hits) > 1:
        problems.append(
            "CI 里调用了 check-web-adapters.sh **%d 处**（行 %s）—— 应当**恰好一处**"
            % (len(hits), ", ".join(str(h) for h in hits))
        )

    run_all_path = os.path.join(root, RUN_ALL)
    if not os.path.isfile(run_all_path):
        problems.append("找不到 %s" % RUN_ALL)
    else:
        run_text = read_text(root, RUN_ALL)
        run_hits = [
            i + 1
            for i, line in enumerate(run_text.split("\n"))
            if "check-web-adapters.sh" in line and not line.strip().startswith("#")
        ]
        if len(run_hits) == 0:
            problems.append(
                "%s 里**没有**调用 check-web-adapters.sh —— "
                "本地全量门禁跑不到它" % RUN_ALL
            )
        elif len(run_hits) > 1:
            problems.append(
                "%s 里调用了 check-web-adapters.sh **%d 处** —— 应当**恰好一处**"
                % (RUN_ALL, len(run_hits))
            )
    return problems


# ---------------------------------------------------------------------------
# 轮 2：枚举表
# ---------------------------------------------------------------------------

def check_tables(root: str) -> list[str]:
    problems: list[str] = []
    try:
        sdk_doc = read_json(root, SDK_ENUM)
        adapter_doc = read_json(root, ADAPTER_ENUM)
    except (OSError, ValueError) as exc:
        return ["读枚举表失败：%s" % exc]

    sdks = sdk_doc.get("sdks") or []
    adapters = adapter_doc.get("adapters") or []
    if not sdks:
        problems.append("%s 里一个 SDK 都没有（空集合必须判红）" % SDK_ENUM)
    if not adapters:
        problems.append("%s 里一个 adapter 都没有（空集合必须判红）" % ADAPTER_ENUM)

    # ---- sdk_id 唯一 + 落在 [0, max_sdk_id] ------------------------------
    max_sdk_id = sdk_doc.get("max_sdk_id")
    if not isinstance(max_sdk_id, int) or max_sdk_id > MAX_SDK_ID:
        problems.append(
            "%s 的 max_sdk_id 必须是 ≤ %d 的整数，实际 %r"
            % (SDK_ENUM, MAX_SDK_ID, max_sdk_id)
        )
    seen_sdk: dict[int, str] = {}
    for sdk in sdks:
        sid = sdk.get("sdk_id")
        key = sdk.get("id")
        if not isinstance(sid, int):
            problems.append("%s：SDK %r 的 sdk_id 不是整数" % (SDK_ENUM, key))
            continue
        if sid in seen_sdk:
            problems.append(
                "%s：sdk_id %d 重复（%s 与 %s）—— 编号**只增不复用**"
                % (SDK_ENUM, sid, seen_sdk[sid], key)
            )
        seen_sdk[sid] = key
        if isinstance(max_sdk_id, int) and not (0 <= sid <= max_sdk_id):
            problems.append(
                "%s：sdk_id %d 越界（必须在 [0, %d] 内）" % (SDK_ENUM, sid, max_sdk_id)
            )

    # ---- adapter_id 唯一 + artifact 唯一 + sdk 存在 -----------------------
    max_adapter_id = adapter_doc.get("max_adapter_id")
    if not isinstance(max_adapter_id, int) or max_adapter_id > MAX_ADAPTER_ID:
        problems.append(
            "%s 的 max_adapter_id 必须是 ≤ %d 的整数，实际 %r"
            % (ADAPTER_ENUM, MAX_ADAPTER_ID, max_adapter_id)
        )
    seen_adapter: dict[int, str] = {}
    seen_artifact: dict[str, int] = {}
    for adapter in adapters:
        aid = adapter.get("adapter_id")
        artifact = adapter.get("artifact")
        sid = adapter.get("sdk_id")
        if not isinstance(aid, int):
            problems.append("%s：adapter %r 的 adapter_id 不是整数" % (ADAPTER_ENUM, artifact))
            continue
        if aid in seen_adapter:
            problems.append(
                "%s：adapter_id %d 重复（%s 与 %s）—— 编号**只增不复用**"
                % (ADAPTER_ENUM, aid, seen_adapter[aid], artifact)
            )
        seen_adapter[aid] = artifact
        if not isinstance(artifact, str) or not artifact:
            problems.append("%s：adapter_id %d 没有 artifact 名" % (ADAPTER_ENUM, aid))
        elif artifact in seen_artifact:
            problems.append(
                "%s：artifact %r 重复（adapter_id %d 与 %d）"
                % (ADAPTER_ENUM, artifact, seen_artifact[artifact], aid)
            )
        else:
            seen_artifact[artifact] = aid
        if isinstance(max_adapter_id, int) and not (0 <= aid <= max_adapter_id):
            problems.append(
                "%s：adapter_id %d 越界（必须在 [0, %d] 内）"
                % (ADAPTER_ENUM, aid, max_adapter_id)
            )
        if not isinstance(sid, int) or sid not in seen_sdk:
            problems.append(
                "%s：adapter %r 指向未登记的 sdk_id %r"
                % (ADAPTER_ENUM, artifact, sid)
            )

    # ---- web 平台这一族必须真的存在 --------------------------------------
    web_sdks = [
        s for s in sdks
        if any(a.get("platform") == WEB_PLATFORM for a in adapters if a.get("sdk_id") == s.get("sdk_id"))
    ]
    if not web_sdks:
        problems.append(
            "%s / %s 里**没有任何 web 平台的适配器** —— "
            "T7.5 的交付物（Web 端适配器）在这个仓里没有登记"
            % (SDK_ENUM, ADAPTER_ENUM)
        )
    for sdk in web_sdks:
        sid = sdk.get("sdk_id")
        anchors = [
            a for a in (sdk.get("init_anchors") or [])
            if a.get("platform") == WEB_PLATFORM
        ]
        if not anchors:
            problems.append(
                "%s：SDK %r 有 web 适配器，却没有 platform=web 的 init_anchors —— "
                "「这个 SDK 在 Web 上怎么初始化」没有结构化事实"
                % (SDK_ENUM, sdk.get("id"))
            )
        web_adapters = [
            a for a in adapters
            if a.get("platform") == WEB_PLATFORM and a.get("sdk_id") == sid
        ]
        if len(web_adapters) > 1:
            problems.append(
                "%s：SDK %r 有 %d 个 web 适配器 —— "
                "`one_adapter_per_sdk_per_platform`（每个 SDK 每个平台只有一个适配器）"
                % (SDK_ENUM, sdk.get("id"), len(web_adapters))
            )
    return problems


# ---------------------------------------------------------------------------
# 轮 3：实现 ↔ 枚举表 ↔ SPI
# ---------------------------------------------------------------------------

def _web_adapter_dirs(root: str) -> list[str]:
    """`adapters/adapters-web/` 下每个**含 src/index.ts** 的子目录。"""
    base = os.path.join(root, WEB_DIR)
    out: list[str] = []
    if not os.path.isdir(base):
        return out
    for name in sorted(os.listdir(base)):
        candidate = os.path.join(base, name)
        if os.path.isdir(candidate) and os.path.isfile(
            os.path.join(candidate, "src", "index.ts")
        ):
            out.append(candidate)
    return out


def check_impl(root: str) -> list[str]:
    problems: list[str] = []
    sdk_doc = read_json(root, SDK_ENUM)
    adapter_doc = read_json(root, ADAPTER_ENUM)
    adapters = adapter_doc.get("adapters") or []
    by_artifact = {a.get("artifact"): a for a in adapters}
    sdk_by_id = {s.get("sdk_id"): s for s in (sdk_doc.get("sdks") or [])}

    dirs = _web_adapter_dirs(root)
    if not dirs:
        return [
            "%s 下**一个 web 适配器都没有**（空集合必须判红）" % WEB_DIR
        ]
    if len(dirs) < MIN_WEB_ADAPTERS:
        problems.append(
            "%s 下只有 %d 个 web 适配器 —— T7.5 的验收标准是 **≥%d 个**"
            % (WEB_DIR, len(dirs), MIN_WEB_ADAPTERS)
        )

    for directory in dirs:
        name = os.path.basename(directory)
        source_path = os.path.join(directory, "src", "index.ts")
        source = tsscan.strip_ts_comments(tsscan.read_text(source_path))
        relative = rel(root, source_path)

        # ---- 目录名 ↔ 枚举表 ---------------------------------------------
        row = by_artifact.get(name)
        if row is None:
            problems.append(
                "%s：目录名 %r **不在** %s 里登记 —— "
                "「这个包是哪个适配器」没有真源" % (relative, name, ADAPTER_ENUM)
            )
            continue
        if row.get("platform") != WEB_PLATFORM:
            problems.append(
                "%s：%s 里登记的 platform 是 %r，不是 %r"
                % (relative, ADAPTER_ENUM, row.get("platform"), WEB_PLATFORM)
            )
        sdk_id = row.get("sdk_id")
        sdk = sdk_by_id.get(sdk_id)
        if sdk is None:
            problems.append(
                "%s：指向未登记的 sdk_id %r" % (relative, sdk_id)
            )
            continue

        # ---- 源码里的 sdkId 常量 ↔ 表里的 sdk_id -------------------------
        actual = tsscan.resolve_int_constant(source, ("sdkId", "SDK_ID", "SDKID"))
        if actual is None:
            problems.append(
                "%s：读不出适配器声明的 sdk_id —— "
                "守卫读不出来 = 这条断言从此**永远不会红**（死模式）" % relative
            )
        elif actual != sdk_id:
            problems.append(
                "%s：源码声明的 sdk_id 是 %d，%s 里登记的是 %d"
                % (relative, actual, ADAPTER_ENUM, sdk_id)
            )

        # ---- 初始化锚点：表里说的入口，源码里必须真的调 ------------------
        anchors = [
            a for a in (sdk.get("init_anchors") or [])
            if a.get("platform") == WEB_PLATFORM
        ]
        for anchor in anchors:
            symbol = anchor.get("symbol") or ""
            method = anchor.get("method") or ""
            if symbol and not tsscan.has_identifier(source, symbol):
                problems.append(
                    "%s：%s 登记的初始化锚点是 %r，但源码里**没有**这个入口 —— "
                    "表与实现对不上" % (relative, SDK_ENUM, symbol)
                )
            if not method:
                continue
            # ⚠️ **必须判「调用点上的实参」，不能判「这个字面量出现过」** ——
            #   松散判定的形状是：适配器里只要还有**别的**同名字符串字面量，
            #   判定就会通过 —— 而这一条断言的全部意义恰恰是
            #   「枚举表登记的那个方法，源码里**真的被调**」。
            #   （这条松散判定是被一条变异用例逼出来的：
            #    只把 `gtag("config", id)` 改成 `gtag("configure", id)`
            #    而留着 `gtag("config", id, cfg)` —— 松散判定照样通过。）
            if symbol:
                called = tsscan.has_call_argument(source, symbol, method)
            else:
                # 没有 symbol 就退回到「字面量出现过」——
                # 宁可松一点，也不要**读不出来**却判成通过。
                called = tsscan.has_string_literal(source, method)
            if not called:
                problems.append(
                    "%s：初始化锚点的方法名 %r 在源码里**找不到对应的调用**"
                    "（枚举表登记的是 %s(%s, …)）"
                    % (relative, method, symbol or "入口", method)
                )

        # ---- 必须用 SPI 的那份，不能自己定义 ------------------------------
        if re.search(r"\binterface\s+RoAdapter\b", source):
            problems.append(
                "%s：**自己定义**了 RoAdapter 接口 —— "
                "SPI 的唯一真源是 %s" % (relative, SPI_DIR)
            )
        if not SPI_IMPORT_RE.search(source):
            problems.append(
                "%s：没有从 %s 引入 SPI —— "
                "适配器必须实现**那一份** RoAdapter，不是自己写一个"
                % (relative, SPI_DIR)
            )

        # ---- 每个适配器都必须有测试（空集合必须判红）----------------------
        test_dir = os.path.join(directory, "test")
        test_files = [
            f
            for f in sorted(os.listdir(test_dir))
            if f.endswith(".test.ts")
        ] if os.path.isdir(test_dir) else []
        if not test_files:
            problems.append(
                "%s：**一个测试都没有** —— 适配器没有测试等于没有契约"
                % rel(root, directory)
            )
        package_json = os.path.join(directory, "package.json")
        if not os.path.isfile(package_json):
            problems.append(
                "%s：缺少 package.json —— 适配器包的基本契约没有落地"
                % rel(root, directory)
            )
        else:
            try:
                with io.open(package_json, "r", encoding="utf-8") as fh:
                    pkg = json.load(fh)
            except ValueError as exc:
                problems.append("%s：package.json 解析失败：%s"
                                % (rel(root, package_json), exc))
                pkg = {}
            if not (pkg.get("scripts") or {}).get("test"):
                problems.append(
                    "%s：package.json 的 scripts 里**没有 test** —— "
                    "「怎么跑它的测试」没有落在仓里" % rel(root, package_json)
                )

    # ---- 「初始化时机可编排」的证据必须在仓里 --------------------------------
    #
    # ⚠️ **这一条对应 T7.5 验收标准之二** ——
    #   「≥2 个 Web SDK 适配器」由上面的数量检查守住，
    #   而「**初始化时机可编排**」的证据是**那个端到端用例**。
    #   用例被删掉 → 适配器还在、门禁也还绿 → 验收标准**静默**落空。
    orchestration_test = os.path.join(
        root, WEB_DIR, "test", "orchestration.test.ts"
    )
    if not os.path.isfile(orchestration_test):
        problems.append(
            "%s：**没有「初始化时机可编排」的端到端用例** —— "
            "T7.5 验收标准之二在这个仓里没有任何证据"
            % rel(root, orchestration_test)
        )

    # ---- SPI 全仓唯一真源 ------------------------------------------------
    #
    # ⚠️ **扫全仓，而不是只扫 adapters/** ——
    #   「SPI 全仓只允许有一份」这句话的**范围就是全仓**；
    #   只扫一部分 = 这条断言比它声称的弱，
    #   而**弱断言比没有断言更坏**（人会以为它守着这条）。
    spi_sources = tsscan.ts_sources(root, SPI_DIR)
    if not spi_sources:
        problems.append(
            "%s 下没有 .ts 源码 —— SPI 的唯一真源**不见了**" % SPI_DIR
        )
    else:
        # ⚠️ **必须规范化后再比较前缀** ——
        #   `os.path.join(root, "adapters/adapter-api-ts")` 在 Windows 上得到的是
        #   `...\ro\adapters/adapter-api-ts`（**混合分隔符**），
        #   而 `os.walk` 给出的是 `...\ro\adapters\adapter-api-ts\...`（全反斜杠）——
        #   直接 `startswith` 会**把 SPI 自己判成「第二份定义」**。
        spi_prefix = _norm_dir(os.path.join(root, SPI_DIR))
        defining = []
        for path in tsscan.ts_sources(root, "."):
            if _norm_dir(path).startswith(spi_prefix + os.sep):
                continue
            text = tsscan.strip_ts_comments(tsscan.read_text(path))
            if re.search(r"\binterface\s+RoAdapter\b", text):
                defining.append(rel(root, path))
        for path in defining:
            problems.append(
                "%s：**第二处** RoAdapter 接口定义 —— SPI 全仓只允许有一份（%s）"
                % (path, SPI_DIR)
            )
    return problems


# ---------------------------------------------------------------------------
# 轮 4：红线扫描
# ---------------------------------------------------------------------------

#: 不得出现在适配器源码里的标识符（**已剥掉注释**的源码）。
REDLINES = [
    (
        "R1",
        "自行判断同意状态（门闩标识符）",
        re.compile(r"\b(consent|granted|denied)\b", re.I),
    ),
    (
        "R2",
        "读取系统时钟",
        re.compile(r"\bDate\s*\.\s*now\b|\bperformance\s*\.\s*now\b|\bnew\s+Date\b"),
    ),
    (
        "R3",
        "自己发网络请求",
        re.compile(
            r"\bfetch\s*\(|\bXMLHttpRequest\b|\bsendBeacon\b|\bWebSocket\b|\bimportScripts\b"
        ),
    ),
    (
        "R4",
        "按 sdk_id 分支（决策必须由 Core 做）",
        re.compile(r"\bsdk[_-]?[Ii]d\s*={2,3}\s*\d+"),
    ),
]


def check_redlines(root: str) -> list[str]:
    problems: list[str] = []
    sdk_doc = read_json(root, SDK_ENUM)
    adapter_doc = read_json(root, ADAPTER_ENUM)
    by_artifact = {a.get("artifact"): a for a in (adapter_doc.get("adapters") or [])}
    sdk_by_id = {s.get("sdk_id"): s for s in (sdk_doc.get("sdks") or [])}

    # 全表的初始化锚点符号 → 「不得调用别的 SDK 的入口」的判定集合。
    all_symbols: list[str] = []
    for sdk in (sdk_doc.get("sdks") or []):
        for anchor in (sdk.get("init_anchors") or []):
            symbol = anchor.get("symbol")
            if isinstance(symbol, str) and symbol and symbol not in all_symbols:
                all_symbols.append(symbol)

    dirs = _web_adapter_dirs(root)
    if not dirs:
        return ["%s 下**一个 web 适配器都没有**（空集合必须判红）" % WEB_DIR]

    for directory in dirs:
        name = os.path.basename(directory)
        row = by_artifact.get(name) or {}
        sdk = sdk_by_id.get(row.get("sdk_id")) or {}
        own_symbols = {
            a.get("symbol")
            for a in (sdk.get("init_anchors") or [])
            if a.get("platform") == WEB_PLATFORM
        }
        # ⚠️ **只扫 `src/`** —— 红线是关于**出货代码**的约束。
        #   `test/` 是开发期代码：它**应该**能自由地谈论「同意」「时钟」
        #   （比如断言「适配器不读时钟」的那个测试本身就得提到时钟）。
        #   扫 test/ 只会制造误报 —— 而**会误报的门禁比没有门禁更坏**。
        src_dir = os.path.join(directory, "src")
        for path in tsscan.ts_sources(root, rel(root, src_dir)):
            code = tsscan.strip_ts_comments(tsscan.read_text(path))
            relative = rel(root, path)
            for code_id, why, pattern in REDLINES:
                m = pattern.search(code)
                if m is not None:
                    problems.append(
                        "%s：违反红线 %s —— %s（%r）"
                        % (relative, code_id, why, m.group(0)[:60])
                    )
            # R5：不得调用**别的** SDK 的初始化入口
            for symbol in all_symbols:
                if symbol in own_symbols:
                    continue
                # ⚠️ **按标识符匹配，不用裸子串** ——
                #   裸子串会把「名字里恰好含有那个符号」误判成「调用了那个 SDK」。
                if tsscan.has_identifier(code, symbol):
                    problems.append(
                        "%s：调用了**别的** SDK 的初始化入口 %r —— "
                        "SDK 之间的顺序由 dependsOn 表达，由 RO Core 决定"
                        % (relative, symbol)
                    )
    return problems


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------

def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="Web 端适配器（TypeScript）门禁检查器")
    ap.add_argument("round", choices=["wiring", "tables", "impl", "redlines"])
    ap.add_argument("--root", default=ROOT, help="仓库根目录")
    args = ap.parse_args(argv)

    if args.round == "wiring":
        problems = check_wiring(args.root)
    elif args.round == "tables":
        problems = check_tables(args.root)
    elif args.round == "impl":
        problems = check_impl(args.root)
    else:
        problems = check_redlines(args.root)

    if problems:
        for p in problems:
            print("[FAIL] %s" % p, file=sys.stderr)
        print("[FAIL] Web 端适配器门禁（%s 轮）未通过 —— %d 项问题"
              % (args.round, len(problems)), file=sys.stderr)
        return 1
    print("[PASS] Web 端适配器门禁（%s 轮）通过" % args.round)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
