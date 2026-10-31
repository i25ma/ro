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
    for k in ("id", "destination", "platform", "label", "sdk"):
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
    print(s["id"] + "\t" + s["destination"] + "\t" + s["platform"] + "\t" + s["sdk"])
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

if ! grep -qE "\.library\(name: *\"$PRODUCT\" *(, *type: *\.[a-zA-Z]+ *)?, *targets: *\[\"$PRODUCT\" *\]\)" "$PKG_MANIFEST"; then
  fail "Package.swift 里没有声明 .library(name: \"$PRODUCT\", …, targets: [\"$PRODUCT\"])"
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

# ---- 5b. 构建脚本的**形态**：四处只有真环境才会暴露的坑 ------------------
#
# 这段脚本**从来没在 macOS CI 上跑通过**（第一次真跑就炸），而下面四条是
# **读代码就能确定**的 —— 它们各自的失败形态都是「报错离原因很远」：
#
#   ① **xcodebuild 跑错目录**：它从当前目录找项目 / 工作区 / 包，仓根没有
#      `Package.swift` → 报「does not appear to be a Swift package」，
#      那句话看起来像「包有问题」，实际是「跑错目录了」。
#   ② **静态库不能用 `archive` 动作**：archive 只支持可归档的产物
#      （动态 framework / app）；契约声明的正是 static。
#   ③ **Mach-O 的符号带一个前导下划线**：`nm` 打印 `_ro_core_init`，
#      头文件里写的是 `ro_core_init` → 直接比对**永远**判「符号缺失」。
#      （ELF 没有这个下划线 → 这个坑**只**在 macOS 上出现。）
#   ④ **契约的 slice 字段靠 dict 插入顺序读**：键序一换，
#      `destination` 与 `label` 就互换 → xcodebuild 拿到不存在的 destination。
#
# ⚠️ 这些断言是**静态**的：它们判的是「脚本的形态对不对」，
#    不是「产物打不打得出来」—— 后者只有 macOS CI 能判定。
LIB_TYPE="$(sed -n 's/.*"library_type"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' "$CONTRACT" | head -n1)"
case "$LIB_TYPE" in
  static|dynamic) ;;
  *)
    fail "打包契约的 library_type 是 '${LIB_TYPE}' —— 构建脚本不知道该用 archive 还是 build"
    exit 1
    ;;
esac
ro_pass "打包契约声明了已知的 library_type（${LIB_TYPE}）"

# ⚠️ 判的是**每一次**构建调用都配一次 `cd "$PKG_PATH"` —— 不是「存在一处就行」。
#    只判存在的话，改坏其中一处它照样绿（而那一处正好是「跑错目录」的那一处）。
BUILD_CALLS="$(grep -vE '^[[:space:]]*#' "$BUILD_SCRIPT" | grep -cE 'xcodebuild (build|archive)' || true)"
PKG_CDS="$(grep -c 'cd "\$PKG_PATH"' "$BUILD_SCRIPT" || true)"
if [ "$PKG_CDS" -eq 0 ] || [ "$PKG_CDS" -lt "$BUILD_CALLS" ]; then
  fail "构建脚本里每一次 xcodebuild 构建调用都必须在 SwiftPM 包目录里跑（现在 ${PKG_CDS} 处 cd / ${BUILD_CALLS} 处构建调用）—— xcodebuild 从当前目录找包，仓根没有 Package.swift，报错会变成「does not appear to be a Swift package」（看起来像包坏了，其实是跑错目录了）"
  exit 1
fi
ro_pass "构建脚本在 SwiftPM 包目录里跑 xcodebuild（${PKG_CDS} 处 cd 覆盖 ${BUILD_CALLS} 处构建调用）"

if ! grep -qE '\[ "\$LIB_TYPE" = "static" \]' "$BUILD_SCRIPT" \
  || ! grep -q 'BUILD_ACTION=' "$BUILD_SCRIPT"; then
  fail "构建脚本没有按契约的 library_type 选构建动作 —— 静态库 product **不可归档**（archive 只支持动态 framework / app），而契约声明的就是 static"
  exit 1
fi
# 契约是 static 时，**静态分支选的动作必须就是 build**。
# ⚠️ 用 bash 的 `case` 而不是 `grep -A3 | grep -q`：管道里 `grep -q` 提前退出会
#    给上游发 SIGPIPE → `set -o pipefail` 下整条管道变成 141 → 判断结果翻转。
STATIC_BRANCH="$(grep -A 3 '\[ "\$LIB_TYPE" = "static" \]' "$BUILD_SCRIPT" || true)"
case "$STATIC_BRANCH" in
  *'BUILD_ACTION="build"'*) ;;
  *)
    fail "构建脚本的静态分支选的动作不是 build —— 静态库 product 不可归档（archive 只支持动态 framework / app），而契约声明的就是 static"
    exit 1
    ;;
esac
ro_pass "构建脚本按 library_type 选构建动作（静态库走 build）"

if ! grep -q "sed 's/^_//'" "$BUILD_SCRIPT"; then
  fail "构建脚本的符号比对没有剥掉 Mach-O 的**前导下划线** —— nm 在 macOS 上打印 _ro_core_init，而头文件里是 ro_core_init → 符号检查**永远**判缺失（这个坑只在 macOS 上出现，本机 Linux 验不到）"
  exit 1
fi
ro_pass "构建脚本的符号比对容忍 Mach-O 的前导下划线"

if ! grep -qE '\("id", *"destination", *"platform", *"label", *"sdk"\)' "$BUILD_SCRIPT"; then
  fail "构建脚本读契约的 slice 字段时**没有显式按键名** —— 靠 dict 插入顺序的话，契约里换个键序 destination 与 label 就会互换 → xcodebuild 拿到不存在的 destination，报错离原因很远"
  exit 1
fi
ro_pass "构建脚本按显式键名读契约的 slice 字段"

# ---- 5c. 失败必须**看得见**：错误行 + 日志可下载 -----------------------------
#
# 2026-10-31 第二次真跑：xcframework 作业红了，而屏幕上只有一串
# `Intermediates.noindex/.../Objects-normal/arm64/xxx.o` 路径 ——
# **一行都没说为什么**（真正的 `error:` 在日志的上面几十行）。
#
# 「报错离原因很远」在这里有**两层**，两层都得堵：
#   ① **诊断信息本身**要含错误行 —— 脚本先捞 `error:` 行，再给日志尾部；
#   ② **完整日志**要能被下载 —— workflow 把它作为 artifact 上传。
#      「在手机上翻日志」不现实，而这是排障的第一手材料。
#
# ⚠️ 判的是**每一处**构建调用都配一次错误行输出（计数比较），
#    不是「存在一处就行」—— 只改坏其中一处它照样绿。
ERROR_GREPS="$(grep -cE "grep -nE 'error:" "$BUILD_SCRIPT" || true)"
XCODEBUILD_CALLS="$(grep -vE '^[[:space:]]*#' "$BUILD_SCRIPT" | grep -cE 'xcodebuild (build|archive)' || true)"
if [ "$ERROR_GREPS" -lt "$XCODEBUILD_CALLS" ]; then
  fail "构建脚本有 ${XCODEBUILD_CALLS} 处构建调用，但只有 ${ERROR_GREPS} 处在失败时输出**错误行** —— xcodebuild 的日志尾部只有「The following build commands failed:」加一串路径，**一行都没说为什么**（2026-10-31 第二次真跑就是这样：屏幕上只看到一串 Intermediates 路径）"
  exit 1
fi
ro_pass "构建脚本每一处构建调用失败时都先输出错误行（${ERROR_GREPS} 处 / ${XCODEBUILD_CALLS} 处）"

if ! grep -q 'xcframework-build-logs' "$RELEASE_YML"; then
  fail "release.yml 没有把 xcframework 的构建日志作为 artifact 上传 —— 失败时**拿不到完整日志**，只能翻页面上的尾部（2026-10-31 第二次真跑就是这样）"
  exit 1
fi
ro_pass "release.yml 把构建日志作为 artifact 上传（失败时可下载）"

# ---- 5d. 静态库不许开 library evolution --------------------------------------
#
# 2026-10-31 第三次真跑（iOS）的**首因**：
#
#     RoCore.private.swiftinterface:188:18: error:
#       'RoTrigger' is not a member type of enum 'RoCore.RoCore'
#
# 机制：`BUILD_LIBRARY_FOR_DISTRIBUTION=YES` 是**动态库**（resilient ABI）的概念；
# 静态库没有 ABI 可演进。它在静态库上不只是「无用」——
# 它会打开 `-enable-library-evolution` → 编译器为每个模块生成 `.swiftinterface`
# （模块 public API 的**文本**表示）→ 而本包的 public API **无法通过 interface 往返**：
#
#   · 模块名叫 `RoCore`，里面**又有一个顶层枚举也叫 `RoCore`**；
#   · `RoPlan.init` / `RoSdkEntry.init` 的**默认参数**引用了同模块的
#     `RoConsentMode` / `RoTrigger` → interface 把它们写成**模块限定名**
#     `RoCore.RoTrigger`；
#   · 重新解析 interface 时 `RoCore` **被同名的枚举遮蔽** →
#     「枚举 `RoCore` 的成员 `RoTrigger`」不存在 → 编译失败。
#
# **macOS 的 `swift build` 复现不了**（它不开 library evolution）→
# 这就是「macOS 全绿 / iOS 全红」的唯一解释。
#
# ⚠️ 判的是**代码行**里这个 flag 出现 0 次 —— **注释行必须剥掉**：
#    禁令的**理由**就写在注释里（含 flag 名本身），
#    不剥注释的话这条断言会对着自己的说明报红（而报红的理由是错的）。
#    → 和「静态守卫的标记会匹配到注释里的散文」是同一条教训。
CODE_FLAG_HITS="$(grep -vE '^[[:space:]]*#' "$BUILD_SCRIPT" \
  | grep -c 'BUILD_LIBRARY_FOR_DISTRIBUTION' || true)"
if [ "$CODE_FLAG_HITS" -ne 0 ]; then
  fail "构建脚本的**代码行**里出现了 BUILD_LIBRARY_FOR_DISTRIBUTION（${CODE_FLAG_HITS} 处）—— 那是**动态库**（resilient ABI）的概念，静态库开了会打开 -enable-library-evolution → 编译器生成 .swiftinterface → 本包模块名 RoCore 与顶层枚举 RoCore 同名 → interface 重解析时被同名枚举遮蔽 → 'RoTrigger' is not a member type of enum 'RoCore.RoCore'（2026-10-31 第三次真跑的首因）"
  exit 1
fi
ro_pass "构建脚本不开 library evolution（代码行里没有 BUILD_LIBRARY_FOR_DISTRIBUTION）"

# 禁令的**理由**必须留在文件里 —— 否则后人会把它当成历史包袱直接删掉，
# 而删掉之后的失败形态是「macOS 全绿 / iOS 全红」的编译错误（极难自查）。
if ! grep -qF 'enable-library-evolution' "$BUILD_SCRIPT" \
  || ! grep -qF 'RoCore.RoTrigger' "$BUILD_SCRIPT"; then
  fail "构建脚本里没有留下「为什么不开 library evolution」的理由（要能看到 -enable-library-evolution 与 RoCore.RoTrigger 这两个标识符）—— 禁令没了理由，下一个维护者会以为它是随手写的历史包袱"
  exit 1
fi
ro_pass "构建脚本留了不开 library evolution 的理由（可自查）"

# 诊断（**不判定成败**）：扫出「模块名 == 顶层类型名」的冲突。
# 冲突在 → 禁令**现在**仍然必要；冲突不在 → 说明那条禁令可以重新评估
# （但那仍是一次**合同变更**，得走三端对账，不在打包脚本里偷偷做）。
#
# ⚠️ 模块名**从 Package.swift 推导**，不写死 —— 写死的名字必然漂移。
MODULE_NAMES="$(grep -oE '\.target\(name: *"[A-Za-z_][A-Za-z0-9_]*"' "$PKG_MANIFEST" \
  | sed 's/.*"\([^"]*\)".*/\1/' | sort -u)"
COLLISIONS=""
for m in $MODULE_NAMES; do
  src_dir="$ROOT/$PKG_DIR/Sources/$m"
  [ -d "$src_dir" ] || continue
  hits="$(grep -hoE "^public (enum|struct|class|actor|protocol) ${m}\b" "$src_dir"/*.swift 2>/dev/null \
    | wc -l | tr -d ' ' || true)"
  if [ "${hits:-0}" -gt 0 ]; then
    COLLISIONS="${COLLISIONS} ${m}(${hits})"
  fi
done
if [ -n "$COLLISIONS" ]; then
  ro_note "检测到「模块名 == 顶层类型名」冲突：${COLLISIONS} → 不开 library evolution 的禁令现在仍然必要"
else
  ro_note "未检测到「模块名 == 顶层类型名」冲突 → 若将来要开 library evolution，需先走合同变更流程"
fi

# ---- 5e. 契约 ↔ Package.swift ↔ 构建脚本：三方不许漂移 ----------------------
#
# 2026-10-31 第四次真跑的新症状：构建**成功**了，可
# `Products/<cfg>-<sdk>/` 里**只有 `.swiftmodule`、没有 `lib*.a`**
# → 「产物根本没生成」。
#
# 根因：`Package.swift` 里那个 product **没写 `type:`** ——
# SwiftPM 的 `.library` 不写 `type` 就是 `automatic`，而
# **xcodebuild 对 `automatic` 的 product 不产出静态库**
# （只编出模块与目标文件）。对称的事实：要产出 framework 也必须显式写
# `type: .dynamic` —— 这是 SwiftPM → XCFramework 配方的硬前提。
#
# 所以三处必须一致，缺一不可：
#   ① 契约 `library_type` ↔ `Package.swift` 里该 product 的 `type:`；
#   ② 契约每个 slice 的 `sdk` ↔ 它的 `platform`；
#   ③ 构建脚本必须**用契约里的 sdk**，不许写死。
#
# 另加一条：**产物定位不许只搜 `Build/Products`** ——
# 「产物落在别处」与「产物根本没生成」是两件**完全不同**的事，
# 只搜一个固定目录会把它们报成同一句话，而这两件事的处置完全不同。
PKG_TYPE="$("$PY" - "$PKG_MANIFEST" "$PRODUCT" <<'PY'
import re, sys
text = open(sys.argv[1], encoding="utf-8").read()
name = sys.argv[2]
m = re.search(r'\.library\(\s*name:\s*"%s"(.*?)\)' % re.escape(name), text, re.S)
if m:
    t = re.search(r'type:\s*\.([A-Za-z]+)', m.group(1))
    if t:
        print(t.group(1))
PY
)"
if [ -z "$PKG_TYPE" ]; then
  fail "Package.swift 里的 product「${PRODUCT}」**没有显式声明 type** —— SwiftPM 的 .library 不写 type 就是 automatic，而 xcodebuild 对 automatic 的 product **不产出静态库**（只编出 .swiftmodule，没有 lib*.a）→ 构建成功却没有产物可打包（2026-10-31 第四次真跑的头号症状）"
  exit 1
fi
if [ "$PKG_TYPE" != "$LIB_TYPE" ]; then
  fail "Package.swift 里 product「${PRODUCT}」的 type 是 .${PKG_TYPE}，而契约的 library_type 是 ${LIB_TYPE} —— 契约与 Package.swift 是两份真源，必须一致，否则 xcodebuild 产出的形态和打包脚本期待的形态对不上"
  exit 1
fi
ro_pass "Package.swift 的 product type（.${PKG_TYPE}）与契约的 library_type（${LIB_TYPE}）一致"

SLICE_BAD=""
while IFS=$'\t' read -r s_id s_dest s_plat s_sdk; do
  [ -z "${s_id:-}" ] && continue
  case "$s_plat" in
    *Simulator*) expect_sdk="iphonesimulator" ;;
    iOS)         expect_sdk="iphoneos" ;;
    *)           expect_sdk="" ;;
  esac
  if [ -n "$expect_sdk" ] && [ "$s_sdk" != "$expect_sdk" ]; then
    SLICE_BAD="${SLICE_BAD} ${s_id}(platform=${s_plat} 但 sdk=${s_sdk})"
  fi
done <<EOF
$SLICE_LINES
EOF
if [ -n "$SLICE_BAD" ]; then
  fail "契约里 slice 的 sdk 与 platform 不一致：${SLICE_BAD} —— 构建用哪个 SDK 由契约说了算，platform 与 sdk 必须对得上（Simulator → iphonesimulator / iOS → iphoneos）"
  exit 1
fi
ro_pass "契约里每个 slice 的 sdk 都与 platform 对得上"

if ! grep -qE '\-sdk +"\$sdk"' "$BUILD_SCRIPT"; then
  fail "构建脚本没有用契约给出的 sdk（-sdk \"\$sdk\"）—— 构建用哪个 SDK 必须由契约说了算"
  exit 1
fi
# ⚠️ 「写死了某个 sdk」这条必须**只看代码行** ——
#    注释里可以出现 `iphoneos`（比如解释映射关系），那不算写死。
HARDCODED_SDK="$(grep -vE '^[[:space:]]*#' "$BUILD_SCRIPT" | grep -cE '\-sdk +"?iphoneos' || true)"
if [ "$HARDCODED_SDK" -ne 0 ]; then
  fail "构建脚本里写死了 -sdk iphoneos（${HARDCODED_SDK} 处）—— SDK 必须来自契约（每个 slice 一个），写死的那份必然和契约漂移"
  exit 1
fi
ro_pass "构建脚本的 SDK 来自契约（没有写死）"

if ! grep -q 'SEARCH_ROOT="$dd"' "$BUILD_SCRIPT" || ! grep -q 'find "$SEARCH_ROOT"' "$BUILD_SCRIPT"; then
  fail "构建脚本的产物定位没有覆盖 derived data 全树（SEARCH_ROOT）—— 只搜 Build/Products 的话，「产物落在别处」和「产物根本没生成」会被报成同一句话，而这两件事的处置完全不同（2026-10-31 第四次真跑）"
  exit 1
fi
if ! grep -q 'LOG_STATIC=' "$BUILD_SCRIPT"; then
  fail "构建脚本没有从构建日志里取产物路径（LOG_STATIC）—— xcodebuild 把自己写的输出路径记在日志里（Touch / Libtool），那是最权威的来源"
  exit 1
fi
ro_pass "构建脚本的产物定位覆盖日志 / 标准路径 / derived data 全树三层"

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
# ---- 8. 门禁自检：新增那几条断言必须**真的会红** ----------------------------
# 这一步的作用是**证明上面那组断言不是摆设**：把构建脚本逐条改回
# 2026-10-31 那几种「只有真环境才会暴露」的形态，门禁必须当场报红，
# 并**点名正确的理由**。
#
# ⚠️ 没有它，一个永远返回 0 的门禁也会全绿 ——
#    而它看起来像在守着那几件事。
#
# ⚠️⚠️ **哨兵 `RO_XCF_SELFTEST=0` 是这个自检能存在的前提。**
#    本自检的做法是「把门禁连同被测文件拷进临时树、改坏、再跑一遍」——
#    而本门禁**自己**又会调用本自检 → 不加哨兵就是**无限递归**。
#    递归的表现极具误导性：临时树里报
#    「can't open file '.../tools/selftest_xcframework_gate.py'」——
#    看着像「路径传错了 / 参数错位了」，实际是**递归把自己套进去了**。
#    哨兵由自检在调用门禁时设置 → 内层门禁跳过本步，递归到此为止。
#    （哨兵本身也被变异 ⑤ 盯着：摘掉它 → 立刻当场报红。）
if [ "${RO_XCF_SELFTEST:-1}" = "1" ]; then
  SELFTEST="$ROOT/tools/selftest_xcframework_gate.py"
  if [ ! -f "$SELFTEST" ]; then
    ro_fail "找不到门禁自检脚本：tools/selftest_xcframework_gate.py"
    exit 1
  fi
  set +e
  "$PY" "$SELFTEST" "$ROOT"
  SELFTEST_RC=$?
  set -e

  if [ "$SELFTEST_RC" -ne 0 ]; then
    ro_fail "门禁自检未通过 —— 上面那组断言不可信（门禁本身可能坏了）"
    exit 1
  fi
  ro_pass "门禁自检通过（每一条形态变异都被抓到，清单见自检输出）"
else
  ro_note "门禁自检在本次调用中被跳过（RO_XCF_SELFTEST=0）—— 这是自检内部再调用门禁的那一层，递归到此为止"
fi

ro_pass "XCFramework 打包链路门禁通过"
exit 0
