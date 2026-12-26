#!/usr/bin/env bash
# =============================================================================
# Kotlin 覆盖率门禁（主计划 T1.2 · 「语句覆盖率 ≥90%」）。
#
# 为什么需要它
# ------------
# T1.2 的验收标准是「语句覆盖率 ≥90%」。此前本机**没有任何覆盖率工具**，
# 于是这条验收既**测不了**、也**守不住** —— 改代码把覆盖率拉低，没有任何东西会红。
# 「没有工具」本身就是一种「门禁不存在」：它不是「暂时没测」，是**测不了**。
#
# 本门禁做两件事：
#   1. **装上仪器**：给 `roTest` 挂 JaCoCo agent，产出覆盖率报告；
#   2. **守住下限**：低于棘轮 → 判红（防回退）；距目标还差多少 → **打印出来**。
#
# 阈值分两档，**别混**：
#   * 棘轮（threshold）= 0.95 —— 低于它判红；
#   * 目标（target）= 0.90 —— 主计划 T1.2 的验收线。
#
# 为什么当初分两档：目标没达成是一个**已知的未完成项**，
# 而一道**长期红着**的门禁会被无视 —— 那等于没有门禁。
# 棘轮保证「不会更差」，缺口在公开仓任务矩阵的 T1.2 行与闭源仓主计划里记账。
#
# ⚠️ **现在两档的关系变了**：实测 **97.13%** 已越过 0.90，
# 于是**棘轮（0.95）被抬到验收线之上** → 门禁从此**真的会守住 0.90**，
# 而不是「达标了仍然只打印缺口」。
# 目标那一档保留着，是为了将来有人把棘轮调回去时**仍然说得清**它在守什么。
#
# 环境变量
# --------
#   RO_JACOCO_AGENT       JaCoCo **agent** jar 的路径（必须）。
#                         没有它 → 本门禁 SKIP（这一环由 CI 的 kotlin coverage job 闭合）。
#   RO_JACOCO_CLI         JaCoCo **CLI** jar 的路径（生成报告用）。
#                         不给就复用 RO_JACOCO_AGENT —— 但发行版里 agent 与 CLI 是**两个
#                         独立的 jar**（`lib/jacocoagent.jar` / `lib/jacococli.jar`；
#                         `org.jacoco:jacoco` 只发布 `.pom` 与 `.zip`，没有合一的 jar），
#                         所以本机 / CI 都**两个都给**（见 ci.yml 的下载步骤）。
#   RO_COVERAGE_THRESHOLD 棘轮下限，默认 0.95。
#                         ⚠️ **为什么是 0.95**：实测已到 **97.13%**（2534/2609 行），
#                         超过 T1.2 的 0.90 验收线 → 棘轮设在**验收线之上**，
#                         门禁从此**真的会守住 0.90**，而不是「达标后仍只看缺口」。
#                         留 ~2.4 个百分点的余量，好让新增源码（分母变大）不至于立刻顶红。
#   RO_COVERAGE_TARGET    目标线，默认 0.90。
#   RO_PYTHON             指定 Python 3 解释器。
#
# 用法
# ----
#   scripts/check-kotlin-coverage.sh [仓库根目录]
#
# 退出码：0 = 通过（可能含 SKIP）；1 = 有断言失败。
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/common.sh
. "$SCRIPT_DIR/lib/common.sh"

ROOT="${1:-$RO_REPO_ROOT}"
KOTLIN_DIR="$ROOT/core/kotlin"
THRESHOLD="${RO_COVERAGE_THRESHOLD:-0.95}"
TARGET="${RO_COVERAGE_TARGET:-0.90}"
REPORT="$KOTLIN_DIR/build/jacoco/jacoco.xml"

# ---- 前置：Gradle / JDK / JaCoCo -------------------------------------------
if [ ! -d "$KOTLIN_DIR" ]; then
    ro_skip "Kotlin 覆盖率跳过：找不到 $KOTLIN_DIR"
    exit 0
fi

GRADLE=""
# ⚠️ **按平台挑转发脚本**：`gradlew.bat` 是 Windows 批处理，在 POSIX 上执行它只会得到
#    `Permission denied`（2026-12-26 本机 macOS 实测，退出码 126 → 门禁红）。
case "$(uname -s 2>/dev/null || echo unknown)" in
  MINGW* | MSYS* | CYGWIN* | Windows_NT* | windows*)
    if [ -f "$KOTLIN_DIR/gradlew.bat" ]; then GRADLE="$KOTLIN_DIR/gradlew.bat"; fi ;;
  *)
    if [ -f "$KOTLIN_DIR/gradlew" ]; then GRADLE="$KOTLIN_DIR/gradlew"; fi ;;
esac
if [ -z "$GRADLE" ]; then
    ro_skip "Kotlin 覆盖率跳过：找不到本平台可用的 gradlew"
    ro_note "这一环由 CI 的 **kotlin** job 闭合"
    exit 0
fi

# ⚠️ **不能只用 `command -v java`**：macOS 的 `/usr/bin/java` 是占位 stub —— 命令存在但没有
#    运行时（`java -version` 退出码非 0）→ 会被误判成「本机有 JDK」。
if [ -z "${JAVA_HOME:-}" ] && ! java -version >/dev/null 2>&1; then
    ro_skip "Kotlin 覆盖率跳过：本机没有可用的 JDK"
    ro_note "这一环由 CI 的 **kotlin** job 闭合"
    exit 0
fi

if [ -z "${RO_JACOCO_AGENT:-}" ] || [ ! -f "${RO_JACOCO_AGENT:-}" ]; then
    ro_skip "Kotlin 覆盖率跳过：没有 JaCoCo agent（环境变量 RO_JACOCO_AGENT 未设置或路径不存在）"
    ro_note "JaCoCo **不进仓**（二进制 + 自带许可证 + 公开仓要求离线可构建）"
    ro_note "这一环由 CI 的 **kotlin** job 闭合（CI 有 maven 网络）"
    exit 0
fi

export RO_JACOCO_AGENT
export RO_JACOCO_CLI="${RO_JACOCO_CLI:-$RO_JACOCO_AGENT}"

# ---- 跑一次带 agent 的测试并生成报告 ---------------------------------------
# ⚠️ **为什么显式传 `-Dro.jacoco.agent=` / `-Dro.jacoco.cli=`**：
#   Gradle **daemon 的环境变量是它启动时的快照**，复用 daemon 时**不会**刷新。
#   只靠 `RO_JACOCO_AGENT` 环境变量 → 一旦复用了「启动时没有这个变量」的 daemon，
#   就会读到空值（报「没有 JaCoCo」），甚至**静默用错一个 jar**。
#   `-D` 走的是**每次构建的参数**，不受 daemon 快照影响。
#   （环境变量仍然导出——给「新建 daemon」和直接手跑 `gradlew` 的场景兜底。）
printf '\n--- Kotlin 覆盖率（JaCoCo） ---\n'
set +e
(cd "$KOTLIN_DIR" && "$GRADLE" --console=plain --offline \
    "-Dro.jacoco.agent=$RO_JACOCO_AGENT" \
    "-Dro.jacoco.cli=$RO_JACOCO_CLI" \
    jacocoReport)
rc=$?
set -e
if [ "$rc" -ne 0 ]; then
    ro_fail "Kotlin 覆盖率任务失败（gradlew jacocoReport 退出码 ${rc}）"
    exit 1
fi

if [ ! -f "$REPORT" ]; then
    ro_fail "没有生成覆盖率报告：$REPORT 不存在"
    exit 1
fi

# ---- 判定 ------------------------------------------------------------------
PY="$(ro_pick_python)" || {
    ro_fail "找不到 Python 3 解释器；断言无法执行 = 门禁无法保证"
    exit 1
}

set +e
"$PY" "$ROOT/scripts/lib/kotlin_coverage.py" \
    --xml "$REPORT" --threshold "$THRESHOLD" --target "$TARGET"
rc=$?
set -e

if [ "$rc" -eq 2 ]; then
    ro_skip "没有覆盖率报告可比对（SKIP）"
    exit 0
fi
if [ "$rc" -ne 0 ]; then
    ro_fail "Kotlin 覆盖率门禁失败"
    exit 1
fi
ro_pass "Kotlin 覆盖率门禁通过（棘轮 ${THRESHOLD} · 目标 ${TARGET}）"
exit 0
