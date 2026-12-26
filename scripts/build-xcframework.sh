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
# 打什么包、叫什么、几个 slice、最低 iOS 版本、**静态还是动态** ——
# 全部来自 `core/swift/xcframework-contract.json`。
# **构建脚本与门禁脚本共用这一份真源。**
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
# ## 2026-10-31：这段脚本在 macOS CI 上第一次真跑之前修掉的四处
# -----------------------------------------------------------
# 这条链路**从来没在真环境里跑通过**（第一次真跑就炸），而下面四条是**读代码
# 就能确定**的 —— 它们各自的失败形态都是「报错离原因很远」：
#
#   ① **xcodebuild 跑错了目录**。`xcodebuild` 从**当前目录**找项目 / 工作区 / 包；
#      仓根**没有** `Package.swift`（它在 `core/swift/`）→ 不切目录的话
#      xcodebuild 直接说「does not appear to be a Swift package」——
#      那句话看起来像「包有问题」，实际是「跑错目录了」。
#   ② **静态库不能用 `archive` 动作**。`archive` 只支持**可归档**的产物
#      （动态 framework / app）；静态库 product 不可归档 →
#      `xcodebuild archive` 会失败。而契约声明的正是 **static**
#      （理由见契约里的 `why_static`）→ 契约与命令自相矛盾。
#   ③ **Mach-O 的符号带一个前导下划线**。`nm` 在 macOS 上打印 `_ro_core_init`，
#      而头文件里声明的是 `ro_core_init` → 直接比对**永远**判「符号缺失」。
#      （ELF 没有这个下划线 —— 所以这个缺陷**只**在 macOS 上出现。）
#   ④ **契约的 slice 字段靠 dict 插入顺序读**。契约文件里换个键序，
#      `destination` 与 `label` 就会互换 → xcodebuild 拿到一个不存在的
#      destination → 报错离原因很远。→ 键名**显式**写出。
#
# ⚠️ 2026-10-31 第三次真跑（iOS）又挖出**第五处** ——
#    这一次是**首因**，前四处都没让它走到那一步：
#
#   ⑤ **静态库不许开 library evolution**。
#      `BUILD_LIBRARY_FOR_DISTRIBUTION=YES` 是**动态库**（resilient ABI）的概念；
#      静态库没有 ABI 可演进。它在静态库上不只是「无用」——
#      它会打开 `-enable-library-evolution` → 编译器为每个模块生成
#      **`.swiftinterface`**（模块 public API 的**文本**表示）。
#      而本包的 public API **无法通过 interface 往返**：
#      模块名叫 `RoCore`，里面**又有一个顶层枚举也叫 `RoCore`** →
#      interface 里模块限定的引用被写成 `RoCore.RoTrigger` →
#      重新解析时 `RoCore` **被同名的枚举遮蔽** →
#      「枚举 `RoCore` 的成员 `RoTrigger`」不存在 → 编译失败：
#
#          RoCore.private.swiftinterface:188:18: error:
#            'RoTrigger' is not a member type of enum 'RoCore.RoCore'
#
#      ⚠️ **这个形态不是孤例** —— 扫全包还有第二处同形的冲突：
#      模块 `RoAdapter` 里也有顶层 `public protocol RoAdapter`，
#      而且它**自引用**（`RoAdapterFactory.create` 返回 `RoAdapter?`）→
#      它的 interface 一样过不了往返。
#      → 「模块名 == 顶层类型名」是本仓的**一种写法习惯**，不是一处手滑。
#
#      **2026-11-05 处置**：两处模块名都已改掉 ——
#      `RoCore` → **`RoCoreKit`**、`RoAdapter` → **`RoAdapterKit`**
#      （只改 Swift 的**模块名**，三端的**类型名**一律不动）。
#      → 那个「模块限定名」现在长成 **`RoCoreKit.RoTrigger`**（模块名部分变了，
#        遮蔽的成因已经消失）。当年现场保留在上面的原文里，**别删** ——
#        它是这条禁令的**理由**，删了禁令就成了随手写的历史包袱。
#      ⚠️ **禁令本身仍然保留**：`BUILD_LIBRARY_FOR_DISTRIBUTION` 是**动态库**
#        的概念，静态库没有 ABI 可演进 —— 与 interface 能否往返是两回事。
#
#      **macOS 的 `swift build` 复现不了**：它不开 library evolution →
#      不生成 interface 文件 → 同一份源码编译通过。
#      → 这也是「macOS 全绿 / iOS 全红」的唯一解释。
#
#      处置：**两个分支都已移除 `BUILD_LIBRARY_FOR_DISTRIBUTION=YES`**
#      （动态分支同样会撞上这个冲突）。
#      要开 library evolution，得先把「模块名 == 顶层类型名」这个冲突解掉 ——
#      那是一次**合同变更**（Swift 模块 / public API 改名），
#      按「改合同 = 改三端 + 冻结向量 + 三方对账」走，不在打包脚本里偷偷做。
#      这条禁令由 `scripts/check-xcframework.sh` 的 5d 段机械守着
#      （它判的是**代码行**里这个 flag 出现 0 次 —— 注释里必须留着原因，
#      否则后人会以为它是可以随手删掉的历史包袱）。
#
# ⚠️ 2026-10-31 第四次真跑（iOS）又挖出**第六处** ——
#    这一次构建**成功**了，却**没有产物**：
#
#   ⑥ **product 必须显式声明 `type:`**（**必要**，但**不充分**）。
#      `Package.swift` 里原本写的是
#          .library(name: "RoCoreC", targets: ["RoCoreC"])      ← 没写 type
#      而契约写的是 `library_type: static` ——
#      两份真源可以漂移，这本身就是缺陷。
#      SwiftPM 的 `.library` 不写 `type` 就是 `automatic`；
#      对称的事实：**要产出 framework 也必须显式写 `type: .dynamic`**。
#
#      处置：`Package.swift` 改成 `type: .static`，
#      **与契约的 `library_type: static` 对齐** ——
#      **契约 ↔ Package.swift ↔ 构建脚本的三方对账**由
#      `scripts/check-xcframework.sh` 的 **5e 段**机械守着。
#
#      ⚠️ **第五次真跑证伪了「显式 type 就够了」这个结论** ——
#         第四次真跑的症状是「构建成功却没有 `.a`」，
#         当时把原因判成「`type` 没写」，改完**症状一模一样**：
#
#             Build/Products/Release-iphoneos/RoCoreC.swiftmodule   ← 只有这个
#             Build/Products/Release-iphoneos/libRoCoreC.a          ← 还是没有
#
#         （第五次真跑的 checkout **带着**显式 `type: .static`，
#           而 xcodebuild 的 `Ld` 行证明它把每个模块都合并成了 `.o`，
#           仍然**没有**产出 `.a`。）
#
#         → **结论要写成它真正的样子**：
#           「显式 `type:` 是**必要条件**（两份真源不许漂移），
#             但它**不是充分条件** ——
#             「xcodebuild 会替我把 product 打成库」**不是可以假设的事**」。
#         → 而这一步本来就是 `libtool -static` 一条命令（见 ⑦）。
#
#         ⚠️ 这条订正**不推翻** ⑤（不开 library evolution）：
#            那条有独立的证据（`.swiftinterface` 里的遮蔽错误），不受影响。
#
#      **顺带把产物定位改成三层**（日志 → 标准路径 → 全树搜索）：
#      只搜一个固定目录，等于把「产物落在别处」与「产物根本没生成」
#      这两件**完全不同**的事报成同一句话 —— 而这两件事的处置完全不同。
#
# ⚠️ 2026-10-31 第五次真跑（iOS）又挖出**第七处** ——
#    这一次构建**成功**了，而且日志里明确写着
#
#        Ld .../Build/Products/Release-iphoneos/RoCore.o normal
#        Ld .../Build/Products/Release-iphoneos/RoAdapter.o normal
#
#      ⚠️ 2026-11-05 订正：模块改名后，这两行现在长成 `RoCoreKit.o` /
#         `RoAdapterKit.o`（**对象文件名 = 模块名**）。当年现场保留在上面 ——
#         它是「xcodebuild 把每个模块合并成 .o，却没产出 .a」这条事实的现场。
#         → 期望的模块集合**从 `Package.swift` 推导**（不写死清单），
#           所以改名**不需要**改本脚本的任何一行代码。
#
#    —— xcodebuild 的 `Ld` 步骤把每个模块**合并成了目标文件**，
#    可**从头到尾没有产出 `.a`**：`Products/<cfg>-<sdk>/` 里只有 `.o` 与
#    `.swiftmodule`。
#
#   ⑦ **「xcodebuild 会替我把 product 打成库」不是可以假设的事** ——
#      而这一步本来就是 `libtool -static` 一条命令。
#      → 脚本改成**自己组装**：把依赖闭包里每个模块的合并目标文件
#      用 `libtool -static` 打成一个静态库；多架构再 `lipo -create` 合并。
#
#      ⚠️ 而且这个静态库**必须自包含**：
#      C ABI 的函数定义在 `RoCoreC` 里，但它调用 `RoCoreKit` / `RoCoreHost` 的实现；
#      只把 product 自己的对象打进去 → 客户那边**链接期缺符号**
#      （本地怎么编都过，进了客户的工程才炸 —— 最难查的一类问题）。
#      → 期望的模块集合**从 `Package.swift` 的依赖闭包推导**（不写死清单），
#      组装完再用 `ar -t` **逐模块核对归档成员**。
#
#      ⚠️ 对象文件**只从 `Products/` 取**，不去 `Intermediates.noindex/` 兜底 ——
#      后者躺着的是**未经合并的原始目标文件**（`ld -r` 的输入），
#      混进来就是**重复符号** → 客户那边链接期报「duplicate symbol」。
#
#      ⚠️ **每个 slice 的静态库必须写到自己的目录** ——
#      两个 slice 都写同一个 `libRoCoreC.a` 时，后一个 slice 的
#      「先删旧产物」会把**前一个 slice 的库删掉**，
#      最后 `-create-xcframework` 拿到的是**同一个路径两次**。
#      → 输出目录带上 `$sid`。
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
        # ⚠️ **键名显式写出**，不靠 dict 的插入顺序 ——
        #    契约文件里换个键序，`destination` 与 `label` 就会互换 →
        #    xcodebuild 拿到一个不存在的 destination → 报错离原因很远。
        #    `sdk` 也在里面：构建用哪个 SDK 由**契约**说了算，
        #    不许在脚本里写死 `iphoneos`（写死的那份必然和契约漂移）。
        print("\t".join(
            str(item[k]) for k in ("id", "destination", "platform", "label", "sdk")
        ))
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
# ⚠️ **构建配置来自契约**，不许写死 —— 写死的那份必然和契约漂移。
CONFIGURATION="$(read_contract configuration)"

HEADER_SRC="$ROOT/$PKG_DIR/include/$HEADER_NAME"
if [ ! -f "$HEADER_SRC" ]; then
  ro_fail "找不到 C 头文件：$HEADER_SRC"
  exit 1
fi

# ⚠️ **xcodebuild 必须在 SwiftPM 包目录里跑**（见文件头 ①）。
PKG_PATH="$ROOT/$PKG_DIR"
if [ ! -f "$PKG_PATH/Package.swift" ]; then
  ro_fail "找不到 SwiftPM 包：$PKG_PATH/Package.swift"
  exit 1
fi

# ⚠️ **构建动作由契约决定**（见文件头 ②）。
#
# `library_type == static` → 用 `build`：
#   · `archive` 动作**只支持可归档的产物**（动态 framework / app）；
#     静态库 product 不可归档 → `xcodebuild archive` 会失败；
#   · `build` 的产物落在 `<derivedData>/Build/Products/<CONFIG>-<platform>/`。
# 其它（dynamic）→ 用 `archive`：
#   · 产物落在 `<archive>/Products/Library/`。
if [ "$LIB_TYPE" = "static" ]; then
  BUILD_ACTION="build"
else
  BUILD_ACTION="archive"
fi
ro_note "构建动作 = xcodebuild ${BUILD_ACTION}（契约的 library_type = ${LIB_TYPE}）"

# ⚠️ **不开 library evolution**（见文件头 ⑤）。
#
#    `BUILD_LIBRARY_FOR_DISTRIBUTION=YES` 是**动态库**（resilient ABI）的概念，
#    静态库没有 ABI 可演进。它在静态库上不只是「无用」——
#    它会打开 `-enable-library-evolution` → 编译器为每个模块生成
#    `.swiftinterface`（模块 public API 的**文本**表示）→
#    而本包的 public API **无法通过 interface 往返**：
#    模块名叫 `RoCore`，里面**又有一个顶层枚举也叫 `RoCore`** →
#    interface 里模块限定的引用被写成 `RoCore.RoTrigger` →
#    重新解析时 `RoCore` **被同名的枚举遮蔽** → 编译失败：
#
#        RoCore.private.swiftinterface:188:18: error:
#          'RoTrigger' is not a member type of enum 'RoCore.RoCore'
#
#    → **两个分支都不传这个 flag**（动态分支同样会撞上这个冲突：
#      模块 `RoAdapter` 里也有顶层 `public protocol RoAdapter` 且自引用，
#      它的 interface 一样过不了往返 —— 这个形态在本仓**有两处**）。
#    → 这条禁令由 `scripts/check-xcframework.sh` 的 5d 段机械守着。
ro_note "不开 library evolution（静态库没有可演进的 ABI；且本包模块名与顶层类型名同名）"

# ---- 期望导出的符号（从**头文件**推导，不手写第二份清单）---------------------
# 头文件是符号契约的**唯一声明真源**（见 include/ro_core.h 的注释）。
# 手写一份符号清单就等于两份真源 —— 加了函数忘了改清单，门禁就成了摆设。
EXPECTED_SYMBOLS="$(grep -oE '\bro_core_[a-z0-9_]+\(' "$HEADER_SRC" \
  | tr -d '(' | sort -u || true)"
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

# ---- 期望打进静态库的模块：product 的**依赖闭包** --------------------------
#
# ⚠️ 从 `Package.swift` **推导**，不写死一份清单 ——
#    写死的那份必然漂移，而漂移的表现是「客户那边链接期缺符号」。
#
# ⚠️ 推导逻辑放在 **`tools/swift_module_closure.py`**（不是脚本内联）——
#    因为它必须**能被门禁独立跑一遍做交叉对账**：
#    门禁自己算一遍闭包、构建脚本算一遍闭包，两边不一致就报红。
#    内联在脚本里的推导，门禁只能「看见它在那儿」，判不了它算得对不对。
#
# 为什么闭包里的模块**全都**要打进去：
#   C ABI 的函数定义在 `${PRODUCT}` 里，但它调用 `RoCoreKit` / `RoCoreHost` 的实现；
#   只把 product 自己的对象打进去 → 客户那边**链接期缺符号**，
#   而那是最难查的一类问题（本地怎么编都过，进了客户的工程才炸）。
#   → 静态库必须**自包含**。
EXPECTED_MODULES="$(python3 "$ROOT/tools/swift_module_closure.py" \
    "$PKG_PATH/Package.swift" "$PRODUCT")" || {
  ro_fail "从 Package.swift 推导 ${PRODUCT} 的依赖闭包失败（详见上面的 [FAIL]）"
  exit 1
}
MODULE_COUNT="$(printf '%s\n' "$EXPECTED_MODULES" | grep -c . || true)"
if [ "$MODULE_COUNT" -eq 0 ]; then
  ro_fail "从 Package.swift 推导不出 ${PRODUCT} 的依赖闭包 —— 静态库要装哪些模块都不知道"
  exit 1
fi
ro_note "静态库要装 ${MODULE_COUNT} 个模块（${PRODUCT} 的依赖闭包，从 Package.swift 推导）：$(printf '%s' "$EXPECTED_MODULES" | tr '\n' ' ')"

SLICE_ARGS=()
while IFS=$'\t' read -r sid dest platform label sdk; do
  [ -z "${sid:-}" ] && continue
  archive="$BUILD_DIR/$sid.xcarchive"
  dd="$BUILD_DIR/dd-$sid"
  ro_note "构建 slice：${label}（${dest}，sdk=${sdk}，config=${CONFIGURATION}）"

  # ⚠️ **在包目录里跑 xcodebuild**（见文件头 ①）；用子 shell，免得改掉外层 cwd。
  #
  # ⚠️ **`-sdk` 由契约给出**（每个 slice 一个）——
  #    少了它，xcodebuild 只认 `-destination` 推导出来的 SDK；
  #    而所有能跑通的 SwiftPM → XCFramework 配方都**显式**给 `-sdk`。
  if [ "$BUILD_ACTION" = "archive" ]; then
    ( cd "$PKG_PATH" && xcodebuild archive \
        -scheme "$PRODUCT" \
        -configuration "$CONFIGURATION" \
        -destination "$dest" \
        -sdk "$sdk" \
        -archivePath "$archive" \
        -derivedDataPath "$dd" \
        -skipPackagePluginValidation \
        SKIP_INSTALL=NO \
        ONLY_ACTIVE_ARCH=NO \
        CODE_SIGNING_ALLOWED=NO \
        CODE_SIGNING_REQUIRED=NO \
      ) >"$BUILD_DIR/$sid.log" 2>&1 || {
        ro_fail "slice ${sid} 构建失败，下面是**错误行**（真正的原因）："
        # ⚠️ **必须先捞错误行**，不能只给日志尾部 ——
        #    xcodebuild 的尾部是「The following build commands failed:」加一串
        #    `Intermediates.noindex/.../Objects-normal/arm64/xxx.o` 路径，
        #    **一行都没说为什么**（2026-10-31 第二次真跑就是这个样子：
        #    屏幕上只看到一串路径，真正的 `error:` 在它上面几十行）。
        #    「报错离原因很远」的第一层解法：**把 error 行捞到最前面**。
        grep -nE 'error:|fatal error|BUILD FAILED|The following build commands failed' \
          "$BUILD_DIR/$sid.log" | tail -n 40 >&2 || true
        ro_fail "—— 日志尾部 ——"
        tail -n 40 "$BUILD_DIR/$sid.log" >&2
        ro_fail "完整日志：${BUILD_DIR}/${sid}.log（CI 会把它作为 artifact 上传，可直接下载）"
        exit 1
      }
    PRODUCTS_DIR="$archive/Products/Library"
    SEARCH_ROOT="$archive"
  else
    ( cd "$PKG_PATH" && xcodebuild build \
        -scheme "$PRODUCT" \
        -configuration "$CONFIGURATION" \
        -destination "$dest" \
        -sdk "$sdk" \
        -derivedDataPath "$dd" \
        -skipPackagePluginValidation \
        SKIP_INSTALL=NO \
        ONLY_ACTIVE_ARCH=NO \
        CODE_SIGNING_ALLOWED=NO \
        CODE_SIGNING_REQUIRED=NO \
      ) >"$BUILD_DIR/$sid.log" 2>&1 || {
        ro_fail "slice ${sid} 构建失败，下面是**错误行**（真正的原因）："
        grep -nE 'error:|fatal error|BUILD FAILED|The following build commands failed' \
          "$BUILD_DIR/$sid.log" | tail -n 40 >&2 || true
        ro_fail "—— 日志尾部 ——"
        tail -n 40 "$BUILD_DIR/$sid.log" >&2
        ro_fail "完整日志：${BUILD_DIR}/${sid}.log（CI 会把它作为 artifact 上传，可直接下载）"
        exit 1
      }
    PRODUCTS_DIR="$dd/Build/Products"
    SEARCH_ROOT="$dd"
  fi

  # ---- 产物组装：把各模块的**合并目标文件**打成一个自包含静态库 ----------
  #
  # ⚠️ 2026-10-31 第五次真跑：构建**成功**了，xcodebuild 的 `Ld` 步骤把每个
  #    模块合并成了目标文件（日志里明确写着
  #    `Ld .../Build/Products/Release-iphoneos/RoCore.o normal`），
  #    可**从头到尾没有产出 `.a`**。
  #    → 「xcodebuild 会不会替我把 product 打成库」**不是可以假设的事**；
  #      而这一步本来就是 `libtool -static` 一条命令。
  #
  #    ⚠️ 2026-11-05 订正：模块改名后，上面那行现在长成 `RoCoreKit.o`
  #       （**对象文件名 = 模块名**）。当年现场保留 —— 它是这条事实的现场。
  #
  # ⚠️ 而且这个静态库**必须自包含**：C ABI 的函数定义在 `${PRODUCT}` 里，
  #    但它调用依赖模块的实现；只把 product 自己的对象打进去 →
  #    客户那边**链接期缺符号**（本地怎么编都过，进了客户的工程才炸）。
  #
  # 细节（收集对象 / 按架构分组 / 组装 / 逐模块核对归档成员）都在
  # `scripts/assemble-static-lib.sh` 里 —— **单独成脚本是因为它必须能真跑**：
  # 见 `tools/selftest_assemble_static_lib.py`（用假的产物树 + 假的
  # lipo/libtool/ar 把收集、分组、组装、核对这几段真跑一遍）。
  # ⚠️ **每个 slice 的输出目录必须不同**（见文件头 ⑦）——
  #    两个 slice 都写同一个 `libRoCoreC.a` 时，后一个 slice 的
  #    「先删旧产物」会把**前一个 slice 的库删掉**，
  #    最后 `-create-xcframework` 拿到的是**同一个路径两次**。
  SLICE_OUT="$BUILD_DIR/lib-$sid"
  # ⚠️ **必须经 `bash` 调用** —— 仓里的 `.sh` 一律是 **100644**（没有可执行位）：
  #    从 Windows 提交的新脚本默认就是 644（`git add` 不会补 +x），
  #    而 macOS / Linux runner 上**直接执行**它就是一句
  #    `Permission denied`（2026-10-31 第六次真跑就是这么红的）。
  #    → 仓的约定：**一律 `bash <脚本>`**，不依赖文件权限位。
  STATIC_LIB="$(bash "$SCRIPT_DIR/assemble-static-lib.sh" \
      --products "$PRODUCTS_DIR" \
      --log "$BUILD_DIR/$sid.log" \
      --out "$SLICE_OUT" \
      --name "$PRODUCT" \
      --modules "$EXPECTED_MODULES")" || {
    ro_fail "静态库组装失败（详见上面的 [FAIL]）"
    exit 1
  }

  # Swift 模块跟着静态库放在一起 —— `xcodebuild -create-xcframework`
  # 会在**同一个目录**里找 `.swiftmodule`。
  #
  # ⚠️ 要放**闭包里每一个模块**的 .swiftmodule，不只是 product 的 ——
  #    静态库里装着它们的实现，客户端 `import` 任何一个都要对应的 .swiftmodule。
  #    只放 product 的那个 → 客户端 import 依赖模块时找不到模块。
  for m in $EXPECTED_MODULES; do
    swmod="$(find "$PRODUCTS_DIR" -maxdepth 3 -name "$m.swiftmodule" 2>/dev/null | head -n 1 || true)"
    if [ -n "$swmod" ]; then
      cp -R "$swmod" "$SLICE_OUT/" 2>/dev/null || true
    fi
  done

  FRAMEWORK=""
  if [ -n "$FRAMEWORK" ]; then
    SLICE_ARGS+=(-framework "$FRAMEWORK" -headers "$FRAMEWORK/Headers")
  elif [ -n "$STATIC_LIB" ]; then
    HEADERS_DIR="$BUILD_DIR/headers-$sid"
    mkdir -p "$HEADERS_DIR"
    cp "$HEADER_SRC" "$HEADERS_DIR/"
    SLICE_ARGS+=(-library "$STATIC_LIB" -headers "$HEADERS_DIR")
  else
    ro_fail "slice $sid 的构建产物里既没有 framework 也没有静态库"
    ro_fail "—— 构建日志里与产物有关的行（Touch / Libtool / Ld / BUILD）——"
    grep -nE 'Touch |Libtool |Ld |CreateStaticLibrary|BUILD SUCCEEDED|BUILD FAILED|\.a\(|\.framework\(' \
      "$BUILD_DIR/$sid.log" | tail -n 40 >&2 || true
    ro_fail "—— Products 目录树（深度 6）——"
    find "$PRODUCTS_DIR" -maxdepth 6 2>/dev/null | head -n 60 >&2 || true
    ro_fail "—— derived data 里的 target 目录（Intermediates.noindex）——"
    find "$SEARCH_ROOT/Build/Intermediates.noindex" -maxdepth 1 -type d 2>/dev/null | head -n 40 >&2 || true
    ro_fail "—— xcodebuild 日志尾部 ——"
    tail -n 40 "$BUILD_DIR/$sid.log" >&2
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
  if ! find "$slice_dir" -name "$HEADER_NAME" -type f | grep . >/dev/null; then
    ro_fail "slice $(basename "$slice_dir") 里没有 $HEADER_NAME"
    HEADER_MISSING=1
  fi
done
[ "$HEADER_MISSING" -eq 0 ] || exit 1
ro_pass "每个 slice 都带 $HEADER_NAME"

# 符号核对：静态库里必须**真的**导出头文件声明的每一个符号
#
# ⚠️ **Mach-O 的 C 符号带一个前导下划线**（`_ro_core_init`），
#    而头文件里声明的是 `ro_core_init` → 直接比对**永远**判「符号缺失」。
#    ELF 没有这个下划线 → 这个坑**只**在 macOS 上出现（本机 Linux 验不到）。
#    → 比对前把**一个**前导下划线剥掉。
#
# ⚠️ **管道末端不能用 `grep -q`**：它一命中就退出，上游 `awk` / `sed` 会被 SIGPIPE 打死，
#    在 `set -o pipefail` 下整条管道返回 **141** → `if` 判成「没找到」，22 个符号会被
#    **全部误报缺失**（2026-12-26 本机实测 `PIPESTATUS=0 141 141 0`；去掉 pipefail 就返回 0）。
#    → 用 `grep -x … >/dev/null`：读完全部输入再退出，判定语义不变、不会 SIGPIPE。
SYMBOL_MISSING=""
for sym in $EXPECTED_SYMBOLS; do
  found=0
  for slice_dir in "$OUT_DIR/$OUTPUT_NAME"/*/; do
    [ -d "$slice_dir" ] || continue
    for bin in $(find "$slice_dir" -type f \( -name '*.a' -o -perm -u+x \) 2>/dev/null); do
      if nm -gU "$bin" 2>/dev/null | awk '{print $NF}' | sed 's/^_//' \
        | grep -x "$sym" >/dev/null; then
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
