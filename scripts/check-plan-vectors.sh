#!/usr/bin/env bash
# =============================================================================
# check-plan-vectors.sh —— `plan.bin` 解码向量：各端 ↔ 冻结契约（+ 端际互比）
#
# ## 它闭合什么
# -----------------
# `golden/plan/vectors.json` 是 `plan.bin` 的**唯一**字节契约（加载成功 + 整份拒绝，
# 分支全覆盖；**条数与分支数见该目录 README 的真源块** —— 这里不复述数字）。
# 这道脚本让**每一端**用**自己的**解码器把这份契约逐条复现一遍，
# 再由 `tools/check_cocos_binding.py` 的 vectors 轮与冻结 `expect` 逐字段对账；
# **跑得了多端时，还让各端之间再互相对账**。
#
# ## 为什么要有它（而不是只靠 `check-cocos-binding.sh`）
# -------------------------------------------------------
# `check-cocos-binding.sh` 是 **`@ro/cocos` 绑定包**的门禁，它在 CI 的
# **typescript core** 作业里跑 —— 那个作业**既没有 JDK、也没有 Swift 工具链**
# → Kotlin 端与 Swift 端的那两半在 CI 里**永远是 SKIP**。
# → 「本机跑过了」在 CI 上并不成立，而**接线断了没人会注意到**。
# → 所以每一端要在**它自己的 CI 作业**里跑一次自己的 runner：
#     · `kotlin core` 作业（有 JDK 17）→ `--only kotlin`
#     · `swift core` 作业（macOS，自带 Swift）→ `--only swift`
#
# ⚠️ **CI 里不许写死某一端的具体调用方式**（契约 §1）：
#   「怎么跑这一端」写在 `scripts/lib/plan_runner.sh` 里（**唯一实现**），
#   CI 只写 `bash scripts/check-plan-vectors.sh --only <端>`。
#
# ## `--only all`（默认）为什么值得单独存在
# -----------------------------------------
# CI 的三个作业里**没有任何一个同时有两端以上**（kotlin 作业只有 Kotlin、
# swift 作业只有 Swift、typescript 作业只有 TS）→ **端际互比在 CI 上做不了**。
# 而「两端一致地错」正是本仓反复踩的形状（各端各写各的解码器、各自测试全绿，
# 却解出不同的计划）→ 只比「报告 vs 期望」抓不到它。
# → 本机三端都在时（`--only all`）就**互比一次**：
#   检查器会让每份报告各自与 `expect` 对账，**并且**让各份之间再逐条互比。
#
# ⚠️ **互比不是「期望值」的替代**：
#   各端**各自**与冻结 `expect` 对账是**第一道**（且是 CI 上唯一的那道）；
#   端际互比是**第二道**，抓的是「各端都过了 expect 那一道、却彼此不一致」。
#
# 用法
# ----
#   scripts/check-plan-vectors.sh [--only all|kotlin|swift|ts] [仓库根目录]
#
#   不给 `--only` = `all`：跑本机跑得了的**每一端**，并做端际互比。
#
# 环境变量：
#   RO_PYTHON=...   指定 Python 3 解释器
#   RO_NODE=...     指定 node 可执行文件（ts 端用）
#   RO_SWIFT=...    指定 swift 可执行文件（swift 端用）
#   JAVA_HOME=...   指定 JDK 17（kotlin 端用；不给就在 PATH 与常见位置里找）
#   RO_PLAN_VECTORS_REQUIRED=1
#                   **显式指定某一端**时，缺工具链算**失败**而不是跳过
#                   （CI 用 —— runner 没装 JDK/Swift 不是环境限制，是 runner 的问题）
#
# 失败方式
# --------
#   端上解码器与冻结契约对不上 / runner 没跑起来 / 报告条数不对 → [FAIL] + 非 0 退出码。
#   本机没有该端的工具链 → [SKIP]（**环境限制**，点名说明由哪个 CI 作业闭合）。
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/common.sh
. "$SCRIPT_DIR/lib/common.sh"
# ⚠️ 「怎么把某一端的 plan runner 跑起来」在 `lib/plan_runner.sh` 里（**唯一实现**）——
#    两处各写一份 → 迟早漂 → 而漂了以后**没人会发现**（两边都还在跑、都还绿）。
# shellcheck source=lib/plan_runner.sh
. "$SCRIPT_DIR/lib/plan_runner.sh"

ONLY="all"
ROOT=""
while [ $# -gt 0 ]; do
  case "$1" in
    --only)
      ONLY="${2:-}"
      shift 2
      ;;
    --only=*)
      ONLY="${1#--only=}"
      shift
      ;;
    -h | --help)
      sed -n '2,60p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
      exit 0
      ;;
    *)
      ROOT="$1"
      shift
      ;;
  esac
done

[ -n "$ROOT" ] || ROOT="$RO_REPO_ROOT"

case "$ONLY" in
  all | kotlin | swift | ts) ;;
  *)
    ro_fail "--only 只能是 all / kotlin / swift / ts，收到：${ONLY}"
    exit 2
    ;;
esac

VECTORS="$ROOT/golden/plan/vectors.json"
CHECKER="$ROOT/tools/check_cocos_binding.py"

if [ ! -d "$ROOT" ]; then
  ro_fail "仓库根目录不存在：$ROOT"
  exit 1
fi
if [ ! -f "$VECTORS" ]; then
  ro_fail "找不到 plan 冻结向量文件：$VECTORS"
  exit 1
fi
if [ ! -f "$CHECKER" ]; then
  ro_fail "找不到门禁检查器：tools/check_cocos_binding.py"
  exit 1
fi

PY="$(ro_need_python)"

TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT

VECTORS_ARG="$(to_native_path "$VECTORS")"
REQUIRED="${RO_PLAN_VECTORS_REQUIRED:-0}"

# ---- 工具链定位 -----------------------------------------------------------
NODE=""
NODE_SKIP=""
PLAN_RUNNER_JAVA_SKIP_REASON=""
PLAN_RUNNER_SWIFT=""
PLAN_RUNNER_SWIFT_SKIP_REASON=""

find_node() {
  if [ -n "${RO_NODE:-}" ] && [ -x "$RO_NODE" ]; then
    NODE="$RO_NODE"
    return 0
  fi
  if command -v node >/dev/null 2>&1; then
    NODE="$(command -v node)"
    return 0
  fi
  # Windows 上 nvm4w 的默认安装位置（**不在 PATH 里**是常态）。
  for candidate in "/c/nvm4w/nodejs/node.exe" "/c/Program Files/nodejs/node.exe"; do
    if [ -x "$candidate" ]; then
      NODE="$candidate"
      return 0
    fi
  done
  NODE_SKIP="本机没有 Node"
  return 1
}

# ---- 跑某一端 -------------------------------------------------------------
# 返回：0 = 这一端跑完了；1 = 这一端**跑不了**（工具链缺失）。
# ⚠️ **「跑不了」与「跑出来对不上」必须分得开** ——
#    前者是环境限制（SKIP），后者是缺陷（FAIL）。
run_end() {
  local end="$1"
  local report="$TMP_DIR/plan-report-$end.jsonl"
  local report_arg so se rc
  report_arg="$(to_native_path "$report")"
  so="$TMP_DIR/$end-runner.stdout"
  se="$TMP_DIR/$end-runner.stderr"

  ro_info "跑 ${end} 端的 plan runner（读真实冻结向量） ..."

  set +e
  case "$end" in
    kotlin)
      plan_runner_run_kotlin "$ROOT" "$VECTORS_ARG" "$report_arg" "$so" "$se"
      ;;
    swift)
      plan_runner_run_swift "$ROOT" "$VECTORS_ARG" "$report_arg" "$so" "$se"
      ;;
    ts)
      plan_runner_run_ts "$ROOT" "$VECTORS_ARG" "$report_arg" "$so" "$se" "$NODE"
      ;;
  esac
  rc=$?
  set -e

  if [ "$rc" -ne 0 ]; then
    ro_fail "${end} 端 plan runner 执行失败（退出码 ${rc}）"
    sed -n '1,20p' "$se"
    exit 1
  fi
  if ! plan_runner_assert_clean_run "$report" "$so" "${end} 端 plan runner"; then
    exit 1
  fi
  ro_pass "${end} 端 plan runner 跑通（产出 $(wc -l <"$report" | tr -d ' ') 行）"
  REPORT_ARGS+=(--report "$report_arg")
  return 0
}

# ---- 端际互比用的报告集合 -------------------------------------------------
REPORT_ARGS=()

# ---- 逐端跑 ---------------------------------------------------------------
#
# ⚠️ **显式 `--only <端>` 时，缺工具链算「失败」**（CI 用）：
#   那个作业本来就该有那个工具链 → 没有是 runner 的问题，不是环境限制。
#   → 不许 SKIP（SKIP = 静默放过，而「没跑过」和「跑过了」长得一模一样）。
skip_end() {
  local end="$1" reason="$2"
  if [ "$ONLY" != "all" ] && [ "$REQUIRED" = "1" ]; then
    ro_fail "${end} 端 plan runner：${reason} —— 这一层**必须**在 CI 里跑"
    exit 1
  fi
  ro_skip "${end} 端 plan runner 跳过：${reason}"
  ro_note "这一环由 CI 的 **${end} core** 作业闭合（check-plan-vectors.sh --only ${end}）"
  return 0
}

RAN_ENDS=""
case "$ONLY" in
  all)
    if find_node; then
      run_end "ts"
      RAN_ENDS="${RAN_ENDS}ts "
    else
      skip_end "ts" "$NODE_SKIP"
    fi
    if plan_runner_setup_java; then
      run_end "kotlin"
      RAN_ENDS="${RAN_ENDS}kotlin "
    else
      skip_end "kotlin" "$PLAN_RUNNER_JAVA_SKIP_REASON"
    fi
    if plan_runner_find_swift; then
      run_end "swift"
      RAN_ENDS="${RAN_ENDS}swift "
    else
      skip_end "swift" "$PLAN_RUNNER_SWIFT_SKIP_REASON"
    fi
    ;;
  kotlin)
    if plan_runner_setup_java; then
      run_end "kotlin"
      RAN_ENDS="kotlin "
    else
      skip_end "kotlin" "$PLAN_RUNNER_JAVA_SKIP_REASON"
      if [ "$REQUIRED" = "1" ]; then
        exit 1
      fi
      exit 0
    fi
    ;;
  swift)
    if plan_runner_find_swift; then
      run_end "swift"
      RAN_ENDS="swift "
    else
      skip_end "swift" "$PLAN_RUNNER_SWIFT_SKIP_REASON"
      if [ "$REQUIRED" = "1" ]; then
        exit 1
      fi
      exit 0
    fi
    ;;
  ts)
    if find_node; then
      run_end "ts"
      RAN_ENDS="ts "
    else
      skip_end "ts" "$NODE_SKIP"
      if [ "$REQUIRED" = "1" ]; then
        exit 1
      fi
      exit 0
    fi
    ;;
esac

# ---- 与冻结契约对账（+ 端际互比）------------------------------------------
# ⚠️ **比较逻辑只有一份，且独立于端上实现**（契约 §5）：
#   报告由端上实现产出，判定由 `tools/check_cocos_binding.py` 做。
# ⚠️ **一份报告都没有 = 判红**（不是 SKIP）：那说明「什么都没跑」，
#   而「什么都没跑」在结果上长得跟「全部通过」一模一样。
if [ "${#REPORT_ARGS[@]}" -eq 0 ]; then
  ro_fail "一份 runner 报告都没有 —— 什么都没跑（空集合必须判红）"
  exit 1
fi

set +e
"$PY" -X utf8 "$CHECKER" vectors \
  --root "$(to_native_path "$ROOT")" \
  "${REPORT_ARGS[@]}"
VECTORS_RC=$?
set -e
if [ "$VECTORS_RC" -ne 0 ]; then
  ro_fail "解码向量与冻结契约对不上（或契约本身坏了）"
  exit 1
fi

ro_pass "各端逐条复现冻结向量并互相对账一致（本轮跑了：${RAN_ENDS}）"
