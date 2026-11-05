#!/usr/bin/env bash
# =============================================================================
# TypeScript 端 Core 门禁（RO 第三份 Core 实现的主计划 T7.1）。
#
# 这道门禁闭合六件事
# ------------------
#   ⓪  CI 接线：断言 `ci.yml` 里**恰好一处**调用了这道门禁。
#      （门禁的价值有一半是「CI 也跑同样的断言」；接线断了没人会注意到。）
#   ①  入口不许强退：仓里任何 TS 源文件都**不许** `process.exit()`。
#      Windows 上 Node 会在**退出期**踩 libuv 断言（上游 nodejs/node#56645）
#      → **活已经干完却 abort**，退出码被 Git Bash 显示成 127 → 门禁**假红**。
#      改用 `process.exitCode` 即可（退出码相同）。**静态**，且**不依赖 node**
#      → 排在找 node **之前**：没有 node 的机器也必须受这条约束。
#   ②  跨端对账：ABI 枚举常量与 Core 公开成员，TS ↔ Kotlin ↔ Swift 三端逐条对账。
#   ③  单测真跑：`node --test`，并断言**真的跑了测试**（条数 > 0）。
#      退出码 0 ≠ 跑了测试 —— 空转必须报红。
#   ④  golden runner 真跑：跑**真实**的 `golden/core/vectors.json`，
#      断言与 `expect` 全部一致，且**输出文件行数 == 向量里的用例数**。
#      ⚠️ 只看退出码会被骗：runner 的入口若没触发，进程会以 0 退出但**什么也没产出**
#      （本仓 2026-11 第一次真跑 TS runner 时就踩到了：`file://` 手工拼路径在
#      Windows 上少一个斜杠 → 入口永不触发 → 退出码 0、输出文件不存在）。
#   ⑤  类型检查：`tsc --noEmit`。**本机没有 tsc 时显式 SKIP**，
#      并点名由 CI 的 node job 闭合 —— 不假装通过。
#
# ⚠️ **顺序：静态对账在运行时检查之前**
#   「ABI 常量漂移」这个缺陷，静态对账能精确点名
#   （`RoReason.CONSENT_DENIED 三端不同：kotlin=1, swift=1, typescript=9`），
#   而单测只会笼统地说「断言失败」。
#   → **先跑便宜且诊断精确的那一半**，再跑运行时那一半。
#
# 为什么需要它
# ------------
# 端上 Core 有三份实现（Kotlin / Swift / TypeScript），共享的唯一行为契约是
# `golden/core/vectors.json`，而**数值型 ABI 契约**冻结在 `spec/core-abi.md`。
# 这类缺陷的形状与本仓 `event_id` 那次一模一样：**每份实现各自自洽、各自测试全绿，
# 却从不产生相同的值**。端上没有对方的测试，所以「两端都是 3」这件事
# 此前**没有任何检查**保证过。
#
# 用法
# ----
#   scripts/check-typescript.sh [仓库根目录]
#
# 环境变量：
#   RO_PYTHON=...            指定 Python 3 解释器
#   RO_NODE=...              指定 node 可执行文件（不给就在 PATH 与常见安装位置里找）
#   RO_TYPESCRIPT_REQUIRED=1 缺 node / 缺 tsc 时算**失败**而不是跳过（CI 用）
#
# 失败方式
# --------
#   任一环节失败 → 打印 [FAIL] 并以非 0 退出码结束。
#   缺工具链 → 该环节 [SKIP]，并说明由哪个 CI job 闭合。
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/common.sh
. "$SCRIPT_DIR/lib/common.sh"

ROOT="${1:-$RO_REPO_ROOT}"
TS_DIR="$ROOT/core/typescript"
VECTORS="$ROOT/golden/core/vectors.json"
CHECKER="$ROOT/tools/check_typescript.py"

if [ ! -d "$ROOT" ]; then
  ro_fail "仓库根目录不存在: $ROOT"
  exit 1
fi
if [ ! -d "$TS_DIR" ]; then
  ro_fail "TypeScript Core 目录不存在: $TS_DIR"
  exit 1
fi
if [ ! -f "$VECTORS" ]; then
  ro_fail "golden 向量文件不存在: $VECTORS"
  exit 1
fi
if [ ! -f "$CHECKER" ]; then
  ro_fail "跨端对账检查器不存在: $CHECKER"
  exit 1
fi

PY="$(ro_need_python)"

# 路径转换：Windows 上的 Git Bash（MSYS）给出的路径形如 /d/workspace/...，
# 但 Windows 版 Node / Python **不认**这种形式——它们只认 D:\workspace\...。
# macOS / Linux CI 上没有 cygpath，原样返回即可。
#
# ⚠️ **这个函数必须在用到它之前定义**：
#   本脚本曾把 `PY_ROOT="$(to_native_path ...)"` 写在函数定义**之前**，
#   结果是 `to_native_path: command not found` → 门禁以 127 退出、
#   **一行输出都没有** —— 看起来像「门禁脚本坏了」，而不是「路径形态不对」。
#   （是变异自检抓到的：基线用例直接 127。）
to_native_path() {
  if command -v cygpath >/dev/null 2>&1; then
    cygpath -w "$1"
  else
    printf '%s' "$1"
  fi
}

PY_ROOT="$(to_native_path "$ROOT")"
CHECKER_ARG="$(to_native_path "$CHECKER")"

# ---- ⓪ CI 接线断言（放最前面：坏接线要**快速**失败）-------------------------
ro_info "断言 CI 接线 ..."
set +e
"$PY" -X utf8 "$CHECKER_ARG" wiring --root "$PY_ROOT"
WIRING_RC=$?
set -e
if [ "$WIRING_RC" -ne 0 ]; then
  ro_fail "CI 接线断言失败 —— 这道门禁没接进流水线"
  exit 1
fi
ro_pass "CI 接线断言通过"

# ---- ① 入口不许强退（静态；排在找 node 之前）---------------------------------
#
# 为什么排在**找 node 之前**：这一轮**不需要 node** ——
# 而「本机没有 node 就整道门禁跳过」正是它要防的那种漏网。
# → 没有 node 的机器**也必须**受这条约束。
#
# 它挡的是什么：Windows 上 Node 在**退出期**会踩 libuv 断言
# `Assertion failed: !(handle->flags & UV_HANDLE_CLOSING)`（上游 nodejs/node#56645）。
# 触发条件正是「退出时还有 handle 在飞」——`process.exit()` 强杀运行时就会撞上。
# → 活已经干完（输出文件写好了）却在退出时 abort → 门禁**假红**。
#   2026-11-05 本机全量门禁就撞到过一次（`scripts/check-golden.sh` 那一步）。
ro_info "断言 TS 入口不许强退（process.exit()）..."
set +e
"$PY" -X utf8 "$CHECKER_ARG" entry --root "$PY_ROOT"
ENTRY_RC=$?
set -e
if [ "$ENTRY_RC" -ne 0 ]; then
  ro_fail "TS 入口强退检查失败 —— 有源文件用了 process.exit()"
  exit 1
fi
ro_pass "TS 入口强退检查通过"

# ---- 找 node ---------------------------------------------------------------
find_node() {
  if [ -n "${RO_NODE:-}" ] && [ -x "$RO_NODE" ]; then
    printf '%s\n' "$RO_NODE"
    return 0
  fi
  if command -v node >/dev/null 2>&1; then
    command -v node
    return 0
  fi
  # Windows 上 nvm4w 的默认安装位置（**不在 PATH 里**是常态）。
  for candidate in "/c/nvm4w/nodejs/node.exe" "/c/Program Files/nodejs/node.exe"; do
    if [ -x "$candidate" ]; then
      printf '%s\n' "$candidate"
      return 0
    fi
  done
  return 1
}

NODE="$(find_node || true)"
if [ -z "$NODE" ]; then
  if [ "${RO_TYPESCRIPT_REQUIRED:-0}" = "1" ]; then
    ro_fail "找不到 node —— TypeScript Core 门禁无法执行（CI 必须有 Node）"
    exit 1
  fi
  ro_skip "TypeScript Core 门禁跳过：本机没有 Node"
  ro_note "这一环由 CI 的 **typescript core** job 闭合（它会 setup-node）"
  exit 0
fi
ro_note "node: $NODE ($("$NODE" --version))"

TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT

# ---- ② 跨端对账（TS ↔ Kotlin ↔ Swift）-------------------------------------
FAILED=0
for sub in constants surface exports manifest; do
  printf '\n--- 跨端对账：%s ---\n' "$sub"
  set +e
  "$PY" -X utf8 "$CHECKER_ARG" "$sub" --root "$PY_ROOT"
  SUB_RC=$?
  set -e
  if [ "$SUB_RC" -ne 0 ]; then
    ro_fail "跨端对账失败：$sub"
    FAILED=1
  fi
done
if [ "$FAILED" -ne 0 ]; then
  exit 1
fi
ro_pass "跨端对账通过（ABI 常量 / Core 公开成员 / 导出面 / 工程契约）"

# ---- ③ 单测真跑 -----------------------------------------------------------
ro_info "运行 TypeScript 单测（node --test，TAP 报告） ..."
set +e
(cd "$TS_DIR" && "$NODE" --test --test-reporter=tap "test/*.test.ts") \
  >"$TMP_DIR/test.tap" 2>&1
TEST_RC=$?
set -e
cat "$TMP_DIR/test.tap"

# **两条独立算法交叉对账 + 空转判定**，交给检查器的 `tap` 子命令
# （与本仓 `check-swift-build.sh` 把 XCTest 输出交给 `check_swift_build.py` 解析的做法一致）。
#
# ⚠️ **不能只看退出码，也不能只看 `# tests N`**：
#   一个**空的**测试文件会被 Node 记成「一条通过的测试」
#   （`ok 1 - empty.test.ts`）→ 两个空文件就是 `# tests 2` → 「跑了 2 个测试」→ 绿。
#   → 必须把「文件级占位」与「真实用例」分开数。
set +e
"$PY" -X utf8 "$CHECKER_ARG" tap \
  --file "$(to_native_path "$TMP_DIR/test.tap")" \
  --tests-dir "$(to_native_path "$TS_DIR/test")" >"$TMP_DIR/tap.summary" 2>&1
TAP_RC=$?
set -e
cat "$TMP_DIR/tap.summary"
TAP_REAL="$(sed -n 's/^REAL=//p' "$TMP_DIR/tap.summary" | tail -1)"
if [ "$TAP_RC" -ne 0 ]; then
  ro_fail "TypeScript 单测判定不通过（见上方 TAP 判定）"
  exit 1
fi
if [ "$TEST_RC" -ne 0 ]; then
  ro_fail "TypeScript 单测失败（退出码 ${TEST_RC}）"
  exit 1
fi
ro_pass "TypeScript 单测通过（真实用例 ${TAP_REAL:-?} 条，退出码 0）"

# ---- ④ golden runner 真跑 --------------------------------------------------
ro_info "运行 TypeScript golden runner（真实冻结向量） ..."
TS_OUT="$TMP_DIR/ts.out"
set +e
(
  cd "$TS_DIR"
  "$NODE" "$TS_DIR/src/golden-runner.ts" \
    --vectors "$(to_native_path "$VECTORS")" \
    --out "$(to_native_path "$TS_OUT")"
) >"$TMP_DIR/golden.stdout" 2>"$TMP_DIR/golden.stderr"
GOLDEN_RC=$?
set -e

if [ -s "$TMP_DIR/golden.stdout" ]; then
  ro_fail "golden runner 往 stdout 写了内容（契约要求 stdout 什么都不输出）"
  sed -n '1,5p' "$TMP_DIR/golden.stdout"
  exit 1
fi
if [ "$GOLDEN_RC" -ne 0 ]; then
  ro_fail "TypeScript golden runner 执行失败（退出码 ${GOLDEN_RC}）"
  sed -n '1,20p' "$TMP_DIR/golden.stderr"
  exit 1
fi
if [ ! -f "$TS_OUT" ]; then
  ro_fail "golden runner 退出码 0 但**没有产出输出文件** —— 入口没触发（这正是最危险的一种失败）"
  exit 1
fi

# 行数必须 == 向量里的用例数（从真源现算，不写死）。
EXPECTED_CASES="$("$PY" -X utf8 -c "
import json, sys
data = json.load(open(sys.argv[1], encoding='utf-8'))
print(sum(len(v.get('cases') or []) for v in data))
" "$(to_native_path "$VECTORS")")"
ACTUAL_LINES="$(wc -l <"$TS_OUT" | tr -d ' ')"
if [ "$ACTUAL_LINES" -ne "$EXPECTED_CASES" ]; then
  ro_fail "golden 输出行数不对：实际 $ACTUAL_LINES 行，向量里有 $EXPECTED_CASES 条用例"
  exit 1
fi
ro_pass "TypeScript golden runner 与冻结向量逐条一致（$ACTUAL_LINES 条用例）"

# ---- ⑤ 类型检查 -----------------------------------------------------------
#
# ⚠️ **入口必须选「包内真实入口」，不能选 `.bin/tsc`**：
#
#    `.bin/*` 是 npm 的**平台相关派生产物**，形态至少三种：
#      · Linux（npm ci）：**符号链接** → `../typescript/bin/tsc`
#      · Windows（npm）：`.cmd` shim + POSIX shell shim
#      · 被 `copytree` 解引用 / 手工拷贝：**普通文件副本**
#
#    副本的内容是 `require('../lib/tsc.js')` —— 这条**相对 require**
#    相对「副本自己所在的目录」解析：
#      · 副本在 `typescript/bin/` → `typescript/lib/tsc.js` ✅
#      · 副本在 `.bin/`           → `node_modules/lib/tsc.js` ❌ **不存在**
#        → node 加载失败 → tsc 退出码 1 → 门禁红
#    → 2026-11-03 CI 首次真跑就栽在这一步：临时树里 Linux 的符号链接
#      被 `copytree` **解引用**成副本 → 类型检查恒定失败 → 自检基线就红。
#      （本机 Windows 装的 `.bin/tsc` 恰好**本来就是**副本 → 症状一模一样。）
#
#    `node_modules/typescript/bin/tsc` 的相对 require 相对**它自己的真实路径**
#    解析 → 永远指向 `typescript/lib/tsc.js` → **与形态无关**。
#
# ⚠️ 另一个坑：直接执行那个 shim 会走 shebang（`#!/usr/bin/env node`）→
#    依赖 **PATH 里有 node**；而 Windows 上 node（nvm4w）常常**不在 PATH**。
#    → 统一用门禁自己找到的 `"$NODE"` 去跑入口。
find_tsc() {
  if [ -f "$TS_DIR/node_modules/typescript/bin/tsc" ]; then
    printf '%s\n' "$TS_DIR/node_modules/typescript/bin/tsc"
    return 0
  fi
  if [ -f "$TS_DIR/node_modules/.bin/tsc" ]; then
    printf '%s\n' "$TS_DIR/node_modules/.bin/tsc"
    return 0
  fi
  if command -v tsc >/dev/null 2>&1; then
    command -v tsc
    return 0
  fi
  return 1
}

TSC="$(find_tsc || true)"
if [ -z "$TSC" ]; then
  if [ "${RO_TYPESCRIPT_REQUIRED:-0}" = "1" ]; then
    ro_fail "找不到 tsc —— 类型检查无法执行（CI 必须先 npm ci）"
    exit 1
  fi
  ro_skip "TypeScript 类型检查跳过：本机没有 tsc"
  ro_note "这一环由 CI 的 **typescript core** job 闭合（它会先 npm ci 再 typecheck）"
  exit 0
fi

ro_info "运行类型检查（tsc --noEmit） ..."
set +e
if [ "$TSC" = "$TS_DIR/node_modules/typescript/bin/tsc" ]; then
  # 用门禁自己找到的 node 去跑入口 →
  #   既不依赖 shim 的 shebang，也不依赖 PATH 里有 node（Windows 上 node 常不在 PATH）。
  (cd "$TS_DIR" && "$NODE" "$(to_native_path "$TSC")" --noEmit)
else
  (cd "$TS_DIR" && "$TSC" --noEmit)
fi
TSC_RC=$?
set -e
if [ "$TSC_RC" -ne 0 ]; then
  ro_fail "TypeScript 类型检查失败（退出码 ${TSC_RC}）"
  exit 1
fi
ro_pass "TypeScript 类型检查通过（tsc --noEmit）"

# ---------------------------------------------------------------------------
# 检查器自检：证明上面那些断言 **真的会红**
# ---------------------------------------------------------------------------
#
# ⚠️ **这里必须用哨兵断开回边**：
#
#   本仓踩过：「门禁调用自己的自检，而自检又调用门禁」= **无限递归**。
#   症状极具误导性：临时树里报
#   `can't open file '.../tools/selftest_xxx.py': No such file or directory`
#   —— 看着像「路径传错了」，实际是**递归把自己套进去了**。
#
#   本自检跑的是 **门禁脚本本身**（因为「空转判定」「golden 无产出判定」
#   这两条断言住在门禁里，不在检查器里），所以门禁 → 自检 → 门禁 → … 会无限套娃。
#   → 用环境变量哨兵：自检调门禁时设 `RO_TS_SELFTEST=0`，门禁见到它就**不再**调自检。
#
# ⚠️ 自检自己也要有「哨兵被摘掉 → 必须报红」的变异覆盖（见 selftest 的 M18）。
SELFTEST="$ROOT/tools/selftest_typescript.py"
if [ "${RO_TS_SELFTEST:-1}" != "1" ]; then
  ro_note "自检内部再调用门禁的那一层，递归到此为止（哨兵 RO_TS_SELFTEST=0）"
  exit 0
fi
# **深度守卫**：哨兵万一失效（例如被人摘掉），这里必须 **当场报红**，
# 而不是让递归无限套娃 —— 后者会挂死，而且症状长得像「路径传错了」。
# → 递归 **有界且响亮**。
#
# ⚠️ 深度守卫必须排在「文件存在」检查 **之前**：
#    哨兵被摘掉时，临时树里根本没有自检脚本 —— 若先查文件，
#    报出来的理由会是「脚本不存在」，那会把人引到**错误的方向**。
if [ "${RO_TS_SELFTEST_DEPTH:-0}" -ge 1 ]; then
  ro_fail "递归进入第二层 —— 哨兵 RO_TS_SELFTEST 失效（门禁自身的缺陷）"
  exit 1
fi
if [ ! -f "$SELFTEST" ]; then
  ro_fail "TypeScript 门禁自检脚本不存在：$(ro_rel "$SELFTEST")"
  exit 1
fi

printf '\n--- TypeScript 门禁自检（变异验证）---\n'
set +e
RO_TS_SELFTEST_DEPTH=1 "$PY" -X utf8 "$SELFTEST"
SELFTEST_RC=$?
set -e
if [ "$SELFTEST_RC" -ne 0 ]; then
  ro_fail "TypeScript 门禁自检未通过 —— 上面那次「全绿」不可信"
  exit 1
fi
ro_pass "TypeScript 门禁自检通过（每条变异都验证过会红）"

exit 0
