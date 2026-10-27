#!/usr/bin/env bash
# =============================================================================
# 汇总运行全部 CI 门禁脚本，并打印结果汇总表。
#
# 用法
# ----
#   scripts/run-all.sh
#   环境变量：
#     RO_PYTHON=...               指定 Python 3 解释器
#     RO_SCAN_MODE=refs|strict   传给断言 ③（默认 refs）
#     RO_DETERMINISM_DIR=<目录>    若设置，则额外跑跨平台确定性比对（目录里放各平台的 plan.bin）
#
# 脚本清单与「硬门禁」标记
# ----------------------
#   1. assert-no-cloud-reference.sh     断言 ③  硬门禁
#   2. assert-no-dex-symbols.sh         断言 ①  硬门禁
#   3. assert-no-hardcoded-decisions.sh 断言 ②  硬门禁
#   4. 「私有仓复扫」脚本                断言 ④  硬门禁（无产物时 SKIP）
#   5. check-spec-consistency.sh        规范一致性  硬门禁
#   6. check-swift-static.sh             Swift 侧静态自洽  硬门禁
#   7. check-telemetry-wire.sh           遥测线格式三方对账  硬门禁
#   8. check-golden.sh                  跨端 golden 一致性  硬门禁（实现未齐备时 SKIP）
#   9. perf-gate.sh                     性能闸门  硬门禁（无真机报告时 SKIP）
#  10. check-determinism.sh             跨平台确定性  条件执行（需 RO_DETERMINISM_DIR）
#  11. check-event-id.sh                event_id 跨端一致性  硬门禁（规范 ↔ 向量 ↔ Kotlin ↔ Swift）
#  12. check-c-abi.sh                   C ABI 四方对账      硬门禁（Swift ↔ C 头 ↔ Unity 头 ↔ .mm）
#  13. check-crash-native.sh            native 崩溃库对账   硬门禁（Java ↔ JNI ↔ 摘要向量 ↔ 单测）
#  14. check-sbom.sh                    SBOM 一致性      硬门禁（SBOM ↔ Cargo.lock 覆盖度 ↔ 许可证）
#  15. check-xcframework.sh             XCFramework 打包  硬门禁（契约 ↔ Package.swift ↔ CI 接线）
#
# 退出码
# ------
#   0 = 全部通过（可能含 SKIP）；1 = 有任一硬门禁失败。
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/common.sh
. "$SCRIPT_DIR/lib/common.sh"

TMP_LOG="$(mktemp)"
trap 'rm -f "$TMP_LOG"' EXIT

PY="$(ro_need_python)"

RESULTS=()   # "名称|断言|状态|说明"

run_one() {
  local script="$1"
  local assertion="$2"
  local name
  name="$(basename "$script")"

  printf '\n\033[1m===== %s（%s）=====\033[0m\n' "$name" "$assertion"

  local out
  out="$(mktemp)"
  set +e
  bash "$SCRIPT_DIR/$script" 2>&1 | tee "$out"
  local rc="${PIPESTATUS[0]}"
  set -e

  local status
  if [ "$rc" -ne 0 ]; then
    status="FAIL"
  elif grep -q '^\[SKIP\]' "$out"; then
    status="SKIP"
  else
    status="PASS"
  fi
  local note
  note="$(grep -m1 '^\[SKIP\]' "$out" 2>/dev/null | sed 's/^\[SKIP\] //' || true)"
  [ -z "$note" ] && note="$(grep -m1 '^\[FAIL\]' "$out" 2>/dev/null | sed 's/^\[FAIL\] //' || true)"
  [ -z "$note" ] && note="-"
  rm -f "$out"
  RESULTS+=("$name|$assertion|$status|$note")
  return 0
}

echo "RO · 门禁脚本全量运行"
echo "仓库根: $RO_REPO_ROOT"
echo "时间:   $(date -u '+%Y-%m-%dT%H:%M:%SZ') (UTC)"

run_one "assert-no-cloud-reference.sh" "断言 ③ · 无私有仓引用"
run_one "assert-no-dex-symbols.sh" "断言 ① · 无 DEX/Mach-O 解析能力"
run_one "assert-no-hardcoded-decisions.sh" "断言 ② · 无硬编码经验判断"
# 断言 ④ 的脚本名不含私有仓名，可直接引用。
run_one "assert-private-rescan.sh" "断言 ④ · 发布产物复扫"
run_one "check-spec-consistency.sh" "规范一致性"
run_one "check-swift-static.sh" "Swift 侧静态自洽"
run_one "check-telemetry-wire.sh" "遥测线格式三方对账"
run_one "check-golden.sh" "跨端 golden 一致性"
run_one "check-event-id.sh" "event_id 跨端一致性"
run_one "check-c-abi.sh" "C ABI 四方对账"
run_one "check-crash-native.sh" "native 崩溃库对账"
run_one "check-sbom.sh" "SBOM 一致性"
run_one "check-xcframework.sh" "XCFramework 打包链路"
run_one "perf-gate.sh" "性能闸门"

if [ -n "${RO_DETERMINISM_DIR:-}" ]; then
  run_one "check-determinism.sh" "跨平台确定性"
else
  echo ""
  echo "跨平台确定性：跳过（未设置 RO_DETERMINISM_DIR）"
  RESULTS+=("check-determinism.sh|跨平台确定性|SKIP|未设置 RO_DETERMINISM_DIR")
fi

# ---- 汇总表 ---------------------------------------------------------------
printf '\n\033[1m===== 汇总 =====\033[0m\n'
printf '脚本\t对应断言/检查\t结果\t说明\n' >"$TMP_LOG"
FAILED=0
for row in "${RESULTS[@]}"; do
  IFS='|' read -r name assertion status note <<<"$row"
  printf '%s\t%s\t%s\t%s\n' "$name" "$assertion" "$status" "$note" >>"$TMP_LOG"
  [ "$status" = "FAIL" ] && FAILED=1
done
"$PY" "$RO_LIB_DIR/summary.py" <"$TMP_LOG"

PASS_COUNT=0
SKIP_COUNT=0
for row in "${RESULTS[@]}"; do
  IFS='|' read -r _ _ status _ <<<"$row"
  case "$status" in
    PASS) PASS_COUNT=$((PASS_COUNT + 1)) ;;
    SKIP) SKIP_COUNT=$((SKIP_COUNT + 1)) ;;
  esac
done

echo "总计: ${#RESULTS[@]} 项 · 通过 $PASS_COUNT · 跳过 $SKIP_COUNT · 失败 $FAILED"

if [ "$FAILED" -ne 0 ]; then
  echo "结果: 失败 —— 有硬门禁未通过"
  exit 1
fi
echo "结果: 通过"
exit 0
