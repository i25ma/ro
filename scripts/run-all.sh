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
#  16. check-release-plan.sh             发布计划        硬门禁（渠道模型 ↔ 处理逻辑一致 ↔ 环境需求声明）
#  17. check-install-script.sh           在线安装器      硬门禁（两份入口 ↔ 声明 ↔ 端到端安装链）
#  18. check-upload-protocol.sh          上传协议        硬门禁（公开规范 ↔ 客户端 payload 逐字段）
#  19. check-perf-gate-selftest.sh        性能闸门自检    硬门禁（**闸门的失败路径**必须被执行过）
#  20. check-unity-conformance.sh         Unity 静态一致性 硬门禁（检查项编号范围**不写死**，由脚本从检查器的 SUMMARY 行取）+ 检查器自检
#  21. check-kotlin-coverage.sh           Kotlin 覆盖率     硬门禁（语句覆盖率棘轮；无 JaCoCo 时 SKIP）
#  22. check-unity-telemetry.sh          Unity 遥测链路   硬门禁（四层对账 + 检查器自检）
#  23. check-shell-portability.sh         Shell 可移植性   硬门禁（$VAR 不许紧跟多字节字符 + 守卫自检）
#  24. check-byte-hygiene.sh              字节卫生        硬门禁（编码 / 行尾 / 末尾换行 / 索引漂移 + 守卫自检）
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
run_one "check-release-plan.sh" "发布计划（渠道一致性 ↔ 环境解耦）"
run_one "check-install-script.sh" "在线安装器（声明一致 ↔ 端到端）"
run_one "check-upload-protocol.sh" "上传协议（公开规范 ↔ 客户端 payload）"
run_one "perf-gate.sh" "性能闸门"
# 闸门的**失败路径**必须被执行过 —— 在接上设备农场之前，真机报告不存在，
# perf-gate 只会走 SKIP 分支。「它能不能拦住回归」至今一次都没被验证过。
run_one "check-perf-gate-selftest.sh" "性能闸门失败路径自检"
# Unity 绑定的静态一致性 + 检查器自检。**不需要 Unity，也不需要 licence**，
# 因此可以现在就接；真编译那两半另见 core/bindings/unity-ci/README.md。
run_one "check-unity-conformance.sh" "Unity 静态一致性"
# Kotlin 语句覆盖率（T1.2）。**需要 JaCoCo** —— 它不进仓（公开仓要求离线可构建），
# 本机没装就 SKIP，由 CI 的 kotlin job 闭合。
run_one "check-kotlin-coverage.sh" "Kotlin 覆盖率（语句覆盖率）"
# Unity 遥测链路的 **四层对账**（C# / Java / Kotlin / Swift）。
# **不需要 Unity，也不需要 licence**——它对的是「四层的方法名与实参是否一致」，
# 而这正是「改了名字忘了改另一层」这类静默失效的克星。
run_one "check-unity-telemetry.sh" "Unity 遥测链路（四层对账）"
# Shell 可移植性：变量引用紧跟非 ASCII 字符 → bash 把那个字符吃进变量名 →
# `set -u` 报 unbound variable。**本机 Git Bash 抓不到**（四种 locale 都不炸），
# 只有 macOS runner 会 → 只能静态扫。带守卫自检（注入缺陷必须被抓到）。
#
# ⚠️ 这一行**自己**就踩过一次同类坑：标签里写成 `$VAR`（真的变量引用），
#    而 `VAR` 没有定义 → `set -u` 当场 unbound variable → 整条门禁总线退出。
#    标签是给人看的文案，**不该引用变量**。
run_one "check-shell-portability.sh" "Shell 可移植性（变量名不许紧跟多字节字符）"
# 字节卫生：入库内容的编码符号 / 行尾 / 末尾换行 / 索引漂移。
# 这条门禁**不是**「顺手检查一下」—— 本仓的「跨平台确定性」硬要求
# （同一份输入在三个 runner 上产出逐字节相同的 plan.bin）就是靠它兜底：
# BOM / CRLF / U+FFFD / 末尾无换行，每一样都会**静默地**破坏那条要求，
# 而且报错位置离原因很远（sh 报在第 1 行，真因是文件编码）。
run_one "check-byte-hygiene.sh" "字节卫生（编码 / 行尾 / 末尾换行 / 索引一致性）"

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
for row in "${RESULTS[@]}"; do
  IFS='|' read -r name assertion status note <<<"$row"
  printf '%s\t%s\t%s\t%s\n' "$name" "$assertion" "$status" "$note" >>"$TMP_LOG"
done
"$PY" "$RO_LIB_DIR/summary.py" <"$TMP_LOG"

PASS_COUNT=0
SKIP_COUNT=0
FAIL_COUNT=0
for row in "${RESULTS[@]}"; do
  IFS='|' read -r _ _ status _ <<<"$row"
  case "$status" in
    PASS) PASS_COUNT=$((PASS_COUNT + 1)) ;;
    SKIP) SKIP_COUNT=$((SKIP_COUNT + 1)) ;;
    FAIL) FAIL_COUNT=$((FAIL_COUNT + 1)) ;;
  esac
done

# ⚠️ **失败数必须是「计数」，不是布尔标志。**
# 之前这里打的是布尔标志，于是「4 项门禁失败」会被写成「失败 1」——
# 看汇总的人（和排查的人）会以为只挂了一项，从而去查错的方向。
# 这个坑真的踩过：一次并发运行挂了 4 项，汇总却显示「失败 1」。
# 现在 `PASS + SKIP + FAIL` 恒等于总数，对不上就说明统计本身有 bug。
if [ $((PASS_COUNT + SKIP_COUNT + FAIL_COUNT)) -ne "${#RESULTS[@]}" ]; then
  echo "结果: 失败 —— 汇总统计与总数不一致（统计逻辑有 bug）" >&2
  exit 1
fi

echo "总计: ${#RESULTS[@]} 项 · 通过 $PASS_COUNT · 跳过 $SKIP_COUNT · 失败 $FAIL_COUNT"

if [ "$FAIL_COUNT" -ne 0 ]; then
  echo "结果: 失败 —— $FAIL_COUNT 项硬门禁未通过（见上方汇总表）"
  exit 1
fi
echo "结果: 通过"
exit 0
