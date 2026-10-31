#!/usr/bin/env bash
# =============================================================================
# check-xcframework.sh —— XCFramework 打包链路的**本地**门禁
#
# ## 它管什么，不管什么
# ----------------------
# 管：**不需要 Xcode 就能判定**的那些事实** —— 打包契约是否自洽、
#     product 是否真的在 Package.swift 里声明了、C 头与契约的 ABI 版本是否一致、
#     构建脚本是否语法正确、CI 是否真的接上了、SwiftPM 包是否零外部依赖。
#
# 不管：**产物的字节** —— 那个只有 `xcodebuild` 能判定，
#     由 `.github/workflows/release.yml` 的 `xcframework` job 闭合。
#
# ⚠️ **这个门禁全绿 ≠ XCFramework 能打出来。**
#     它只保证「打出来的那一步的前提是齐的」。真正的闭合在 macOS CI。
#     把它当成「产物正确」的证据，是把证据不足当成了证据。
#
# 用法
# ----
#   scripts/check-xcframework.sh [仓库根目录]
#
# 退出码：0 = 通过；1 = 失败。
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/common.sh
. "$SCRIPT_DIR/lib/common.sh"

ROOT="${1:-$RO_REPO_ROOT}"
CONTRACT="$ROOT/core/swift/xcframework-contract.json"
BUILD_SCRIPT="$ROOT/scripts/build-xcframework.sh"
RELEASE_YML="$ROOT/.github/workflows/release.yml"

FAILED=0
fail() { ro_fail "$*"; FAILED=1; }

if [ ! -f "$CONTRACT" ]; then
  fail "找不到打包契约：core/swift/xcframework-contract.json"
  exit 1
fi

PY="$(ro_need_python)"

# ---- 1. 契约本身必须自洽 ------------------------------------------------------
CONTRACT_OUT="$("$PY" - "$CONTRACT" <<'PY'
import json, sys
doc = json.load(open(sys.argv[1], "r", encoding="utf-8"))
required = ["product", "output_name", "module_name", "header", "library_type",
            "package_dir", "min_ios_version", "abi_version", "dist_dir", "slices"]
missing = [k for k in required if k not in doc]
if missing:
    print("MISSING " + ",".join(missing))
    sys.exit(0)
if not doc["slices"]:
    print("NO_SLICES")
    sys.exit(0)
for s in doc["slices"]:
    for k in ("id", "destination", "platform", "label"):
        if k not in s:
            print("SLICE_MISSING " + s.get("id", "?") + ":" + k)
            sys.exit(0)
print("OK")
print(doc["product"])
print(doc["output_name"])
print(doc["header"])
print(doc["package_dir"])
print(doc["abi_version"])
print(doc["min_ios_version"])
for s in doc["slices"]:
    print(s["id"] + "\t" + s["destination"])
PY
)"

if printf '%s' "$CONTRACT_OUT" | grep -qE '^(MISSING|NO_SLICES|SLICE_MISSING)'; then
  fail "打包契约不自洽：$(printf '%s' "$CONTRACT_OUT" | head -n1)"
  exit 1
fi

PRODUCT="$(printf '%s\n' "$CONTRACT_OUT" | sed -n '2p')"
OUTPUT_NAME="$(printf '%s\n' "$CONTRACT_OUT" | sed -n '3p')"
HEADER_NAME="$(printf '%s\n' "$CONTRACT_OUT" | sed -n '4p')"
PKG_DIR="$(printf '%s\n' "$CONTRACT_OUT" | sed -n '5p')"
ABI_VERSION="$(printf '%s\n' "$CONTRACT_OUT" | sed -n '6p')"
MIN_IOS="$(printf '%s\n' "$CONTRACT_OUT" | sed -n '7p')"
SLICE_LINES="$(printf '%s\n' "$CONTRACT_OUT" | sed -n '8,$p')"
SLICE_COUNT="$(printf '%s\n' "$SLICE_LINES" | grep -c . || true)"

ro_pass "打包契约自洽：product=${PRODUCT}，slice 数=${SLICE_COUNT}，最低 iOS $MIN_IOS"

# ---- 2. Package.swift 必须真的声明了这个 product -----------------------------
PKG_MANIFEST="$ROOT/$PKG_DIR/Package.swift"
if [ ! -f "$PKG_MANIFEST" ]; then
  fail "找不到 Package.swift：$PKG_MANIFEST"
  exit 1
fi

if ! grep -qE "\.library\(name: *\"$PRODUCT\" *, *targets: *\[\"$PRODUCT\" *\]\)" "$PKG_MANIFEST"; then
  fail "Package.swift 里没有声明 .library(name: \"$PRODUCT\", targets: [\"$PRODUCT\"])"
  exit 1
fi
ro_pass "Package.swift 声明了 product「${PRODUCT}」"

# targets 里也必须有同名 target（否则 product 指向不存在的 target）
if ! grep -qE "\.target\(name: *\"$PRODUCT\"" "$PKG_MANIFEST"; then
  fail "Package.swift 的 targets 里没有 .target(name: \"$PRODUCT\")"
  exit 1
fi
ro_pass "Package.swift 的 targets 里存在 target「${PRODUCT}」"

# ---- 3. 零外部依赖：打包时不能去网上拉东西 -----------------------------------
if grep -nE '\.package\(|url: *"(https?|git)' "$PKG_MANIFEST" >/dev/null; then
  fail "Package.swift 出现了外部依赖 —— 打包链路必须能在离线环境里跑"
  exit 1
fi
ro_pass "SwiftPM 包零外部依赖（打包不依赖网络）"

# ---- 4. C 头与契约对账 -------------------------------------------------------
HEADER_PATH="$ROOT/$PKG_DIR/include/$HEADER_NAME"
if [ ! -f "$HEADER_PATH" ]; then
  fail "找不到 C 头：$PKG_DIR/include/$HEADER_NAME"
  exit 1
fi

HEADER_ABI="$(grep -oE '#define[[:space:]]+RO_CORE_ABI_VERSION[[:space:]]+[0-9]+' "$HEADER_PATH" \
  | grep -oE '[0-9]+$' || true)"
if [ "$HEADER_ABI" != "$ABI_VERSION" ]; then
  fail "C 头的 RO_CORE_ABI_VERSION=$HEADER_ABI 与契约的 $ABI_VERSION 不一致"
  exit 1
fi
ro_pass "C 头 RO_CORE_ABI_VERSION 与契约一致（${ABI_VERSION}）"

SYMBOLS="$(grep -oE '\bro_core_[a-z0-9_]+\(' "$HEADER_PATH" | tr -d '(' | sort -u)"
SYMBOL_COUNT="$(printf '%s\n' "$SYMBOLS" | grep -c . || true)"
if [ "$SYMBOL_COUNT" -eq 0 ]; then
  fail "C 头里解析不出任何 ro_core_* 符号"
  exit 1
fi
DUPED="$(printf '%s\n' "$SYMBOLS" | uniq -d)"
if [ -n "$DUPED" ]; then
  fail "C 头里有重复声明的符号：$(printf '%s' "$DUPED" | tr '\n' ' ')"
  exit 1
fi
ro_pass "C 头声明了 $SYMBOL_COUNT 个 C ABI 符号（无重复声明）"

# ---- 5. 构建脚本：存在、语法正确、且**读契约**而不是写死 ----------------------
if [ ! -f "$BUILD_SCRIPT" ]; then
  fail "找不到构建脚本：scripts/build-xcframework.sh"
  exit 1
fi
if ! bash -n "$BUILD_SCRIPT"; then
  fail "构建脚本有语法错误：scripts/build-xcframework.sh"
  exit 1
fi
ro_pass "构建脚本存在且 bash 语法正确"

if ! grep -q 'xcframework-contract.json' "$BUILD_SCRIPT"; then
  fail "构建脚本没有引用打包契约 —— 它必须读契约，而不是自己写死一份常量"
  exit 1
fi
ro_pass "构建脚本读契约（不写死第二份常量）"

# 构建脚本必须从**头文件**推导符号清单，而不是手写一份
if ! grep -qE 'ro_core_\[a-z0-9_\]' "$BUILD_SCRIPT"; then
  fail "构建脚本没有从 C 头推导期望符号 —— 手写符号清单就是第二份真源"
  exit 1
fi
ro_pass "构建脚本从 C 头推导期望符号（无第二份符号清单）"

# ---- 6. CI 必须真的接上 ------------------------------------------------------
if [ ! -f "$RELEASE_YML" ]; then
  fail "找不到 release.yml"
  exit 1
fi
if ! grep -q 'build-xcframework.sh' "$RELEASE_YML"; then
  fail "release.yml 里没有调用 build-xcframework.sh —— 打包链路没有接进流水线"
  exit 1
fi
ro_pass "release.yml 接上了打包脚本"

if ! grep -q "$OUTPUT_NAME" "$RELEASE_YML"; then
  fail "release.yml 里没有出现产物名 $OUTPUT_NAME"
  exit 1
fi
ro_pass "release.yml 的产物名与契约一致（${OUTPUT_NAME}）"

# ---- 7. 说明：产物字节由 macOS CI 闭合 --------------------------------------
ro_note "产物字节由 macOS CI 的 xcframework job 闭合（本地无 Xcode，本门禁只管前提）"

if [ "$FAILED" -ne 0 ]; then
  exit 1
fi
ro_pass "XCFramework 打包链路门禁通过"
exit 0
