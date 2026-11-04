#!/usr/bin/env bash
# =============================================================================
# check-web-adapters.sh —— Web 端适配器（TypeScript）门禁（主计划 T7.5）
#
# ## 它闭合六件事
# ------------------
#   ⓪  CI 接线：断言 `ci.yml` 与 `scripts/run-all.sh` 里**各恰好一处**调用了它。
#   ①  枚举表：`spec/sdk-enum.json` / `spec/adapter-enum.json` 自洽，
#       且 **web 平台这一族真的存在**（每个 web SDK 都有 `platform=web` 的初始化锚点）。
#   ②  三方对账：**目录名 ↔ 枚举表 ↔ 源码里的 `sdk_id` 常量**，
#       外加「枚举表里登记的初始化锚点，源码里必须真的调」+「SPI 全仓唯一真源」。
#   ③  适配器红线扫描（`spec/adapter-interface.md` §5.1 的 R1–R5）。
#   ④  单测真跑（三个包：两个适配器 + 编排端到端）+ 类型检查。
#   ⑤  变异自检：注入缺陷 → 上面每一轮都必须报红**并点名正确的理由**。
#
# ## 为什么 §5.1 的红线要**机械**守住
# ----------------------------------
# 规范不会自己报警。红线的形状是「**写了就错，但看不出来**」：
#
# | 红线 | 违反的后果 | 为什么看不出来 |
# |---|---|---|
# | R1 不得自行判断同意状态 | 出现**第二个门闩** | 代码照常跑，只是「同意前也初始化了」 |
# | R2 不得读取系统时钟 | 适配器与 Core 的时间基准分叉 | 数值看起来都对，只是不可比 |
# | R3 不得自己发网络请求 | 「未同意时零请求」这条验收直接失效 | 请求照发，只是「早了一点」 |
# | R4 不得按 `sdk_id` 分支 | 排期决策被写进公开仓 | 行为正常，但边界破了 |
# | R5 不得调用别的 SDK | SDK 之间的顺序绕过 `dependsOn` | 两个 SDK 都初始化了，只是顺序错了 |
#
# → 每一条都必须在**提交前**就红，而不是等客户投诉。
#
# ## ⚠️ 为什么红线只扫 `src/`
# -------------------------
# 红线是关于**出货代码**的约束。`test/` 是开发期代码：它**应该**能自由地谈论
# 「同意」「时钟」「网络」（比如断言「适配器不读时钟」的那个测试本身就得提到时钟）。
# → 扫 `test/` 只会制造误报，而**会误报的门禁比没有门禁更坏**：
#   被人忽略的门禁，连真漂移也一起放过。
#
# ## ⚠️ 为什么扫描前必须剥掉注释
# ------------------------------
# 注释里出现 `consent` / `Date.now` 是**合法的说明文字**，
# 而「源码里真的用了」才是缺陷。不剥就会误报 —— 而误报的门禁会被忽略。
# → 剥注释由 `tools/tsscan.py` **单独一份实现**（不重复定义第二遍）。
#
# 用法
# ----
#   scripts/check-web-adapters.sh [仓库根目录]
#
# 环境变量：
#   RO_PYTHON=...   指定 Python 3 解释器
#   RO_NODE=...     指定 node 可执行文件（不给就在 PATH 与常见安装位置里找）
#   RO_WEB_REQUIRED=1  缺 node 时算**失败**而不是跳过（CI 用）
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
WEB_DIR="$ROOT/adapters/adapters-web"
SPI_DIR="$ROOT/adapters/adapter-api-ts"
CHECKER="$ROOT/tools/check_web_adapters.py"
TS_CHECKER="$ROOT/tools/check_typescript.py"
SELFTEST="$ROOT/tools/selftest_web_adapters.py"

if [ ! -d "$ROOT" ]; then
  ro_fail "仓库根目录不存在: $ROOT"
  exit 1
fi
if [ ! -d "$WEB_DIR" ]; then
  ro_fail "找不到 Web 适配器目录: $WEB_DIR"
  exit 1
fi
if [ ! -d "$SPI_DIR" ]; then
  ro_fail "找不到 TypeScript 适配器 SPI: $SPI_DIR"
  exit 1
fi
if [ ! -f "$CHECKER" ]; then
  ro_fail "找不到门禁检查器: tools/check_web_adapters.py"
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
  if [ "${RO_WEB_REQUIRED:-0}" = "1" ]; then
    ro_fail "找不到 node —— Web 适配器门禁无法执行（CI 必须有 Node）"
    exit 1
  fi
  ro_skip "Web 适配器门禁跳过：本机没有 Node"
  ro_note "这一环由 CI 的 **typescript core** job 闭合（它会 setup-node）"
  exit 0
fi
ro_note "node: $NODE ($("$NODE" --version))"

TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT

# ---- ① 枚举表 ---------------------------------------------------------------
ro_info "枚举表检查（自洽 + web 平台这一族真的存在） ..."
set +e
"$PY" -X utf8 "$CHECKER_ARG" tables --root "$PY_ROOT"
TABLES_RC=$?
set -e
if [ "$TABLES_RC" -ne 0 ]; then
  ro_fail "枚举表检查失败 —— 表与实现对不上"
  exit 1
fi
ro_pass "枚举表检查通过"

# ---- ② 三方对账 -------------------------------------------------------------
ro_info "三方对账（目录名 ↔ 枚举表 ↔ 源码里的 sdk_id + 初始化锚点 + SPI 唯一真源） ..."
set +e
"$PY" -X utf8 "$CHECKER_ARG" impl --root "$PY_ROOT"
IMPL_RC=$?
set -e
if [ "$IMPL_RC" -ne 0 ]; then
  ro_fail "三方对账失败 —— 目录、枚举表与源码三者对不上"
  exit 1
fi
ro_pass "三方对账通过"

# ---- ③ 适配器红线 -----------------------------------------------------------
ro_info "适配器红线扫描（R1 同意 / R2 时钟 / R3 网络 / R4 按编号分支 / R5 调别的 SDK） ..."
set +e
"$PY" -X utf8 "$CHECKER_ARG" redlines --root "$PY_ROOT"
REDLINES_RC=$?
set -e
if [ "$REDLINES_RC" -ne 0 ]; then
  ro_fail "适配器红线扫描失败 —— 有适配器越过了 §5.1 的硬约束"
  exit 1
fi
ro_pass "适配器红线扫描通过"

# ---- ④ 单测真跑 + 类型检查 --------------------------------------------------
#
# ⚠️ **三个包都要跑**：
#   · 两个适配器包 —— 各自的调用形态与失败路径；
#   · `adapters/adapters-web/` —— **「初始化时机可编排」的端到端用例**
#     （它证明的是「计划 + Core + 适配器」合在一起的行为，
#      前两个包证不了这件事）。
#
# ⚠️ **不能只看退出码，也不能只看 `# tests N`**：
#   一个**空的**测试文件会被 Node 记成「一条通过的测试」
#   （`ok 1 - empty.test.ts`）→ 两个空文件就是「跑了 2 个测试」→ 绿。
#   → 复用 `tools/check_typescript.py tap` 的判定（它把「文件级占位」与
#     「真实用例」分开数，并用**两条独立算法**交叉对账）。
run_suite() {
  local label="$1"
  local dir="$2"
  local tap_file="$3"
  local test_rc

  ro_info "运行 $label 的单测（node --test，TAP 报告） ..."
  set +e
  (cd "$dir" && "$NODE" --test --test-reporter=tap "test/*.test.ts") \
    >"$tap_file" 2>&1
  test_rc=$?
  set -e
  cat "$tap_file"

  set +e
  "$PY" -X utf8 "$(to_native_path "$TS_CHECKER")" tap \
    --file "$(to_native_path "$tap_file")" \
    --tests-dir "$(to_native_path "$dir/test")" >"$tap_file.summary" 2>&1
  local tap_rc=$?
  set -e
  cat "$tap_file.summary"
  local real
  real="$(sed -n 's/^REAL=//p' "$tap_file.summary" | tail -1)"

  if [ "$tap_rc" -ne 0 ]; then
    ro_fail "$label 单测判定不通过（见上方 TAP 判定）"
    exit 1
  fi
  if [ "$test_rc" -ne 0 ]; then
    ro_fail "$label 单测失败（退出码 ${test_rc}）"
    exit 1
  fi
  if [ -z "$real" ] || [ "$real" -eq 0 ]; then
    ro_fail "$label 单测**一个真实用例都没有** —— 空转不算通过"
    exit 1
  fi
  ro_pass "$label 单测通过（真实用例 ${real} 条，退出码 0）"
}

run_suite "@ro/adapter-ga4-web" \
  "$WEB_DIR/ro-adapter-ga4-web" "$TMP_DIR/ga4.tap"
run_suite "@ro/adapter-facebook-pixel-web" \
  "$WEB_DIR/ro-adapter-facebook-pixel-web" "$TMP_DIR/fb.tap"
run_suite "Web 适配器编排端到端" \
  "$WEB_DIR" "$TMP_DIR/orchestration.tap"

# ---- ④b 类型检查 ------------------------------------------------------------
#
# ⚠️ **入口必须选「包内真实入口」，不能选 `.bin/tsc`**：
#    `.bin/*` 是 npm 的**平台相关派生产物**（Linux 符号链接 / Windows cmd shim /
#    被拷贝或解引用后的普通副本），它内部那条 `require('../lib/tsc.js')` 的
#    **解析基准是「文件自己所在的目录」** → 副本落在 `.bin/` 就找不到
#    `node_modules/lib/tsc.js` → 加载失败（2026-11-03 CI 首次真跑踩到）。
#    `node_modules/typescript/bin/tsc` 的相对 require 相对**它自己的真实路径**解析
#    → 与形态无关。
#
# ⚠️ **这些包不装自己的 devDependencies** —— 它们**零运行时依赖**，
#    而 `typescript` / `@types/node` 只在类型检查时用一次。
#    → 复用 `core/typescript` 那一份（那个包已经在 CI 里 `npm ci` 过了）。
#    本机没有它时**显式 SKIP**，并点名由 CI 闭合 —— 不假装通过。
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
  ro_skip "Web 适配器类型检查跳过：本机没有 tsc"
  ro_note "这一环由 CI 的 **typescript core** job 闭合（它会先 npm ci 再跑本门禁）"
else
  for tsconfig in \
    "$SPI_DIR/tsconfig.json" \
    "$WEB_DIR/ro-adapter-ga4-web/tsconfig.json" \
    "$WEB_DIR/ro-adapter-facebook-pixel-web/tsconfig.json" \
    "$WEB_DIR/tsconfig.json"; do
    if [ ! -f "$tsconfig" ]; then
      ro_fail "找不到 tsconfig: $(ro_rel "$tsconfig")"
      exit 1
    fi
    ro_info "类型检查：$(ro_rel "$tsconfig") ..."
    set +e
    (cd "$(dirname "$tsconfig")" && "$NODE" "$(to_native_path "$TSC")" --noEmit -p tsconfig.json)
    TSC_RC=$?
    set -e
    if [ "$TSC_RC" -ne 0 ]; then
      ro_fail "类型检查失败：$(ro_rel "$tsconfig")（退出码 ${TSC_RC}）"
      exit 1
    fi
  done
  ro_pass "三个包的类型检查通过（tsc --noEmit）"
fi

# ---------------------------------------------------------------------------
# ⑤ 变异自检：证明上面那些断言 **真的会红**
# ---------------------------------------------------------------------------
#
# ⚠️ **这里必须用哨兵断开回边**：
#   本自检会调门禁的**检查器**（不调门禁脚本本身）→ 不会无限递归。
#   但仍要防「哨兵失效 → 无限套娃」—— 深度守卫当场报红，而不是挂死。
if [ "${RO_WEB_SELFTEST:-1}" != "1" ]; then
  ro_note "自检内部再调用门禁的那一层，递归到此为止（哨兵 RO_WEB_SELFTEST=0）"
  exit 0
fi
if [ "${RO_WEB_SELFTEST_DEPTH:-0}" -ge 1 ]; then
  ro_fail "递归进入第二层 —— 哨兵 RO_WEB_SELFTEST 失效（门禁自身的缺陷）"
  exit 1
fi
if [ ! -f "$SELFTEST" ]; then
  ro_fail "门禁自检脚本不存在：$(ro_rel "$SELFTEST")"
  exit 1
fi

printf '\n--- Web 适配器门禁自检（变异验证）---\n'
set +e
RO_NODE="$NODE" RO_WEB_SELFTEST_DEPTH=1 "$PY" -X utf8 "$(to_native_path "$SELFTEST")"
SELFTEST_RC=$?
set -e
if [ "$SELFTEST_RC" -ne 0 ]; then
  ro_fail "Web 适配器门禁自检未通过 —— 上面那次「全绿」不可信"
  exit 1
fi
ro_pass "Web 适配器门禁自检通过（每条变异都验证过会红）"

exit 0
