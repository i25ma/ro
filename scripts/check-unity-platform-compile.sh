#!/usr/bin/env bash
# =============================================================================
# Unity **平台桥接层** 真编译（iOS / Android）+ 变异自检。
#
# 为什么需要它
# ------------
# `core/bindings/unity/Runtime/Interop/RoNativeBridge.iOS.cs` 与
# `RoNativeBridge.Android.cs` 两个文件都被
# `#if UNITY_IOS / UNITY_ANDROID && !UNITY_EDITOR` 包着 ——
# 于是：
#
#   * Unity 的 **编辑器构建**（EditMode / PlayMode 作业）**不编** 它们；
#   * 本仓的 Unity CI **不构建** Android / iOS 播放器。
#
# → 它们在 CI 里 **一次都没被编译过**。
#
# 2026-11-05 实测的代价：两个文件 **都缺** `using RoUnity.Core;`
# → 真编译直接报 **CS0246**（未能找到类型或命名空间名 `IRoCoreBridge`）。
# 那道错误 **只有** 在真的构建 iOS / Android 播放器时才会暴露 ——
# 也就是 **客户** 构建时。
#
# 本脚本用 **探针工程**（`core/bindings/unity-ci/PlatformCompileProbe/`）
# 在 **没有 Unity 的机器上** 把那一层编一遍。
#
# 它闭合三件事
# ------------
#   ① **真编译**：iOS 与 Android 两个平台桥接各编一遍（C# 7.3）。
#   ② **不是假绿**：探针里有一个 **编译锚点**（`ProbeAnchor.*.cs`），
#      它直接引用 **只存在于桥接文件里** 的那个类型 →
#      桥接文件没被编进来就是 **CS0246**。
#      另有 `[GUARD] core-files=N` 那行 —— **N 必须 > 0**
#      （MSBuild 的 glob 匹配到 0 个文件时 **不报错**，工程照样「编译成功」）。
#   ③ **变异自检**：把基类改成一个不存在的名字 → 必须 **报红**，
#      且报错必须 **点名那个桥接文件**（否则「因为别的原因红」就不算数）。
#
# ⚠️ **它不是 Unity 编译器**：`UnityEngine` 那一小块是 **桩**
# （见 `UnityEngineStub.cs`）→ 它比真身 **松**，
# 只能挡住「语法错误 / 类型不存在」这一类粗错，
# **挡不住**「Unity API 用错了」这一类。
#
# 用法
# ----
#   scripts/check-unity-platform-compile.sh [仓库根目录]
#   环境变量：
#     RO_DOTNET=...        指定 dotnet 可执行文件
#     RO_REQUIRE_DOTNET=1  缺 dotnet 时判红（不许跳过）—— CI 上用
#
# 失败 / 跳过方式
# --------------
#   编译不过 / 变异没被抓到 → [FAIL] + 非 0 退出码。
#   本机没有 dotnet → [SKIP] + 0 退出码（**必须** 说清楚缺了什么）。
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/common.sh
. "$SCRIPT_DIR/lib/common.sh"

ROOT="${1:-$RO_REPO_ROOT}"
PROBE_REL="core/bindings/unity-ci/PlatformCompileProbe"
PROBE_DIR="$ROOT/$PROBE_REL"
INTEROP_REL="core/bindings/unity/Runtime/Interop"

# ---- 输入是否齐全（缺文件 = FAIL，不是 SKIP）--------------------------------
MISSING=""
for f in "$PROBE_DIR/RoUnity.IosBridge.CompileProbe.csproj" \
         "$PROBE_DIR/RoUnity.AndroidBridge.CompileProbe.csproj" \
         "$PROBE_DIR/UnityEngineStub.cs" \
         "$PROBE_DIR/ProbeAnchor.Ios.cs" \
         "$PROBE_DIR/ProbeAnchor.Android.cs" \
         "$ROOT/$INTEROP_REL/RoNativeBridge.iOS.cs" \
         "$ROOT/$INTEROP_REL/RoNativeBridge.Android.cs"; do
  if [ ! -f "$f" ]; then
    MISSING="$MISSING $(ro_rel "$f")"
  fi
done
if [ -n "$MISSING" ]; then
  ro_fail "缺少被检查的文件：$MISSING"
  exit 1
fi

# ---- 找 dotnet --------------------------------------------------------------
DOTNET="${RO_DOTNET:-}"
if [ -z "$DOTNET" ]; then
  if command -v dotnet >/dev/null 2>&1; then
    DOTNET="$(command -v dotnet)"
    # Git Bash 的 `command -v` 给出的是 **不带扩展名** 的路径，
    # 而 Windows 只认 `.exe`（不补就 exec 不到）。
    case "$DOTNET" in
      *.exe) ;;
      *) if [ -f "$DOTNET.exe" ]; then DOTNET="$DOTNET.exe"; fi ;;
    esac
  elif [ -n "${DOTNET_ROOT:-}" ] && [ -f "$DOTNET_ROOT/dotnet.exe" ]; then
    DOTNET="$DOTNET_ROOT/dotnet.exe"
  elif [ -n "${DOTNET_ROOT:-}" ] && [ -f "$DOTNET_ROOT/dotnet" ]; then
    DOTNET="$DOTNET_ROOT/dotnet"
  fi
fi
if [ -z "$DOTNET" ]; then
  if [ "${RO_REQUIRE_DOTNET:-0}" = "1" ]; then
    ro_fail "平台桥接真编译：本机没有 dotnet SDK（RO_REQUIRE_DOTNET=1，不许跳过）"
    exit 1
  fi
  ro_skip "平台桥接真编译跳过：本机没有 dotnet SDK"
  ro_note "这一条由 CI 的 **unity-platform-compile** 作业闭合（那里 dotnet 一定有）"
  exit 0
fi

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

# POSIX 路径 → Windows 路径（dotnet.exe 吃后者；Linux 上 cygpath 不存在，原样返回）。
to_native() {
  if command -v cygpath >/dev/null 2>&1; then
    cygpath -w "$1"
  else
    printf '%s\n' "$1"
  fi
}

# 编一个探针；输出打到 stdout，退出码透传。
run_build() {
  # $1 = csproj 路径；$2 = artifacts 目录
  "$DOTNET" build "$(to_native "$1")" \
    --artifacts-path "$(to_native "$2")" \
    -v:m --nologo 2>&1
}

# ---- ① iOS 平台桥接：真编译 -------------------------------------------------
printf '\n--- 平台桥接真编译：iOS ---\n'
set +e
IOS_OUT="$(run_build "$PROBE_DIR/RoUnity.IosBridge.CompileProbe.csproj" "$WORK/artifacts-ios")"
IOS_RC=$?
set -e
printf '%s\n' "$IOS_OUT"

if [ "$IOS_RC" -ne 0 ]; then
  ro_fail "iOS 平台桥接编译不过（探针：$PROBE_REL/RoUnity.IosBridge.CompileProbe.csproj）"
  exit 1
fi
# 空集合必须判红：GUARD 里的 Core 文件数必须 > 0。
# ⚠️ 只匹配 **ASCII**（`[GUARD] core-files=N`）——
#    dotnet 的子进程输出在 Windows 上会按 **控制台代码页** 编码，
#    中文消息匹配不到（那不是「消息变了」，是「编码变了」）。
if ! printf '%s\n' "$IOS_OUT" | grep -qE '\[GUARD\] core-files=[1-9][0-9]*'; then
  ro_fail "iOS 探针的编译里没有 Core 源文件 —— 这次编译是假的（glob 匹配到 0 个文件）"
  exit 1
fi
ro_pass "iOS 平台桥接真编译通过（C# 7.3；UnityEngine 用桩）"

# ---- ② Android 平台桥接：真编译 ---------------------------------------------
printf '\n--- 平台桥接真编译：Android ---\n'
set +e
AND_OUT="$(run_build "$PROBE_DIR/RoUnity.AndroidBridge.CompileProbe.csproj" "$WORK/artifacts-android")"
AND_RC=$?
set -e
printf '%s\n' "$AND_OUT"

if [ "$AND_RC" -ne 0 ]; then
  ro_fail "Android 平台桥接编译不过（探针：$PROBE_REL/RoUnity.AndroidBridge.CompileProbe.csproj）"
  exit 1
fi
if ! printf '%s\n' "$AND_OUT" | grep -qE '\[GUARD\] core-files=[1-9][0-9]*'; then
  ro_fail "Android 探针的编译里没有 Core 源文件 —— 这次编译是假的"
  exit 1
fi
ro_pass "Android 平台桥接真编译通过（C# 7.3；UnityEngine 用桩）"

# ---- ③ 变异自检：注入缺陷必须报红，且必须点名那个桥接文件 -------------------
#
# 变异方式：把桥接类的 **基类** 改成一个 **不存在** 的名字 →
# 真编译必然报 **CS0246**，而报错落在 **那个桥接文件** 上。
#
# ⚠️ 不用 `sed -i`：GNU sed 与 BSD sed 的 `-i` 语义不同（macOS 要 `-i ''`），
#    而这个仓库的脚本要同时在 Git Bash 与 Linux runner 上跑。
#    `awk` 的行为两边一致 ✓。
printf '\n--- 变异自检：注入缺陷必须报红 ---\n'

mutate_and_expect_red() {
  # $1 = 平台名（ios / android）
  # $2 = 桥接文件名（RoNativeBridge.iOS.cs / RoNativeBridge.Android.cs）
  # $3 = 类名（IosNativeBridge / AndroidNativeBridge）
  # $4 = 探针 csproj 文件名
  local platform="$1"
  local bridge_file="$2"
  local class_name="$3"
  local probe_file="$4"

  local tree="$WORK/mutant-$platform"
  mkdir -p "$tree/core/bindings/unity-ci" "$tree/core/bindings/unity"
  cp -R "$ROOT/core/bindings/unity/Runtime" "$tree/core/bindings/unity/Runtime"
  cp -R "$PROBE_DIR" "$tree/core/bindings/unity-ci/PlatformCompileProbe"

  local target="$tree/$INTEROP_REL/$bridge_file"
  if [ ! -f "$target" ]; then
    ro_fail "变异注入失败：副本里找不到 $bridge_file"
    exit 1
  fi

  # 基类换成不存在的名字（`awk` 两边行为一致）。
  awk -v cls="$class_name" '
    index($0, "class " cls " : IRoCoreBridge") > 0 {
      print "    internal sealed class " cls " : __RoSelfTestMissingBase";
      next;
    }
    { print }
  ' "$target" > "$target.new"
  mv "$target.new" "$target"

  # 副本里必须 **真的** 注入成功（回读校验）。
  if ! grep -q '__RoSelfTestMissingBase' "$target"; then
    ro_fail "变异注入失败：$bridge_file 里没有出现注入的基类（锚点没命中）"
    exit 1
  fi

  local out
  set +e
  out="$(run_build "$tree/core/bindings/unity-ci/PlatformCompileProbe/$probe_file" \
    "$WORK/artifacts-mutant-$platform")"
  local rc=$?
  set -e

  if [ "$rc" -eq 0 ]; then
    ro_fail "变异自检失败：注入了缺陷的 $platform 桥接 **居然编过了** —— 这道门禁不会红"
    exit 1
  fi
  # 必须点名那个桥接文件（否则「因为别的原因红」就不算数）。
  if ! printf '%s\n' "$out" | grep -qF "$bridge_file"; then
    ro_fail "变异自检失败：$platform 桥接报红了，但输出里没有点名 $bridge_file"
    exit 1
  fi
  ro_pass "变异自检：$platform 桥接注入缺陷后报红并点名了 $bridge_file"
}

mutate_and_expect_red "ios" "RoNativeBridge.iOS.cs" "IosNativeBridge" \
  "RoUnity.IosBridge.CompileProbe.csproj"
mutate_and_expect_red "android" "RoNativeBridge.Android.cs" "AndroidNativeBridge" \
  "RoUnity.AndroidBridge.CompileProbe.csproj"

ro_pass "Unity 平台桥接真编译（iOS / Android）+ 变异自检通过"
exit 0
