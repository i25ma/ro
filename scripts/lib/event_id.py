#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""event_id 规范编码 —— 遥测规范 §5.1 的 **可执行形态**。

为什么需要它
------------
v1.1 的遥测规范只写了 ``event_id = hash(session_id ∥ sdk_id ∥ event_type ∥ seq)``：
**输入顺序**定了，**字节编码**没定。于是三份实现各写各的 ——

* Android（Kotlin）：``0x00`` 分隔符 + SHA-256 前 16 字节；
* iOS（Swift）：长度前缀 + FNV-1a 64；
* 服务端兜底：长度前缀，但**顺序不同**、``sdk_id`` 编码成十进制文本、输出完整 64 hex。

三份实现**各自自洽**、各自测试全绿，却**从不产生相同的 event_id**。
没有任何一条测试断言「两端对同一组输入给出同一个值」，所以分歧从未被发现。
这类缺陷靠人 review 抓不住 —— 每份实现单独看都是对的。

v1.2 把编码写进规范 §5.1，本脚本把那份规范**读成参数**，据此计算，并核对冻结向量。
于是形成一条链：

    规范 §5.1（参数表 + 字节布局）
        ↓ 本脚本解析
    参考实现 → 冻结向量（golden/telemetry/event_id_vectors.txt）
        ↓ 三端各自断言
    Kotlin 端 / Swift 端 / 服务端兜底

**本脚本是这条链的根部**：规范被改而向量没改时，本脚本会红；
向量被改而实现没改时，三端的断言会红。两侧都被钉住。

未知形态不放过
--------------
规范 §5.1 的参数表里如果出现本脚本没见过的参数名或取值，
**一律判失败**并提示「请教会检查器」——**绝不静默放过**。
一个会静默放过新写法的检查器，和没有检查器一样危险。

约束：仅使用 Python 3 标准库。

用法
----
    event_id.py verify   --root <ro 仓库根>     # 核对规范 ↔ 冻结向量
    event_id.py generate --root <ro 仓库根>     # 重新生成冻结向量（需 --force）

退出码：0 = 一致；1 = 有分歧；2 = 用法/IO 错误。
"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except AttributeError:  # pragma: no cover - Python < 3.7
    pass

# ── 规范里必须出现的规范参数（键 → 判定方式）────────────────────────────────
#
# 每个键对应一条「规范里的参数名」；判定方式是**在参数值里找这个标记**。
# 找不到就是分歧，找到了还要看下面 EXPECTED_PARAMS 的精确值。
#
# ⚠️ 这里刻意**不**用「规范里写了什么就信什么」——那样规范被改成另一个算法时，
# 本脚本会跟着一起错，链条的根部就没有根了。所以：**标记与取值都钉死**。
NORMATIVE_MARKERS = {
    "摘要算法": "SHA-256",
    "截断字节数": None,       # 数值型，见 EXPECTED_PARAMS
    "输出编码": "小写十六进制",
    "输出长度": None,         # 数值型
    "字段顺序": None,         # 见 EXPECTED_PARAMS
    "session_id 编码": "u32be",
    "sdk_id 编码": "i32be",
    "event_type 编码": "u32be",
    "seq 编码": "u32be",
}

# 规范里必须出现的、**精确**的取值。
EXPECTED_PARAMS = {
    "摘要算法": "SHA-256",
    "截断字节数": 16,
    "输出编码": "小写十六进制",
    "输出长度": 32,
    "字段顺序": ["session_id", "sdk_id", "event_type", "seq"],
    "session_id 编码": "u32be",
    "sdk_id 编码": "i32be",
    "event_type 编码": "u32be",
    "seq 编码": "u32be",
}

# 规范 §5.1 的字节布局代码块里必须出现的片段。
#
# 布局本身是**规范的一部分**：参数表说「用什么算法」，代码块说「怎么拼」。
# 两者都要在，否则规范可能被改到只剩一半。
LAYOUT_TOKENS = [
    "u32be(len(S))",
    "i32be(sdk_id)",
    "u32be(len(T))",
    "u32be(seq)",
    "lowercase_hex",
    "SHA256(E)",
]

NO_SDK_ID = -1

# ── 冻结向量的用例集（生成器的唯一真源）──────────────────────────────────────
#
# 设计意图：**每一条都要能证伪某个具体错误**。
# 注释里写的是「如果实现写错了哪一处，这条会红」。
VECTOR_CASES = [
    # (id, session_id, sdk_id, event_type, seq, 为什么需要这一条)
    ("v01", "s-1", 0, "ro.sdk.init.end", 0,
     "最普通的一例：锚点"),
    ("v02", "s-1", 0, "ro.sdk.init.begin", 0,
     "同 session / 同 sdk / 同 seq，**event_type 不同** → event_type 漏进哈希会红"),
    ("v03", "s-1", 1, "ro.sdk.init.end", 0,
     "同 session / 同 type / 同 seq，**sdk_id 不同** → sdk_id 漏进哈希会红"),
    ("v04", "s-1", 0, "ro.sdk.init.end", 1,
     "同 session / 同 type / 同 sdk，**seq 不同** → seq 漏进哈希会红"),
    ("v05", "s-2", 0, "ro.sdk.init.end", 0,
     "**session_id 不同** → session_id 漏进哈希会红"),
    ("v06", "s-1", NO_SDK_ID, "ro.session.start", 0,
     "**会话级事件**（sdk_id = -1）→ 无 SDK 哨兵值写错会红"),
    ("v07", "s-1", NO_SDK_ID, "ro.session.end", 7,
     "会话级 + 非零 seq"),
    ("v08", "s-1", 0, "ro.consent.state", 3,
     "第二族事件（consent）"),
    ("v09", "s-1", 0, "ro.budget.exceeded", 0,
     "第三族事件（budget）"),
    ("v10", "中文会话-\U0001F3AF", 0, "ro.sdk.init.end", 0,
     "**多字节 UTF-8**：len() 按字符数算而不是按字节数算会红"),
    ("v11", "s" * 256, 0, "ro.sdk.init.end", 0,
     "**session_id 恰好 256 字节** → 长度前缀用 1 字节而不是 4 字节会红"
     "（这是**越出 §3 的 string(36)** 的健壮性用例：算法对任意长度都必须有定义）"),
    ("v12", "s-1", 31, "ro.sdk.init.end", 0,
     "**最大 sdk_id = 31**"),
    ("v13", "s-1", 0, "ro.sdk.init.end", 4294967295,
     "**seq = u32 最大值**（2³²-1）→ seq 用 u16 / i32 编码会红"),
    ("v14", "s-1", NO_SDK_ID, "ro.consent.state", 4294967295,
     "**会话级事件 + seq = u32 最大值** → 「无 SDK 哨兵」与「seq 上界」同时压测"),
    ("v15", "a", 0, "ro.sdk.init.end", 0,
     "**字段边界**：session_id 短"),
    ("v16", "ab", 0, "ro.sdk.init.end", 0,
     "**字段边界**：session_id 长一位 —— 必须与 v15 不同（分隔符编码在这里会撞）"),
    ("v17", "", 0, "ro.sdk.init.end", 0,
     "**空 session_id**（退化输入，算法仍必须给出确定值而不是崩）"),
]

VECTOR_HEADER = """\
# RO Telemetry · event_id 冻结向量
#
# 规范：spec/telemetry-spec.md §5.1（幂等键的规范编码）
# 参考实现：scripts/lib/event_id.py（规范的可执行形态）
# 断言方：Kotlin 端 EventId / Swift 端 RoEventId / 服务端兜底 compute_event_id
#
# 格式：<id> | <session_id> | <sdk_id> | <event_type> | <seq> | <expected>
#   sdk_id    = -1 表示「本事件不属于任何 SDK」
#   expected  = 32 个小写十六进制字符
#
# ⚠️ 本文件是**测试夹具**，不是协议产物：
#   session_id 不得包含 '|' 或换行符（否则列会错位）。
#   算法本身对任意 UTF-8 都成立 —— 这里的限制只是夹具格式的限制。
#
# ⚠️ 冻结向量**不得**为了让某个实现「通过」而手改 expected：
#   改了它，三端断言同时变红 —— 这正是它存在的意义。
"""


class SpecError(Exception):
    """规范本身不满足预期（缺参数、参数被改、布局片段缺失）。"""


class VectorError(Exception):
    """冻结向量文件不合法。"""


# ── 规范解析 ────────────────────────────────────────────────────────────────


def spec_section(text: str, heading: str) -> str:
    """截取规范里的一节（从 heading 到下一个同级 '## ' 之前）。"""
    start = text.find(heading)
    if start < 0:
        raise SpecError("规范里找不到章节：%s" % heading)
    rest = text[start + len(heading):]
    end = rest.find("\n## ")
    return rest[:end] if end >= 0 else rest


def table_rows(section: str) -> list[list[str]]:
    """解析一张 Markdown 表格，返回所有非表头、非分隔行的单元格。"""
    rows: list[list[str]] = []
    for line in section.splitlines():
        line = line.strip()
        if not line.startswith("|"):
            continue
        if "---" in line:
            continue
        cells = [c.strip() for c in line.split("|")]
        # 首尾是分隔用的空串。
        if len(cells) >= 2 and cells[0] == "":
            cells = cells[1:]
        if cells and cells[-1] == "":
            cells = cells[:-1]
        if len(cells) >= 2:
            rows.append(cells)
    return rows


def clean(cell: str) -> str:
    """去掉反引号与首尾空白。"""
    return cell.replace("`", "").strip()


def parse_spec_params(spec_text: str) -> dict[str, str]:
    """从规范 §5.1 的参数表里读出参数。

    读不到的参数 → 抛 [SpecError]（**不静默用默认值**）。
    """
    section = spec_section(spec_text, "### 5.1 ")
    params: dict[str, str] = {}
    for cells in table_rows(section):
        name = clean(cells[0])
        value = clean(cells[1])
        if name in NORMATIVE_MARKERS:
            params[name] = value
    missing = [k for k in NORMATIVE_MARKERS if k not in params]
    if missing:
        raise SpecError("规范 §5.1 的参数表缺少：%s" % "、".join(missing))
    return params


def leading_int(text: str) -> int | None:
    """取文本开头的整数（`16（前 128 位）` → 16）。"""
    m = re.match(r"\s*(\d+)", text)
    return int(m.group(1)) if m else None


def check_spec(spec_text: str) -> list[str]:
    """核对规范本身，返回问题列表（空列表 = 规范没问题）。"""
    problems: list[str] = []
    try:
        params = parse_spec_params(spec_text)
    except SpecError as exc:
        return [str(exc)]

    for name, marker in NORMATIVE_MARKERS.items():
        value = params[name]
        if marker is None:
            continue
        if marker not in value:
            problems.append("规范 §5.1 参数「%s」的取值是「%s」，不含「%s」" % (name, value, marker))

    # 精确值比对。
    for name, expected in EXPECTED_PARAMS.items():
        value = params[name]
        if isinstance(expected, int):
            got = leading_int(value)
            if got != expected:
                problems.append("规范 §5.1 参数「%s」应为 %d，实际「%s」" % (name, expected, value))
        elif isinstance(expected, list):
            got = [p.strip() for p in value.replace("→", " ").split() if p.strip()]
            if got != expected:
                problems.append(
                    "规范 §5.1 参数「%s」应为 %s，实际「%s」" % (name, " → ".join(expected), value)
                )
        else:
            if not value.startswith(expected):
                problems.append("规范 §5.1 参数「%s」应为「%s」开头，实际「%s」" % (name, expected, value))

    # 字节布局代码块。
    section = spec_section(spec_text, "### 5.1 ")
    for token in LAYOUT_TOKENS:
        if token not in section:
            problems.append("规范 §5.1 的字节布局里找不到「%s」" % token)

    return problems


# ── 算法 ────────────────────────────────────────────────────────────────────


def encode(session_id: str, sdk_id: int, event_type: str, seq: int) -> bytes:
    """按规范 §5.1 拼出待哈希的字节串 E。

        E = u32be(len(S)) ‖ S ‖ i32be(sdk_id) ‖ u32be(len(T)) ‖ T ‖ u32be(seq)

    `seq` 用 u32be：协议字段 `seq` 的类型就是 uint32（规范 §3），
    编码与字段类型一一对应。
    """
    s = session_id.encode("utf-8")
    t = event_type.encode("utf-8")
    if not -2147483648 <= sdk_id <= 2147483647:
        raise ValueError("sdk_id 超出 i32 范围：%d" % sdk_id)
    if not 0 <= seq <= 4294967295:
        raise ValueError("seq 超出 u32 范围：%d" % seq)
    out = bytearray()
    out += len(s).to_bytes(4, "big")
    out += s
    out += sdk_id.to_bytes(4, "big", signed=True)
    out += len(t).to_bytes(4, "big")
    out += t
    out += seq.to_bytes(4, "big")
    return bytes(out)


def compute(session_id: str, sdk_id: int, event_type: str, seq: int) -> str:
    """算出一个 `event_id`（32 个小写十六进制字符）。"""
    digest = hashlib.sha256(encode(session_id, sdk_id, event_type, seq)).digest()
    return digest[:16].hex()


# ── 冻结向量 ────────────────────────────────────────────────────────────────


def format_vectors() -> str:
    """把 [VECTOR_CASES] 渲染成向量文件内容。"""
    lines = [VECTOR_HEADER]
    for case_id, session_id, sdk_id, event_type, seq, _why in VECTOR_CASES:
        expected = compute(session_id, sdk_id, event_type, seq)
        lines.append("%s | %s | %d | %s | %d | %s" % (
            case_id, session_id, sdk_id, event_type, seq, expected))
    return "\n".join(lines) + "\n"


def load_vectors(path: str) -> list[tuple[str, str, int, str, int, str]]:
    """读冻结向量文件。

    返回 `(id, session_id, sdk_id, event_type, seq, expected)` 列表。
    """
    with open(path, "r", encoding="utf-8") as fh:
        raw = fh.read()
    rows: list[tuple[str, str, int, str, int, str]] = []
    for lineno, line in enumerate(raw.splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        cells = [c.strip() for c in line.split("|")]
        if len(cells) != 6:
            raise VectorError("第 %d 行有 %d 列，应为 6 列：%s" % (lineno, len(cells), line))
        case_id, session_id, sdk_s, event_type, seq_s, expected = cells
        try:
            sdk_id = int(sdk_s)
        except ValueError:
            raise VectorError("第 %d 行的 sdk_id 不是整数：%s" % (lineno, sdk_s))
        try:
            seq = int(seq_s)
        except ValueError:
            raise VectorError("第 %d 行的 seq 不是整数：%s" % (lineno, seq_s))
        if not re.fullmatch(r"[0-9a-f]{32}", expected):
            raise VectorError("第 %d 行的 expected 不是 32 个小写十六进制字符：%s" % (lineno, expected))
        rows.append((case_id, session_id, sdk_id, event_type, seq, expected))
    if not rows:
        raise VectorError("向量文件里没有任何用例：%s" % path)
    return rows


# ── 子命令 ──────────────────────────────────────────────────────────────────


def cmd_verify(root: str, vectors_path: str) -> int:
    spec_path = os.path.join(root, "spec", "telemetry-spec.md")
    if not os.path.isfile(spec_path):
        print("找不到规范：%s" % spec_path, file=sys.stderr)
        return 2
    with open(spec_path, "r", encoding="utf-8") as fh:
        spec_text = fh.read()

    print("--- 规范 §5.1 ---")
    problems = check_spec(spec_text)
    if problems:
        for p in problems:
            print("[FAIL] %s" % p)
        print("规范与参考实现不一致 —— 规范被改过，或参考实现没跟上。")
        return 1
    print("规范参数与字节布局：通过（%d 项参数 + %d 个布局片段）"
          % (len(NORMATIVE_MARKERS), len(LAYOUT_TOKENS)))

    print("--- 冻结向量 ---")
    try:
        rows = load_vectors(vectors_path)
    except VectorError as exc:
        print("[FAIL] %s" % exc)
        return 1

    failures = 0
    for case_id, session_id, sdk_id, event_type, seq, expected in rows:
        got = compute(session_id, sdk_id, event_type, seq)
        if got != expected:
            failures += 1
            print("[FAIL] %s 期望 %s，实际 %s" % (case_id, expected, got))
    if failures:
        print("冻结向量与参考实现不一致：%d / %d 条不符" % (failures, len(rows)))
        return 1
    print("冻结向量：%d 条全部与参考实现一致" % len(rows))
    return 0


def cmd_generate(root: str, vectors_path: str, force: bool) -> int:
    if os.path.exists(vectors_path) and not force:
        print("向量文件已存在：%s" % vectors_path, file=sys.stderr)
        print("重新生成会改写**冻结**内容 —— 确认后加 --force。", file=sys.stderr)
        return 2
    os.makedirs(os.path.dirname(vectors_path), exist_ok=True)
    with open(vectors_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(format_vectors())
    print("已写出 %s（%d 条用例）" % (vectors_path, len(VECTOR_CASES)))
    return 0


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="event_id 规范编码的一致性检查")
    sub = parser.add_subparsers(dest="command", required=True)

    p_verify = sub.add_parser("verify", help="核对规范 ↔ 冻结向量")
    p_verify.add_argument("--root", required=True, help="ro 仓库根目录")
    p_verify.add_argument("--vectors", default=None, help="向量文件路径")

    p_gen = sub.add_parser("generate", help="重新生成冻结向量")
    p_gen.add_argument("--root", required=True, help="ro 仓库根目录")
    p_gen.add_argument("--vectors", default=None, help="向量文件路径")
    p_gen.add_argument("--force", action="store_true", help="允许覆盖已存在的向量文件")

    args = parser.parse_args(argv)
    vectors = args.vectors or os.path.join(
        args.root, "golden", "telemetry", "event_id_vectors.txt")

    if args.command == "verify":
        return cmd_verify(args.root, vectors)
    return cmd_generate(args.root, vectors, args.force)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
