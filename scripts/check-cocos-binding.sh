#!/usr/bin/env bash
# =============================================================================
# check-cocos-binding.sh —— `@ro/cocos` 绑定包门禁（主计划 T7.3）
#
# ## 它闭合六件事
# ------------------
#   ⓪  CI 接线：断言 `ci.yml` 里**恰好一处**调用了这道门禁，
#       **并且** `scripts/check-plan-vectors.sh --only kotlin` / `--only swift`
#       也**各恰好一处**（那两端在**它们自己的** CI 作业里跑自己的 runner）。
#   ①  参考实现 ↔ 冻结向量：`tools/gen_plan_vectors.py --check`
#       （Python 参考**编码器**重新生成一遍，与仓里的向量文件逐字段比对；
#        顺带跑它自带的文档自检 —— 含「22 条拒绝分支每一条都要被覆盖过」）。
#   ②  **跨端对账**：TS 解码器解出来的结果 ↔ 冻结 `expect`。
#       ⚠️ **这里只跑 TS 一端**（TS 是这个包自己的那一半）——
#       Kotlin / Swift 两端由 `scripts/check-plan-vectors.sh --only <端>`
#       在**它们自己的** CI 作业里跑；**端际互比**由同一脚本的 `--only all`
#       在本地跑（三端都在本机时才有意义）。
#   ③  plan 布局常量四方对账：Python 参考实现 ↔ Kotlin ↔ Swift ↔ TypeScript。
#   ④  包契约：`package.json` 的形状 + `src/` 的「零原生桥」静态扫描。
#   ⑤  TS 单测真跑（并断言**真的跑了测试** —— 退出码 0 ≠ 跑了测试）。
#   ⑥  变异自检：注入缺陷 → 上面每一轮都必须报红**并点名正确的理由**。
#
# ⚠️ **为什么 ② 要单列一层，而不是「让各端自己测自己」**
#   TS 端如果只用「TS 构造器 → TS 解码器」自测，它证明的只是
#   「TS 跟自己一致」—— 而 TS 编码侧的布局理解与 Python 参考编码器**不一致**时，
#   它照样全绿。
#   → ② 把 **Python 编码出来的字节**喂给 **TS 解码器**，再拿结果与契约对账。
#   ⚠️ **这条检查第一次真跑就抓到 4 处真缺陷**（全在参考编码器那一侧）：
#      「`entry_count = 33` 越界」那条向量实际编码的是 `entry_count = 1`
#      （`entry_count` 参数**根本没接上**）；
#      「`requires_mask` 含未知位」那条向量实际编码出的是**合法**掩码；
#      另两条的期望关键词与字节**实际命中的分支**对不上。
#      → 没有 ② 的话，TS 解码器会被**改成**去迎合错误的期望值。
#
# ⚠️ **顺序：静态对账在运行时检查之前**
#   「常量漂了」这件事，静态对账能精确点名
#   （`header_size 各端不一致：kotlin=96, swift=96, typescript=88`），
#   而运行时只会笼统地说「对不上」。
#   → **先跑便宜且诊断精确的那一半**，再跑运行时那一半。
#
# 用法
# ----
#   scripts/check-cocos-binding.sh [仓库根目录]
#
# 环境变量：
#   RO_PYTHON=...   指定 Python 3 解释器
#   RO_NODE=...     指定 node 可执行文件（不给就在 PATH 与常见安装位置里找）
#   RO_COCOS_REQUIRED=1  缺 node 时算**失败**而不是跳过（CI 用）
#
# 失败方式
# --------
#   任一环节失败 → 打印 [FAIL] 并以非 0 退出码结束。
#   缺 node → 该环节 [SKIP]，并说明由哪个 CI job 闭合。
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/common.sh
. "$SCRIPT_DIR/lib/common.sh"

ROOT="${1:-$RO_REPO_ROOT}"
PKG_DIR="$ROOT/core/bindings/cocos"
VECTORS="$ROOT/golden/plan/vectors.json"
GENERATOR="$ROOT/tools/gen_plan_vectors.py"
CHECKER="$ROOT/tools/check_cocos_binding.py"
TS_CHECKER="$ROOT/tools/check_typescript.py"
SELFTEST="$ROOT/tools/selftest_cocos_binding.py"

if [ ! -d "$ROOT" ]; then
  ro_fail "仓库根目录不存在: $ROOT"
  exit 1
fi
if [ ! -d "$PKG_DIR" ]; then
  ro_fail "找不到 @ro/cocos 包目录: $PKG_DIR"
  exit 1
fi
if [ ! -f "$VECTORS" ]; then
  ro_fail "找不到 plan 冻结向量文件: $VECTORS"
  exit 1
fi
if [ ! -f "$CHECKER" ]; then
  ro_fail "找不到门禁检查器: tools/check_cocos_binding.py"
  exit 1
fi
if [ ! -f "$GENERATOR" ]; then
  ro_fail "找不到参考实现: tools/gen_plan_vectors.py"
  exit 1
fi

PY="$(ro_need_python)"

# 路径转换：Windows 上的 Git Bash（MSYS）给出的路径形如 /d/workspace/...，
# 但 Windows 版 Node / Python **不认**这种形式——它们只认 D:\workspace\...。
to_native_path() {
  if command -v cygpath >/dev/null 2>&1; then
    cygpath -w "$1"
  else
    printf '%s' "$1"
  fi
}

PY_ROOT="$(to_native_path "$ROOT")"
CHECKER_ARG="$(to_native_path "$CHECKER")"
GENERATOR_ARG="$(to_native_path "$GENERATOR")"
VECTORS_ARG="$(to_native_path "$VECTORS")"

# ---- ⓪ CI 接线断言（放最前面：坏接线要**快速**失败）-------------------------
ro_info "断言 CI 接线 ..."
set +e
"$PY" -X utf8 "$CHECKER_ARG" wiring --root "$PY_ROOT"
WIRING_RC=$?
set -e
if [ "$WIRING_RC" -ne 0 ]; then
  ro_fail "CI 接线断言失败 —— 这道门禁没接进流水线（它的价值有一半在 CI）"
  exit 1
fi
ro_pass "CI 接线断言通过"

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
  if [ "${RO_COCOS_REQUIRED:-0}" = "1" ]; then
    ro_fail "找不到 node —— @ro/cocos 门禁无法执行（CI 必须有 Node）"
    exit 1
  fi
  ro_skip "@ro/cocos 门禁跳过：本机没有 Node"
  ro_note "这一环由 CI 的 **typescript core** job 闭合（它会 setup-node）"
  exit 0
fi
ro_note "node: $NODE ($("$NODE" --version))"

TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT

# ---- ① 参考实现 ↔ 冻结向量 --------------------------------------------------
ro_info "运行参考实现自检（gen_plan_vectors.py --check） ..."
set +e
"$PY" -X utf8 "$GENERATOR_ARG" --check
GEN_RC=$?
set -e
if [ "$GEN_RC" -ne 0 ]; then
  ro_fail "plan 参考实现自检未通过（仓里的向量文件与生成器算出来的不一致）"
  exit 1
fi
ro_pass "plan 参考实现 ↔ 冻结向量一致"

# ---- ② 跨端对账（TS 解码器 ↔ 冻结 expect）----------------------------------
ro_info "运行 plan runner（TS 解码器读真实冻结向量） ..."
REPORT="$TMP_DIR/plan-report.jsonl"
set +e
(
  cd "$PKG_DIR"
  "$NODE" "$PKG_DIR/tools/plan-runner.ts" \
    --vectors "$VECTORS_ARG" \
    --out "$(to_native_path "$REPORT")"
) >"$TMP_DIR/runner.stdout" 2>"$TMP_DIR/runner.stderr"
RUNNER_RC=$?
set -e

if [ -s "$TMP_DIR/runner.stdout" ]; then
  ro_fail "plan runner 往 stdout 写了内容（契约要求 stdout 什么都不输出）"
  sed -n '1,5p' "$TMP_DIR/runner.stdout"
  exit 1
fi
if [ "$RUNNER_RC" -ne 0 ]; then
  ro_fail "plan runner 执行失败（退出码 ${RUNNER_RC}）"
  sed -n '1,20p' "$TMP_DIR/runner.stderr"
  exit 1
fi
if [ ! -f "$REPORT" ]; then
  ro_fail "plan runner 退出码 0 但**没有产出输出文件** —— 入口没触发（这正是最危险的一种失败）"
  exit 1
fi

# ---- ②b 与冻结契约对账（**各端报告可以有多份**）----------------------------
#
# ⚠️ **传多份 --report**：检查器会把每份报告各自与冻结 `expect` 对账，
#    **并且**让各端之间再逐条互比 ——
#    「两端一致地错」只有靠**端与端互比**才抓得到。
#
# ⚠️ **这里只交 TS 一份** —— 这道门禁在 CI 的 **typescript core** 作业里跑，
#    那个作业**既没有 JDK、也没有 Swift 工具链** → Kotlin / Swift 那两端
#    在这里永远是 SKIP（而且让这个作业去跑一次 Gradle / Swift 构建
#    = 白烧额度 + 多一个失败面）。
#    → 那两端由 `scripts/check-plan-vectors.sh --only <端>`
#    在**它们自己的** CI 作业里跑；**端际互比**由同一脚本的 `--only all`
#    在本地跑（三端都在本机时才有意义）。
set +e
"$PY" -X utf8 "$CHECKER_ARG" vectors \
  --root "$PY_ROOT" \
  --report "$(to_native_path "$REPORT")"
VECTORS_RC=$?
set -e
if [ "$VECTORS_RC" -ne 0 ]; then
  ro_fail "跨端对账未通过 —— TS 解码器与冻结契约对不上（或契约本身坏了）"
  exit 1
fi
ro_pass "跨端对账通过（TS 解码器逐条复现冻结向量）"

# ---- ③ plan 布局常量四方对账 -----------------------------------------------
ro_info "plan 布局常量四方对账（Python ↔ Kotlin ↔ Swift ↔ TypeScript） ..."
set +e
"$PY" -X utf8 "$CHECKER_ARG" constants --root "$PY_ROOT"
CONST_RC=$?
set -e
if [ "$CONST_RC" -ne 0 ]; then
  ro_fail "plan 布局常量对账失败 —— 某一端的布局常量漂了"
  exit 1
fi
ro_pass "plan 布局常量四方对账通过"

# ---- ④ 包契约 + 零原生桥 ---------------------------------------------------
ro_info "包契约检查（零运行时依赖 / 零原生桥 / 不依赖 cc） ..."
set +e
"$PY" -X utf8 "$CHECKER_ARG" package --root "$PY_ROOT"
PACKAGE_RC=$?
set -e
if [ "$PACKAGE_RC" -ne 0 ]; then
  ro_fail "包契约检查失败 —— 包的形状变了（依赖 / 原生桥 / cc 模块）"
  exit 1
fi
ro_pass "包契约检查通过"

# ---- ④b 类型检查 -----------------------------------------------------------
#
# ⚠️ **入口必须选「包内真实入口」，不能选 `.bin/tsc`**：
#    `.bin/*` 是 npm 的**平台相关派生产物**（Linux 符号链接 / Windows cmd shim /
#    被拷贝或解引用后的普通副本），它内部那条 `require('../lib/tsc.js')` 的
#    **解析基准是「文件自己所在的目录」** → 副本落在 `.bin/` 就找不到
#    `node_modules/lib/tsc.js` → 加载失败（2026-11-03 CI 首次真跑踩到）。
#    `node_modules/typescript/bin/tsc` 的相对 require 相对**它自己的真实路径**解析
#    → 与形态无关。
#
# ⚠️ **本包不装自己的 devDependencies** —— 它**零运行时依赖**，
#    而 `typescript` 只在类型检查时用一次。
#    → 复用 `core/typescript` 那一份（那个包已经在 CI 里 `npm ci` 过了）。
#    本机没有它时**显式 SKIP**，并点名由 CI 闭合 —— 不假装通过。
#
# ⚠️ `tsconfig.json` 只 `include` `src/**`：
#    · `src/` 是**要被游戏加载**的代码 → 不许依赖任何 Node 类型；
#    · `test/` 与 `tools/` 需要 `@types/node`，那属于**开发期**，不进这个门禁。
find_tsc() {
  local candidate
  for candidate in \
    "$ROOT/core/typescript/node_modules/typescript/bin/tsc" \
    "$ROOT/core/bindings/cocos/node_modules/typescript/bin/tsc"; do
    if [ -f "$candidate" ]; then
      printf '%s\n' "$candidate"
      return 0
    fi
  done
  if command -v tsc >/dev/null 2>&1; then
    command -v tsc
    return 0
  fi
  return 1
}

TSC="$(find_tsc || true)"
if [ -z "$TSC" ]; then
  ro_skip "@ro/cocos 类型检查跳过：本机没有 tsc"
  ro_note "这一环由 CI 的 **typescript core** job 闭合（它会先 npm ci 再跑本门禁）"
else
  ro_info "运行类型检查（tsc --noEmit） ..."
  set +e
  (cd "$PKG_DIR" && "$NODE" "$(to_native_path "$TSC")" --noEmit -p tsconfig.json)
  TSC_RC=$?
  set -e
  if [ "$TSC_RC" -ne 0 ]; then
    ro_fail "@ro/cocos 类型检查失败（退出码 ${TSC_RC}）"
    exit 1
  fi
  ro_pass "@ro/cocos 类型检查通过（tsc --noEmit）"
fi

# ---- ⑤ TS 单测真跑 ---------------------------------------------------------
ro_info "运行 @ro/cocos 单测（node --test，TAP 报告） ..."
set +e
(cd "$PKG_DIR" && "$NODE" --test --test-reporter=tap "test/*.test.ts") \
  >"$TMP_DIR/test.tap" 2>&1
TEST_RC=$?
set -e
cat "$TMP_DIR/test.tap"

# ⚠️ **不能只看退出码，也不能只看 `# tests N`**：
#   一个**空的**测试文件会被 Node 记成「一条通过的测试」
#   （`ok 1 - empty.test.ts`）→ 两个空文件就是「跑了 2 个测试」→ 绿。
#   → 复用 `tools/check_typescript.py tap` 的判定（它把「文件级占位」与
#     「真实用例」分开数，并用**两条独立算法**交叉对账）。
set +e
"$PY" -X utf8 "$(to_native_path "$TS_CHECKER")" tap \
  --file "$(to_native_path "$TMP_DIR/test.tap")" \
  --tests-dir "$(to_native_path "$PKG_DIR/test")" >"$TMP_DIR/tap.summary" 2>&1
TAP_RC=$?
set -e
cat "$TMP_DIR/tap.summary"
TAP_REAL="$(sed -n 's/^REAL=//p' "$TMP_DIR/tap.summary" | tail -1)"
if [ "$TAP_RC" -ne 0 ]; then
  ro_fail "@ro/cocos 单测判定不通过（见上方 TAP 判定）"
  exit 1
fi
if [ "$TEST_RC" -ne 0 ]; then
  ro_fail "@ro/cocos 单测失败（退出码 ${TEST_RC}）"
  exit 1
fi
ro_pass "@ro/cocos 单测通过（真实用例 ${TAP_REAL:-?} 条，退出码 0）"

# ---------------------------------------------------------------------------
# ⑥ 变异自检：证明上面那些断言 **真的会红**
# ---------------------------------------------------------------------------
#
# ⚠️ **这里必须用哨兵断开回边**：
#   本自检会调门禁的**检查器**（不调门禁脚本本身）→ 不会无限递归。
#   但仍要防「哨兵失效 → 无限套娃」—— 深度守卫当场报红，而不是挂死。
if [ "${RO_COCOS_SELFTEST:-1}" != "1" ]; then
  ro_note "自检内部再调用门禁的那一层，递归到此为止（哨兵 RO_COCOS_SELFTEST=0）"
  exit 0
fi
if [ "${RO_COCOS_SELFTEST_DEPTH:-0}" -ge 1 ]; then
  ro_fail "递归进入第二层 —— 哨兵 RO_COCOS_SELFTEST 失效（门禁自身的缺陷）"
  exit 1
fi
if [ ! -f "$SELFTEST" ]; then
  ro_fail "门禁自检脚本不存在：$(ro_rel "$SELFTEST")"
  exit 1
fi

printf '\n--- @ro/cocos 门禁自检（变异验证）---\n'
set +e
RO_NODE="$NODE" RO_COCOS_SELFTEST_DEPTH=1 "$PY" -X utf8 "$(to_native_path "$SELFTEST")"
SELFTEST_RC=$?
set -e
if [ "$SELFTEST_RC" -ne 0 ]; then
  ro_fail "@ro/cocos 门禁自检未通过 —— 上面那次「全绿」不可信"
  exit 1
fi
ro_pass "@ro/cocos 门禁自检通过（每条变异都验证过会红）"

exit 0
