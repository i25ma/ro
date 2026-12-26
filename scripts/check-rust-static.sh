#!/usr/bin/env bash
# =============================================================================
# check-rust-static.sh —— Rust 静态判定门禁（fmt + clippy）+ 非空转自检
#
# ## 它管什么
# ----------
# CI 的 `rust` 作业里有两条**静态**判定：
#
#   · `cargo fmt --all -- --check`
#   · `cargo clippy --workspace --all-targets -- -D warnings`
#
# 而**本地的 `scripts/run-all.sh` 里原本一条都没有** →
# 「本地全绿」与「CI 全绿」在这两件事上**完全对不上**，
# 而没有任何东西提示两者不一致。
#
# 本仓真的踩过（2026-12-27）：给 `crates/ro-cli/src/cmd_perf.rs` 加了一段测试模块，
# ① rustfmt 不认那种折行；② clippy 判 `needless_lifetimes`。
# 结果是：**本地 37 项全绿**，CI 的 `rust` 作业在三个平台上同时变红；
# 更糟的是**闭源仓的 Supply Chain 作业也会红** ——
# 那边的公开仓检出落在闭源仓 workspace **内部**（`ro/`），
# `cargo fmt --all` 会顺着那条路径依赖摸进去 → 公开仓的 Rust 格式也在那边被判。
#
# ⚠️ **判定必须用仓里钉死的那个工具链**：
# rustfmt 的输出会随版本变 → 不钉版本的话，这道门禁比的是「本机的 rustfmt」
# 而不是「CI 的 rustfmt」→ 红了也不知道是谁的错。
# `rust-toolchain.toml` 钉住 channel，而 rustup 是按**当前工作目录**向上找它的
# → 所以本脚本必须 `cd` 到仓根再跑。
#
# ## 为什么还要跑自检
# ------------------
# 守卫自己全绿**不等于**它真的会红。一条从没被触发过的检查，
# 和一条根本没有的检查，在结果上长得一模一样。
#
# 自检做的事：在临时目录里造两个**故意不合规**的最小 crate ——
# 一个格式不合、一个触发 clippy 默认告警 —— 同一条命令必须**报红**。
# 它证明的是「这两条命令确实能判出问题」——
# 判定本身是 rustfmt / clippy 的事，本门禁不重复实现它们，
# 只保证**接的那两条线是通的**。
#
# 用法
# ----
#   scripts/check-rust-static.sh [仓库根目录]
#
# 失败方式
# --------
#   格式或 clippy 不合规 → 打印 [FAIL] 并以非 0 退出码结束。
#   自检没抓满          → 同上（**自检没过说明门禁本身坏了**）。
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/common.sh
. "$SCRIPT_DIR/lib/common.sh"

ROOT="${1:-$RO_REPO_ROOT}"

# ---- 1. 工具链 --------------------------------------------------------------
if ! command -v cargo >/dev/null 2>&1; then
  ro_skip "没有 cargo —— Rust 静态判定这一层**没跑**（CI 里它是硬失败）"
  exit 0
fi

# 钉死的那个工具链不在本机 → **没跑**，不是「通过」。
CHANNEL="$(sed -n 's/^[[:space:]]*channel[[:space:]]*=[[:space:]]*"\([^"]*\)".*/\1/p' "$ROOT/rust-toolchain.toml" 2>/dev/null || true)"
if [ -n "$CHANNEL" ]; then
  if ! rustup toolchain list 2>/dev/null | grep -q "^${CHANNEL}"; then
    ro_skip "本机没有钉住的工具链 ${CHANNEL} —— Rust 静态判定这一层**没跑**" \
      "rustup toolchain install ${CHANNEL} --component rustfmt --component clippy"
    exit 0
  fi
fi

# ⚠️ 必须 `cd` 到仓根：rustup 是按**当前工作目录**向上找 `rust-toolchain.toml` 的，
#    从仓外启动 → pin 静默失效 → 用默认 stable 去比 → 比的不是同一套标准。
cd "$ROOT" || exit 1

ro_info "工具链：${CHANNEL:-（仓里没钉 channel → 用当前默认）}"

# ---- 2. 格式（与 CI 同一条命令）---------------------------------------------
set +e
FMT_OUT="$(cargo fmt --all -- --check 2>&1)"
FMT_RC=$?
set -e

if [ "$FMT_RC" -ne 0 ]; then
  printf '%s\n' "$FMT_OUT"
  ro_fail "Rust 格式门禁未通过（cargo fmt --all -- --check）" \
    "改法：cargo fmt --all"
  exit 1
fi
ro_pass "Rust 格式符合 rustfmt（cargo fmt --all -- --check）"

# ---- 3. clippy（与 CI 同一条命令）-------------------------------------------
set +e
CLIPPY_OUT="$(cargo clippy --workspace --all-targets -- -D warnings 2>&1)"
CLIPPY_RC=$?
set -e

if [ "$CLIPPY_RC" -ne 0 ]; then
  printf '%s\n' "$CLIPPY_OUT"
  ro_fail "Rust clippy 门禁未通过（cargo clippy --workspace --all-targets -- -D warnings）"
  exit 1
fi
ro_pass "Rust clippy 零告警（cargo clippy --workspace --all-targets -- -D warnings）"

# ---- 4. 非空转自检 ----------------------------------------------------------
# 造两个故意不合规的最小 crate → 同一条命令必须分别报红。
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

mk_crate() {
  local dir="$1"
  mkdir -p "$dir/src"
  cat >"$dir/Cargo.toml" <<'TOML'
[package]
name = "ro-static-selftest"
version = "0.1.0"
edition = "2021"
TOML
}

# ① 格式不合：多余空格 + 缺尾逗号
mk_crate "$TMP/badfmt"
cat >"$TMP/badfmt/src/main.rs" <<'RUST'
fn  main( ) {
let x   =  1;
println!( "{}", x ) ;
}
RUST

# ② clippy 默认告警：显式生命周期（needless_lifetimes）
mk_crate "$TMP/badclippy"
cat >"$TMP/badclippy/src/main.rs" <<'RUST'
fn echo<'a>(text: &'a str) -> &'a str { text }

fn main() {
    let _ = echo("x");
}
RUST

set +e
(cd "$TMP/badfmt" && cargo fmt --all -- --check) >/dev/null 2>&1
FMT_SELFTEST_RC=$?
(cd "$TMP/badclippy" && cargo clippy --all-targets -- -D warnings) >/dev/null 2>&1
CLIPPY_SELFTEST_RC=$?
set -e

if [ "$FMT_SELFTEST_RC" -eq 0 ]; then
  ro_fail "非空转自检未通过：故意写坏格式的 crate，cargo fmt --check 居然**没报红**" \
    "→ 这道门禁的格式那一半现在抓不到任何东西（它的「全绿」不可信）"
  exit 1
fi
ro_pass "非空转自检：写坏的格式确实会被 cargo fmt --check 判红"

if [ "$CLIPPY_SELFTEST_RC" -eq 0 ]; then
  ro_fail "非空转转自检未通过：故意触发 clippy 告警的 crate，cargo clippy 居然**没报红**" \
    "→ 这道门禁的 clippy 那一半现在抓不到任何东西（它的「全绿」不可信）"
  exit 1
fi
ro_pass "非空转自检：触发 clippy 告警的代码确实会被判红"

ro_pass "Rust 静态判定门禁（fmt + clippy）+ 非空转自检通过"
exit 0
