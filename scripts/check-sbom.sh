#!/usr/bin/env bash
# =============================================================================
# check-sbom.sh —— SBOM 门禁
#
# 断言两件事，**互不替代**：
#
#   A. **不漂移**：用 `tools/gen_sbom.py` 重新生成一份，与入库的
#      `sbom/cyclonedx.json` **逐字节**比较。锁文件变了而 SBOM 没重生成 = 红。
#
#   B. **覆盖度**：用 `tools/verify_sbom.py` 独立地从 `Cargo.lock` 重新推导事实，
#      断言 SBOM 里的组件集合与锁文件**恰好相等**（不漏、不多、不重）。
#
# 为什么要 A + B 两条：只做 A，那是「用生成器验证生成器」，抓不住生成器自身的
# 系统性错误；只做 B，那 SBOM 里被手改的字段没人拦。两件事各管一头。
#
# 本仓（公开仓）额外锁住一条事实：四个本地 crate 都必须带 **Apache-2.0**，
# 且 `ro-plan-format` 的许可证绝不能被改成别的 —— 它是**跨仓契约**，
# 许可证变了会连带改变闭源仓的 NOTICE 义务（ADR-010 第 ⑧ 条）。
#
# 退出码：0 = 通过；1 = 失败。
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/common.sh
. "$SCRIPT_DIR/lib/common.sh"

PY="$(ro_need_python)"

SBOM="$RO_REPO_ROOT/sbom/cyclonedx.json"
LOCK="$RO_REPO_ROOT/Cargo.lock"
CARGO="$RO_REPO_ROOT/Cargo.toml"

if [ ! -f "$SBOM" ]; then
  ro_fail "SBOM 文件不存在: sbom/cyclonedx.json"
  exit 1
fi

echo "[INFO] SBOM: $(ro_rel "$SBOM")"

# ---- 发布版本：唯一真源是 Cargo.toml 的 [workspace.package] version ----------
# 写死一个版本号 = 下一个漂移点：版本一改，SBOM 里的 subject 版本就悄悄过期，
# 而门禁**照样全绿** —— 因为它拿写死的旧值去比对那份同样写着旧值的文件。
# 所以这里从真源推导；读法与 release.yml 里那道版本闸**逐字相同**。
RO_VERSION="$(sed -n '/^\[workspace\.package\]/,/^\[/p' "$CARGO" \
  | grep -m1 '^version' | cut -d'"' -f2 || true)"
if [ -z "$RO_VERSION" ]; then
  ro_fail "读不到 Cargo.toml 的 [workspace.package] version —— 发布版本的唯一真源坏了"
  exit 1
fi

# ---- A. 不漂移 -------------------------------------------------------------
if ! "$PY" "$RO_REPO_ROOT/tools/gen_sbom.py" \
      --lock "$LOCK" \
      --workspace-root "$RO_REPO_ROOT" \
      --out "$SBOM" \
      --subject-name ro-cli \
      --subject-version "$RO_VERSION" \
      --subject-license Apache-2.0 \
      --check; then
  ro_fail "SBOM 已漂移：重新生成并提交 sbom/cyclonedx.json"
  exit 1
fi
ro_pass "SBOM 与 Cargo.lock 逐字节一致（未漂移）"

# ---- B. 覆盖度（独立推导）-------------------------------------------------
if ! "$PY" "$RO_REPO_ROOT/tools/verify_sbom.py" \
      --lock "$LOCK" \
      --sbom "$SBOM" \
      --expect-local ro-cli=Apache-2.0 \
      --expect-local ro-build=Apache-2.0 \
      --expect-local ro-scan=Apache-2.0 \
      --expect-local ro-plan-format=Apache-2.0; then
  ro_fail "SBOM 覆盖度 / 依赖图 / 校验和 与 Cargo.lock 不一致"
  exit 1
fi
ro_pass "SBOM 覆盖度与 Cargo.lock 恰好相等（独立推导）"

echo "[PASS] SBOM 门禁通过"
exit 0
