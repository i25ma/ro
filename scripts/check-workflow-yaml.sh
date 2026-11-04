#!/usr/bin/env bash
# =============================================================================
# check-workflow-yaml.sh —— workflow 文件可解析性门禁 + 守卫自检
#
# ## 它管什么
# ----------
# `.github/workflows/*.yml` 能不能**被 YAML 解析**，以及解析出来有没有作业。
#
# 为什么它是**硬门禁**而不是「顺手检查一下」：
# 本仓真的踩过 —— `ci.yml` 里有一行
#
#     - name: @ro/cocos 绑定包（跨端对账 + 包契约 + 变异自检）
#
# `@` 在 YAML 里是**保留指示符**，不能作为 plain scalar 的开头 →
# **整个 ci.yml 无法被 YAML 解析**。而这件事的后果是**全线静默**的：
#
#   * GitHub Actions 在**加载阶段**就拒绝这个 workflow →
#     **一个作业都不会跑**（fmt / clippy / test / 边界断言…全部失效）；
#   * 本地 `scripts/run-all.sh` 照常全绿 →
#     **「本地绿」与「CI 绿」在结果上完全一样**，没有任何东西提示两者不一致；
#   * 那行字**看起来**完全正常，`git diff` 里也只是一行普通文本。
#
# 换句话说：**门禁的接线本身坏掉时，门禁不会告诉你**——
# 而这正是最需要门禁的那种场景。
#
# ## 为什么还要跑自检
# ------------------
# 守卫自己全绿**不等于**它真的会红。一条从没被触发过的检查，
# 和一条根本没有的检查，在结果上长得一模一样。
#
# 自检里 W2 用例就是**本仓真实踩过的那一行**：
# 注入 `- name: @ro/cocos ...` → 守卫必须当场报红**并点名文件与字符**。
#
# 另外钉死两条容易出的错：
#   * **空集合必须报红** —— 一个 workflow 文件都没有 = 守卫空转，不算通过；
#   * **重复的映射键必须报红** —— GitHub 的解析器对它报错，
#     而 PyYAML 默认「后者覆盖前者」**静默**吞掉。
#
# 用法
# ----
#   scripts/check-workflow-yaml.sh [仓库根目录]
#   环境变量：
#     RO_PYTHON=...            指定 Python 3 解释器
#     RO_WORKFLOW_REQUIRED=1   缺 PyYAML 时**不许**跳过（CI 用）
#
# 失败方式
# --------
#   守卫发现违规 → 打印 [FAIL] 并以非 0 退出码结束。
#   自检没抓满   → 同上（**自检没过说明守卫本身坏了**）。
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/common.sh
. "$SCRIPT_DIR/lib/common.sh"

ROOT="${1:-$RO_REPO_ROOT}"
GUARD="$ROOT/tools/check_workflow_yaml.py"
SELFTEST="$ROOT/tools/selftest_workflow_yaml.py"

if [ ! -f "$GUARD" ]; then
  ro_fail "找不到守卫：tools/check_workflow_yaml.py"
  exit 1
fi
if [ ! -f "$SELFTEST" ]; then
  ro_fail "找不到守卫自检：tools/selftest_workflow_yaml.py"
  exit 1
fi

PY="$(ro_need_python)"

# ---- 1. 守卫本身 ------------------------------------------------------------
ro_info "扫描仓库：$(ro_rel "$ROOT")"

set +e
GUARD_OUT="$("$PY" "$GUARD" --root "$ROOT" 2>&1)"
GUARD_RC=$?
set -e
printf '%s\n' "$GUARD_OUT"

if [ "$GUARD_RC" -ne 0 ]; then
  ro_fail "workflow 可解析性守卫未通过（某个 workflow 文件加载不了 ⇒ 整个 CI 都不会跑）"
  exit 1
fi
if printf '%s\n' "$GUARD_OUT" | grep -q '^\[SKIP\]'; then
  # ⚠️ 别把「跳过了」说成「验证过了」——
  #    本机没装 PyYAML 时这条门禁**没跑**，这时候打印「通过」就是撒谎。
  ro_skip "没装 PyYAML —— workflow 可解析性这一层**没跑**（CI 里用 RO_WORKFLOW_REQUIRED=1 把它变成硬失败）"
  exit 0
fi
ro_pass "workflow 可解析性守卫通过（每个 workflow 都能被 YAML 解析，且有作业）"

# ---- 2. 守卫自检 ------------------------------------------------------------
# 这一步的作用是**证明守卫不是空转**：注入缺陷，守卫必须抓到。
# 如果自检抓不满，上面那一步的「全绿」是**没有意义的** ——
# 一个永远返回 0 的守卫也会全绿。
set +e
SELFTEST_OUT="$("$PY" "$SELFTEST" 2>&1)"
SELFTEST_RC=$?
set -e
printf '%s\n' "$SELFTEST_OUT"

if [ "$SELFTEST_RC" -ne 0 ]; then
  ro_fail "守卫自检未通过 —— 守卫的「全绿」不可信（守卫本身可能坏了）"
  exit 1
fi
ro_pass "守卫自检通过（每条规则都验证过会红，且不误报）"

ro_pass "workflow 可解析性门禁 + 守卫自检通过"
exit 0
