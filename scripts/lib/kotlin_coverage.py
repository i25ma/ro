#!/usr/bin/env python3
# =============================================================================
# Kotlin 覆盖率守卫 —— 主计划 T1.2 的「语句覆盖率 ≥90%」。
#
# 为什么需要它
# ------------
# T1.2 的验收标准是「语句覆盖率 ≥90%」，而此前本机**没有任何覆盖率工具**，
# 于是这条验收既**测不了**、也**守不住**：改代码把覆盖率拉低，没有任何东西会红。
# 「没有工具」本身就是一种「门禁不存在」——它不是「暂时没测」，是**测不了**。
#
# 口径（必须写死，否则每次测出来的数不可比）
# --------------------------------------------
# * **语句覆盖率** = JaCoCo 的 **LINE** 计数器：covered / (covered + missed)；
# * **分母** = `src/main/kotlin` 下**全部** main 源集（含 golden runner 与 MiniJson）；
#   **不按包挑选** —— 挑分母等于把「哪部分代码重要」变成人的口味，
#   数字会好看，但守不住任何东西；
# * **一次运行** = 一次 `roTest`（全部测试）+ 一次报告生成。
#
# 阈值分两档，**别混**：
# * `--threshold`：**棘轮**（下限）—— 低于它 → **判红**（防回退）；
# * `--target`：**目标**（主计划 T1.2 的验收线）—— 低于它 → **只打印缺口，不判红**。
#
# 为什么目标不判红：目标没达成是一个**已知的未完成项**（要补测试才达成），
# 而一道**长期红着**的门禁会被无视 —— 那等于没有门禁。
# 棘轮保证「不会更差」，缺口由计划文档与复盘记账（不许悄悄烂在那里）。
#
# ⚠️ **现状**：实测 **97.36%** 已越过 0.90，棘轮被抬到 **0.95**（验收线之上）
# → 门禁从此**真的会守住 0.90**。目标那一档保留着，
# 是为了将来有人把棘轮调回去时**仍然说得清**它在守什么。
#
# 退出码：0 = 通过；1 = 低于棘轮；2 = 报告不存在（SKIP）。
# =============================================================================
from __future__ import annotations

import argparse
import os
import sys
import xml.etree.ElementTree as ET

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):  # pragma: no cover
        pass


def parse_package_lines(root: ET.Element) -> list[tuple[str, int, int]]:
    """每个 package 的 (名字, covered 行数, missed 行数)。"""
    out: list[tuple[str, int, int]] = []
    for pkg in root.findall("package"):
        name = pkg.get("name") or "?"
        covered = 0
        missed = 0
        for counter in pkg.findall("counter"):
            if counter.get("type") != "LINE":
                continue
            covered = int(counter.get("covered") or 0)
            missed = int(counter.get("missed") or 0)
            break
        out.append((name, covered, missed))
    return out


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="Kotlin 覆盖率守卫（T1.2）")
    ap.add_argument("--xml", required=True, help="JaCoCo XML 报告路径")
    ap.add_argument("--threshold", type=float, default=0.95, help="棘轮下限（低于它判红）")
    ap.add_argument("--target", type=float, default=0.90, help="目标线（低于它只打印缺口）")
    args = ap.parse_args(argv)

    if not os.path.isfile(args.xml):
        print("[SKIP] 没有覆盖率报告：%s 不存在" % args.xml)
        print("       没有报告 = 没有测过；这一环由 CI 的 kotlin coverage job 闭合")
        return 2

    try:
        root = ET.parse(args.xml).getroot()
    except ET.ParseError as exc:
        print("[FAIL] 覆盖率报告解析失败：%s（%s）" % (args.xml, exc), file=sys.stderr)
        return 1

    if root.tag != "report":
        print("[FAIL] 覆盖率报告根节点不是 <report>：%s" % root.tag, file=sys.stderr)
        return 1

    packages = parse_package_lines(root)
    total_covered = sum(c for _, c, _ in packages)
    total_missed = sum(m for _, _, m in packages)
    total = total_covered + total_missed
    if total == 0:
        print("[FAIL] 覆盖率为空：报告里一行代码都没有", file=sys.stderr)
        return 1

    ratio = total_covered / total
    pct = ratio * 100.0

    print("语句覆盖率（JaCoCo LINE）：%.2f%%（covered %d / missed %d，共 %d 行）"
          % (pct, total_covered, total_missed, total))
    print("")
    print("按包（覆盖率低的在前）：")
    for name, covered, missed in sorted(packages, key=lambda p: (p[1] / (p[1] + p[2]) if (p[1] + p[2]) else 1.0)):
        pkg_total = covered + missed
        pkg_pct = (covered / pkg_total * 100.0) if pkg_total else 100.0
        print("  %-34s %6.2f%%  (covered %4d / missed %4d)" % (name, pkg_pct, covered, missed))

    print("")
    if ratio < args.threshold:
        print("[FAIL] 覆盖率 %.2f%% 低于棘轮 %.2f%% —— 相对上次是**回退**" % (pct, args.threshold * 100))
        return 1

    if ratio < args.target:
        gap_lines = int(round(args.target * total)) - total_covered
        print("[PASS] 覆盖率 %.2f%% ≥ 棘轮 %.2f%%（没有回退）" % (pct, args.threshold * 100))
        print("[NOTE] 距目标 %.2f%%（T1.2 的验收线）还差 %.2f 个百分点，约 %d 行未被覆盖"
              % (args.target * 100, args.target * 100 - pct, max(0, gap_lines)))
        print("       这一项**尚未达成**：门禁只防回退，达标要靠补测试（见公开仓任务矩阵 T1.2 行）")
        return 0

    print("[PASS] 覆盖率 %.2f%% ≥ 目标 %.2f%%（T1.2 达成）" % (pct, args.target * 100))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
