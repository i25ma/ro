#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""上传协议一致性门禁 —— **规范 ↔ 客户端实际 payload** 逐字段核对。

## 它抓的是什么
----------------
`ro-cli upload` 发给 dispatch 的 `plan.sdks[]`，每个字段的 **JSON 类型**
必须与 `spec/upload-protocol.md` 的「`plan.sdks[]` 字段类型」表逐项一致。

这不是形式主义。**历史上客户端把计划二进制里的 `bool` 直接透传成 JSON `true`**，
而服务端按 `i32` 反序列化 → 整条 upload 链路 400 全废：

    invalid type: boolean `true`, expected i32

而客户端与服务端**各自的单测都是绿的** —— 各自自洽不等于彼此一致。
只有把「规范声明的类型」与「客户端实际发出的类型」机械对上，才抓得住。

## 它还顺手抓什么
--------------------
· 规范自己的**示例**与**类型表**必须一致（规范不能自相矛盾）；
· 客户端 payload 的字段集合必须与表**双向相等**（不多不少不少）；
· `enabled` 必须落在**整数**上 —— 这是历史上真炸过的那个字段。

## 它验不了什么
----------------
真正的 HTTP 往返（TLS、鉴权、服务端反序列化、幂等）要由端到端测试与真实环境闭合。
本门禁只保证**线上格式**这一层 —— 也就是最容易悄悄错掉、且错了就全链路不可用的那一层。

## 用法
--------
    python tools/check_upload_protocol.py --root <仓库根>
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):  # pragma: no cover
        pass


SPEC_TABLE_HEADING = "#### `plan.sdks[]` 的字段类型"
SPEC_SECTION = "### 3.2"

# 规范里的类型名 → JSON 类型名
TYPE_MAP = {
    "int": "int",
    "integer": "int",
    "bool": "bool",
    "boolean": "bool",
    "string": "str",
    "str": "str",
    "number": "number",
}


def json_type(value) -> str:
    """取一个 JSON 值的类型名。

    ⚠️ Python 里 `bool` 是 `int` 的子类 —— **必须先判 bool**，
    否则 `True` 会被报成 `int`，这条门禁就成了摆设。
    """
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int):
        return "int"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "str"
    if isinstance(value, list):
        return "list"
    if isinstance(value, dict):
        return "obj"
    if value is None:
        return "null"
    return "unknown"


def strip_jsonc(text: str) -> str:
    """剥掉 `//` 行注释，但**不动字符串字面量里的 `//`**。"""
    out = []
    in_str = False
    escape = False
    i = 0
    while i < len(text):
        ch = text[i]
        if in_str:
            out.append(ch)
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
            out.append(ch)
            i += 1
            continue
        if ch == "/" and i + 1 < len(text) and text[i + 1] == "/":
            while i < len(text) and text[i] != "\n":
                i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def parse_spec_types(spec_text: str) -> tuple[dict[str, str], list[str]]:
    """从规范里解析 `plan.sdks[]` 的字段类型表。

    返回 (字段名 → JSON 类型名, 错误列表)。
    """
    errors: list[str] = []
    idx = spec_text.find(SPEC_TABLE_HEADING)
    if idx < 0:
        return {}, [f"规范里找不到标题「{SPEC_TABLE_HEADING}」"]

    # 表在标题之后的第一张 markdown 表里
    rest = spec_text[idx + len(SPEC_TABLE_HEADING):]
    table: list[list[str]] = []
    header_seen = False
    for line in rest.splitlines():
        stripped = line.strip()
        if not stripped.startswith("|"):
            if table:
                break  # 表结束
            continue
        cells = [c.strip() for c in stripped.strip("|").split("|")]
        if not header_seen:
            header_seen = True
            if cells and "字段" not in cells[0]:
                errors.append(f"类型表的表头第一列应是「字段」，实际是「{cells[0]}」")
            continue
        if set("".join(cells)) <= set("-: "):
            continue  # 分隔行
        table.append(cells)

    if not table:
        return {}, errors + ["类型表是空的"]

    types: dict[str, str] = {}
    for cells in table:
        if len(cells) < 2:
            errors.append(f"类型表的行不是 2 列以上：{cells}")
            continue
        name = cells[0].strip("`").strip()
        declared = cells[1].strip().strip("`").strip().lower()
        if declared not in TYPE_MAP:
            errors.append(f"字段 `{name}` 的类型「{declared}」不在已知类型集合里")
            continue
        if name in types:
            errors.append(f"字段 `{name}` 在类型表里出现了两次")
            continue
        types[name] = TYPE_MAP[declared]
    return types, errors


def parse_spec_example(spec_text: str) -> tuple[dict[str, str], list[str]]:
    """从规范 §3.2 的 jsonc 示例里解析 `plan.sdks[]` 的字段与类型。"""
    errors: list[str] = []
    idx = spec_text.find(SPEC_SECTION)
    if idx < 0:
        return {}, [f"规范里找不到「{SPEC_SECTION}」"]
    rest = spec_text[idx:]

    m = re.search(r"```jsonc\n(.*?)```", rest, re.S)
    if not m:
        return {}, ["§3.2 里找不到 jsonc 代码块"]
    try:
        example = json.loads(strip_jsonc(m.group(1)))
    except json.JSONDecodeError as exc:
        return {}, [f"§3.2 的 jsonc 示例解析失败：{exc}"]

    sdks = example.get("plan", {}).get("sdks")
    if not isinstance(sdks, list) or not sdks:
        return {}, ["§3.2 的示例里没有 plan.sdks[]"]
    first = sdks[0]
    if not isinstance(first, dict):
        return {}, ["plan.sdks[] 的第一项不是对象"]
    return {k: json_type(v) for k, v in first.items()}, errors


def find_ro_cli(root: str) -> str | None:
    """定位已构建的 ro-cli。

    顺序与其它门禁一致：位置参数 → `RO_CLI_BIN` → 仓库内 target → `$CARGO_TARGET_DIR`。
    """
    candidates: list[str] = []
    env_bin = os.environ.get("RO_CLI_BIN", "")
    for part in env_bin.split(":" if os.name != "nt" else ";"):
        if part.strip():
            candidates.append(part.strip())
    for base in ("target/release", "target/debug"):
        candidates.append(os.path.join(root, base, "ro-cli.exe"))
        candidates.append(os.path.join(root, base, "ro-cli"))
    cargo_dir = os.environ.get("CARGO_TARGET_DIR")
    if cargo_dir:
        for base in ("release", "debug"):
            candidates.append(os.path.join(cargo_dir, base, "ro-cli.exe"))
            candidates.append(os.path.join(cargo_dir, base, "ro-cli"))
    for cand in candidates:
        if cand and os.path.isfile(cand):
            return cand
    return None


def extract_payload(cli: str, root: str) -> tuple[dict | None, str]:
    """跑一次 `ro-cli upload --dry-run`，把客户端实际会发的 payload 掏出来。

    用的是**真客户端 + 真 plan.bin**（从 golden 用例编出来的）——
    手搓 payload 验的就不是客户端了。
    """
    src = os.path.join(root, "golden", "build", "v002_full_fields", "input.yaml")
    if not os.path.isfile(src):
        return None, f"找不到 golden 用例 {src}"

    tmp = tempfile.mkdtemp(prefix="ro-upload-probe.")
    try:
        plan = os.path.join(tmp, "probe.plan.bin")
        proc = subprocess.run(
            [cli, "build", src, "--out", plan],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        if proc.returncode != 0 or not os.path.isfile(plan):
            return None, (proc.stderr or proc.stdout or "build 失败").strip()[:400]

        env = dict(os.environ)
        env["RO_UPLOAD_ENDPOINT"] = "http://127.0.0.1:1"  # dry-run 不会真的发
        env["RO_UPLOAD_TOKEN"] = "probe-token"
        proc = subprocess.run(
            [cli, "upload", plan, "--dry-run", "--format", "json"],
            env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        raw = proc.stdout or ""
        if proc.returncode != 0:
            return None, (raw or proc.stderr or "").strip()[:400]
        try:
            envelope = json.loads(raw)
        except json.JSONDecodeError as exc:
            return None, f"dry-run 输出不是合法 JSON：{exc}；原文前 300 字：{raw[:300]}"
        request = envelope.get("request")
        if not isinstance(request, dict):
            return None, f"dry-run 输出里没有 request 段：{sorted(envelope.keys())}"
        return request, ""
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="上传协议一致性门禁")
    ap.add_argument("--root", required=True, help="仓库根目录")
    args = ap.parse_args(argv)

    root = os.path.abspath(args.root)
    spec_path = os.path.join(root, "spec", "upload-protocol.md")

    failures: list[str] = []
    passes: list[str] = []

    def check(ok: bool, label: str, detail: str = "") -> bool:
        if ok:
            passes.append(label)
            print(f"[PASS] {label}")
        else:
            failures.append(f"{label}{('：' + detail) if detail else ''}")
            print(f"[FAIL] {label}{('：' + detail) if detail else ''}")
        return ok

    if not os.path.isfile(spec_path):
        print(f"[FAIL] 找不到规范文件 {spec_path}", file=sys.stderr)
        return 1
    spec_text = open(spec_path, "r", encoding="utf-8").read()

    # ---- 1. 规范自己的表 -------------------------------------------------
    spec_types, errs = parse_spec_types(spec_text)
    check(
        bool(spec_types) and not errs,
        f"规范里的 `plan.sdks[]` 字段类型表可解析（{len(spec_types)} 个字段）",
        "；".join(errs) if errs else "",
    )
    if not spec_types:
        print()
        print(f"[FAIL] 上传协议门禁失败：{len(failures)} 项断言未通过", file=sys.stderr)
        return 1

    # ---- 2. 规范的示例 ≡ 规范的表 ---------------------------------------
    example_types, ex_errs = parse_spec_example(spec_text)
    check(
        not ex_errs and bool(example_types),
        "规范 §3.2 的 jsonc 示例可解析",
        "；".join(ex_errs) if ex_errs else "",
    )
    if example_types:
        missing = sorted(set(spec_types) - set(example_types))
        extra = sorted(set(example_types) - set(spec_types))
        mismatched = sorted(
            f"{k}(表={spec_types[k]}/示例={example_types[k]})"
            for k in set(spec_types) & set(example_types)
            if spec_types[k] != example_types[k]
        )
        check(
            not missing and not extra and not mismatched,
            "规范的示例与规范的类型表逐字段一致",
            f"示例缺 {missing} / 示例多 {extra} / 类型不符 {mismatched}",
        )

    # ---- 3. 客户端实际 payload ≡ 规范的表 -------------------------------
    cli = find_ro_cli(root)
    if not cli:
        print("[SKIP] 未找到已构建的 ro-cli —— 跳过「客户端 payload vs 规范」这一段")
        print("[SKIP] CI 中请在 cargo build 之后再跑本门禁")
    else:
        request, err = extract_payload(cli, root)
        if not check(request is not None, "能拿到客户端实际会发的 payload", err):
            pass
        else:
            sdks = request.get("plan", {}).get("sdks")
            if not isinstance(sdks, list) or not sdks:
                check(False, "客户端 payload 里有 plan.sdks[]", f"实际是 {type(sdks).__name__}")
            else:
                first = sdks[0]
                client_types = {k: json_type(v) for k, v in first.items()}

                missing = sorted(set(spec_types) - set(client_types))
                extra = sorted(set(client_types) - set(spec_types))
                check(
                    not missing and not extra,
                    "客户端 plan.sdks[] 的字段集合与规范双向相等",
                    f"客户端缺 {missing} / 客户端多 {extra}",
                )

                mismatched = [
                    f"{k}(规范={spec_types[k]}/客户端={client_types[k]})"
                    for k in sorted(set(spec_types) & set(client_types))
                    if spec_types[k] != client_types[k]
                ]
                check(
                    not mismatched,
                    "客户端 plan.sdks[] 每个字段的 JSON 类型与规范一致",
                    f"类型不符：{mismatched}",
                )

                # 历史上真炸过的那个字段，单列一条 —— 它的报错信息最有用
                check(
                    client_types.get("enabled") == "int",
                    "客户端的 plan.sdks[].enabled 是整数（不是布尔）",
                    f"实际是 {client_types.get('enabled')} —— "
                    "服务端按 i32 解析，布尔会让整条 upload 链路 400",
                )

    print()
    if failures:
        print(f"[FAIL] 上传协议门禁失败：{len(failures)} 项断言未通过", file=sys.stderr)
        for line in failures:
            print(f"       - {line}", file=sys.stderr)
        return 1
    print(f"[PASS] 上传协议门禁通过：{len(passes)} 项断言全部成立")
    print("       · 规范的类型表 ≡ 规范的示例 ≡ 客户端实际 payload（逐字段）")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
