#!/usr/bin/env bash
# =============================================================================
# `event_id` 跨端一致性检查（规范 ↔ 冻结向量 ↔ Kotlin ↔ Swift）。
#
# 为什么需要它
# ------------
# 遥测规范 v1.1 只写了 `event_id = hash(session_id ∥ sdk_id ∥ event_type ∥ seq)`：
# **输入顺序**定了，**字节编码**没定。结果三份实现各写各的 ——
#
#   * Android（Kotlin）：`0x00` 分隔符 + SHA-256 前 16 字节 → 32 hex
#   * iOS（Swift）：长度前缀 + FNV-1a 64          → 16 hex
#   * 服务端兜底：长度前缀，顺序还不同               → 64 hex
#
# 三份实现**各自自洽**、各自测试全绿，**却从不产生相同的 `event_id`**。
# 之所以没人发现：三份实现的测试**都只断言「确定性」和「互异性」**，
# 从来没有一条断言「两端对同一组输入给出同一个值」。
# 各自自洽的测试，证不了跨端一致。
#
# v1.2 把编码写进规范 §5.1，并用**冻结向量**把三端钉在同一组值上。
# 本脚本检查的正是那条链的每一环：
#
#   ① spec     规范 §5.1 的参数表 + 字节布局 ↔ 冻结向量   （`scripts/lib/event_id.py`）
#   ② kotlin   冻结向量 ↔ Kotlin 实算                       （Kotlin eventIdRun runner）
#   ③ swift    冻结向量 ↔ Swift 实算                        （swift test）
#
# 服务端那一侧（闭源仓）由私有仓的 `event_id_test.rs` 对**同一份公开向量**校验，
# 于是形成完整链条：**规范 ↔ 向量 ↔ Kotlin ↔ 规范 ↔ Swift ↔ 规范 ↔ 服务端**。
#
# 用法
# ----
#   scripts/check-event-id.sh [--only spec|kotlin|swift] [仓库根目录]
#   默认仓库根 = 本脚本所在目录的上一级；默认 --only = 全部可执行的阶段。
#
#   CI 按阶段拆开跑：
#     ① spec    → 开源边界断言 job（三平台，只依赖 Python）
#     ② kotlin  → kotlin core job（有 JDK）
#     ③ swift   → swift core job（有 Swift 工具链）
#
# 环境变量：
#   RO_PYTHON=...   指定 Python 3 解释器
#
# 失败方式
# --------
#   任一环节不一致 → 打印 [FAIL] 并以非 0 退出码结束。
#   缺工具链（无 JDK / 无 Swift）→ 该阶段 [SKIP]，并说明「这一环由哪个 CI job 闭合」。
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/common.sh
. "$SCRIPT_DIR/lib/common.sh"

ONLY="all"
ROOT="$RO_REPO_ROOT"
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

case "$ONLY" in
  all | spec | kotlin | swift) ;;
  *)
    ro_fail "--only 只能是 spec / kotlin / swift / all，收到：$ONLY"
    exit 2
    ;;
esac

CHECKER="$SCRIPT_DIR/lib/event_id.py"
VECTORS="$ROOT/golden/telemetry/event_id_vectors.txt"
KOTLIN_DIR="$ROOT/core/kotlin"
SWIFT_DIR="$ROOT/core/swift"

if [ ! -f "$CHECKER" ]; then
  ro_fail "检查脚本不存在：$CHECKER"
  exit 1
fi
if [ ! -f "$VECTORS" ]; then
  ro_fail "冻结向量文件不存在：$VECTORS"
  exit 1
fi

PY="$(ro_need_python)"

# 临时目录（Kotlin 阶段的两个输出文件）。
TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT

# 各阶段的状态记录（ok / skip / fail）—— 供末尾汇总判断「跑了几段」。
PHASE_STATE="$TMP_DIR/phases.txt"
: >"$PHASE_STATE"

# 路径转换：Windows 上的 Git Bash（MSYS）给出的路径形如 /d/workspace/...，
# 但 JVM 与 Windows 版 Python **不认**这种形式——它们只认 D:\workspace\...。
# macOS / Linux CI 上没有 cygpath，原样返回即可。
to_native_path() {
  if command -v cygpath >/dev/null 2>&1; then
    cygpath -w "$1"
  else
    printf '%s' "$1"
  fi
}

# 本机有没有可用的 JDK（Kotlin 实算需要）。
have_java() {
  if [ -n "${JAVA_HOME:-}" ] && [ -x "$JAVA_HOME/bin/java" ]; then
    return 0
  fi
  command -v java >/dev/null 2>&1
}

run_phase_spec() {
  printf '\n--- 规范 §5.1 ↔ 冻结向量 ---\n'
  set +e
  "$PY" "$CHECKER" verify --root "$ROOT" --vectors "$VECTORS"
  local rc=$?
  set -e
  if [ "$rc" -ne 0 ]; then
    echo "SPEC_PHASE=fail" >>"$PHASE_STATE"
    ro_fail "规范 §5.1 与冻结向量不一致"
    return 1
  fi
  echo "SPEC_PHASE=ok" >>"$PHASE_STATE"
  ro_pass "规范 §5.1 与冻结向量一致"
}

run_phase_kotlin() {
  if [ ! -f "$KOTLIN_DIR/gradlew" ] || [ ! -f "$KOTLIN_DIR/build.gradle.kts" ]; then
    echo "KOTLIN_PHASE=skip" >>"$PHASE_STATE"
    ro_note "Kotlin 侧实算跳过：找不到 $KOTLIN_DIR/gradlew"
    ro_note "Kotlin 端由 CI 的 :ro-core:test 断言同一份向量"
    return 0
  fi
  if ! have_java; then
    echo "KOTLIN_PHASE=skip" >>"$PHASE_STATE"
    ro_note "Kotlin 侧实算跳过：本机没有可用的 JDK"
    ro_note "这一环由 CI 的 **kotlin core** job 闭合"
    return 0
  fi

  local kt_out="$TMP_DIR/kotlin.out"
  local expected_out="$TMP_DIR/expected.out"

  ro_info "运行 Kotlin event_id runner ..."
  set +e
  (
    cd "$KOTLIN_DIR"
    ./gradlew --quiet --console=plain eventIdRun \
      --args="--vectors $(to_native_path "$VECTORS") --out $(to_native_path "$kt_out")"
  )
  local kt_rc=$?
  set -e
  if [ "$kt_rc" -ne 0 ] || [ ! -f "$kt_out" ]; then
    echo "KOTLIN_PHASE=fail" >>"$PHASE_STATE"
    ro_fail "Kotlin event_id runner 执行失败（退出码 ${kt_rc}）"
    ro_note "常见原因：JAVA_HOME 未指向 JDK 17，或 Gradle 不在离线缓存中"
    return 1
  fi

  # 从向量文件里取出「id | expected」两列，作为比对基准。
  # ⚠️ 用 `-F'[|]'` 而不是 `-F'|'`：awk 的 FS 是**正则**，
  #    单独一个 `|` 是「空交替」，会匹配任何位置。
  awk -F'[|]' '
    /^[[:space:]]*#/ { next }
    /^[[:space:]]*$/ { next }
    NF != 6 { next }
    {
      gsub(/^[[:space:]]+|[[:space:]]+$/, "", $1)
      gsub(/^[[:space:]]+|[[:space:]]+$/, "", $6)
      print $1 " | " $6
    }
  ' "$VECTORS" >"$expected_out"

  if cmp -s "$kt_out" "$expected_out"; then
    local line_count
    line_count="$(wc -l <"$kt_out" | tr -d ' ')"
    echo "KOTLIN_PHASE=ok" >>"$PHASE_STATE"
    ro_pass "Kotlin 实算与冻结向量逐字节相同（$line_count 行）"
    return 0
  fi

  echo "KOTLIN_PHASE=fail" >>"$PHASE_STATE"
  ro_fail "Kotlin 实算与冻结向量不一致"
  local diff_line
  diff_line="$(diff "$expected_out" "$kt_out" | grep -E '^[0-9]' | head -1 | sed -E 's/^([0-9]+).*/\1/' || true)"
  diff_line="${diff_line:-1}"
  ro_note "第一处差异位于第 $diff_line 行"
  ro_note "期望: $(sed -n "${diff_line}p" "$expected_out" | cut -c1-200)"
  ro_note "实际: $(sed -n "${diff_line}p" "$kt_out" | cut -c1-200)"
  return 1
}

run_phase_swift() {
  # ⚠️ 写这段时本机（Windows）**没有** Swift 编译器，这一环只能由 macOS CI 的
  #    `swift test` 闭合。**本机现在有 Swift 工具链了**（Swift 6.4.1）→
  #    这一环**本机就能跑**（下面 `command -v swift` 找得到就会跑）。
  #    这里**不**用 Python 镜像顶替 —— 镜像就是参考实现本身，拿它证明 Swift 等于没证明。
  if ! command -v swift >/dev/null 2>&1; then
    echo "SWIFT_PHASE=skip" >>"$PHASE_STATE"
    ro_note "Swift 侧实算跳过：本机没有 Swift 工具链"
    ro_note "**这一环只能由 macOS CI 的 swift test 闭合**（RoTelemetryTests/EventIdVectorTests）"
    ro_note "本机可验证的部分已全部验证：规范 ↔ 冻结向量 ↔ Kotlin 实算"
    return 0
  fi
  if [ ! -d "$SWIFT_DIR" ]; then
    echo "SWIFT_PHASE=skip" >>"$PHASE_STATE"
    ro_note "Swift 侧实算跳过：找不到 $SWIFT_DIR"
    return 0
  fi

  printf '\n--- Swift 实算 ↔ 冻结向量 ---\n'
  set +e
  (cd "$SWIFT_DIR" && swift test --filter EventIdVectorTests)
  local sw_rc=$?
  set -e
  if [ "$sw_rc" -ne 0 ]; then
    echo "SWIFT_PHASE=fail" >>"$PHASE_STATE"
    ro_fail "Swift 侧 event_id 向量断言失败"
    return 1
  fi
  echo "SWIFT_PHASE=ok" >>"$PHASE_STATE"
  ro_pass "Swift 实算与冻结向量一致"
  return 0
}

phase_state() {
  # 读某一阶段的状态（ok / skip / fail）；没跑过 = 空。
  local key="$1"
  sed -n "s/^${key}=\\(.*\\)$/\\1/p" "$PHASE_STATE" | tail -1
}

FAILED=0
if [ "$ONLY" = "all" ] || [ "$ONLY" = "spec" ]; then
  run_phase_spec || FAILED=1
fi
if [ "$ONLY" = "all" ] || [ "$ONLY" = "kotlin" ]; then
  run_phase_kotlin || FAILED=1
fi
if [ "$ONLY" = "all" ] || [ "$ONLY" = "swift" ]; then
  run_phase_swift || FAILED=1
fi

if [ "$FAILED" -ne 0 ]; then
  exit 1
fi

# ── 汇总 ────────────────────────────────────────────────────────────────────
#
# ⚠️ **「跳过的阶段」不等于「整项跳过」**：本机可能只跑得了其中一段。
#    所以在 `--only all` 下，缺工具链的阶段记 [NOTE]（并说明由哪个 CI job 闭合），
#    整项仍记 [PASS] —— 否则汇总表会把「跑了两段」误标成「整项没跑」，
#    后来的回归就可能从眼皮底下溜过去。
#
# 显式 `--only <phase>` 时，该阶段跑不了就是 [SKIP]（那一项在本机确实没跑）。
if [ "$ONLY" = "all" ]; then
  SKIPPED_PHASES=""
  [ "$(phase_state KOTLIN_PHASE)" = "skip" ] && SKIPPED_PHASES="${SKIPPED_PHASES}Kotlin "
  [ "$(phase_state SWIFT_PHASE)" = "skip" ] && SKIPPED_PHASES="${SKIPPED_PHASES}Swift "
  if [ -n "$SKIPPED_PHASES" ]; then
    ro_pass "event_id 跨端一致性通过（规范 ↔ 冻结向量 ↔ Kotlin 实算）；${SKIPPED_PHASES}那一段由对应的 CI job 闭合"
  else
    ro_pass "event_id 跨端一致性通过（规范 ↔ 冻结向量 ↔ Kotlin ↔ Swift）"
  fi
else
  # 显式 `--only <phase>` 时，该阶段跑不了就是 [SKIP]（那一项在本机确实没跑）。
  # 跑得了的话，阶段自己已经打印过 [PASS] 了 —— 这里**不**重复打印。
  case "$ONLY" in
    kotlin)
      if [ "$(phase_state KOTLIN_PHASE)" = "skip" ]; then
        ro_skip "Kotlin 侧实算跳过（本机没有可用的 JDK / 工程）"
      fi
      ;;
    swift)
      if [ "$(phase_state SWIFT_PHASE)" = "skip" ]; then
        ro_skip "Swift 侧实算跳过（本机没有 Swift 工具链）"
      fi
      ;;
  esac
fi

exit 0
