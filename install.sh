#!/bin/sh
# =============================================================================
# ro-cli 在线安装器 —— POSIX 入口（Linux / macOS / Windows 的 Git Bash、WSL）
#
# 用法（一步式）：
#     curl -fsSL https://raw.githubusercontent.com/ro-runtime/ro/<tag>/install.sh | sh
#
# 用法（推荐：先下载、看清再执行）：
#     curl -fsSL https://raw.githubusercontent.com/ro-runtime/ro/<tag>/install.sh -o install.sh
#     less install.sh
#     sh install.sh
#
# 用法（带参数）：
#     curl -fsSL .../install.sh | sh -s -- --version v0.1.0
#     curl -fsSL .../install.sh | sh -s -- --bin-dir ~/bin
#     curl -fsSL .../install.sh | sh -s -- --check
#
# ## 它做什么
# ------------
#   1. 判定当前平台 → 查表拿到该平台的 target triple 与归档名；
#   2. 下载 SHA256SUMS 与对应平台的归档；
#   3. **校验 SHA-256**（不匹配即失败，不匹配绝不安装）；
#   4. 可选 `--require-signature`：用 cosign 离线验签（验归档自己的 bundle）；
#   5. 解压并原子安装到 `$HOME/.local/bin/ro-cli`。
#
# ## 设计约束（每一条都有门禁守着）
# ----------------------------------
#   · **不依赖 jq**：安装器跑在客户的机器上，jq 不是所有系统都装了。
#     平台表内嵌在脚本里，由 `scripts/check-install-script.sh` 与
#     `release-targets.json` 双向比对锁死。
#   · **不读 stdin**：脚本全程无交互，因此 `curl | sh` 这种管道形态不会卡住。
#   · **不自动 sudo**：默认装到用户目录，不需要管理员权限。
#   · **sha256 校验是硬失败**：SHA256SUMS 拿不到、或清单里查不到这个归档，
#     都直接失败 —— 绝不「拿不到就靠 TLS 蒙混过关」。
#   · **原子安装**：先写 `.new` 再 `mv`，避开 Linux 上的 ETXTBSY。
#   · **幂等**：已装且版本一致就直接跳过（`--force` 可强制重装）。
#
# ## 退出码
# ----------
#   0 = 成功（或 `--check` 正常退出） · 1 = 失败
# =============================================================================
set -eu

# -----------------------------------------------------------------------------
# 部署事实 —— 与 `release-targets.json` 的 `install` 段同源。
# `scripts/check-install-script.sh` 会逐项双向核对，改这里必须同步改那边。
# -----------------------------------------------------------------------------
REPO="ro-runtime/ro"
BASE_URL="https://github.com"
SHASUMS_FILE="SHA256SUMS"
BINARY_NAME="ro-cli"
DEFAULT_BIN_DIR="$HOME/.local/bin"
COSIGN_CERT_IDENTITY="https://github.com/ro-runtime/ro/.github/workflows/release.yml@refs/tags/*"
COSIGN_CERT_OIDC_ISSUER="https://token.actions.githubusercontent.com"

# >>> PLATFORM_TABLE BEGIN
PLATFORM_TABLE='
# 平台表：<platform-key>|<target-triple>|<archive-file>|<binary-inside-archive>
# 键的集合必须与 release-targets.json 的 platform_map 双向相等。
linux-x86_64|x86_64-unknown-linux-gnu|ro-cli-linux-x64.tar.gz|ro-cli
macos-x86_64|x86_64-apple-darwin|ro-cli-macos-x64.tar.gz|ro-cli
macos-aarch64|aarch64-apple-darwin|ro-cli-macos-arm64.tar.gz|ro-cli
windows-x86_64|x86_64-pc-windows-msvc|ro-cli-windows-x64.tar.gz|ro-cli.exe
'
# <<< PLATFORM_TABLE END

# ---- 运行期状态 -------------------------------------------------------------
VERSION=""
BIN_DIR="$DEFAULT_BIN_DIR"
CHECK_ONLY=false
FORCE=false
QUIET=false
REQUIRE_SIGNATURE=false
DL=""

# ---- 输出helpers ------------------------------------------------------------
if [ -t 2 ] && [ -z "${NO_COLOR:-}" ]; then
    _red='\033[31m'; _yel='\033[33m'; _grn='\033[32m'; _bld='\033[1m'; _rst='\033[0m'
else
    _red=''; _yel=''; _grn=''; _bld=''; _rst=''
fi

say()  { [ "$QUIET" = true ] || printf '%s\n' "$*"; }
ok()   { [ "$QUIET" = true ] || printf '%bok:%b %s\n' "$_grn" "$_rst" "$*"; }
warn() { printf '%bwarn:%b %s\n' "$_yel" "$_rst" "$*" >&2; }
die()  { printf '%berror:%b %s\n' "$_red" "$_rst" "$*" >&2; exit 1; }

usage() {
    cat <<EOF
用法: install.sh [选项]

安装或升级 ro-cli（默认装到 \$HOME/.local/bin/$BINARY_NAME）

选项:
  --version TAG          安装指定版本（默认取最新 Release）
  --bin-dir DIR          安装目录（默认 \$HOME/.local/bin）
  --repo OWNER/NAME      托管 Release 的仓库（默认 $REPO）
  --base-url URL         下载源根（默认 $BASE_URL，用于内网镜像）
  --require-signature    额外用 cosign 验签（需要 cosign 在 PATH 上）
  --check                只打印将要安装的版本与地址，不安装
  --force                即使版本相同也重装
  --quiet                静默模式
  -h, --help             显示本帮助

环境变量:
  RO_INSTALL_REPO        同 --repo
  RO_INSTALL_BASE_URL    同 --base-url
  RO_INSTALL_BIN_DIR     同 --bin-dir
  RO_INSTALL_VERSION     同 --version
EOF
}

while [ $# -gt 0 ]; do
    case "$1" in
        --version)        VERSION="${2:?--version 需要参数}"; shift 2 ;;
        --version=*)      VERSION="${1#*=}"; shift ;;
        --bin-dir)        BIN_DIR="${2:?--bin-dir 需要参数}"; shift 2 ;;
        --bin-dir=*)      BIN_DIR="${1#*=}"; shift ;;
        --repo)           REPO="${2:?--repo 需要参数}"; shift 2 ;;
        --repo=*)         REPO="${1#*=}"; shift ;;
        --base-url)       BASE_URL="${2:?--base-url 需要参数}"; shift 2 ;;
        --base-url=*)     BASE_URL="${1#*=}"; shift ;;
        --require-signature) REQUIRE_SIGNATURE=true; shift ;;
        --check)          CHECK_ONLY=true; shift ;;
        --force)          FORCE=true; shift ;;
        --quiet)          QUIET=true; shift ;;
        -h|--help)        usage; exit 0 ;;
        *) printf 'install.sh: 未知选项: %s\n\n' "$1" >&2; usage >&2; exit 2 ;;
    esac
done

# 环境变量覆盖命令行之外的默认值（命令行优先，上面已解析完）
: "${RO_INSTALL_REPO:=$REPO}"
: "${RO_INSTALL_BASE_URL:=$BASE_URL}"
: "${RO_INSTALL_BIN_DIR:=$BIN_DIR}"
: "${RO_INSTALL_VERSION:=$VERSION}"
REPO="$RO_INSTALL_REPO"
BASE_URL="$RO_INSTALL_BASE_URL"
BIN_DIR="$RO_INSTALL_BIN_DIR"
VERSION="$RO_INSTALL_VERSION"

# -----------------------------------------------------------------------------
# 平台判定
#
# 产出 `<os>-<arch>` 键，再查平台表。
# 查不到 = **我们没为这个平台发布预编译包** —— 明确报错并指向从源码安装，
# 而不是去下一个不存在的文件（那会得到 404 页面而不是二进制）。
#
# ## 测试钩子（**故意不出现在 --help 里**）
# ---------------------------------------------------------
#   RO_INSTALL_PRINT_PLATFORM=1
#       只打印平台判定结果就退出。抄 rustup 的 `RUSTUP_INIT_SH_PRINT=arch` ——
#       它让「平台判定」这个**行为**可被观测，而不是只能靠人读代码。
#
#   RO_INSTALL_FORCE_PLATFORM=<key>
#       强制使用某个平台键。仅供本仓的 e2e 测试使用：它让
#       「下载 → 校验 → 解压 → 安装」这条链在**任何**宿主平台上
#       都能跑同一条路径。
#
# 两个钩子都**不改变校验强度**，也不跳过任何校验 —— 它们只影响「选哪个包」。
# -----------------------------------------------------------------------------
detect_platform() {
    if [ -n "${RO_INSTALL_FORCE_PLATFORM:-}" ]; then
        printf '%s' "$RO_INSTALL_FORCE_PLATFORM"
        return 0
    fi
    _os="$(uname -s)"
    _arch="$(uname -m)"
    case "$_os" in
        Linux)  _pfx="linux" ;;
        Darwin) _pfx="macos" ;;
        MINGW*|MSYS*|CYGWIN*|Windows_NT) _pfx="windows" ;;
        *) die "不支持的操作系统: $_os" ;;
    esac
    case "$_arch" in
        x86_64|amd64)  _arch="x86_64" ;;
        aarch64|arm64) _arch="aarch64" ;;
        *) die "不支持的架构: $_arch" ;;
    esac
    printf '%s-%s' "$_pfx" "$_arch"
}

table_lookup() {
    # $1 = 键，$2 = 取第几列（2=target，3=归档名，4=归档内二进制名）
    awk -F'|' -v k="$1" -v c="$2" '
        $1 == k { print $c; exit }
    ' <<EOF
$PLATFORM_TABLE
EOF
}

# -----------------------------------------------------------------------------
# 下载器：curl 优先，wget 兜底（有些精简镜像只有 wget）
# -----------------------------------------------------------------------------
detect_downloader() {
    if command -v curl >/dev/null 2>&1; then
        DL="curl"
    elif command -v wget >/dev/null 2>&1; then
        DL="wget"
    else
        die "需要 curl 或 wget 之一"
    fi
}

download_to() {
    # $1 = url，$2 = 输出路径
    case "$DL" in
        curl)
            if [ "$QUIET" = true ]; then
                curl -fsSL "$1" -o "$2"
            else
                curl -fSL --progress-bar "$1" -o "$2"
            fi
            ;;
        wget)
            wget -q -O "$2" "$1"
            ;;
        *) die "下载器未初始化" ;;
    esac
}

# 解析最新 Release 的 tag —— **只用于幂等比较与提示**，不用于拼下载地址
# （我们的归档名不含版本，所以下载走 `releases/latest/download/` 稳定 URL）。
# 拿不到不是致命的：只是没法判断「是否已是最新」。
resolve_latest_tag() {
    command -v curl >/dev/null 2>&1 || return 1
    _final="$(curl -fsSL -o /dev/null -w '%{url_effective}' \
        "$BASE_URL/$REPO/releases/latest" 2>/dev/null)" || return 1
    case "$_final" in
        */releases/tag/*) printf '%s' "${_final##*/tag/}" ;;
        *) return 1 ;;
    esac
}

sha256_of() {
    if command -v sha256sum >/dev/null 2>&1; then
        sha256sum "$1" | awk '{print $1}'
    elif command -v shasum >/dev/null 2>&1; then
        shasum -a 256 "$1" | awk '{print $1}'
    else
        die "找不到 sha256 工具（sha256sum 或 shasum）"
    fi
}

# 从 SHA256SUMS 里查某个文件的期望摘要。
# 兼容两种格式：`<hash>  <name>` 与 `<hash> *<name>`。
shasums_lookup() {
    awk -v f="$2" '$2 == f || $2 == "*" f { print $1; exit }' "$1"
}

verify_signature() {
    # $1 = 被验签的文件。bundle 是 <file>.sigstore.json。
    command -v cosign >/dev/null 2>&1 || die \
        "--require-signature 需要 cosign 在 PATH 上（https://github.com/sigstore/cosign）"
    [ -f "$1.sigstore.json" ] || die "找不到签名证书包: $1.sigstore.json"
    cosign verify-blob \
        --bundle "$1.sigstore.json" \
        --certificate-identity-regexp "$COSIGN_CERT_IDENTITY" \
        --certificate-oidc-issuer "$COSIGN_CERT_OIDC_ISSUER" \
        "$1" || die "签名校验失败: $1"
    ok "签名校验通过: $1"
}

# -----------------------------------------------------------------------------
# 主流程
# -----------------------------------------------------------------------------
detect_downloader

PLATFORM_KEY="$(detect_platform)"
TARGET="$(table_lookup "$PLATFORM_KEY" 2)"
ARCHIVE="$(table_lookup "$PLATFORM_KEY" 3)"
BIN_IN_ARCHIVE="$(table_lookup "$PLATFORM_KEY" 4)"

if [ -z "$TARGET" ] || [ -z "$ARCHIVE" ] || [ -z "$BIN_IN_ARCHIVE" ]; then
    die "本平台 ($PLATFORM_KEY) 没有预编译包。
请从源码安装：
    cargo install --path crates/ro-cli
（预编译包覆盖的平台见 release-targets.json 的 platform_map）"
fi

say "平台:     $PLATFORM_KEY（$TARGET）"
say "仓库:     $REPO"
say "下载源:   $BASE_URL"

# 测试钩子：只打印平台判定结果就退出（见 detect_platform 的说明）
if [ -n "${RO_INSTALL_PRINT_PLATFORM:-}" ]; then
    printf '%s %s %s\n' "$PLATFORM_KEY" "$TARGET" "$ARCHIVE"
    exit 0
fi

# 下载地址：**稳定 URL**，不需要先知道版本号（归档名不含版本）。
DOWNLOAD_URL="$BASE_URL/$REPO/releases/latest/download/$ARCHIVE"
SHASUMS_URL="$BASE_URL/$REPO/releases/latest/download/$SHASUMS_FILE"

if [ -z "$VERSION" ]; then
    VERSION="$(resolve_latest_tag || true)"
fi

say "版本:     ${VERSION:-<最新>}"
say "归档:     $ARCHIVE"
say "下载地址: $DOWNLOAD_URL"

if [ "$CHECK_ONLY" = true ]; then
    say "(--check) 不安装"
    exit 0
fi

# ---- 幂等：已装且版本一致就跳过 -------------------------------------------
EXISTING_BIN="$BIN_DIR/$BINARY_NAME"
if [ -x "$EXISTING_BIN" ] && [ "$FORCE" != true ] && [ -n "$VERSION" ]; then
    current="$("$EXISTING_BIN" --version 2>/dev/null | awk 'NR==1 {print $NF}' || true)"
    current="${current#v}"
    want="${VERSION#v}"
    if [ -n "$current" ] && [ "$current" = "$want" ]; then
        ok "$BINARY_NAME $current 已安装于 $EXISTING_BIN（用 --force 强制重装）"
        exit 0
    fi
fi

TMPDIR_BASE="${TMPDIR:-/tmp}"
tmpdir="$(mktemp -d "$TMPDIR_BASE/ro-cli-install.XXXXXX")" || die "无法创建临时目录"
trap 'rm -rf "$tmpdir"' EXIT INT TERM HUP

# ---- 下载 SHA256SUMS（硬失败：拿不到就不装） ------------------------------
say "下载校验和清单"
if ! download_to "$SHASUMS_URL" "$tmpdir/$SHASUMS_FILE"; then
    die "下载 SHA256SUMS 失败: $SHASUMS_URL
没有校验和清单就不安装 —— 这一步不做，下载到的东西无法验证来源。"
fi
[ -s "$tmpdir/$SHASUMS_FILE" ] || die "SHA256SUMS 是空的: $SHASUMS_URL"

EXPECTED="$(shasums_lookup "$tmpdir/$SHASUMS_FILE" "$ARCHIVE")"
[ -n "$EXPECTED" ] || die \
    "SHA256SUMS 里没有 $ARCHIVE 的条目 —— 不安装
（清单与产物不一致时继续安装，等于放弃校验。）"

# ---- 下载归档 --------------------------------------------------------------
say "下载 $ARCHIVE"
download_to "$DOWNLOAD_URL" "$tmpdir/$ARCHIVE" || die "下载失败: $DOWNLOAD_URL"
[ -s "$tmpdir/$ARCHIVE" ] || die "下载到的归档是空的: $DOWNLOAD_URL"

# ---- 校验（硬失败）--------------------------------------------------------
GOT="$(sha256_of "$tmpdir/$ARCHIVE")"
[ "$GOT" = "$EXPECTED" ] || die \
    "SHA-256 不匹配
  期望: $EXPECTED
  实际: $GOT
不安装。"
ok "SHA-256 校验通过"

if [ "$REQUIRE_SIGNATURE" = true ]; then
    verify_signature "$tmpdir/$ARCHIVE"
fi

# ---- 解压 ------------------------------------------------------------------
say "解压"
tar -xzf "$tmpdir/$ARCHIVE" -C "$tmpdir" || die "解压失败: $ARCHIVE"

SRC_BIN="$tmpdir/$BIN_IN_ARCHIVE"
[ -f "$SRC_BIN" ] || SRC_BIN="$(find "$tmpdir" -type f -name "$BIN_IN_ARCHIVE" | head -1 || true)"
[ -n "$SRC_BIN" ] && [ -f "$SRC_BIN" ] || die "归档里找不到 $BIN_IN_ARCHIVE"

# ---- 原子安装 --------------------------------------------------------------
mkdir -p "$BIN_DIR"
NEW_BIN="$BIN_DIR/$BINARY_NAME.new"
cp "$SRC_BIN" "$NEW_BIN"
chmod +x "$NEW_BIN"
mv "$NEW_BIN" "$EXISTING_BIN"

ok "已安装 $BINARY_NAME${VERSION:+ $VERSION} → $EXISTING_BIN"

if [ "$QUIET" != true ]; then
    printf '\n'
    case ":${PATH:-}:" in
        *":$BIN_DIR:"*) ;;
        *)
            printf '注意: %s 不在 PATH 上。\n' "$BIN_DIR"
            printf '把它加进 shell 配置（~/.bashrc / ~/.zshrc / ~/.profile）：\n\n'
            printf '    %bexport PATH="%s:$PATH"%b\n\n' "$_bld" "$BIN_DIR" "$_rst"
            ;;
    esac
    printf '运行: %b%s --help%b\n' "$_bld" "$EXISTING_BIN" "$_rst"
fi

exit 0
