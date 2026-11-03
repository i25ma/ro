#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""`scripts/lib/summary.py`（门禁汇总表渲染器）的**变异自检**。

这道自检守的是一件事：**门禁变红时你还能不能看到失败清单**。

## 为什么需要它

`scripts/run-all.sh` 的汇总表里有一列「说明」，它直接摘自各门禁脚本的
输出行（`run_one` 抓 `[FAIL]` / `[SKIP]` 行）。那些行里可能混着 **GBK 字节** ——
Windows 控制台代码页下的中文错误信息（例如 Gradle 的失败摘要）。

汇总表渲染器此前按 **UTF-8 严格**解码 stdin：

    UnicodeDecodeError: 'utf-8' codec can't decode byte 0xb2

于是**汇总表整个崩掉** → 门禁明明红了，你看到的却是解码器的 traceback。
**报错离原因很远** —— 最坏的形态：**红的原因被另一个红盖住了**。

## 这道自检怎么证明自己有用

它不是「跑一下看看没崩」就算过：

1. **基线**：纯 UTF-8 输入 → 必须正常出表（回归）。
2. **GBK 输入** → 必须**不崩**，且那一行必须**正确解出**（不是乱码）。
3. **二进制垃圾** → 必须**不崩**（替换字符兜底）。
4. **变异**：把容错解码**改回**严格 UTF-8 → 第 2 条**必须失败**。
   → 这一条证明「自检真的会红」—— 没有它，上面三条只是「看着绿」。

用法
----
    python tools/selftest_summary.py

约束：仅使用 Python 3 标准库。
"""

from __future__ import annotations

import io
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SUMMARY = os.path.join("scripts", "lib", "summary.py")

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except AttributeError:  # pragma: no cover - Python < 3.7
    pass


def read_text(path: str) -> str:
    with io.open(path, "r", encoding="utf-8", newline="") as fh:
        return fh.read()


def write_text(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with io.open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write(text)


def run_summary(script: str, payload: bytes):
    """把 `payload` 喂给汇总表渲染器，返回 (rc, stdout+stderr)。"""
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    proc = subprocess.run(
        [sys.executable, "-X", "utf8", script],
        input=payload,
        env=env,
        capture_output=True,
        timeout=120,
    )
    out = (proc.stdout or b"") + (proc.stderr or b"")
    return proc.returncode, out.decode("utf-8", errors="replace")


# 用来测 GBK 的那一句中文（**故意不用别的向量**，
# 因为别的向量的编码会随 Python 版本变化，测试就不稳定了）。
GBK_TEXT = "构建失败：测试任务失败"
UTF8_TEXT = "构建成功"


def case_baseline(script: str) -> None:
    """纯 UTF-8 输入 → 必须正常出表。"""
    payload = ("脚本\t结果\ncheck-a.sh\t%s\n" % UTF8_TEXT).encode("utf-8")
    rc, out = run_summary(script, payload)
    if rc != 0:
        raise AssertionError("退出码 %d（期望 0）\n%s" % (rc, out[-400:]))
    if "脚本" not in out or "check-a.sh" not in out:
        raise AssertionError("输出里少了表头或数据行：\n%s" % out[-400:])


def case_gbk(script: str) -> None:
    """GBK 字节输入 → 必须**不崩**，且那一行必须正确解出。"""
    payload = ("脚本\t结果\ncheck-a.sh\t%s\n" % GBK_TEXT).encode("gbk")
    rc, out = run_summary(script, payload)
    if rc != 0:
        raise AssertionError(
            "退出码 %d（期望 0）—— GBK 字节必须被容错解码，"
            "不能崩（崩了门禁变红时你就看不到失败清单了）\n%s" % (rc, out[-400:]))
    if GBK_TEXT not in out:
        raise AssertionError("输出里没有正确解出的那一行：\n%s" % out[-400:])


def case_binary_garbage(script: str) -> None:
    """连 GBK 都不是的字节 → 必须**不崩**（替换字符兜底）。"""
    payload = b"a\tb\n\xff\xfe\x00\x80\t\x81\x82\n"
    rc, out = run_summary(script, payload)
    if rc != 0:
        raise AssertionError("退出码 %d（期望 0）—— 二进制垃圾也必须被兜住\n%s"
                             % (rc, out[-400:]))


def mutate_to_strict_utf8(tree: str) -> None:
    """把容错解码改回「严格 UTF-8」→ 上面那条 GBK 用例必须失败。

    ⚠️ 这一步是「**自检真的会红吗**」的证据：
    没有它，前三条只是「看着绿」而已。
    """
    path = os.path.join(tree, SUMMARY)
    text = read_text(path)
    old = ('    try:\n'
           '        return raw.decode("utf-8")\n'
           '    except UnicodeDecodeError:\n'
           '        pass\n')
    new = '    return raw.decode("utf-8")\n'
    if text.count(old) != 1:
        raise AssertionError("锚点在 summary.py 里命中 %d 次（期望 1）" % text.count(old))
    write_text(path, text.replace(old, new))


CASES = (
    {"id": "S1", "name": "纯 UTF-8 输入 → 必须正常出表",
     "run": case_baseline, "expect_rc": 0},
    {"id": "S2", "name": "GBK 字节输入 → 必须不崩且正确解出",
     "run": case_gbk, "expect_rc": 0},
    {"id": "S3", "name": "二进制垃圾 → 必须不崩",
     "run": case_binary_garbage, "expect_rc": 0},
)


def main() -> int:
    work = tempfile.mkdtemp(prefix="ro-summary-selftest-")
    print("临时树: %s" % work)
    try:
        tree = os.path.join(work, "tree")
        src = os.path.join(ROOT, SUMMARY)
        if not os.path.isfile(src):
            raise SystemExit("被测文件不存在：%s" % SUMMARY)
        dst = os.path.join(tree, SUMMARY)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy2(src, dst)
        script = dst

        passed = 0
        failed = 0

        # ---- 1) 正常输入：必须绿 -------------------------------------------
        for case in CASES:
            try:
                case["run"](script)
            except AssertionError as exc:
                failed += 1
                print("[FAIL] %s %s" % (case["id"], case["name"]))
                print("       · %s" % exc)
                continue
            passed += 1
            print("[PASS] %s %s" % (case["id"], case["name"]))

        # ---- 2) 变异：容错解码被改回严格 UTF-8 → GBK 用例**必须失败** ------
        # ⚠️ 变异树从**干净副本**开始（不复制上面可能已被改过的文件）。
        mutated = os.path.join(work, "mutated")
        m_dst = os.path.join(mutated, SUMMARY)
        os.makedirs(os.path.dirname(m_dst), exist_ok=True)
        shutil.copy2(src, m_dst)
        try:
            mutate_to_strict_utf8(mutated)
        except AssertionError as exc:
            failed += 1
            print("[FAIL] S4 变异注入失败：%s" % exc)
        else:
            try:
                case_gbk(m_dst)
            except AssertionError:
                passed += 1
                print("[PASS] S4 变异（容错解码改回严格 UTF-8）→ GBK 用例必须红：红得对")
            else:
                failed += 1
                print("[FAIL] S4 变异（容错解码改回严格 UTF-8）→ GBK 用例竟然还是绿的")
                print("       · 说明这条自检**证明不了任何事** —— 它只会一直绿")

        total = passed + failed
        print("")
        print("汇总器自检: %d/%d 全中" % (passed, total))
        if failed:
            print("结果: 失败 —— 有 %d 条用例没被抓住" % failed)
            return 1
        if total == 0:
            print("结果: 失败 —— 一条用例都没有（空集合必须判红）")
            return 1
        print("结果: 通过")
        return 0
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
