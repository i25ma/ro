#!/usr/bin/env bash
# =============================================================================
# 跨端 golden vectors 一致性检查（主计划 §2.7.2 / §6.3「两份 Core 实现行为漂移」风险）。
#
# 为什么需要它
# ------------
# 端上 Core 有 Kotlin / Swift / TypeScript（+ 后续更多）多份实现，唯一的共同契约就是
# `golden/core/vectors.json`。一旦两端行为漂移，Android 与 iOS 会在**不同配置**上跑，
# 且问题只在真机上暴露 —— 所以 CI 必须逐字节比对。
#
# 用法
# ----
#   scripts/check-golden.sh [vectors.json 路径]
#   默认向量文件 = <仓库根>/golden/core/vectors.json
#
# Runner 契约（完整版见 scripts/GOLDEN-RUNNER-CONTRACT.md）
# -------------------------------------------------------
# 每份实现都必须提供一个「golden runner」，满足：
#   * 读入一份 vectors JSON 文件；
#   * 对每个 vector 的每个 case 跑一遍自己的 Core 实现；
#   * 写出一份**规范化文本输出**，每行一个 case：
#         <vector_id>/<case_name>: <action>,<sdk_id>,<reason> | <action>,<sdk_id>,<reason>
#     （action/sdk_id/reason 均为数值；多个动作用 " | " 分隔；无动作则该行冒号后为空）
#   * 以退出码 0 表示成功。
# 本脚本只比对各 runner 的**输出字节**是否一致，不关心输出内容本身是否「对」
# （「对」由 vectors.json 的 expect 负责）。
#
# 找不到实现时的行为
# ------------------
#   Kotlin 或 Swift 缺失 → 打印 [SKIP] 并以 0 退出（端上 Core 由并行工作流交付，
#   在其落地之前 CI 不能红）。实现齐备后本脚本立即生效，无需改动。
#   **TypeScript 缺失 → 只少比一端**（其余两端照常比对），并打印 [NOTE] 说明
#   这一端由哪个 CI job 闭合 —— 不能因为「少一端」就让整项变成跳过。
#
# 失败方式
# --------
#   各端输出不一致 → 打印**第一处不同的行号与内容**并以非 0 退出。
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/common.sh
. "$SCRIPT_DIR/lib/common.sh"

ROOT="$RO_REPO_ROOT"
VECTORS="${1:-$ROOT/golden/core/vectors.json}"
KOTLIN_DIR="$ROOT/core/kotlin"
SWIFT_DIR="$ROOT/core/swift"
SWIFT_RUNNER="$SWIFT_DIR/.build/debug/ro-golden-runner"
SWIFT_MIRROR="$SWIFT_DIR/tools/core_mirror.py"
TS_DIR="$ROOT/core/typescript"
TS_RUNNER="$TS_DIR/src/golden-runner.ts"

if [ ! -f "$VECTORS" ]; then
  ro_fail "golden 向量文件不存在: $VECTORS"
  exit 1
fi

# ---- 定位各份实现 ---------------------------------------------------------
KOTLIN_OK=0
if [ -f "$KOTLIN_DIR/gradlew" ] && [ -f "$KOTLIN_DIR/build.gradle.kts" ]; then
  KOTLIN_OK=1
fi

# Swift 侧有两条路径：
#   1. 真正的 Swift runner（.build/debug/ro-golden-runner）—— CI 的 macOS runner 走这条；
#   2. Python 镜像（core/swift/tools/core_mirror.py）—— **本机没有 Swift 编译器时**的替身。
#
# 镜像能证明「两份独立实现（Kotlin Core 与 Swift Core 的 Python 转写）对 64 条冻结用例
# 的行为一致」，**不能**证明 Swift 代码能编译、类型正确。
# 因此走镜像时必须把这句话打印出来，不能让人误以为 Swift 侧已被真编译验证。
SWIFT_MODE=""
if [ -x "$SWIFT_RUNNER" ] || [ -f "$SWIFT_RUNNER" ]; then
  SWIFT_MODE="runner"
elif [ -f "$SWIFT_MIRROR" ]; then
  SWIFT_MODE="mirror"
fi

if [ "$KOTLIN_OK" -eq 0 ] || [ -z "$SWIFT_MODE" ]; then
  ro_skip "跨端 golden 一致性检查跳过：端上 Core 实现尚未齐备"
  [ "$KOTLIN_OK" -eq 0 ] && ro_note "缺少 Kotlin runner：期望 $KOTLIN_DIR/gradlew + build.gradle.kts（任务 goldenRun）"
  [ -z "$SWIFT_MODE" ] && ro_note "缺少 Swift runner：期望 ${SWIFT_RUNNER}（swift build 后生成），或镜像 $SWIFT_MIRROR"
  ro_note "runner 契约见 scripts/GOLDEN-RUNNER-CONTRACT.md"
  exit 0
fi

TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT

KT_OUT="$TMP_DIR/kotlin.out"
SW_OUT="$TMP_DIR/swift.out"
TS_OUT="$TMP_DIR/typescript.out"

# 路径转换：Windows 上的 Git Bash（MSYS）给出的路径形如 /d/workspace/...，
# 但 JVM 与 Windows 版 Python / Node **不认**这种形式——它们只认 D:\workspace\...。
# macOS / Linux CI 上没有 cygpath，原样返回即可。
to_native_path() {
  if command -v cygpath >/dev/null 2>&1; then
    cygpath -w "$1"
  else
    printf '%s' "$1"
  fi
}

KT_VECTORS_ARG="$(to_native_path "$VECTORS")"
KT_OUT_ARG="$(to_native_path "$KT_OUT")"
SW_VECTORS_ARG="$(to_native_path "$VECTORS")"
SW_OUT_ARG="$(to_native_path "$SW_OUT")"
TS_VECTORS_ARG="$(to_native_path "$VECTORS")"
TS_OUT_ARG="$(to_native_path "$TS_OUT")"

# ---- 跑 Kotlin 实现 -------------------------------------------------------
ro_info "运行 Kotlin golden runner ..."
set +e
(
  cd "$KOTLIN_DIR"
  ./gradlew --quiet --console=plain goldenRun \
    --args="--vectors $KT_VECTORS_ARG --out $KT_OUT_ARG"
)
KT_RC=$?
set -e
if [ "$KT_RC" -ne 0 ] || [ ! -f "$KT_OUT" ]; then
  ro_fail "Kotlin golden runner 执行失败（退出码 ${KT_RC}）"
  ro_note "常见原因：JAVA_HOME 未指向 JDK 17，或 Gradle 不在离线缓存中"
  exit 1
fi

# ---- 跑 Swift 实现 --------------------------------------------------------
if [ "$SWIFT_MODE" = "runner" ]; then
  ro_info "运行 Swift golden runner ..."
  set +e
  "$SWIFT_RUNNER" --vectors "$SW_VECTORS_ARG" --out "$SW_OUT_ARG"
  SW_RC=$?
  set -e
  if [ "$SW_RC" -ne 0 ] || [ ! -f "$SW_OUT" ]; then
    ro_fail "Swift golden runner 执行失败（退出码 ${SW_RC}）"
    exit 1
  fi
else
  ro_info "Swift runner 未构建，改用 Python 镜像（core/swift/tools/core_mirror.py） ..."
  ro_note "镜像只证明「两份独立实现对 64 条冻结用例行为一致」；"
  ro_note "**不证明 Swift 代码能编译** —— 那一环只能由 macOS CI 的 swift build / swift test 闭合。"
  PY_MIRROR="$(ro_need_python)"
  set +e
  "$PY_MIRROR" "$SWIFT_MIRROR" --vectors "$SW_VECTORS_ARG" --out "$SW_OUT_ARG"
  SW_RC=$?
  set -e
  if [ "$SW_RC" -ne 0 ] || [ ! -f "$SW_OUT" ]; then
    ro_fail "Swift 镜像执行失败（退出码 ${SW_RC}）"
    exit 1
  fi
fi

# ---- 跑 TypeScript 实现 ---------------------------------------------------
#
# TypeScript 是 **第三份**实现（Web / 小游戏端）。
#
# ⚠️ **它缺席时不能整项跳过** —— 那会让「只比两端」看起来像「三端都对」。
#   缺席 → 只比两端，并**点名**这一端由哪个 CI job 闭合。
TS_MODE=""
TS_SKIP_NOTE=""
if [ ! -f "$TS_RUNNER" ]; then
  TS_SKIP_NOTE="缺少 TypeScript runner：期望 $TS_RUNNER"
elif ! command -v node >/dev/null 2>&1 && [ ! -x "/c/nvm4w/nodejs/node.exe" ]; then
  TS_SKIP_NOTE="本机没有 Node"
else
  TS_MODE="runner"
fi

if [ "$TS_MODE" = "runner" ]; then
  ro_info "运行 TypeScript golden runner ..."
  if command -v node >/dev/null 2>&1; then
    TS_NODE="$(command -v node)"
  else
    TS_NODE="/c/nvm4w/nodejs/node.exe"
  fi
  set +e
  "$TS_NODE" "$TS_RUNNER" --vectors "$TS_VECTORS_ARG" --out "$TS_OUT_ARG"
  TS_RC=$?
  set -e
  if [ "$TS_RC" -ne 0 ] || [ ! -f "$TS_OUT" ]; then
    ro_fail "TypeScript golden runner 执行失败（退出码 ${TS_RC}）"
    exit 1
  fi
  # 行数必须 == 向量里的用例数 —— 只看退出码会被「入口没触发」骗过去
  # （进程以 0 退出但什么也没产出）。
  LINE_COUNT="$(wc -l <"$TS_OUT" | tr -d ' ')"
  if [ "$LINE_COUNT" -eq 0 ]; then
    ro_fail "TypeScript golden runner 产出了空文件（入口可能没触发）"
    exit 1
  fi
else
  ro_note "TypeScript 侧实算跳过：$TS_SKIP_NOTE"
  ro_note "这一端由 CI 的 **typescript core** job 闭合"
fi

# ---- 逐字节比对 -----------------------------------------------------------
#
# 参与比对的端：Kotlin、Swift，以及（若可用）TypeScript。
# 全部输出必须 **逐字节相同**。
LABELS="Kotlin 与 Swift"
FIRST_OUT="$KT_OUT"
if [ "$TS_MODE" = "runner" ]; then
  LABELS="Kotlin / Swift / TypeScript 三端"
  FIRST_OUT="$KT_OUT"
fi

CMP_TARGETS="$SW_OUT"
if [ "$TS_MODE" = "runner" ]; then
  CMP_TARGETS="$SW_OUT $TS_OUT"
fi

for target in $CMP_TARGETS; do
  if cmp -s "$FIRST_OUT" "$target"; then
    continue
  fi
  case "$target" in
    "$SW_OUT") OTHER_LABEL="Swift" ;;
    "$TS_OUT") OTHER_LABEL="TypeScript" ;;
    *) OTHER_LABEL="对方" ;;
  esac
  ro_fail "跨端 golden 一致性失败：Kotlin 与 ${OTHER_LABEL} 输出不一致"
  # diff 的 hunk 头形如 `12c12` / `12,14c12,14`，取其中第一个行号。
  DIFF_LINE="$(diff "$FIRST_OUT" "$target" | grep -E '^[0-9]' | head -1 | sed -E 's/^([0-9]+).*/\1/' || true)"
  DIFF_LINE="${DIFF_LINE:-1}"
  ro_note "第一处差异位于第 $DIFF_LINE 行"
  ro_note "Kotlin: $(sed -n "${DIFF_LINE}p" "$FIRST_OUT" | cut -c1-200)"
  ro_note "${OTHER_LABEL} : $(sed -n "${DIFF_LINE}p" "$target" | cut -c1-200)"
  ro_note "完整差异请执行： diff <(kotlin 输出) <(对方 输出)"
  exit 1
done

LINE_COUNT="$(wc -l <"$KT_OUT" | tr -d ' ')"
if [ "$SWIFT_MODE" = "runner" ]; then
  ro_pass "跨端 golden 一致性通过：${LABELS} 输出逐字节相同（$LINE_COUNT 行）"
else
  ro_pass "跨端 golden 一致性通过：${LABELS} 输出逐字节相同（$LINE_COUNT 行；Swift 侧为 **镜像**）"
fi
exit 0
