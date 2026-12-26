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
#   ⚠️ **下面的顺序就是实际执行顺序**（条件项单列在末尾）。
#      `tools/check_gate_manifest.py` 把这份清单与脚本里的 `run_one` 调用
#      **逐条对账** —— 清单与实际一旦漂移（新增门禁忘了登记 / 顺序对不上 /
#      脚本根本不存在），门禁当场报红。
#      → 所以**这份清单是机器校验的**：改它必须同时改 `run_one`，反之亦然。
#      → 清单里的**序号是给人看的**，它必须等于该项所在的位置；
#        新增一道门禁就把后面全部 +1 —— 所以别手抄序号，让机器算。
#
# ==== GATE-MANIFEST:BEGIN ====
#   1. assert-no-cloud-reference.sh     断言 ③  硬门禁
#   2. assert-no-dex-symbols.sh         断言 ①  硬门禁
#   3. assert-no-hardcoded-decisions.sh 断言 ②  硬门禁（无硬编码判断 + 变异自检）
#   4. assert-private-rescan.sh         断言 ④  硬门禁（无产物时 SKIP）
#   5. check-spec-consistency.sh        规范一致性  硬门禁
#   6. check-swift-static.sh             Swift 侧静态自洽  硬门禁
#   7. check-telemetry-wire.sh           遥测线格式三方对账  硬门禁
#   8. check-golden.sh                  跨端 golden 一致性  硬门禁（实现未齐备时 SKIP）
#   9. check-typescript.sh              TypeScript 端 Core  硬门禁（单测 + golden + 三端对账 + 类型检查 + 变异自检）
#  10. check-cocos-binding.sh           @ro/cocos 绑定包   硬门禁（跨端对账 + 常量四方对账 + 包契约 + 类型检查 + 变异自检）
#  11. check-plan-vectors.sh            plan 解码向量     硬门禁（各端 ↔ 冻结契约 + 端际互比；缺工具链的端显式 SKIP）
#  12. check-web-adapters.sh            Web 端适配器       硬门禁（三方对账 + 红线扫描 + 编排端到端 + 类型检查 + 变异自检）
#  13. check-event-id.sh                event_id 跨端一致性  硬门禁（规范 ↔ 向量 ↔ Kotlin ↔ Swift）
#  14. check-c-abi.sh                   C ABI 四方对账      硬门禁（Swift ↔ C 头 ↔ Unity 头 ↔ .mm）
#  15. check-crash-native.sh            native 崩溃库对账   硬门禁（Java ↔ JNI ↔ 摘要向量 ↔ 单测）
#  16. check-sbom.sh                    SBOM 一致性      硬门禁（SBOM ↔ Cargo.lock 覆盖度 ↔ 许可证）
#  17. check-xcframework.sh             XCFramework 打包  硬门禁（契约 ↔ Package.swift ↔ CI 接线）
#  18. check-release-plan.sh             发布计划        硬门禁（渠道模型 ↔ 处理逻辑一致 ↔ 环境需求声明）
#  19. check-install-script.sh           在线安装器      硬门禁（两份入口 ↔ 声明 ↔ 端到端安装链）
#  20. check-upload-protocol.sh          上传协议        硬门禁（公开规范 ↔ 客户端 payload 逐字段）
#  21. perf-gate.sh                     性能闸门  硬门禁（无真机报告时 SKIP）
#  22. check-perf-gate-selftest.sh      性能闸门自检    硬门禁（**闸门的失败路径**必须被执行过）
#  23. check-unity-conformance.sh       Unity 静态一致性 硬门禁（检查项编号范围**不写死**，由脚本从检查器的 SUMMARY 行取）+ 检查器自检
#  24. check-kotlin-coverage.sh         Kotlin 覆盖率     硬门禁（语句覆盖率棘轮；无 JaCoCo 时 SKIP）
#  25. check-unity-telemetry.sh         Unity 遥测链路   硬门禁（四层对账 + 检查器自检）
#  26. check-unity-platform-compile.sh  平台桥接真编译  硬门禁（iOS / Android 两个平台桥接真编译 + 变异自检）
#  27. check-onboarding-docs.sh         接入文档对账    硬门禁（文档 ↔ 实现：ro-cli 语法 / SPM product / Gradle 坐标 / 仓库地址 / 符号 / 链接 / 占位符 + 变异自检）
#  28. check-android-artifact.sh        Android 发布件  硬门禁（产出 / 回读核对 / 变异自检 / AGP 真消费）
#  29. check-shell-portability.sh       Shell 可移植性   硬门禁（$VAR 不许紧跟多字节字符 + 守卫自检）
#  30. check-byte-hygiene.sh            字节卫生        硬门禁（编码 / 行尾 / 末尾换行 / 索引漂移 + 守卫自检）
#  31. check-swift-build.sh             Swift 编译+测试 硬门禁（整包编译 + **全量**测试 + 空转判定 + 判定器自检）
#  32. check-task-matrix.sh             任务矩阵结构    硬门禁（47 行 / 分布行逐行一致 / 无表格断裂 / 无未转义竖线 + 检查器自检）
#  33. check-naming.sh                  命名守卫        硬门禁（Swift 模块名 ≠ 顶层类型名 / 旧模块名零残留 / 改名台账对账 / 三端类型名未变 + 变异自检）
#  34. check-workflow-yaml.sh           workflow 可解析 硬门禁（每个 workflow 都能被 YAML 解析 + 有 jobs + 无重复键 + 守卫自检）
#  35. check-adapters-conformance.sh    适配器层 conformance 硬门禁（结构对账 + 套件真跑 + 空转判定 + 变异自检）
#  36. check-rust-static.sh              Rust 静态判定   硬门禁（与 CI 同一条 `cargo fmt --all -- --check` + `cargo clippy --workspace --all-targets -- -D warnings` + 非空转自检）
#  37. check-gate-manifest.sh           门禁清单对账    硬门禁（清单 ↔ 实际执行顺序 / 序号 / 登记 / 文档不写死编号 + 检查器自检）
# ==== GATE-MANIFEST:END ====
#
# ==== GATE-MANIFEST-CONDITIONAL:BEGIN ====
#  38. check-determinism.sh             跨平台确定性  条件执行（需 RO_DETERMINISM_DIR）
# ==== GATE-MANIFEST-CONDITIONAL:END ====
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

# ---- 汇总器自检（**先跑**）------------------------------------------------
#
# ⚠️ 为什么放在最前面：汇总表是「门禁红了以后你唯一能看到的东西」。
#    它自己崩了（此前遇 GBK 字节直接 `UnicodeDecodeError`）→
#    门禁明明红了，你看到的却是解码器的 traceback ——
#    **红的原因被另一个红盖住了**。
#
#    → 汇总器坏掉时**立刻停下**，并把话说清楚，
#      而不是跑完全部 27 项再崩在最后（那时前面的输出已经被淹了）。
if ! "$PY" "$RO_REPO_ROOT/tools/selftest_summary.py"; then
  echo ""
  echo "汇总器自检失败 —— 门禁变红时你**看不到失败清单**。"
  echo "先修 scripts/lib/summary.py（逐行容错解码：UTF-8 → GBK → 替换字符）。"
  exit 1
fi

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
  # ---- 状态判定 ------------------------------------------------------------
  # ⚠️ **不能按「有没有 `[SKIP]` 行」一刀切**。
  #    一道门禁往往有**多层**：本机跑得了的层都 PASS、只有某一层因环境受限而
  #    SKIP —— 把它整条记成 SKIP，等于把「4 层真跑过了」压成了「什么都没跑」。
  #    （真踩过：`check-crash-native.sh` 的五层里 ①②④⑤ **全 PASS**
  #    —— 含 Android NDK 真编出 aarch64 的 `libro_crash.so` ——
  #    只有 POSIX 信号处理器那一层受环境限制 → 汇总表却只显示 SKIP。）
  # → 所以分三态：
  #     FAIL     退出码非 0
  #     SKIP     **一个 `[PASS]` 行都没有**、只有 `[SKIP]`（真的什么都没跑）
  #     PARTIAL  有 `[PASS]` 也有 `[SKIP]`（跑了一部分，剩下的是环境限制）
  #     PASS     没有 `[SKIP]` 行
  local pass_lines skip_lines
  pass_lines="$(grep -c '^\[PASS\]' "$out" || true)"
  skip_lines="$(grep -c '^\[SKIP\]' "$out" || true)"
  if [ "$rc" -ne 0 ]; then
    status="FAIL"
  elif [ "$skip_lines" -gt 0 ] && [ "$pass_lines" -eq 0 ]; then
    status="SKIP"
  elif [ "$skip_lines" -gt 0 ]; then
    status="PARTIAL"
  else
    status="PASS"
  fi

  local note
  if [ "$status" = "PARTIAL" ]; then
    note="$(grep -m1 '^\[SKIP\]' "$out" | sed 's/^\[SKIP\] //' || true)"
    note="${pass_lines} 层通过 / ${skip_lines} 层环境受限：${note}"
  elif [ "$status" = "SKIP" ]; then
    note="$(grep -m1 '^\[SKIP\]' "$out" | sed 's/^\[SKIP\] //' || true)"
  else
    note="$(grep -m1 '^\[FAIL\]' "$out" | sed 's/^\[FAIL\] //' || true)"
  fi
  if [ -z "$note" ]; then
    note="-"
  fi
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
# TypeScript 端 Core（第三份实现）。**跨端 golden 比对**由上面那项负责；
# 这一项管的是 TypeScript 自己的那一半：单测真跑（空转报红）、
# golden runner 真产出、**ABI 常量与 Core 公开成员三端逐条对账**、
# 类型检查，以及 **20 条变异自检**（证明上面那些断言真的会红）。
run_one "check-typescript.sh" "TypeScript 端 Core（单测 + golden + 三端对账 + 类型检查）"
# `@ro/cocos` 绑定包（T7.3 · Cocos Creator 3.x 的 JS 层绑定）。
# 它管的是**这个包自己的那一半**：
#   · **跨端对账** —— Python 参考编码器写下的字节与契约 ↔ TS 解码器解出来的结果；
#     （各端各写各的解码器、各自测试全绿，却可能**解出不同的计划**）
#   · **plan 布局常量四方对账**（Python ↔ Kotlin ↔ Swift ↔ TypeScript）
#   · **包契约** —— 零运行时依赖 / 零原生桥 / 不依赖 Cocos 的 `cc` 模块
#   · **单测真跑**（空转报红）+ **类型检查**
#   · **变异自检** —— 注入缺陷 → 上面每一轮都必须报红并点名正确的理由
run_one "check-cocos-binding.sh" "@ro/cocos 绑定包（跨端对账 + 包契约 + 变异自检）"
# `plan.bin` 解码向量：**各端**用自己的解码器复现冻结契约。
# 它管的是**解码器这一层**（cocos 绑定包门禁只跑 TS 一端）：
#   · **各端 ↔ 冻结 `expect` 逐字段对账**（TS / Kotlin / Swift）
#   · **端际互比** —— 「两端一致地错」只比「报告 vs 期望」抓不到
#   · **每端各一个 plan runner**（契约 scripts/PLAN-RUNNER-CONTRACT.md）
# ⚠️ 默认 `--only all`：本机跑得了的几端就跑几端，跑不了的**显式 SKIP**
#    并点名由 CI 的 kotlin / swift 作业闭合（那两边才有各自的工具链）。
run_one "check-plan-vectors.sh" "plan 解码向量（各端 ↔ 冻结契约 + 端际互比）"
# Web 端适配器（T7.5）。它管的是**这一族适配器自己的那一半**：
#   · **三方对账** —— 目录名 ↔ `adapter-enum.json` ↔ 源码里的 `sdk_id` 常量，
#     外加「枚举表登记的初始化锚点，源码里必须真的调」（表与实现漂了没人会发现）
#   · **SPI 唯一真源** —— 适配器接口全仓只允许有一份
#   · **适配器红线** —— 不得自行判断同意 / 不得读时钟 / 不得自己发请求 /
#     不得按 sdk_id 分支 / 不得调用别的 SDK（`spec/adapter-interface.md` §5.1）
#   · **单测真跑**（三个包：两个适配器 + **「初始化时机可编排」的端到端用例**）+ 类型检查
#   · **变异自检** —— 注入缺陷 → 上面每一轮都必须报红并点名正确的理由
run_one "check-web-adapters.sh" "Web 端适配器（对账 + 红线 + 编排端到端 + 变异自检）"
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
run_one "check-unity-telemetry.sh" "Unity 遥测链路（分层对账）"
# Unity 的 **平台桥接层**（`RoNativeBridge.iOS.cs` / `RoNativeBridge.Android.cs`）
# 在 **编辑器构建** 里被 `#if UNITY_IOS/UNITY_ANDROID && !UNITY_EDITOR` 排除 →
# 本仓的 Unity CI **一次都没编译过**它们（2026-11-05 实测：两个都缺
# `using RoUnity.Core;` → 真编译直接 CS0246）。
# 这一道用 **探针工程**（配 `UnityEngine` 桩）把那一层编一遍 + 变异自检。
run_one "check-unity-platform-compile.sh" "Unity 平台桥接真编译（iOS / Android）"
# 客户接入文档 ↔ 实现 对账（主计划 T5.3）。
#
# 为什么它必须是**硬门禁**：接入文档是唯一会离开这个仓的产物 ——
# 文档里的坐标 / product 名 / 命令行**一个字都不进编译期**，
# 所以「文档看起来对」与「文档真的对」在结果上长得一模一样。
# 2026-11-06 照着文档真跑，当场抓到 7 类缺陷（5 类「照抄必失败」）。
# 这道门禁把其中可机械判定的那部分变成必然报红。
run_one "check-onboarding-docs.sh" "客户接入文档 ↔ 实现对账"
# Android 端上 Core 的发布件：产出 → 回读核对 → 变异自检 → **真的被 AGP 消费**。
#
# ⚠️ 为什么要单列成一项，而不只是「产出脚本跑通」：
#    「AAR 的 zip 结构看起来对」**不等于**「AGP 能吃下它」——
#    manifest 少 `package`、aar-metadata 写了 `minAgpVersion`、
#    classes.jar 里混进 kotlin-stdlib，这三个都只有在**真被消费**时才现形，
#    而三个的失败形态都长在**客户那边**（装不上 / 构建失败）。
run_one "check-android-artifact.sh" "Android 发布件 ↔ 产出 / 核对 / 消费"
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
# Swift 整包编译 + **全量**测试。
#
# 为什么本地要跑全量：本地门禁原本**只跑选中的几个** Swift 测试
# （golden runner + `EventIdVectorTests` 4 个），其余 ~170 个**只有 CI 会跑**
# → 一处 Swift 回归在本地看不见。而**每次推送都触发流水线 = 烧 CI 额度**，
# 所以把全量搬到本地，是在烧额度**之前**把它拦住。
#
# 最要紧的一条：**断言真的跑了测试**。`swift test` 退出码 0 ≠ 它跑了测试 ——
# 本仓用 XCTest，而输出末尾是 swift-testing 的「0 tests in 0 suites」那行。
run_one "check-swift-build.sh" "Swift 编译 + 全量测试（空转必须报红）"
# Phase 1 台账的结构自检。
#
# 为什么台账也需要门禁：任务矩阵是 Phase 1 的**唯一台账**，而它是**手写的**
# Markdown 表格 —— 手写的东西会漂，而且漂了没人会发现（表格看着还是齐整）。
# 这道门禁挡三类「看起来没问题、实际上错了」的缺陷：
#   ① 「分布」行与 47 行状态各写各的；
#   ② 单元格里塞硬换行 → GFM **当场关掉整张表**（后半张表渲染成裸文本）；
#   ③ 单元格里出现未转义的 `|` → 状态列被挤到第二列。
run_one "check-task-matrix.sh" "任务矩阵结构（分布行逐行一致 / 无表格断裂）"
# 命名守卫：Swift **模块名** ≠ **顶层类型名**（`.swiftinterface` 往返失败的根因）
# + 旧模块名零残留 + 改名台账对账 + 三端类型名未变。
# 「模块名 == 顶层类型名」是本仓的一种**写法习惯** → 必须机械守住，不能靠记性。
run_one "check-naming.sh" "命名守卫（模块名 ≠ 顶层类型名 / 旧名零残留 / 三端类型名未变）"
# workflow 可解析性：**门禁自己的接线**坏了，**门禁不会告诉你**——
# 一个解析不了的 ci.yml → GitHub 在加载阶段就拒绝它 → 一个作业都不跑，
# 而本地门禁照常全绿 → 「本地绿」与「CI 绿」在结果上完全一样。
run_one "check-workflow-yaml.sh" "workflow 可解析（每个 workflow 都能被 YAML 解析 + 有作业）"
# RO 适配器层（Kotlin）。它管的是**这一族适配器自己的那一半**：
#   · **结构对账（六方）** —— 磁盘上的模块目录 ↔ `settings.gradle.kts` 的 include ↔
#     注册表 ↔ 注册表的 `when` 映射 ↔ `spec/adapter-enum.json` ↔ conformance 被测清单
#   · **每个适配器模块都声明了 `mainClass`**（否则它的 roTest 被 SKIPPED → 空转）
#   · **conformance 套件真跑**（通过数 > 0 —— 空转不算通过）
#   · **适配器全量测试真跑**，且**每个模块都有真跑过的用例**
#   · **变异自检** —— 注入缺陷 → 上面每一轮都必须报红并点名正确的理由
#
# ⚠️ **这道门禁之前不存在**：此前 32 项里**一项也没有**指向 `ro/adapters/` →
#    第 5 个适配器建出来之后，它在 CI 里**完全没有任何保护**。
run_one "check-adapters-conformance.sh" "适配器层 conformance（结构对账 + 套件真跑 + 空转判定 + 变异自检）"

# ---- Rust 静态判定（CI 有、本地原本没有）------------------------------------
# ⚠️ **本地全绿 ≠ CI 全绿**的最短路径就是这个：
#    CI 的 `rust` 作业里有 `cargo fmt --all -- --check` 与
#    `cargo clippy --workspace --all-targets -- -D warnings`，
#    而本地总线里**原本一条都没有** → 不合规的提交在本地看不出来，
#    推到 CI 才变红（2026-12-27 实测：给 cmd_perf.rs 加测试模块 →
#    本地 37 项全绿，CI 的 rust 作业在三个平台同时变红，
#    闭源仓的 Supply Chain 作业也跟着变红）。
#    这里跑的是**与 CI 同一条命令**，且工具链由 `rust-toolchain.toml` 钉死。
run_one "check-rust-static.sh" "Rust 静态判定（与 CI 同一条 fmt + clippy + 非空转自检）"

# 门禁清单 ↔ 实际执行顺序 对账（**总线自己的接线**）。
#
# ⚠️ 为什么排在最后：它对账的不是任何业务事实，而是**总线自己** ——
#    头部那份清单必须与这里的 `run_one` 调用逐条对得上。
#    它一旦报红，说明有人改了总线却没同步清单 —— 而那份清单是
#    「人怎么知道会跑什么」的唯一入口。
run_one "check-gate-manifest.sh" "门禁清单 ↔ 实际执行顺序对账"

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
PARTIAL_COUNT=0
FAIL_COUNT=0
for row in "${RESULTS[@]}"; do
  IFS='|' read -r _ _ status _ <<<"$row"
  case "$status" in
    PASS) PASS_COUNT=$((PASS_COUNT + 1)) ;;
    PARTIAL) PARTIAL_COUNT=$((PARTIAL_COUNT + 1)) ;;
    SKIP) SKIP_COUNT=$((SKIP_COUNT + 1)) ;;
    FAIL) FAIL_COUNT=$((FAIL_COUNT + 1)) ;;
  esac
done

# ⚠️ **失败数必须是「计数」，不是布尔标志。**
# 之前这里打的是布尔标志，于是「4 项门禁失败」会被写成「失败 1」——
# 看汇总的人（和排查的人）会以为只挂了一项，从而去查错的方向。
# 这个坑真的踩过：一次并发运行挂了 4 项，汇总却显示「失败 1」。
# 现在 `PASS + PARTIAL + SKIP + FAIL` 恒等于总数，对不上就说明统计本身有 bug。
if [ $((PASS_COUNT + PARTIAL_COUNT + SKIP_COUNT + FAIL_COUNT)) -ne "${#RESULTS[@]}" ]; then
  echo "结果: 失败 —— 汇总统计与总数不一致（统计逻辑有 bug）" >&2
  exit 1
fi

echo "总计: ${#RESULTS[@]} 项 · 通过 $PASS_COUNT · 部分 $PARTIAL_COUNT · 跳过 $SKIP_COUNT · 失败 $FAIL_COUNT"

if [ "$FAIL_COUNT" -ne 0 ]; then
  echo "结果: 失败 —— $FAIL_COUNT 项硬门禁未通过（见上方汇总表）"
  exit 1
fi
echo "结果: 通过"
exit 0
