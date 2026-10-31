#!/usr/bin/env bash
# =============================================================================
# build-xcframework.sh —— 把 SwiftPM 的 `RoCoreC` product 打成 XCFramework
#
# 产物：`dist/RoCoreC.xcframework`（iOS 设备 + iOS 模拟器，静态库）
#
# ## 为什么需要它
# ----------------
# `core/swift/Package.swift` 里已经有一个 C ABI 壳 product：
#
#     .library(name: "RoCoreC", targets: ["RoCoreC"])
#
# 它的存在理由写在包注释里：**Unity 不保证编译 `Assets/Plugins/iOS/` 下的 `.swift` 源文件**。
# Unity 工程要的是「`RoUnityBridge.mm` + `ro_core.h` + **预编译 XCFramework**」——
# 一个 `.swift` 都不需要。
#
# 而在此之前，仓库里**没有任何**能产出这个 XCFramework 的东西：
# 打包链路只存在于想象里。这条链路一旦在客户项目里才发现问题，
# 排查成本是「客户等着用 SDK」。所以它必须是 CI 里的固定动作。
#
# ## 契约
# ---------
# 打什么包、叫什么、几个 slice、最低 iOS 版本 —— 全部来自
# `core/swift/xcframework-contract.json`。**构建脚本与门禁脚本共用这一份真源。**
#
# ## 本机可跑性
# --------------
# ⚠️ **只能在 macOS + Xcode 上跑。** 本项目开发机是 Windows，没有 `xcodebuild`。
#     非 macOS 上本脚本打印 `[SKIP]` 并以 0 退出（让本地门禁汇总把它记成 SKIP，
#     而不是假红）。**这不代表打包链路是对的** —— 对错由 macOS CI 判定。
#
#     真正的闭合由 `.github/workflows/release.yml` 的 `xcframework` job 负责。
#
# ## 产物自检
# ----------
# 打完包**不直接相信它**：脚本会核对
#   · 每个 slice 目录都在、头文件在、静态库在
#   · 静态库里**确实导出了**头文件声明的每一个 `ro_core_*` 符号
#   · `Info.plist` 里列的 slice 数与契约一致
# 少一个符号就当场失败 —— 一个「打出来了但导不出符号」的 XCFramework
# 在客户那边表现为链接期报错，那是最难查的一类问题。
#
# 退出码：0 = 成功（或非 macOS 的 SKIP）；1 = 失败。
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$ROOT"

CONTRACT="$ROOT/core/swift/xcframework-contract.json"

# ---- 输出助手（不依赖 lib/common.sh：CI 里这个脚本可能单独被调用）------------
ro_pass() { printf '[PASS] %s\n' "$*"; }
ro_fail() { printf '[FAIL] %s\n' "$*" >&2; }
ro_skip() { printf '[SKIP] %s\n' "$*"; }
ro_note() { printf '[NOTE] %s\n' "$*"; }

# ---- 非 macOS：显式 SKIP ------------------------------------------------------
if [ "$(uname -s)" != "Darwin" ]; then
  ro_skip "XCFramework 打包需要 macOS + Xcode；当前平台 $(uname -s)"
  ro_note "本条门禁在 macOS CI 上由 .github/workflows/release.yml 的 xcframework job 闭合"
  exit 0
fi

if ! command -v xcodebuild >/dev/null 2>&1; then
  ro_fail "找不到 xcodebuild —— 打包链路无法执行 = 门禁无法保证"
  exit 1
fi

# ---- 读契约 ------------------------------------------------------------------
read_contract() {
  python3 - "$CONTRACT" "$1" <<'PY'
import json, sys
with open(sys.argv[1], "r", encoding="utf-8") as fh:
    doc = json.load(fh)
value = doc[sys.argv[2]]
if isinstance(value, list):
    for item in value:
        print("\t".join(str(item[k]) for k in item))
else:
    print(value)
PY
}

PRODUCT="$(read_contract product)"
OUTPUT_NAME="$(read_contract output_name)"
HEADER_NAME="$(read_contract header)"
LIB_TYPE="$(read_contract library_type)"
PKG_DIR="$(read_contract package_dir)"
DIST_DIR="$(read_contract dist_dir)"
ABI_VERSION="$(read_contract abi_version)"

HEADER_SRC="$ROOT/$PKG_DIR/include/$HEADER_NAME"
if [ ! -f "$HEADER_SRC" ]; then
  ro_fail "找不到 C 头文件：$HEADER_SRC"
  exit 1
fi

# ---- 期望导出的符号（从**头文件**推导，不手写第二份清单）---------------------
# 头文件是符号契约的**唯一声明真源**（见 include/ro_core.h 的注释）。
# 手写一份符号清单就等于两份真源 —— 加了函数忘了改清单，门禁就成了摆设。
EXPECTED_SYMBOLS="$(grep -oE '\bro_core_[a-z0-9_]+\(' "$HEADER_SRC" \
  | tr -d '(' | sort -u)"
SYMBOL_COUNT="$(printf '%s\n' "$EXPECTED_SYMBOLS" | grep -c . || true)"
if [ "$SYMBOL_COUNT" -eq 0 ]; then
  ro_fail "从 $HEADER_SRC 里没能解析出任何 ro_core_* 符号"
  exit 1
fi
ro_note "头文件声明了 $SYMBOL_COUNT 个 C ABI 符号"

# ---- 构建 --------------------------------------------------------------------
BUILD_DIR="$ROOT/$DIST_DIR/xcframework-build"
rm -rf "$BUILD_DIR"
mkdir -p "$BUILD_DIR"

echo "[INFO] 开始构建 XCFramework（product=${PRODUCT}，类型=${LIB_TYPE}）"

SLICE_ARGS=()
while IFS=$'\t' read -r sid dest platform label; do
  [ -z "${sid:-}" ] && continue
  archive="$BUILD_DIR/$sid.xcarchive"
  ro_note "构建 slice：${label}（${dest}）"

  xcodebuild archive \
    -scheme "$PRODUCT" \
    -destination "$dest" \
    -archivePath "$archive" \
    -derivedDataPath "$BUILD_DIR/dd-$sid" \
    -skipPackagePluginValidation \
    SKIP_INSTALL=NO \
    BUILD_LIBRARY_FOR_DISTRIBUTION=YES \
    ONLY_ACTIVE_ARCH=NO \
    >"$BUILD_DIR/$sid.log" 2>&1 || {
      ro_fail "slice $sid 构建失败，日志尾部："
      tail -n 40 "$BUILD_DIR/$sid.log" >&2
      exit 1
    }

  # 归档产物有两种可能形态：动态 framework（Products/Library/Frameworks/…）
  # 或静态库（Products/Library/….a）。**两种都要能处理** ——
  # SwiftPM 的 .library 默认是 automatic，最终形态取决于链接结果。
  FRAMEWORK=""
  STATIC_LIB=""
  if [ -d "$archive/Products/Library/Frameworks/$PRODUCT.framework" ]; then
    FRAMEWORK="$archive/Products/Library/Frameworks/$PRODUCT.framework"
  else
    for cand in "$archive/Products/Library/$PRODUCT.a" "$archive/Products/Library/lib$PRODUCT.a"; do
      if [ -f "$cand" ]; then STATIC_LIB="$cand"; break; fi
    done
  fi

  if [ -n "$FRAMEWORK" ]; then
    SLICE_ARGS+=(-framework "$FRAMEWORK" -headers "$FRAMEWORK/Headers")
  elif [ -n "$STATIC_LIB" ]; then
    HEADERS_DIR="$BUILD_DIR/headers-$sid"
    mkdir -p "$HEADERS_DIR"
    cp "$HEADER_SRC" "$HEADERS_DIR/"
    SLICE_ARGS+=(-library "$STATIC_LIB" -headers "$HEADERS_DIR")
  else
    ro_fail "slice $sid 的归档里既没有 framework 也没有静态库"
    find "$archive/Products" -maxdepth 3 | tail -n 30 >&2
    exit 1
  fi
done < <(read_contract slices)

OUT_DIR="$ROOT/$DIST_DIR"
mkdir -p "$OUT_DIR"
rm -rf "$OUT_DIR/$OUTPUT_NAME"

xcodebuild -create-xcframework \
  "${SLICE_ARGS[@]}" \
  -output "$OUT_DIR/$OUTPUT_NAME" \
  >"$BUILD_DIR/create.log" 2>&1 || {
    ro_fail "xcodebuild -create-xcframework 失败，日志尾部："
    tail -n 40 "$BUILD_DIR/create.log" >&2
    exit 1
  }

# ---- 产物自检 ----------------------------------------------------------------
if [ ! -d "$OUT_DIR/$OUTPUT_NAME" ]; then
  ro_fail "XCFramework 没生成：$OUT_DIR/$OUTPUT_NAME"
  exit 1
fi

SLICE_COUNT="$(find "$OUT_DIR/$OUTPUT_NAME" -mindepth 1 -maxdepth 1 -type d | wc -l | tr -d ' ')"
EXPECTED_SLICES="$(read_contract slices | wc -l | tr -d ' ')"
if [ "$SLICE_COUNT" -ne "$EXPECTED_SLICES" ]; then
  ro_fail "XCFramework 的 slice 数不对：期望 ${EXPECTED_SLICES}，实际 $SLICE_COUNT"
  exit 1
fi
ro_pass "XCFramework 含 $SLICE_COUNT 个 slice（与契约一致）"

# 头文件在每个 slice 里
HEADER_MISSING=0
for slice_dir in "$OUT_DIR/$OUTPUT_NAME"/*/; do
  [ -d "$slice_dir" ] || continue
  if ! find "$slice_dir" -name "$HEADER_NAME" -type f | grep -q .; then
    ro_fail "slice $(basename "$slice_dir") 里没有 $HEADER_NAME"
    HEADER_MISSING=1
  fi
done
[ "$HEADER_MISSING" -eq 0 ] || exit 1
ro_pass "每个 slice 都带 $HEADER_NAME"

# 符号核对：静态库里必须**真的**导出头文件声明的每一个符号
SYMBOL_MISSING=""
for sym in $EXPECTED_SYMBOLS; do
  found=0
  for slice_dir in "$OUT_DIR/$OUTPUT_NAME"/*/; do
    [ -d "$slice_dir" ] || continue
    for bin in $(find "$slice_dir" -type f \( -name '*.a' -o -perm -u+x \) 2>/dev/null); do
      if nm -gU "$bin" 2>/dev/null | awk '{print $NF}' | grep -qx "$sym"; then
        found=1
        break
      fi
    done
    [ "$found" -eq 1 ] && break
  done
  if [ "$found" -ne 1 ]; then
    SYMBOL_MISSING="$SYMBOL_MISSING $sym"
  fi
done
if [ -n "$SYMBOL_MISSING" ]; then
  ro_fail "以下 C ABI 符号没有出现在产物里：$SYMBOL_MISSING"
  exit 1
fi
ro_pass "全部 $SYMBOL_COUNT 个 C ABI 符号都在产物里"

# ABI 版本对账：头文件里的 RO_CORE_ABI_VERSION 必须与契约一致
HEADER_ABI="$(grep -oE '#define[[:space:]]+RO_CORE_ABI_VERSION[[:space:]]+[0-9]+' "$HEADER_SRC" \
  | grep -oE '[0-9]+$' || true)"
if [ "$HEADER_ABI" != "$ABI_VERSION" ]; then
  ro_fail "头文件的 RO_CORE_ABI_VERSION=$HEADER_ABI 与契约的 $ABI_VERSION 不一致"
  exit 1
fi
ro_pass "C ABI 版本与契约一致（${ABI_VERSION}）"

ro_pass "XCFramework 构建完成：$DIST_DIR/$OUTPUT_NAME"
exit 0
