#!/usr/bin/env bash
# =============================================================================
# 在线安装器 · 端到端测试（对着本机 mock Release 跑）
#
# ## 它测什么
# ------------
# 「下载 → 校验 → 解压 → 原子安装 → 幂等」这条链**真的跑一遍**：
#
#   1. `--check` 只打印地址，不安装
#   2. 正常安装 → 文件到位、内容正确
#   3. **归档被篡改 → 安装必须失败**，且失败原因必须是 sha256 校验
#   3b. **清单里的摘要被改 → 安装必须失败**，原因同样是 sha256 校验
#   4. **SHA256SUMS 缺失 → 安装必须失败**（不许降级成「靠 TLS 蒙混过关」）
#   5. 幂等：再装一次 → 识别出「已是最新」并跳过
#   6. 平台判定可观测（`RO_INSTALL_PRINT_PLATFORM`）
#   7. 未发布的平台 → 明确失败并指向从源码安装（而不是下一个 404 页面）
#   8. `--require-signature` → 验签没通过就不许装
#
# ## 用例 3 为什么必须断言「失败原因」
# -----------------------------------
# 第一版只断言「安装失败」—— 那是**假通过**：往归档尾部追加字节会让
# `tar` 退出码非 0（gzip: trailing garbage ignored），于是**解压失败
# 替 sha256 校验背了锅**。把 sha256 校验整段删掉，这个用例照样绿。
# 变异验证实测过这件事 —— 所以现在改成重新打包一个「内容不同但仍能
# 正常解开」的归档，并额外断言输出里出现 `SHA-256`。
# 解压不再背锅之后，安装失败的原因**只可能**是摘要比对。
#
# ## 它测不了什么
# ----------------
# 真实的 TLS、真实的 GitHub 行为、真实产物的字节。
# 那些只能由 CI 与真实发布闭合 —— **本测试全绿不等于「能从网上装上」**。
#
# ## 为什么用 FORCE_PLATFORM
# -------------------------
# 测试把平台**强制**成 `linux-x86_64`，于是无论在 Linux / macOS / Windows
# 上跑，走的都是同一条路径、同一份产物、同一套断言 —— 跨平台一致。
# 平台判定本身的行为由第 6 项单独观测。
#
# 退出码：0 = 全部通过；1 = 有用例失败。
# =============================================================================
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/common.sh
. "$SCRIPT_DIR/lib/common.sh"

ROOT="${1:-$RO_REPO_ROOT}"
PY="$(ro_need_python)"

TMP="$(mktemp -d "${TMPDIR:-/tmp}/ro-install-e2e.XXXXXX")"
MOCK_PID=""
cleanup() {
    if [ -n "$MOCK_PID" ]; then
        kill "$MOCK_PID" 2>/dev/null || true
        wait "$MOCK_PID" 2>/dev/null || true
    fi
    rm -rf "$TMP"
}
trap cleanup EXIT INT TERM HUP

FAILED=0
PASSED=0

ok_case() {
    PASSED=$((PASSED + 1))
    printf '  [PASS] %s\n' "$1"
}

fail_case() {
    FAILED=$((FAILED + 1))
    printf '  [FAIL] %s\n' "$1"
    if [ $# -gt 1 ]; then
        printf '         %s\n' "$2"
    fi
}

# -----------------------------------------------------------------------------
# ⚠️ **本机 mock Release 在 127.0.0.1 —— 别让代理碰它**
# -----------------------------------------------------------------------------
# 环境里只要设了 `http_proxy` / `https_proxy`（公司代理 / Clash 之类），`install.sh` 里的
# curl 就会把对 `127.0.0.1` 的请求**也交给代理** → 代理回 502，于是「正常安装 / 归档被篡改 /
# 摘要被改 / 幂等」这 4 个**需要真的下载**的用例假红（2026-12-26 本机实测：9 项里挂 4 项）。
# → 这里显式把本机回环地址排除出代理；只影响本脚本派生的子进程。
export no_proxy="${no_proxy:+$no_proxy,}127.0.0.1,localhost,::1"
export NO_PROXY="${NO_PROXY:+$NO_PROXY,}127.0.0.1,localhost,::1"

# -----------------------------------------------------------------------------
# 起 mock Release
# -----------------------------------------------------------------------------
ASSET_DIR="$TMP/assets"
PORT_FILE="$TMP/port"
"$PY" "$ROOT/tools/mock_release_server.py" \
    --repo-root "$ROOT" --port 0 --port-file "$PORT_FILE" --asset-dir "$ASSET_DIR" \
    >"$TMP/mock.log" 2>&1 &
MOCK_PID=$!

for _ in $(seq 1 100); do
    [ -f "$PORT_FILE" ] && break
    sleep 0.1
done
if [ ! -f "$PORT_FILE" ]; then
    ro_fail "mock Release 服务器没起来"
    cat "$TMP/mock.log"
    exit 1
fi
PORT="$(cat "$PORT_FILE")"
BASE="http://127.0.0.1:$PORT"
ARCHIVE="ro-cli-linux-x64.tar.gz"

# 强制平台：让任何宿主都跑同一条路径
FORCE_ENV="RO_INSTALL_FORCE_PLATFORM=linux-x86_64"

run_install() {
    # $1 = 安装目录，其余 = 传给 install.sh 的参数
    local bindir="$1"; shift
    env $FORCE_ENV RO_INSTALL_BASE_URL="$BASE" \
        sh "$ROOT/install.sh" --base-url "$BASE" --bin-dir "$bindir" "$@" 2>&1
}

echo "=== 在线安装器 · 端到端测试（mock Release @ ${BASE}） ==="

# -----------------------------------------------------------------------------
# 用例 1：--check 只打印地址，不安装
# -----------------------------------------------------------------------------
BIN1="$TMP/bin1"
OUT="$(run_install "$BIN1" --check)"
RC=$?
if [ $RC -eq 0 ] && [ ! -e "$BIN1/ro-cli" ]; then
    ok_case "--check 只打印下载地址，不安装"
else
    fail_case "--check 只打印下载地址，不安装" "rc=$RC, out=$(printf '%s' "$OUT" | head -3)"
fi

# -----------------------------------------------------------------------------
# 用例 2：正常安装 → 文件到位、内容正确
# -----------------------------------------------------------------------------
BIN2="$TMP/bin2"
OUT="$(run_install "$BIN2")"
RC=$?
if [ $RC -eq 0 ] && [ -x "$BIN2/ro-cli" ]; then
    VER="$("$BIN2/ro-cli" --version 2>/dev/null || true)"
    if [ "$VER" = "ro-cli 0.1.0" ]; then
        ok_case "正常安装：文件到位，且装出来的二进制可执行、版本正确"
    else
        fail_case "正常安装：文件到位，且装出来的二进制可执行、版本正确" "version=$VER"
    fi
else
    fail_case "正常安装：文件到位，且装出来的二进制可执行、版本正确" "rc=$RC, out=$(printf '%s' "$OUT" | tail -5)"
fi

# -----------------------------------------------------------------------------
# 用例 3：归档被篡改 → 安装必须失败，**且失败原因是 sha256 校验**
#
# ## 为什么必须断言「失败原因」
# --------------------------------
# 第一版只断言「安装失败」。那是**假通过**：
# 直接往归档尾部追加字节会让 `tar` 退出码非 0
# （gzip: decompression OK, trailing garbage ignored），
# 于是**解压失败替 sha256 校验背了锅** ——
# 把 sha256 校验整段删掉，这个用例照样绿。
# 变异验证实测过：删掉校验 → 门禁全绿。
#
# 所以这里改成：重新打包一个**内容不同但仍能正常解开**的归档。
# 这样解压不会背锅，安装失败的原因**只可能**是摘要比对。
# -----------------------------------------------------------------------------
BIN3="$TMP/bin3"
cp "$ASSET_DIR/$ARCHIVE" "$TMP/$ARCHIVE.bak"
MEMBER="$(tar -tzf "$ASSET_DIR/$ARCHIVE" | head -1)"
mkdir -p "$TMP/tamper"
tar -xzf "$ASSET_DIR/$ARCHIVE" -C "$TMP/tamper"
printf 'tampered\n' >>"$TMP/tamper/$MEMBER"
tar -czf "$ASSET_DIR/$ARCHIVE" -C "$TMP/tamper" "$MEMBER"
OUT="$(run_install "$BIN3")"
RC=$?
cp "$TMP/$ARCHIVE.bak" "$ASSET_DIR/$ARCHIVE"
if [ $RC -ne 0 ] && [ ! -e "$BIN3/ro-cli" ] && printf '%s' "$OUT" | grep -q "SHA-256"; then
    ok_case "归档被篡改（内容不同但仍可解压）→ sha256 校验失败，拒绝安装"
else
    fail_case "归档被篡改（内容不同但仍可解压）→ sha256 校验失败，拒绝安装" \
        "rc=$RC, out=$(printf '%s' "$OUT" | tail -5)"
fi

# -----------------------------------------------------------------------------
# 用例 3b：清单里的摘要被改 → 安装必须失败，失败原因同样是 sha256 校验
#
# 归档本身**完全合法**（能正常解开），所以安装失败的原因**只可能**是
# 摘要比对。这条与用例 3 互为对照：一个改归档，一个改清单。
# -----------------------------------------------------------------------------
BIN3B="$TMP/bin3b"
cp "$ASSET_DIR/SHA256SUMS" "$TMP/SHA256SUMS.bak"
sed 's/^[0-9a-fA-F]\{64\}/0000000000000000000000000000000000000000000000000000000000000000/' \
    "$TMP/SHA256SUMS.bak" >"$ASSET_DIR/SHA256SUMS"
OUT="$(run_install "$BIN3B")"
RC=$?
cp "$TMP/SHA256SUMS.bak" "$ASSET_DIR/SHA256SUMS"
if [ $RC -ne 0 ] && [ ! -e "$BIN3B/ro-cli" ] && printf '%s' "$OUT" | grep -q "SHA-256"; then
    ok_case "SHA256SUMS 里的摘要被改 → sha256 校验失败，拒绝安装"
else
    fail_case "SHA256SUMS 里的摘要被改 → sha256 校验失败，拒绝安装" \
        "rc=$RC, out=$(printf '%s' "$OUT" | tail -5)"
fi

# -----------------------------------------------------------------------------
# 用例 4：SHA256SUMS 缺失 → 必须失败（不许降级）
# -----------------------------------------------------------------------------
BIN4="$TMP/bin4"
mv "$ASSET_DIR/SHA256SUMS" "$TMP/SHA256SUMS.bak"
OUT="$(run_install "$BIN4")"
RC=$?
mv "$TMP/SHA256SUMS.bak" "$ASSET_DIR/SHA256SUMS"
if [ $RC -ne 0 ] && [ ! -e "$BIN4/ro-cli" ] && printf '%s' "$OUT" | grep -q "SHA256SUMS"; then
    ok_case "SHA256SUMS 缺失 → 直接失败（没有降级成『靠 TLS 蒙混过关』）"
else
    fail_case "SHA256SUMS 缺失 → 直接失败（没有降级成『靠 TLS 蒙混过关』）" \
        "rc=$RC, out=$(printf '%s' "$OUT" | tail -5)"
fi

# -----------------------------------------------------------------------------
# 用例 5：幂等 —— 再装一次应识别出「已是最新」并跳过
# -----------------------------------------------------------------------------
BIN5="$TMP/bin5"
run_install "$BIN5" >/dev/null 2>&1
OUT="$(run_install "$BIN5")"
RC=$?
if [ $RC -eq 0 ] && printf '%s' "$OUT" | grep -q "已安装"; then
    ok_case "幂等：已装同版本 → 跳过重装"
else
    fail_case "幂等：已装同版本 → 跳过重装" "rc=$RC, out=$(printf '%s' "$OUT" | tail -3)"
fi

# -----------------------------------------------------------------------------
# 用例 6：平台判定可观测
# -----------------------------------------------------------------------------
OUT="$(RO_INSTALL_PRINT_PLATFORM=1 sh "$ROOT/install.sh" 2>&1)"
RC=$?
if [ $RC -eq 0 ] && printf '%s' "$OUT" | grep -qE '^(linux|macos|windows)-[a-z0-9_]+ .+ .+'; then
    ok_case "平台判定可观测（RO_INSTALL_PRINT_PLATFORM）"
else
    fail_case "平台判定可观测（RO_INSTALL_PRINT_PLATFORM）" "rc=$RC, out=$OUT"
fi

# -----------------------------------------------------------------------------
# 用例 7：未发布的平台 → 明确失败并指向从源码安装
# -----------------------------------------------------------------------------
OUT="$(RO_INSTALL_FORCE_PLATFORM=linux-aarch64 sh "$ROOT/install.sh" \
    --base-url "$BASE" --bin-dir "$TMP/bin7" 2>&1)"
RC=$?
if [ $RC -ne 0 ] && printf '%s' "$OUT" | grep -q "cargo install"; then
    ok_case "未发布的平台 → 明确失败并指向从源码安装（不去下 404 页面）"
else
    fail_case "未发布的平台 → 明确失败并指向从源码安装（不去下 404 页面）" \
        "rc=$RC, out=$(printf '%s' "$OUT" | tail -3)"
fi

# -----------------------------------------------------------------------------
# 用例 8：--require-signature → 验签没通过时**不许装**
#
# 本机没有 cosign（也不该有），所以这条测的是「严格模式下不放行」：
# 拿不到签名就失败，绝不能「验不了就当验过了」。
#
# 这条是**反向**的：如果哪天有人把 --require-signature 变成一个被忽略的
# 参数（分支还在、标志位没人用），这里会立刻红。
# -----------------------------------------------------------------------------
BIN8="$TMP/bin8"
OUT="$(run_install "$BIN8" --require-signature)"
RC=$?
if [ $RC -ne 0 ] && [ ! -e "$BIN8/ro-cli" ]; then
    ok_case "--require-signature：验签没通过 → 拒绝安装（不放行未验签的二进制）"
else
    fail_case "--require-signature：验签没通过 → 拒绝安装（不放行未验签的二进制）" \
        "rc=$RC, out=$(printf '%s' "$OUT" | tail -5)"
fi

echo
echo "总计: $((PASSED + FAILED)) 项 · 通过 $PASSED · 失败 $FAILED"
if [ "$FAILED" -ne 0 ]; then
    ro_fail "在线安装器端到端测试失败：$FAILED 项"
    exit 1
fi
ro_pass "在线安装器端到端测试通过（$PASSED 项）"
exit 0
