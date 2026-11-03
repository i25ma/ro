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
  fail "构建脚本的**代码行**里出现了 BUILD_LIBRARY_FOR_DISTRIBUTION（${CODE_FLAG_HITS} 处）—— 那是**动态库**（resilient ABI）的概念，静态库开了会打开 -enable-library-evolution → 编译器生成 .swiftinterface → 当年模块名 RoCore 与顶层枚举 RoCore 同名 → interface 重解析时被同名枚举遮蔽 → 'RoTrigger' is not a member type of enum 'RoCore.RoCore'（2026-10-31 第三次真跑的首因；2026-11-05 模块已改名 RoCoreKit，遮蔽的成因已消失 —— 但**这条禁令本身不变**：它是动态库的概念，静态库没有 ABI 可演进）"
  exit 1
fi
ro_pass "构建脚本不开 library evolution（代码行里没有 BUILD_LIBRARY_FOR_DISTRIBUTION）"

# 禁令的**理由**必须留在文件里 —— 否则后人会把它当成历史包袱直接删掉，
# 而删掉之后的失败形态是「macOS 全绿 / iOS 全红」的编译错误（极难自查）。
#
# ⚠️ 标记 `RoCoreKit.RoTrigger` 里的**模块名**必须跟着改名走（2026-11-05：
#    模块 `RoCore` → `RoCoreKit`）。这里判的是「文件里还留着当年的现场」，
#    而**现场就在构建脚本的注释里**（`RoCoreKit.RoTrigger` 是 interface
#    往返失败时写下的那个**模块限定名**）。
if ! grep -qF 'enable-library-evolution' "$BUILD_SCRIPT" \
  || ! grep -qF 'RoCoreKit.RoTrigger' "$BUILD_SCRIPT"; then
  fail "构建脚本里没有留下「为什么不开 library evolution」的理由（要能看到 -enable-library-evolution 与 RoCoreKit.RoTrigger 这两个标识符）—— 禁令没了理由，下一个维护者会以为它是随手写的历史包袱"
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
  # ⚠️ **`final class` 也必须认** ——
  #    2026-11-05：本段原来只认 `^public (enum|struct|class|actor|protocol) X`，
  #    于是 `public final class RoTelemetry` **被判成「不冲突」** →
  #    诊断输出「未检测到冲突」，而实际上**有**一处（第三处，早于改名）。
  #    → 判定口径必须与 `tools/check_naming.py`（新命名守卫）**一致**（那边认 `final `）。
  #      两份口径漂了，就会出现「守卫报冲突、诊断说没冲突」这种自相矛盾。
  #    ⚠️ 第三处随后**一并改名**（`RoTelemetry` → `RoTelemetryKit`）→ 现在一处都不剩，
  #       所以本诊断现在的输出是「未检测到冲突」—— 那是**真的**没有，
  #       不是当年那种「漏判 `final class` 造成的假阴性」。
  hits="$(grep -hoE "^public (final )?(enum|struct|class|actor|protocol) ${m}\b" "$src_dir"/*.swift 2>/dev/null \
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

# ⚠️ **下面这组断言只看代码行** ——
#    「为什么这么做」的说明就写在构建脚本的注释里，而说明里**必然**会出现
#    `ar -t` / `libtool -static` / `Intermediates.noindex` 这些标记 →
#    不剥注释的话，这组断言会**对着自己的说明报绿**（标记还在，只是搬进了注释）。
#    → 和「静态守卫的标记会匹配到注释里的散文」是同一条教训。
BUILD_CODE_LINES="$(grep -vE '^[[:space:]]*#' "$BUILD_SCRIPT" || true)"

# ⚠️ 「失败诊断要列出 derived data 里的 target 目录」这条**也只看代码行** ——
#    构建脚本的**注释里也在讲** Intermediates.noindex（文件头 ⑦ 段就写着
#    「不去 Intermediates.noindex 兜底」）→ 不剥注释的话，
#    把诊断那行**代码**删掉，这条断言照样绿。
#
# ⚠️ 而且判的是「**真的去搜**那个目录」，不是「提到那个目录」——
#    失败消息里的那句话（`ro_fail "……（Intermediates.noindex）……"`）
#    本身也含这个标识符 → 只数「提到」的话，删掉搜索那行照样绿。
INTERMEDIATES_HITS="$(printf '%s\n' "$BUILD_CODE_LINES" | grep -cE 'find .*Intermediates\.noindex' || true)"
if [ "$INTERMEDIATES_HITS" -eq 0 ]; then
  fail "构建脚本的失败诊断没有列出 derived data 里的 target 目录（Intermediates.noindex）—— 只看 Build/Products 的话，「产物落在别处」和「产物根本没生成」会被报成同一句话，而这两件事的处置完全不同（2026-10-31 第四次真跑）"
  exit 1
fi
ro_pass "构建脚本的失败诊断覆盖 derived data 的 target 目录"

# ---- 5f. 静态库必须**自己组装**且**自包含** --------------------------------
#
# 2026-10-31 第五次真跑：构建**成功**了，日志里明确写着
# `Ld .../Build/Products/Release-iphoneos/RoCore.o normal` ——
# xcodebuild 把每个模块合并成了目标文件，**可从头到尾没有产出 .a**。
# → 「xcodebuild 会替我把 product 打成库」**不是可以假设的事**，
#   而这一步本来就是 libtool -static 一条命令。
#
# ⚠️ 2026-11-05 订正：模块改名后，上面那行现在长成 `RoCoreKit.o`
#    （**对象文件名 = 模块名**）。当年现场保留 —— 它是这条事实的现场。
#
# 而且这个静态库**必须自包含**：C ABI 的函数定义在 RoCoreC 里，
# 但它调用 RoCoreKit / RoCoreHost 的实现；只把 product 自己的对象打进去
# → 客户那边**链接期缺符号**（本地怎么编都过，进了客户的工程才炸）。
ASSEMBLE_SCRIPT="$ROOT/scripts/assemble-static-lib.sh"
if [ ! -f "$ASSEMBLE_SCRIPT" ]; then
  fail "找不到静态库组装脚本：scripts/assemble-static-lib.sh"
  exit 1
fi
# ⚠️ 下面这组断言的「只看代码行」规则见上面 BUILD_CODE_LINES 的说明 ——
#    （同一个变量在这里复用，不再重复定义。）
ASSEMBLE_CODE_LINES="$(grep -vE '^[[:space:]]*#' "$ASSEMBLE_SCRIPT" || true)"

EXPECTED_MODULES_HITS="$(printf '%s\n' "$BUILD_CODE_LINES" | grep -c 'EXPECTED_MODULES=' || true)"
if [ "$EXPECTED_MODULES_HITS" -eq 0 ]; then
  fail "构建脚本没有推导「静态库要装哪些模块」—— 静态库必须**自包含**（C ABI 的函数在 RoCoreC 里，但它调用 RoCoreKit / RoCoreHost 的实现）；只把 product 自己的对象打进去 → 客户那边链接期缺符号"
  exit 1
fi
ASSEMBLE_CALL_HITS="$(printf '%s\n' "$BUILD_CODE_LINES" | grep -c 'assemble-static-lib.sh' || true)"
if [ "$ASSEMBLE_CALL_HITS" -eq 0 ]; then
  fail "构建脚本没有调用 scripts/assemble-static-lib.sh —— 静态库的组装必须走那一条路（xcodebuild **不产出** .a，这一步得自己做）"
  exit 1
fi
LIBTOOL_HITS="$(printf '%s\n' "$ASSEMBLE_CODE_LINES" | grep -c 'libtool -static' || true)"
if [ "$LIBTOOL_HITS" -eq 0 ]; then
  fail "组装脚本没有用 libtool -static 组装静态库 —— xcodebuild **不产出** .a（第五次真跑：构建成功却只有 .o 与 .swiftmodule），这一步得自己做"
  exit 1
fi
AR_T_HITS="$(printf '%s\n' "$ASSEMBLE_CODE_LINES" | grep -c 'ar -t' || true)"
if [ "$AR_T_HITS" -eq 0 ]; then
  fail "组装脚本没有核对归档成员（ar -t）—— 少一个模块的对象就是客户那边链接期缺符号"
  exit 1
fi
# ⚠️ 对象文件**只从 Products 取**，不去 Intermediates.noindex 兜底 ——
#    后者是**未经合并的原始目标文件**，混进来就是重复符号。
PRODUCTS_ONLY_HITS="$(printf '%s\n' "$ASSEMBLE_CODE_LINES" | grep -c 'grep -F "$PRODUCTS_DIR/"' || true)"
if [ "$PRODUCTS_ONLY_HITS" -eq 0 ]; then
  fail "组装脚本没有把对象文件的来源限制在 Products/ 下 —— Intermediates.noindex 里躺着的是**未经合并的原始目标文件**（ld -r 的输入），混进来就是重复符号 → 客户那边链接期报 duplicate symbol"
  exit 1
fi
ro_pass "静态库自己组装（libtool -static）且自包含（逐模块核对归档成员）"

# ⚠️ **每个 slice 的静态库必须写到自己的目录** ——
#    两个 slice 都写同一个 `lib*.a` 时，后一个 slice 的「先删旧产物」
#    会把**前一个 slice 的库删掉** → `-create-xcframework` 拿到同一个路径两次。
#
# ⚠️ **静态库要装哪些模块，必须等于 Package.swift 的依赖闭包** ——
#    少一个模块 → 客户端**链接期缺符号**（现场在客户的链接器里，不在本仓）。
#
#    两条都在下面那段 Python 里判：它能**解析变量**（`--out "$SLICE_OUT"`
#    要顺着 `SLICE_OUT=` 的定义看），而纯 grep 判不了「间接引用」。
CLOSURE_TOOL="$ROOT/tools/swift_module_closure.py"
if [ ! -f "$CLOSURE_TOOL" ]; then
  fail "找不到模块闭包推导工具：tools/swift_module_closure.py"
  exit 1
fi
CLOSURE_CALL_HITS="$(printf '%s\n' "$BUILD_CODE_LINES" | grep -c 'swift_module_closure.py' || true)"
if [ "$CLOSURE_CALL_HITS" -eq 0 ]; then
  fail "构建脚本没有调用 tools/swift_module_closure.py 推导依赖闭包 —— 写死一份模块清单必然漂移，而漂移的现场在客户端的链接器里（不在本仓）"
  exit 1
fi
CLOSURE_OUT="$("$PY" - "$PKG_MANIFEST" "$PRODUCT" "$CLOSURE_TOOL" "$BUILD_SCRIPT" <<'PY'
import re, subprocess, sys

manifest, product, tool, build_script = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]

DECL = re.compile(r'(?:^|[^A-Za-z0-9_])(?:executable|test)?[Tt]arget\s*\(\s*name:\s*"([^"]+)"')


def targets_array(text):
    """按**括号配对**取出 Package(...) 里的 targets 数组（不靠正则猜边界）。"""
    idx = text.rfind("targets: [")
    if idx < 0:
        return ""
    i = text.index("[", idx)
    depth = 0
    for j in range(i, len(text)):
        if text[j] == "[":
            depth += 1
        elif text[j] == "]":
            depth -= 1
            if depth == 0:
                return text[i + 1:j]
    return ""


def closure_from(text, product):
    """门禁**自己**算一遍闭包（写法与 tools/swift_module_closure.py 刻意不同）。"""
    body = targets_array(text)
    matches = list(DECL.finditer(body))
    graph = {}
    for i, m in enumerate(matches):
        name = m.group(1)
        end = matches[i + 1].start() if i + 1 < len(matches) else len(body)
        chunk = body[m.end():end]
        dm = re.search(r'dependencies\s*:\s*\[([^\]]*)\]', chunk)
        graph[name] = re.findall(r'"([^"]+)"', dm.group(1)) if dm else []
    seen, stack = set(), [product]
    while stack:
        name = stack.pop()
        if name in seen:
            continue
        seen.add(name)
        stack.extend(graph.get(name, []))
    return sorted(seen)


def resolve(value, code):
    """把 --out 的取值**顺着变量定义**解析一层（间接引用也要看得穿）。"""
    seen = set()
    cur = value
    for _ in range(8):
        vm = re.fullmatch(r"\s*\$\{?(\w+)\}?\s*", cur)
        if not vm or vm.group(1) in seen:
            break
        seen.add(vm.group(1))
        dm = re.search(r"^\s*%s=\"([^\"]*)\"" % re.escape(vm.group(1)), code, re.M)
        if not dm:
            break
        cur = dm.group(1)
    return cur


with open(manifest, "r", encoding="utf-8") as fh:
    text = fh.read()

# ---- ① 每个 slice 的静态库输出目录必须不同 --------------------------------
with open(build_script, "r", encoding="utf-8") as fh:
    build = fh.read()
code = "\n".join(l for l in build.split("\n") if not l.strip().startswith("#"))
out_m = re.search(r'--out\s+"([^"]+)"', code)
if not out_m:
    print("SLICE_OUT 构建脚本里没有 --out 参数")
else:
    resolved = resolve(out_m.group(1), code)
    if not re.search(r"\$sid\b", resolved):
        print("SLICE_OUT --out 最终取到 %s，里面没有 slice 变量" % resolved)
    else:
        print("OK_OUT " + resolved)

# ---- ② 模块闭包必须与 Package.swift 一致 ----------------------------------
mine = closure_from(text, product)
proc = subprocess.run(
    [sys.executable, tool, manifest, product],
    capture_output=True, text=True, encoding="utf-8", errors="replace",
)
if proc.returncode != 0:
    print("HELPER_FAIL " + (proc.stderr or "").strip().replace("\n", " "))
    sys.exit(0)
theirs = sorted(proc.stdout.split())
if theirs != mine:
    print("MISMATCH helper=" + ",".join(theirs) + " gate=" + ",".join(mine))
    sys.exit(0)
print("OK " + " ".join(mine))
PY
)"
if printf '%s' "$CLOSURE_OUT" | grep -qE '^(MISMATCH|HELPER_FAIL|SLICE_OUT)'; then
  fail "静态库的模块集合 / 输出目录对不上：$(printf '%s' "$CLOSURE_OUT" | grep -E '^(MISMATCH|HELPER_FAIL|SLICE_OUT)' | head -n1) —— 静态库要装哪些模块必须等于 Package.swift 的依赖闭包（少一个就是客户端链接期缺符号，现场在客户的链接器里），而且每个 slice 必须写到自己的目录（写同一个 lib*.a 时后一个会把前一个删掉）"
  exit 1
fi
ro_pass "静态库的模块集合 = Package.swift 的依赖闭包（$(printf '%s\n' "$CLOSURE_OUT" | grep '^OK ' | sed 's/^OK //' | tr '\n' ' ')）"
ro_pass "每个 slice 的静态库写到自己的目录（$(printf '%s\n' "$CLOSURE_OUT" | grep '^OK_OUT ' | sed 's/^OK_OUT //')）"

# ---- 5g. 双引号里不许包反引号 ----------------------------------------------
#
# 反引号在 **bash 的双引号字符串里是命令替换** —— 里面的内容会被**真的执行掉**。
# 写「产物里没有 `.a`」这种话时，反引号里的 .a 会被当成命令去执行 →
# 门禁自己报出一句莫名其妙的「.a: command not found」。
# ⚠️ 这不是假设：本轮真踩过（而且是**门禁自己的消息**里踩的）。
BACKTICK_HITS="$("$PY" - "$SCRIPT_DIR/check-xcframework.sh" "$BUILD_SCRIPT" "$ASSEMBLE_SCRIPT" <<'PY'
import re, sys
bad = []
# ⚠️ 用 \x60 而不是字面的反引号 —— 否则这条检查会**匹配到它自己的源码**。
pat = re.compile(r'"[^"\n]*\x60[^"\n]*"')
for path in sys.argv[1:]:
    try:
        text = open(path, encoding="utf-8").read()
    except OSError:
        continue
    for i, line in enumerate(text.split("\n"), 1):
        if line.lstrip().startswith("#"):
            continue
        if pat.search(line):
            bad.append("%s:%d" % (path.rsplit("/", 1)[-1], i))
print(len(bad))
PY
)"
if [ "$BACKTICK_HITS" -ne 0 ]; then
  fail "脚本里有**双引号字符串包着反引号**的写法（$BACKTICK_HITS 处）—— 反引号在双引号里是**命令替换**，里面的内容会被真的执行掉（写 .a 会变成「执行 .a」）"
  exit 1
fi
ro_pass "脚本里没有「双引号包反引号」的写法（那会被当成命令替换执行）"

# ---- 5h. `.sh` 一律经 `bash` 调用（不许依赖文件权限位）----------------------
#
# 2026-10-31 第六次真跑：组装脚本是**新增**的 `.sh`，而仓里的 `.sh` 一律是
# **100644**（**没有可执行位**）—— 从 Windows 提交的新脚本默认就是 644
# （`git add` 不会补 +x），macOS / Linux runner 上**直接执行**它就是一句：
#
#     /Users/runner/work/ro/ro/scripts/assemble-static-lib.sh: Permission denied
#
# → 仓的约定：**一律 `bash <脚本>`**。
# → 约定落在**调用方式**上而不是**文件模式**上：权限位在不同平台的 checkout 上
#   并不一致（Windows 提交 / tar 归档 / 制品同步都可能丢 +x），
#   只有调用方式是稳定的那个。
#
# ⚠️ 全仓那条同名检查在 `tools/check_shell_portability.py`（它扫所有 `.sh`
#    与 workflow 的 `run:` 块）；这里是**针对本链路关键调用点**的钉子 ——
#    即使只跑这一个门禁，也不该放过它。
if ! printf '%s\n' "$BUILD_CODE_LINES" | grep -qE 'bash +"?\$[A-Za-z_][A-Za-z0-9_]*/assemble-static-lib\.sh'; then
  fail "构建脚本没有用 bash 调用组装脚本 —— 仓里的 .sh 一律是 100644（没有可执行位，从 Windows 提交的新脚本默认就是 644），直接执行在 macOS / Linux runner 上会报 Permission denied（2026-10-31 第六次真跑）"
  exit 1
fi
ro_pass "组装脚本经 bash 调用（不依赖文件权限位）"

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

# ---- 9. 组装脚本的**运行时**自检 --------------------------------------------
#
# 上面那套断言全是**静态**的：判「脚本里有没有某个形状」。
# 而静态守卫判不了**运行时行为**：
#   · 对象到底收集对了没有？Intermediates 里的原始对象混进来了没有？
#   · 胖对象拆架构时，归档**成员名**有没有被写坏（写成 arm64-RoCoreKit.o
#     → 胖归档里两份同名符号 → 客户端链接期 duplicate symbol）？
#   · 归档少了模块时，脚本**会不会**报错？
#
# → 造一棵**假的产物树** + 三个**假的 macOS 工具**，把组装脚本真跑一遍。
# ⚠️ 假的工具只模拟**命令行契约**，不模拟 macOS 的真实行为 ——
#    「真实的 lipo/libtool/ar 是不是这么用」由 macOS CI 的真跑闭合。
if [ "${RO_XCF_SELFTEST:-1}" = "1" ]; then
  ASM_SELFTEST="$ROOT/tools/selftest_assemble_static_lib.py"
  if [ ! -f "$ASM_SELFTEST" ]; then
    ro_fail "找不到组装脚本自检：tools/selftest_assemble_static_lib.py"
    exit 1
  fi
  set +e
  "$PY" "$ASM_SELFTEST" "$ROOT"
  ASM_SELFTEST_RC=$?
  set -e
  if [ "$ASM_SELFTEST_RC" -ne 0 ]; then
    ro_fail "组装脚本自检未通过 —— 组装逻辑的运行时行为没被验证过（收集 / 分组 / 组装 / 核对）"
    exit 1
  fi
  ro_pass "组装脚本自检通过（收集 / 分组 / 组装 / 核对 的运行时行为）"
else
  ro_note "组装脚本自检在本次调用中被跳过（RO_XCF_SELFTEST=0）"
fi

ro_pass "XCFramework 打包链路门禁通过"
exit 0
