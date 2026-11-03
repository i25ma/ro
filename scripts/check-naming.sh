#!/usr/bin/env bash
# =============================================================================
# 命名守卫（RO 公开仓）
#
# 这道门禁闭合四件事
# ------------------
#   A. **Swift 模块名 ≠ 顶层类型名** —— 对 Package.swift 推导出的每一个 target。
#      2026-10-31 第三次真跑（iOS）的首因：模块 `RoCore` 里**又有一个顶层
#      枚举也叫 `RoCore`** → `.swiftinterface` 的模块限定名被同名类型遮蔽 →
#      interface 往返失败：
#          'RoTrigger' is not a member type of enum 'RoCore.RoCore'
#   B. **旧模块名零残留** —— Package.swift / 目录 / `import` 三处都不许留。
#   C. **改名台账 ↔ Package.swift 对账** —— 台账不许漂。
#   D. **三端类型名一致且未变** —— Swift / Kotlin / TypeScript 逐端点名。
#
# 为什么需要它
# ------------
# 「模块名 == 顶层类型名」是本仓的一种**写法习惯**，不是一处手滑
# → 它需要一道**机械守卫**，而不是靠人的记性。
#
# 2026-11-05 已处置：Swift 的**模块名**改成 `RoCoreKit` / `RoAdapterKit`，
# **三端的类型名一个都没动**。这道守卫守的就是这次处置的**边界**。
#
# ⚠️ **「已登记的冲突」≠ 豁免**
#   守卫当年抓出模块 `RoTelemetry` 里还有一个 `public final class RoTelemetry`
#   （第三处同形冲突，2026-11-05 改名扫描时漏掉的，**早于**那次改名）。
#   它随后**一并改名**（`RoTelemetry` → `RoTelemetryKit`）→ 现在一处都不剩。
#   → 守卫的「已知冲突」表（`tools/check_naming.py` 的 `KNOWN_CONFLICTS`）是**空的**。
#   → 将来若再出现同形的冲突：**未登记**的一律**判红**；
#     登记的必须写明「为什么不判红」，且**位置对不上也判红**。
#
# 用法
# ----
#   scripts/check-naming.sh [仓库根目录]
#
# 环境变量：
#   RO_PYTHON=...   指定 Python 3 解释器
#
# 失败方式
# --------
#   任一断言失败 → 打印 [FAIL] 并以非 0 退出码结束。
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/common.sh
. "$SCRIPT_DIR/lib/common.sh"

ROOT="${1:-$RO_REPO_ROOT}"
CHECKER="$ROOT/tools/check_naming.py"

if [ ! -d "$ROOT" ]; then
  ro_fail "仓库根目录不存在: $ROOT"
  exit 1
fi
if [ ! -f "$CHECKER" ]; then
  ro_fail "命名守卫检查器不存在: $CHECKER"
  exit 1
fi

PY="$(ro_need_python)"

# 路径转换：Windows 上的 Git Bash（MSYS）给出的路径形如 /d/workspace/...，
# 但 Windows 版 Python **不认**这种形式——它只认 D:\workspace\...。
to_native_path() {
  if command -v cygpath >/dev/null 2>&1; then
    cygpath -w "$1"
  else
    printf '%s' "$1"
  fi
}

# ---- ⓪ CI 接线断言（放最前面：坏接线要**快速**失败）-------------------------
ro_info "断言 CI 接线 ..."
set +e
"$PY" -X utf8 "$(to_native_path "$CHECKER")" wiring --root "$(to_native_path "$ROOT")"
WIRING_RC=$?
set -e
if [ "$WIRING_RC" -ne 0 ]; then
  ro_fail "CI 接线断言失败 —— 这道门禁没接进流水线（CI 不跑 = 这道守卫的价值少一半）"
  exit 1
fi
ro_pass "CI 接线断言通过"

# ---- 断言组 -----------------------------------------------------------------
ro_info "运行命名守卫（模块名 ≠ 顶层类型名 / 旧名零残留 / 台账对账 / 三端类型名） ..."
set +e
"$PY" -X utf8 "$(to_native_path "$CHECKER")" --root "$(to_native_path "$ROOT")"
RC=$?
set -e
if [ "$RC" -ne 0 ]; then
  ro_fail "命名守卫未通过 —— 见上方逐条 [FAIL]（模块名 == 顶层类型名 / 旧名残留 / 台账漂移）"
  exit 1
fi
ro_pass "命名守卫通过（模块名 ≠ 顶层类型名 / 旧名零残留 / 三端类型名未变）"

# ---------------------------------------------------------------------------
# 检查器自检：证明上面那些断言 **真的会红**
# ---------------------------------------------------------------------------
#
# ⚠️ **哨兵**：自检只跑**检查器**（纯 Python），不会回调本脚本 → 本来不会递归。
#   但哨兵仍然留着 —— 将来自检若改成跑门禁脚本，递归会立刻套娃。
#   而**哨兵本身也要有变异覆盖**（见 selftest 的最后一条），否则它会被无声摘掉。
SELFTEST="$ROOT/tools/selftest_naming.py"
if [ "${RO_NAMING_SELFTEST:-1}" != "1" ]; then
  ro_note "自检内部再调用门禁的那一层，递归到此为止（哨兵 RO_NAMING_SELFTEST=0）"
  exit 0
fi
if [ "${RO_NAMING_SELFTEST_DEPTH:-0}" -ge 1 ]; then
  ro_fail "递归进入第二层 —— 哨兵 RO_NAMING_SELFTEST 失效（门禁自身的缺陷）"
  exit 1
fi
if [ ! -f "$SELFTEST" ]; then
  ro_fail "命名守卫自检脚本不存在：$(ro_rel "$SELFTEST")"
  exit 1
fi

printf '\n--- 命名守卫自检（变异验证）---\n'
set +e
RO_NAMING_SELFTEST_DEPTH=1 "$PY" -X utf8 "$(to_native_path "$SELFTEST")" \
  --root "$(to_native_path "$ROOT")"
SELFTEST_RC=$?
set -e
if [ "$SELFTEST_RC" -ne 0 ]; then
  ro_fail "命名守卫自检未通过 —— 上面那次「全绿」不可信"
  exit 1
fi
ro_pass "命名守卫自检通过（每条变异都验证过会红）"

exit 0
