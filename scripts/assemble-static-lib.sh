#!/usr/bin/env bash
# =============================================================================
# assemble-static-lib.sh —— 把各 Swift 模块的**合并目标文件**打成一个静态库
#
# ## 为什么它存在
# ----------------
# 2026-10-31 第五次真跑（iOS）：xcodebuild **构建成功**了，日志里明确写着
#
#     Ld .../Build/Products/Release-iphoneos/RoCore.o normal
#     Ld .../Build/Products/Release-iphoneos/RoAdapter.o normal
#
# ⚠️ 2026-11-05 订正：模块改名后，这两行现在长成 `RoCoreKit.o` /
#    `RoAdapterKit.o`（**对象文件名 = 模块名**）。当年现场保留在上面 ——
#    它是「xcodebuild 把每个模块合并成 .o，却从头到尾没产出 .a」这条事实的现场。
#    → 本脚本**按模块名动态找** `$m.o`（不写死），所以改名**不需要**改这里一行代码。
#
# —— 每个模块都被合并成了一个目标文件，**可从头到尾没有产出 `.a`**：
# `Products/<cfg>-<sdk>/` 里只有 `.o` 与 `.swiftmodule`。
# → 「xcodebuild 会替我把 product 打成库」**不是可以假设的事**；
#   而这一步本来就是 `libtool -static` 一条命令。
#
# ## 三条硬要求
# ----------------
#   ① **自包含**：C ABI 的函数定义在 product 里，但它调用依赖模块的实现；
#      只把 product 自己的对象打进去 → 客户那边**链接期缺符号**
#      （本地怎么编都过，进了客户的工程才炸 —— 最难查的一类问题）。
#      → 期望的模块集合由调用方给出（从 `Package.swift` 的依赖闭包推导），
#        组装完再**逐模块核对归档成员**。
#   ② **对象只从 Products/ 取**：`Intermediates.noindex` 里躺着的是
#      **未经合并的原始目标文件**（`ld -r` 的输入），混进来就是**重复符号**
#      → 客户那边链接期报「duplicate symbol」。
#   ③ **胖对象拆架构后，成员名必须保持原样**：归档成员名 = 目标文件 basename。
#      若把架构写进文件名（arm64-RoCoreKit.o / x86_64-RoCoreKit.o），两个架构的
#      归档成员名就不一样 → `lipo -create` 合出来的胖归档里躺着**两份同名符号**
#      → 客户那边链接期照样报「duplicate symbol」。
#      → 瘦对象放进按架构分的**子目录**，文件名不动。
#
# ## 输出
# ----------------
# 标准输出**只有一行**：组装出来的静态库路径。
# 所有诊断信息走标准错误 → 调用方可以直接 `$(...)` 取路径。
#
# 用法：
#   assemble-static-lib.sh --products <dir> --log <file> --out <dir> \
#                          --name <product> --modules "m1 m2 ..."
#
# 退出码：0 = 组装成功；1 = 失败。
# =============================================================================
set -euo pipefail

# ---- 输出助手（自包含：这个脚本可能被单独调用）---------------------------
ro_pass() { printf '[PASS] %s\n' "$*" >&2; }
ro_fail() { printf '[FAIL] %s\n' "$*" >&2; }
ro_note() { printf '[NOTE] %s\n' "$*" >&2; }

# ---- 参数 ------------------------------------------------------------------
PRODUCTS_DIR=""
LOG_FILE=""
OUT_DIR=""
LIB_NAME=""
MODULES=""
while [ $# -gt 0 ]; do
  case "$1" in
    --products) PRODUCTS_DIR="${2:-}"; shift 2 ;;
    --log)      LOG_FILE="${2:-}"; shift 2 ;;
    --out)      OUT_DIR="${2:-}"; shift 2 ;;
    --name)     LIB_NAME="${2:-}"; shift 2 ;;
    --modules)  MODULES="${2:-}"; shift 2 ;;
    *)
      ro_fail "未知参数：$1"
      exit 1
      ;;
  esac
done

if [ -z "$PRODUCTS_DIR" ] || [ -z "$LOG_FILE" ] || [ -z "$OUT_DIR" ] \
   || [ -z "$LIB_NAME" ] || [ -z "$MODULES" ]; then
  ro_fail "参数不全：--products / --log / --out / --name / --modules 都要给"
  exit 1
fi
if [ ! -d "$PRODUCTS_DIR" ]; then
  ro_fail "找不到 Products 目录：$PRODUCTS_DIR"
  exit 1
fi
if [ ! -f "$LOG_FILE" ]; then
  ro_fail "找不到构建日志：$LOG_FILE"
  exit 1
fi

mkdir -p "$OUT_DIR"
OBJ_DIR="$OUT_DIR/obj-$LIB_NAME"
rm -rf "$OBJ_DIR"
mkdir -p "$OBJ_DIR"

# ---- ① 收集每个模块的合并目标文件 -----------------------------------------
# ⚠️ 日志里的路径**只收 Products 下面的**：
#    `ld -r` 的**命令行**里也会出现 Intermediates 里的原始目标文件
#    （那是输入，不是输出）—— 混进来就是重复符号。
MISSING_MODULES=""
for m in $MODULES; do
  raw="$OBJ_DIR/$m.raw"
  list="$OBJ_DIR/$m.list"
  : > "$raw"
  grep -oE "[^ ]*${m}\.o" "$LOG_FILE" 2>/dev/null \
    | grep -F "$PRODUCTS_DIR/" | sort -u >> "$raw" || true
  find "$PRODUCTS_DIR" -type f -name "$m.o" 2>/dev/null | sort -u >> "$raw" || true
  sort -u "$raw" | while IFS= read -r o; do
    if [ -n "$o" ] && [ -f "$o" ]; then echo "$o"; fi
  done > "$list"
  if [ ! -s "$list" ]; then
    MISSING_MODULES="$MISSING_MODULES $m"
  fi
done

if [ -n "$MISSING_MODULES" ]; then
  ro_fail "没找到这些模块的合并目标文件：$MISSING_MODULES"
  ro_fail "—— 构建日志里与产物有关的行（Ld / Libtool / Touch / BUILD）——"
  grep -nE 'Ld |Libtool |Touch |CreateStaticLibrary|BUILD SUCCEEDED|BUILD FAILED' \
    "$LOG_FILE" | tail -n 40 >&2 || true
  ro_fail "—— Products 目录树（深度 6）——"
  find "$PRODUCTS_DIR" -maxdepth 6 2>/dev/null | head -n 60 >&2 || true
  exit 1
fi

# ---- ② 按架构分组（多架构的 slice 每个架构一份对象）----------------------
ARCH_MAP="$OBJ_DIR/arch.list"
: > "$ARCH_MAP"
for m in $MODULES; do
  while IFS= read -r o; do
    [ -n "$o" ] || continue
    archs="$(lipo -archs "$o" 2>/dev/null || true)"
    if [ -z "$archs" ]; then
      ro_fail "判断不了目标文件的架构：$o"
      exit 1
    fi
    for a in $archs; do
      if [ "$archs" = "$a" ]; then
        echo "$a $o" >> "$ARCH_MAP"
      else
        # ⚠️ **瘦对象必须沿用原来的文件名**（只是放进按架构分的子目录）——
        #    归档里的**成员名**就是目标文件的 basename。
        #    若把架构写进文件名（arm64-RoCoreKit.o / x86_64-RoCoreKit.o），
        #    两个架构的归档**成员名就不一样** → `lipo -create` 合并出来的
        #    胖归档里会同时躺着两份同名不同架构的符号 →
        #    客户端链接期报 **duplicate symbol**。
        #    （成员名一致时，lipo 会把它们合成一个胖成员 —— 这才是要的形态。）
        thin="$OBJ_DIR/$a/$(basename "$o")"
        mkdir -p "$OBJ_DIR/$a"
        if lipo -thin "$a" "$o" -output "$thin" >/dev/null 2>&1 && [ -f "$thin" ]; then
          echo "$a $thin" >> "$ARCH_MAP"
        else
          ro_fail "从胖目标文件里拆不出架构 ${a}：$o"
          exit 1
        fi
      fi
    done
  done < "$OBJ_DIR/$m.list"
done

ARCHS="$(awk '{print $1}' "$ARCH_MAP" | sort -u)"
ARCH_COUNT="$(printf '%s\n' "$ARCHS" | grep -c . || true)"
if [ "$ARCH_COUNT" -eq 0 ]; then
  ro_fail "没有任何可用架构，无法组装静态库"
  exit 1
fi

# ---- ③ 每个架构一个静态库（多架构再 lipo 合并）---------------------------
LIB_BASE="$OUT_DIR/lib$LIB_NAME"
rm -f "$LIB_BASE"*.a
for a in $ARCHS; do
  list="$OBJ_DIR/objs-$a.list"
  awk -v want="$a" '$1==want {print $2}' "$ARCH_MAP" > "$list"
  objs=""
  while IFS= read -r o; do
    if [ -n "$o" ]; then objs="$objs $o"; fi
  done < "$list"
  # ⚠️ 这里的词分割是**故意的**：路径里没有空格（CI 的工作目录路径如此），
  #    而「数组化」在 bash 3.2（macOS 自带）里没有可移植写法。
  # shellcheck disable=SC2086
  if ! libtool -static -o "$LIB_BASE-$a.a" $objs; then
    ro_fail "libtool 组装架构 $a 的静态库失败"
    exit 1
  fi
done

if [ "$ARCH_COUNT" -gt 1 ]; then
  if ! lipo -create "$LIB_BASE"-*.a -output "$LIB_BASE.a"; then
    ro_fail "lipo 合并多架构静态库失败"
    exit 1
  fi
  ro_pass "静态库含 $ARCH_COUNT 个架构：$ARCHS"
else
  cp "$LIB_BASE-$ARCHS.a" "$LIB_BASE.a"
  ro_pass "静态库架构：$ARCHS"
fi

# ---- ④ 自包含核对：每个期望模块的对象都必须在归档里 ------------------------
# 少一个 → 客户那边链接期缺符号（最难查的一类问题）。
# 在**每个架构的瘦归档**上核对（胖归档的 ar 行为不可靠）。
for a in $ARCHS; do
  members="$(ar -t "$LIB_BASE-$a.a" 2>/dev/null || true)"
  missing=""
  for m in $MODULES; do
    case "$members" in
      *"$m.o"*) ;;
      *) missing="$missing $m" ;;
    esac
  done
  if [ -n "$missing" ]; then
    ro_fail "静态库（架构 ${a}）里缺少这些模块的对象：$missing"
    ro_fail "—— 静态库必须**自包含**（C ABI 的函数在 product 里，但它调用依赖模块的实现；少一个模块就是客户那边链接期缺符号）"
    ro_fail "—— 归档成员 ——"
    printf '%s\n' "$members" >&2 || true
    exit 1
  fi
done
ro_pass "静态库自包含（含全部期望模块的对象）"

printf '%s\n' "$LIB_BASE.a"
