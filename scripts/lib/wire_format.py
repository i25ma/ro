#!/usr/bin/env python3
# =============================================================================
# 遥测**线格式**（wire format）的规范可执行形态 + 冻结向量的生成 / 校验。
#
# 为什么需要它
# ------------
# 规范 §6.3 此前只写「批量 POST + gzip」，**从未规定 JSON 的形态**。
# 结果两端各写各的：
#
#   * Android（Kotlin）：{"event_type",…,"severity":…,"payload":{…}}
#   * iOS（Swift）：    {"events":[{"event_id",…,"fields":{…}}]}
#
# 两端**互不相同**，而且**都不是服务端要的那种**（服务端要平铺）。
# 于是服务端一条都收不了 —— 嵌套键不在可接受键集合里被丢弃，
# 顶层的 session_id / t_mono / t_wall 又不在，按必填校验整批拒收。
#
# 之所以长期没人发现：§3 的字段字典对账只查**字段名集合**，
# 从不对账**键在哪一层**。**集合闭合 ≠ 形状闭合。**
#
# 本文件把线格式钉成三件事：
#
#   ① 规范 §6.5 的条款存在性（防止条款被改到只剩一半）；
#   ② 冻结向量 `golden/telemetry/wire_format_vectors.txt` 的**自洽性**
#      （向量必须符合规范，且与 event_id 算法一致）；
#   ③ 供各端实现断言的**期望值**（Kotlin / Swift / 服务端读同一份）。
#
# 用法
# ----
#   python scripts/lib/wire_format.py generate --root . [--force]
#   python scripts/lib/wire_format.py verify   --root . [--vectors <path>]
#
# 失败方式
# --------
#   任何一条对不上 → 打印 [FAIL] 原因并以非 0 退出码结束。
# =============================================================================
import argparse
import io
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import event_id  # noqa: E402  —— 同目录下的规范可执行形态

# ---------------------------------------------------------------------------
# 传输层字段（**不在** §3 的 33 字段字典里，但属于协议）。
#
# 与服务端 `ACCEPTED_FIELDS = SPEC_FIELDS ∪ TRANSPORT_FIELDS` 一一对应。
# ---------------------------------------------------------------------------
TRANSPORT_FIELDS = ("event_id", "spec_version", "event_type")

SPEC_FIELD_COUNT = 33
"""规范 §3 的字段字典大小（**闭集**）。"""

#: 端上 **不得** 写进顶层键的「嵌套信封」名。
#:
#: 这些是历史上出现过的嵌套层：写了就等于把字段藏进服务端读不到的地方。
NESTED_ENVELOPE_KEYS = ("payload", "fields", "data", "body")

#: 规范里必须存在的线格式条款锚点（防止条款被改到只剩一半）。
#:
#: 与 `event_id.py` 的 `LAYOUT_TOKENS` 同一思路：
#: 规范被改到只剩一半时，这里会红。
#:
#: ⚠️ **锚点必须用整句标题，不能用单个词**：
#: 「平铺」这个词在规范里到处都有（摘要、§6.5.1 正文、§6.5.6 的表格…），
#: 拿它当锚点等于**判据白送** —— 条款被删了半截也照样命中全文里的别处。
#: 「限定词必须比被限定对象更独特」在这里的落法就是**锚到小节标题整句**。
SPEC_ANCHORS = (
    "### 6.5 线格式",
    "#### 6.5.1 一条事件 = 一个**平铺**的 JSON 对象",
    "#### 6.5.2 `severity` 不上线",
    "#### 6.5.3 请求体 = 裸数组 或 `{\"events\": [...]}`",
    "#### 6.5.4 `spec_version` 的值",
    "#### 6.5.5 冻结向量",
    "#### 6.5.6 为什么必须写这一节",
)


# ---------------------------------------------------------------------------
# 用例表
#
# 每条用例 = 一个事件类型的**一次完整上报**。
#
# 设计原则（每条都要能证伪某个具体错误）：
#   * 8 个事件类型**各至少一条** —— 否则某个事件类型的形状没被钉住；
#   * 至少一条「只带必填字段」—— 证伪「可选字段被无条件写成 null / 空串」；
#   * `ro.sdk.init.end` 有 ok / exception 两条 —— 证伪「result_detail 无条件上报」；
#   * `ro.sdk.init.skipped` 带 `consent_state`、不带 `stack_digest` ——
#     证伪「携带者集合照抄 init.end」；
#   * `ro.consent.state` **不带** `sdk_id` —— 证伪「sdk_id 无条件上报」。
# ---------------------------------------------------------------------------
CASES = [
    {
        "id": "w01",
        "event_type": "ro.session.start",
        "sdk_id": -1,
        "payload": {
            "session_id": "s-1",
            "seq": 0,
            "t_mono": 1000,
            "t_wall": 1760000000000,
            "platform": "android",
            "app_version": "1.2.3",
            "cold_start": True,
            "device_class": "phone",
            "variant_id": "exp_a",
        },
    },
    {
        "id": "w02",
        "event_type": "ro.session.start",
        "sdk_id": -1,
        "payload": {
            "session_id": "s-1",
            "seq": 1,
            "t_mono": 2000,
            "t_wall": 1760000001000,
            "platform": "ios",
            "app_version": "1.2.3",
        },
    },
    {
        "id": "w03",
        "event_type": "ro.sdk.init.begin",
        "sdk_id": 0,
        "payload": {
            "session_id": "s-1",
            "seq": 2,
            "t_mono": 3000,
            "t_wall": 1760000002000,
            "sdk_id": 0,
            "trigger": "first_frame",
            "priority": 100,
            "requires_consent": True,
            "attempt": 1,
            "sdk_version": "2.0.0",
            "host_engine": "unity",
            "platform": "android",
            "app_version": "1.2.3",
            "cold_start": False,
            "device_class": "tablet",
            "variant_id": "exp_b",
        },
    },
    {
        "id": "w04",
        "event_type": "ro.sdk.init.end",
        "sdk_id": 0,
        "payload": {
            "session_id": "s-1",
            "seq": 3,
            "t_mono": 4000,
            "t_wall": 1760000003000,
            "sdk_id": 0,
            "duration_ms": 120,
            "result": "ok",
            "sdk_version": "2.0.0",
            "host_engine": "native",
            "platform": "android",
            "app_version": "1.2.3",
            "cold_start": True,
            "device_class": "phone",
        },
    },
    {
        "id": "w05",
        "event_type": "ro.sdk.init.end",
        "sdk_id": 3,
        "payload": {
            "session_id": "s-1",
            "seq": 4,
            "t_mono": 5000,
            "t_wall": 1760000004000,
            "sdk_id": 3,
            "duration_ms": 7,
            "result": "exception",
            "result_detail": "System.InvalidOperationException",
            "host_engine": "native",
            "platform": "ios",
            "app_version": "1.2.3",
        },
    },
    {
        "id": "w06",
        "event_type": "ro.sdk.init.skipped",
        "sdk_id": 1,
        "payload": {
            "session_id": "s-1",
            "seq": 5,
            "t_mono": 6000,
            "t_wall": 1760000005000,
            "sdk_id": 1,
            "reason": "consent_denied",
            "consent_state": "denied",
            "host_engine": "native",
            "platform": "android",
            "app_version": "1.2.3",
        },
    },
    {
        "id": "w07",
        "event_type": "ro.sdk.circuit.open",
        "sdk_id": 2,
        "payload": {
            "session_id": "s-1",
            "seq": 6,
            "t_mono": 7000,
            "t_wall": 1760000006000,
            "sdk_id": 2,
            "consecutive_failures": 3,
            "fault_domain": "java",
            "stack_digest": "9ab1",
        },
    },
    {
        "id": "w08",
        "event_type": "ro.consent.state",
        "sdk_id": -1,
        "payload": {
            "session_id": "s-1",
            "seq": 7,
            "t_mono": 8000,
            "t_wall": 1760000007000,
            "state": "granted",
            "source": "cmp",
            "reason": "user_accepted",
        },
    },
    {
        "id": "w09",
        "event_type": "ro.budget.exceeded",
        "sdk_id": -1,
        "payload": {
            "session_id": "s-1",
            "seq": 8,
            "t_mono": 9000,
            "t_wall": 1760000008000,
            "budget_kind": "init_total",
            "actual": 2000,
            "limit": 1500,
        },
    },
    {
        "id": "w10",
        "event_type": "ro.session.end",
        "sdk_id": -1,
        "payload": {
            "session_id": "s-1",
            "seq": 9,
            "t_mono": 10000,
            "t_wall": 1760000009000,
            "total_init_ms": 800,
            "sdk_count": 3,
            "deferred_count": 1,
            "partial": True,
        },
    },
]


# ---------------------------------------------------------------------------
# 规范读取
# ---------------------------------------------------------------------------
def spec_version(spec_text: str) -> str:
    """从规范标题里读出版本号（`# RO Telemetry Spec v1.7（`spec_version = 1.7`）`）。

    ⚠️ **标题里的版本号是端上 `spec_version` 的唯一真源** ——
    端上常量与它不一致时，门禁要红。
    """
    first = spec_text.splitlines()[0] if spec_text else ""
    if "spec_version" not in first:
        raise OSError("规范标题里没有 spec_version：%s" % first)
    marker = "spec_version"
    idx = first.index(marker)
    tail = first[idx + len(marker):]
    digits = ""
    for ch in tail:
        if ch.isdigit() or ch == ".":
            digits += ch
        elif digits:
            break
    if not digits:
        raise OSError("规范标题里读不出版本号：%s" % first)
    return digits


def check_spec_anchors(spec_text: str) -> list:
    """核对规范里的线格式条款是否齐全，返回问题列表。"""
    problems = []
    for anchor in SPEC_ANCHORS:
        if anchor not in spec_text:
            problems.append("规范里找不到线格式条款锚点：%s" % anchor)
    return problems


# ---------------------------------------------------------------------------
# 向量生成
# ---------------------------------------------------------------------------
def _expected_for(case: dict, version: str) -> dict:
    """算出这条用例的期望线格式事件（顶层平铺）。"""
    payload = dict(case["payload"])
    expected = {
        "event_id": event_id.compute(
            payload["session_id"],
            case["sdk_id"],
            case["event_type"],
            payload["seq"],
        ),
        "spec_version": version,
        "event_type": case["event_type"],
    }
    expected.update(payload)
    return expected


def _input_for(case: dict) -> dict:
    """端上构造事件所需的输入（**不含** `event_id` / `spec_version`）。"""
    payload = dict(case["payload"])
    return {"event_type": case["event_type"], "payload": payload}


def build_vectors(spec_text: str) -> list:
    """按用例表 + 规范版本号，算出全部向量的 `input` / `expected`。"""
    version = spec_version(spec_text)
    out = []
    for case in CASES:
        out.append(
            {
                "id": case["id"],
                "input": _input_for(case),
                "expected": _expected_for(case, version),
            }
        )
    return out


def format_vectors(spec_text: str) -> str:
    """把向量渲染成文件内容（JSONL，一行一个用例）。"""
    version = spec_version(spec_text)
    lines = [
        "# RO Telemetry · 线格式冻结向量",
        "#",
        "# 规范：spec/telemetry-spec.md §6.5（线格式）与 §3（33 字段闭集）",
        "# 参考实现：scripts/lib/wire_format.py（规范的可执行形态）",
        "# 断言方：Kotlin 端 TelemetryClient / Swift 端 RoTelemetry / 服务端 Collector",
        "#",
        "# 格式：每行一个 JSON 对象（JSONL）",
        "#   id       = 用例编号",
        "#   input    = 端上用来构造事件的输入（不含 event_id / spec_version ——",
        "#              前者由端上按 §5.1 算法算出，后者由端上按规范版本号填）",
        "#   expected = 端上编码后**必须逐键相同**的线格式事件（顶层平铺）",
        "#",
        "# ⚠️ 比对方式是**逐键**（键集合 + 每个键的值），不是逐字节：",
        "#   两端的键顺序不同（Kotlin 按固定写入序，Swift 按字母序），",
        "#   线格式约束的是**形状**（哪些键、值是什么），不是顺序。",
        "#",
        "# ⚠️ 本文件是**测试夹具**：expected 的键顺序无关，但**键集合与值**不可改。",
        "#   改了它，三端断言同时变红 —— 这正是它存在的意义。",
        "#",
        "# ⚠️ 冻结向量**不得**为了让某个实现「通过」而手改 expected。",
        "#   真正要改的是**规范**；改完规范之后：",
        "#",
        "#     python scripts/lib/wire_format.py generate --root . --force",
        "#     python scripts/lib/wire_format.py verify   --root .",
        "#",
        "# spec_version = %s" % version,
        "",
    ]
    for vec in build_vectors(spec_text):
        lines.append(json.dumps(vec, ensure_ascii=False, sort_keys=True))
    return "\n".join(lines) + "\n"


def load_vectors(path: str) -> list:
    """读冻结向量文件 → [{id, input, expected}]。"""
    if not os.path.isfile(path):
        raise OSError("找不到线格式冻结向量：%s" % path)
    out = []
    with io.open(path, encoding="utf-8") as handle:
        for lineno, raw in enumerate(handle, 1):
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            try:
                out.append(json.loads(line))
            except ValueError as exc:
                raise OSError("向量文件第 %d 行不是合法 JSON：%s" % (lineno, exc))
    return out


# ---------------------------------------------------------------------------
# 向量校验
# ---------------------------------------------------------------------------
def verify_vectors(spec_text: str, vectors: list, spec_fields: dict, event_fields: dict) -> list:
    """核对向量与规范是否一致，返回问题列表。"""
    problems = []
    version = spec_version(spec_text)
    accepted = set(spec_fields) | set(TRANSPORT_FIELDS)

    seen_ids = set()
    covered_events = set()

    for vec in vectors:
        vid = vec.get("id", "?")
        if vid in seen_ids:
            problems.append("[%s] 用例编号重复" % vid)
        seen_ids.add(vid)

        inp = vec.get("input") or {}
        exp = vec.get("expected") or {}
        event_type = inp.get("event_type")
        payload = inp.get("payload") or {}
        covered_events.add(event_type)

        # ① 事件类型必须在封闭目录里。
        if event_type not in event_fields:
            problems.append("[%s] 事件类型不在规范的事件目录里：%s" % (vid, event_type))
            continue

        allowed = event_fields[event_type]
        allowed_all = set(allowed["required"]) | set(allowed["optional"])

        # ② expected 的键：必须是传输层字段 ∪ 负载字段，且不多不少。
        exp_keys = set(exp)
        payload_keys = set(payload)
        if exp_keys != (set(TRANSPORT_FIELDS) | payload_keys):
            missing = (set(TRANSPORT_FIELDS) | payload_keys) - exp_keys
            extra = exp_keys - (set(TRANSPORT_FIELDS) | payload_keys)
            if missing:
                problems.append("[%s] expected 少了键：%s" % (vid, ", ".join(sorted(missing))))
            if extra:
                problems.append("[%s] expected 多了键：%s" % (vid, ", ".join(sorted(extra))))

        # ③ expected 的每个键都必须在「可接受键集合」里（33 规范字段 + 3 传输层字段）。
        for key in sorted(exp_keys):
            if key not in accepted:
                problems.append("[%s] expected 的键不在可接受集合里：%s" % (vid, key))

        # ④ expected 不得出现嵌套信封。
        for key in sorted(exp_keys & set(NESTED_ENVELOPE_KEYS)):
            problems.append("[%s] expected 出现了嵌套信封键：%s" % (vid, key))

        # ⑤ expected 的值必须是标量（不得嵌套）。
        for key, value in exp.items():
            if isinstance(value, (dict, list)):
                problems.append("[%s] expected 的值不得是嵌套结构：%s" % (vid, key))

        # ⑥ 必填字段齐全（规范 §2 的必填列 ∪ 传输层字段）。
        for field in sorted(set(allowed["required"]) | set(TRANSPORT_FIELDS)):
            if field not in exp:
                problems.append("[%s] expected 缺必填字段：%s" % (vid, field))

        # ⑦ input 的键必须落在「该事件允许携带」的集合里。
        for key in sorted(payload_keys):
            if key not in allowed_all:
                problems.append("[%s] input 带了该事件不允许的字段：%s" % (vid, key))
            if key not in spec_fields:
                problems.append("[%s] input 的字段不在 33 字段闭集里：%s" % (vid, key))

        # ⑧ input 必须带齐该事件的必填字段。
        for field in sorted(allowed["required"]):
            if field not in payload:
                problems.append("[%s] input 缺该事件的必填字段：%s" % (vid, field))

        # ⑨ spec_version 必须与规范一致。
        if exp.get("spec_version") != version:
            problems.append(
                "[%s] expected 的 spec_version=%s 与规范版本号 %s 不一致"
                % (vid, exp.get("spec_version"), version)
            )

        # ⑩ event_id 必须与 §5.1 的算法一致。
        sdk_id = case_sdk_id(payload)
        want = event_id.compute(
            payload.get("session_id", ""),
            sdk_id,
            event_type,
            payload.get("seq", 0),
        )
        if exp.get("event_id") != want:
            problems.append(
                "[%s] expected 的 event_id=%s 与按 §5.1 算出的 %s 不一致"
                % (vid, exp.get("event_id"), want)
            )

    # ⑪ 8 个事件类型必须全部被覆盖。
    for event_type in sorted(event_fields):
        if event_type not in covered_events:
            problems.append("冻结向量没有覆盖事件类型：%s" % event_type)

    return problems


def case_sdk_id(payload: dict) -> int:
    """事件所属的 `sdk_id`（不在负载里时 = -1，即「不属于任何 SDK」）。"""
    value = payload.get("sdk_id")
    if value is None:
        return -1
    return int(value)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="遥测线格式的一致性检查")
    sub = parser.add_subparsers(dest="command", required=True)

    gen = sub.add_parser("generate", help="生成冻结向量文件")
    gen.add_argument("--root", default=".")
    gen.add_argument("--vectors", default=None)
    gen.add_argument("--force", action="store_true")

    ver = sub.add_parser("verify", help="核对规范 ↔ 冻结向量")
    ver.add_argument("--root", default=".")
    ver.add_argument("--vectors", default=None)

    args = parser.parse_args(argv)

    root = os.path.abspath(args.root)
    spec_path = os.path.join(root, "spec", "telemetry-spec.md")
    if not os.path.isfile(spec_path):
        print("[FAIL] 找不到遥测规范：%s" % spec_path, file=sys.stderr)
        return 1
    spec_text = io.open(spec_path, encoding="utf-8").read()

    vectors_path = args.vectors or os.path.join(
        root, "golden", "telemetry", "wire_format_vectors.txt"
    )

    if args.command == "generate":
        if os.path.exists(vectors_path) and not args.force:
            print("[FAIL] 向量文件已存在（要覆盖请加 --force）：%s" % vectors_path, file=sys.stderr)
            return 1
        content = format_vectors(spec_text)
        directory = os.path.dirname(vectors_path)
        if directory and not os.path.isdir(directory):
            os.makedirs(directory)
        with io.open(vectors_path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
        print("[PASS] 已生成线格式冻结向量：%s" % vectors_path)
        return 0

    # verify
    import telemetry_wire as tw

    problems = []
    problems += check_spec_anchors(spec_text)
    try:
        spec_fields = tw.parse_spec(spec_path)
    except OSError as exc:
        print("[FAIL] %s" % exc, file=sys.stderr)
        return 1
    event_fields = tw.parse_spec_event_fields(spec_path)

    if len(spec_fields) != SPEC_FIELD_COUNT:
        problems.append(
            "规范 §3 的字段字典是 %d 个字段，应为 %d 个" % (len(spec_fields), SPEC_FIELD_COUNT)
        )

    try:
        vectors = load_vectors(vectors_path)
    except OSError as exc:
        print("[FAIL] %s" % exc, file=sys.stderr)
        return 1

    problems += verify_vectors(spec_text, vectors, spec_fields, event_fields)

    if problems:
        for problem in problems:
            print("[FAIL] %s" % problem, file=sys.stderr)
        print("[FAIL] 线格式核对失败：%d 个问题" % len(problems), file=sys.stderr)
        return 1

    print(
        "[PASS] 线格式一致：规范 §6.5 条款齐全；冻结向量 %d 条（覆盖 %d 个事件类型）；"
        "可接受键集合 %d 个"
        % (len(vectors), len({v["input"]["event_type"] for v in vectors}), len(spec_fields) + len(TRANSPORT_FIELDS))
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
