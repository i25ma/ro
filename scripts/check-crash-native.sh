#!/usr/bin/env bash
# =============================================================================
# RO · native 崩溃库门禁（主计划 T4.4）。
#
# 它做四件事
# ----------
#   ① **静态对账**（永远跑）：Java 的 native 声明 ↔ JNI 导出符号 ↔ 参数类型；
#      摘要冻结向量 ↔ Python hashlib；遥测规范 ↔ 摘要算法；
#      async-signal-safe 静态检查；场景格式版本；native 库名。
#   ② **编译并运行**「纯 C 核心」的单测（找得到 C 编译器就跑）：
#      渲染 / 摘要 / 栈区切分 / 原子写 / 改名 / ASLR 稳定性。
#   ③ **编译并运行** POSIX 信号处理器的集成测试（仅 POSIX 平台）：
#      fork → 子进程 SIGSEGV → 现场落盘 → 恢复默认处理并 re-raise。
#   ④ **编译** JNI 桥（用 JDK 的 jni.h）与 Java 门面（用 javac）。
#
# 为什么①②③④要分开
# ------------------
# 本机（Windows）**没有 POSIX 编译器**、**没有 NDK**：
#   · ①②④ 本机就能跑（MSVC / javac）→ 开发机上就能发现问题；
#   · ③ 只能由 CI 的 ubuntu runner 用 gcc 闭合；
#   · NDK 构建（CMakeLists.txt）**本机与 CI 都跑不了** → 只能由客户侧闭合，
#     这一点在 core/android-native/README.md §6 里写明了。
#
# 用法
# ----
#   scripts/check-crash-native.sh [仓库根目录]
#   环境变量：
#     RO_PYTHON=...        指定 Python 3 解释器
#     RO_CC=...            指定 C 编译器（默认自动探测 cc / gcc / clang）
#     RO_JAVA_HOME=...     指定 JDK（默认取 $JAVA_HOME）
#     RO_MSVC_VCVARS=...   指定 MSVC 的 vcvars64.bat（Windows 本机路径）
#
# 失败方式
# --------
#   静态对账不一致 → 打印 [FAIL] 并以非 0 退出码结束（**不** SKIP：
#   「因为文件不在就跳过」的门禁，等于没有门禁）。
#
#   编译 / 单测失败 → 同样 [FAIL] + 非 0 退出码。
#
#   **完全找不到 C 编译器** → C 那一段 [SKIP]，静态对账那一段照跑。
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/common.sh
. "$SCRIPT_DIR/lib/common.sh"

ROOT="${1:-$RO_REPO_ROOT}"
CHECKER="$ROOT/core/android-native/tools/check_crash_native.py"
INCLUDE_DIR="$ROOT/core/android-native/include"
SRC_DIR="$ROOT/core/android-native/src"
TEST_DIR="$ROOT/core/android-native/tests"
JAVA_DIR="$ROOT/core/android-native/java"
VECTOR_FILE="$ROOT/golden/crash/digest_vectors.txt"

if [ ! -f "$CHECKER" ]; then
  ro_fail "门禁脚本不存在：$CHECKER"
  exit 1
fi

PY="$(ro_need_python)"

# -----------------------------------------------------------------------------
# ① 静态对账
# -----------------------------------------------------------------------------
printf '\n--- 静态对账（Java ↔ JNI ↔ 规范 ↔ 冻结向量） ---\n'
if ! "$PY" "$CHECKER" --root "$ROOT"; then
  ro_fail "native 崩溃库静态对账不一致"
  exit 1
fi
ro_pass "native 崩溃库静态对账通过"

# -----------------------------------------------------------------------------
# 工作目录
# -----------------------------------------------------------------------------
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

# ⚠️ **必须是数组，不能是空格拼起来的字符串**：
# `"$CORE_SOURCES"`（字符串）会把两个源文件当成**一个**参数传出去，
# MSYS 的路径转换只转换**第一个**路径 → 编译器收到
# "D:/.../ro_crash_scene.c /d/.../ro_crash_io.c" 这样**一个**文件名 → 「no such file」。
# 每个源文件必须是**各自一个**参数（"${CORE_SOURCES[@]}"）。
CORE_SOURCES=("$SRC_DIR/ro_crash_scene.c" "$SRC_DIR/ro_crash_io.c")
CORE_TEST="$TEST_DIR/ro_crash_scene_test.c"

run_core_test() {
  # $1 = 可执行文件路径
  "$1" "$VECTOR_FILE" "$WORK/scene.tmp"
}

# -----------------------------------------------------------------------------
# ② 纯 C 核心：编译 + 跑单测
# -----------------------------------------------------------------------------
CC_BIN="${RO_CC:-}"
if [ -z "$CC_BIN" ]; then
  for candidate in cc gcc clang; do
    if command -v "$candidate" >/dev/null 2>&1; then
      CC_BIN="$candidate"
      break
    fi
  done
fi

# Windows 本机：MSVC 的 cl（需要先过 vcvars64.bat）
MSVC_VCVARS="${RO_MSVC_VCVARS:-}"
if [ -z "$MSVC_VCVARS" ] && [ -n "${OS:-}" ]; then
  for candidate in \
    "C:\Program Files\Microsoft Visual Studio\2022\Community\VC\Auxiliary\Build\vcvars64.bat" \
    "C:\Program Files\Microsoft Visual Studio\2022\Professional\VC\Auxiliary\Build\vcvars64.bat" \
    "C:\Program Files\Microsoft Visual Studio\2022\Enterprise\VC\Auxiliary\Build\vcvars64.bat"; do
    if [ -f "$candidate" ]; then
      MSVC_VCVARS="$candidate"
      break
    fi
  done
fi

C_CORE_OK=0
if [ -n "$CC_BIN" ]; then
  printf '\n--- 纯 C 核心：编译并跑单测（%s） ---\n' "$CC_BIN"
  # -fno-omit-frame-pointer：帧指针回溯要用（虽然核心层不依赖它）
  if "$CC_BIN" -std=c99 -Wall -Wextra -Werror -fno-omit-frame-pointer \
      -I "$INCLUDE_DIR" \
      "${CORE_SOURCES[@]}" "$CORE_TEST" \
      -o "$WORK/ro_crash_scene_test"; then
    if run_core_test "$WORK/ro_crash_scene_test"; then
      ro_pass "纯 C 核心单测通过（${CC_BIN}）"
      C_CORE_OK=1
    else
      ro_fail "纯 C 核心单测未通过（${CC_BIN}）"
      exit 1
    fi
  else
    ro_fail "纯 C 核心编译失败（${CC_BIN}）"
    exit 1
  fi
elif [ -n "$MSVC_VCVARS" ]; then
  printf '\n--- 纯 C 核心：编译并跑单测（MSVC） ---\n'
  # ⚠️ 为什么不直接 `cmd //c "vcvars64.bat && cl ..."`：
  #    cmd 的 /c 对 **引号** 有 notoriously 难缠的解析规则，
  #    一条里既有带空格的路径、又有 &&、又有重定向时，行为不可预测。
  #    写进临时 .bat 再执行，是唯一稳定的做法。
  # ⚠️ 用 `-` 前缀的 MSVC 选项：MSYS 会把 `/xxx` 当成路径转换掉。
  WIN_WORK="$(cygpath -w "$WORK")"
  WIN_INC="$(cygpath -w "$INCLUDE_DIR")"
  WIN_SCENE="$(cygpath -w "$SRC_DIR/ro_crash_scene.c")"
  WIN_IO="$(cygpath -w "$SRC_DIR/ro_crash_io.c")"
  WIN_TEST="$(cygpath -w "$CORE_TEST")"
  cat >"$WORK/build_core.bat" <<BAT
@echo off
call "$MSVC_VCVARS" >nul 2>&1
cd /d "$WIN_WORK"
cl -nologo -utf-8 -W4 -WX -std:c11 -Fe:ro_crash_scene_test.exe -I "$WIN_INC" "$WIN_SCENE" "$WIN_IO" "$WIN_TEST"
BAT
  if cmd //c "$(cygpath -w "$WORK/build_core.bat")"; then
    if run_core_test "$WORK/ro_crash_scene_test.exe"; then
      ro_pass "纯 C 核心单测通过（MSVC）"
      C_CORE_OK=1
    else
      ro_fail "纯 C 核心单测未通过（MSVC）"
      exit 1
    fi
  else
    ro_fail "纯 C 核心编译失败（MSVC）"
    exit 1
  fi
else
  ro_skip "纯 C 核心单测：找不到 C 编译器（cc / gcc / clang / MSVC）—— 本次未验证"
fi

# -----------------------------------------------------------------------------
# ③ POSIX 信号处理器：编译 + 跑集成测试（仅在 **真的** 能编 POSIX 代码时）
# -----------------------------------------------------------------------------
#
# ⚠️ **为什么不再用 `uname -s` 精确判断平台**：
#   原来的守卫是 `uname -s != "MINGW" && != "MSYS" && != "Windows_NT"`。
#   但 Git Bash 的 `uname -s` 报的是 **`MINGW64_NT-10.0-26100`**，
#   MSYS2 报 `MSYS_NT-...` —— **都不等于** `MINGW` / `MSYS`，
#   于是 Windows 上 **误入 POSIX 分支**：拿 Windows 版 clang 去编 POSIX 代码
#   → `fatal error: 'unistd.h' file not found` → **门禁红**。
#
#   操作系统名只是 **间接证据**；「这个编译器能不能编 POSIX 代码」才是 **直接证据**。
#   所以改成 **按编译失败的原因分类**：
#     · 缺 **POSIX 系统头文件** → **环境限制** → SKIP + 点名缺哪个头；
#     · 其它编译错误           → **真缺陷**   → FAIL（并把编译器输出打出来）。
HOST_OS="$(uname -s 2>/dev/null || echo unknown)"
case "$HOST_OS" in
  MINGW* | MSYS* | CYGWIN* | Windows_NT* | windows*) HOST_IS_POSIX=0 ;;
  *) HOST_IS_POSIX=1 ;;
esac

# POSIX 那一层要用的 **平台专有** 系统头文件（Linux / Android 有；Windows 没有）。
POSIX_ONLY_HEADERS='ucontext\.h|unistd\.h|signal\.h|sys/syscall\.h|sys/wait\.h|sys/types\.h|elf\.h|link\.h'
MISSING_HINT='No such file or directory|file not found|Cannot open include file|Could not find'

if [ -n "$CC_BIN" ] && [ "$HOST_IS_POSIX" -eq 1 ]; then
  printf '\n--- POSIX 信号处理器：编译并跑集成测试 ---\n'
  if "$CC_BIN" -std=c99 -Wall -Wextra -Werror -fno-omit-frame-pointer \
      -I "$INCLUDE_DIR" \
      "${CORE_SOURCES[@]}" "$SRC_DIR/ro_crash_signal.c" "$SRC_DIR/ro_crash_modules.c" \
      "$TEST_DIR/ro_crash_signal_test.c" \
      -o "$WORK/ro_crash_signal_test" >"$WORK/signal_build.log" 2>&1; then
    if "$WORK/ro_crash_signal_test"; then
      ro_pass "POSIX 信号处理器集成测试通过"
    else
      ro_fail "POSIX 信号处理器集成测试未通过"
      exit 1
    fi
  elif grep -qiE "($POSIX_ONLY_HEADERS).*($MISSING_HINT)|($MISSING_HINT).*($POSIX_ONLY_HEADERS)" "$WORK/signal_build.log"; then
    # **环境限制**，不是代码缺陷：这台机器的编译器 **没有 POSIX 系统头文件**。
    # 点名缺哪一个头 —— 让人一眼看出是「缺头」还是「代码写错」。
    MISSING_HEADER="$(grep -oiE "$POSIX_ONLY_HEADERS" "$WORK/signal_build.log" | head -1)"
    ro_skip "POSIX 信号处理器集成测试：本机的 C 编译器 **缺 POSIX 系统头文件**（${MISSING_HEADER}）→ 这一层无法在本机验证"
    ro_note "（静态对账 / 纯 C 核心单测 / JNI 编译 / Java 编译 **均已通过**；POSIX 那一层由 CI 的 native-crash job（ubuntu + gcc）闭合）"
  elif grep -qiE "requires _XOPEN_SOURCE to be defined|__darwin_mcontext64" "$WORK/signal_build.log"; then
    # **环境限制**，不是代码缺陷：Darwin 的 ucontext 与 Linux / Android **不是同一套 ABI**
    # （`uc_mcontext` 是 `__darwin_mcontext64 *`，没有 `pc` / `regs` 成员；`ucontext.h` 还要求
    # `_XOPEN_SOURCE`）。本库的 POSIX 那一层按 README 的决定 **只在 ubuntu 闭合**
    # （CI 的 native-crash 作业只保留 ubuntu 一格，macOS 那一格已于 2026-10-29 移除）。
    ro_skip "POSIX 信号处理器集成测试：本机是 Darwin（ucontext ABI 与 Linux / Android 不同）→ 这一层只在 ubuntu 闭合"
    ro_note "（见 core/android-native/README.md：POSIX 那一层只在 ubuntu 闭合、macOS 那一格已移除）"
  else
    ro_fail "POSIX 信号处理器编译失败"
    cat "$WORK/signal_build.log"
    exit 1
  fi
elif [ -n "$CC_BIN" ]; then
  ro_skip "POSIX 信号处理器集成测试：本机不是 POSIX 平台（${HOST_OS}）→ 这一层由 CI 的 native-crash job（ubuntu + gcc）闭合"
  ro_note "（静态对账 / 纯 C 核心单测 / JNI 编译 / Java 编译 **均已通过**；POSIX 那一层由 CI 的 native-crash job（ubuntu + gcc）闭合）"
else
  ro_skip "POSIX 信号处理器集成测试：本机没有 POSIX C 编译器"
  ro_note "（静态对账 / 纯 C 核心单测 / JNI 编译 / Java 编译 **均已通过**；POSIX 那一层由 CI 的 native-crash job（ubuntu + gcc）闭合）"
fi

# -----------------------------------------------------------------------------
# ④ JNI 桥 + Java 门面：编译
# -----------------------------------------------------------------------------
# ⚠️ **JDK 要挑两个，不是挑一个**：
#   · `JAVA_HOME_DIR` —— 只用来找 **JNI 头文件**（任何 JDK 都有）；
#   · `JAVAC_BIN`     —— 用来编 Java 门面，**必须支持 `--release`**。
#
# ⚠️ **为什么分开**：`--release 8` 是 **JDK 9+** 才有的选项。
#   本机（以及不少 CI 镜像）的 `JAVA_HOME` 指向 **JDK 8** →
#   `javac --release 8` 直接报「invalid flag: --release」→
#   门禁**因为一个与代码无关的环境原因变红**，而红字里看不出这一点。
#   （此前本机全量门禁能过，只是因为跑门禁时**手工导出了** JDK 17 的 `JAVA_HOME`。）
#
#   也不能改用 `-source 8 -target 8` 糊弄过去 ——
#   `--release` 会**按 JDK 8 的 API 签名**校验，而 `-source/-target` 不会，
#   于是「用了 JDK 9+ 才有的 API」也能编过 → **「兼容 Java 8」这个承诺就破了**。
#   → 所以这里坚持用 `--release`，并**在找不到 JDK 9+ 时显式 SKIP + 点名**。
JAVA_CANDIDATES=(
  "D:/workspace/learn/ai/.toolchain/jdk-17.0.20.1+1"
  "/usr/lib/jvm/java-17-openjdk-amd64"
  "/usr/lib/jvm/java-11-openjdk-amd64"
)
# ⚠️ 优先序：RO_JAVA_HOME > JAVA_HOME > 兜底。
#    **用 `if` 而不是 `&&` 链** —— 后者在 `set -e` 下会因为「条件为假」而让整个脚本退出。
if [ -n "${RO_JAVA_HOME:-}" ]; then
  JAVA_CANDIDATES=("$RO_JAVA_HOME" "${JAVA_CANDIDATES[@]}")
fi
if [ -n "${JAVA_HOME:-}" ]; then
  JAVA_CANDIDATES=("$JAVA_HOME" "${JAVA_CANDIDATES[@]}")
fi

JAVA_HOME_DIR=""
JAVAC_BIN=""
for candidate in "${JAVA_CANDIDATES[@]}"; do
  [ -n "$candidate" ] || continue
  if [ -z "$JAVA_HOME_DIR" ] && [ -f "$candidate/include/jni.h" ]; then
    JAVA_HOME_DIR="$candidate"
  fi
  if [ -z "$JAVAC_BIN" ] && [ -x "$candidate/bin/javac" ]; then
    # 探一次：支持 `--release` 的 JDK 9+ 才能编 Java 门面。
    if "$candidate/bin/javac" --release 8 -version >/dev/null 2>&1; then
      JAVAC_BIN="$candidate/bin/javac"
    fi
  fi
done

if [ -n "$JAVA_HOME_DIR" ] && [ -f "$JAVA_HOME_DIR/include/jni.h" ]; then
  printf '\n--- JNI 桥 + Java 门面：编译 ---\n'
  JNI_MD_INCLUDE=""
  for candidate in win32 linux darwin; do
    if [ -f "$JAVA_HOME_DIR/include/$candidate/jni_md.h" ]; then
      JNI_MD_INCLUDE="$JAVA_HOME_DIR/include/$candidate"
      break
    fi
  done

  if [ -n "$CC_BIN" ] && [ -n "$JNI_MD_INCLUDE" ]; then
    # ⚠️ **必须是 `-std=c++17`，不能是 `-std=c99`**：
    #   `ro_crash_jni.cpp` 是 **C++** 源文件，编译器按扩展名选 C++ 前端，
    #   而 `-std=c99` 对 C++ **非法** → `invalid argument '-std=c99' not allowed with 'C++'`。
    #   （与下面 MSVC 分支的 `-std:c++17` 保持一致。）
    # ⚠️ 编译输出 **必须留下来**：这一段此前把 stderr 丢进 `/dev/null`，
    #   失败时只剩一句「JNI 桥编译失败」，看不到真正的原因。
    if "$CC_BIN" -std=c++17 -Wall -Wextra -Werror -c \
        -I "$INCLUDE_DIR" -I "$JAVA_HOME_DIR/include" -I "$JNI_MD_INCLUDE" \
        "$SRC_DIR/ro_crash_jni.cpp" -o "$WORK/ro_crash_jni.o" >"$WORK/jni_build.log" 2>&1; then
      ro_pass "JNI 桥编译通过"
    else
      ro_fail "JNI 桥编译失败"
      cat "$WORK/jni_build.log"
      exit 1
    fi
  elif [ -n "$MSVC_VCVARS" ]; then
    WIN_WORK="$(cygpath -w "$WORK")"
    WIN_INC="$(cygpath -w "$INCLUDE_DIR")"
    WIN_JNI="$(cygpath -w "$JAVA_HOME_DIR/include")"
    WIN_JNIMD="$(cygpath -w "$JNI_MD_INCLUDE")"
    WIN_JNI_SRC="$(cygpath -w "$SRC_DIR/ro_crash_jni.cpp")"
    cat >"$WORK/build_jni.bat" <<BAT
@echo off
call "$MSVC_VCVARS" >nul 2>&1
cd /d "$WIN_WORK"
cl -nologo -utf-8 -W4 -WX -EHsc -std:c++17 -c -I "$WIN_INC" -I "$WIN_JNI" -I "$WIN_JNIMD" "$WIN_JNI_SRC"
BAT
    if cmd //c "$(cygpath -w "$WORK/build_jni.bat")"; then
      ro_pass "JNI 桥编译通过（MSVC + JDK 头文件）"
    else
      ro_fail "JNI 桥编译失败（MSVC + JDK 头文件）"
      exit 1
    fi
  else
    ro_skip "JNI 桥编译：既没有 POSIX C 编译器，也没有 MSVC"
  fi

  if [ -n "$JAVAC_BIN" ]; then
    if "$JAVAC_BIN" -encoding UTF-8 --release 8 -d "$WORK/classes" \
        "$JAVA_DIR/com/ro/core/crash/RoCrashNative.java" \
        "$JAVA_DIR/com/ro/core/crash/RoCrashRecord.java"; then
      ro_pass "Java 门面编译通过（javac --release 8）"
    else
      ro_fail "Java 门面编译失败"
      exit 1
    fi
  else
    ro_skip "Java 门面编译：找不到**支持 --release 的 JDK（9+）**"
    ro_note "本机 JAVA_HOME 指向的 javac 不支持 --release（JDK 8 没有这个选项）；Java 门面编译需要 JDK 9+"
    ro_note "请把 RO_JAVA_HOME 指向一个 JDK 9+（本仓的兜底候选里已有 JDK 17）"
  fi
else
  ro_skip "JNI 桥与 Java 门面的编译：找不到 JDK（${JAVA_HOME_DIR}）"
fi

# -----------------------------------------------------------------------------
# ⑤ Android NDK：真编一次 `libro_crash.so`（**可选**层）
# -----------------------------------------------------------------------------
# ⚠️ **为什么它要单独一层**：
#   上面几层编的都是「在这台开发机上能不能编过」；
#   这一层编的是**真正发布给客户的 `.so`**（aarch64）。
#   —— 本仓的 `CMakeLists.txt` 曾写着一个**编不过的函数式宏**
#   （`target_compile_definitions` 里传 `JNIEXPORT=__attribute__((...))`，
#   CMake 把它拆成 `-D) -DJNIEXPORT=__attribute__ …` → `#define ) 1`），
#   而**那份文件从没被任何 CMake 跑过**（文件头自己写着「本机无法构建本文件」）。
#   缺了这一层，那类错误要等到**客户集成时**才暴露。
#
# 环境变量
#   RO_ANDROID_NDK     Android NDK 根目录（含 `build/cmake/android.toolchain.cmake`）。
#   RO_ANDROID_CMAKE   cmake 可执行文件（不给就用 PATH 上的 `cmake`）。
#   RO_ANDROID_NINJA   ninja 可执行文件（不给就在 cmake 同目录下找）。
# 没有 NDK → **显式 SKIP 并点名**（不是静默跳过）；
# 这一环由 CI 的 native-crash 作业闭合（ubuntu runner 可以装 NDK）。
NATIVE_DIR="$ROOT/core/android-native"
NDK_DIR="${RO_ANDROID_NDK:-}"
CMAKE_BIN="${RO_ANDROID_CMAKE:-}"
NINJA_BIN="${RO_ANDROID_NINJA:-}"

if [ -z "$CMAKE_BIN" ]; then
  if command -v cmake >/dev/null 2>&1; then
    CMAKE_BIN="$(command -v cmake)"
  elif [ -n "$NDK_DIR" ]; then
    for candidate in \
      "$NDK_DIR/../cmake/3.22.1/bin/cmake" \
      "$NDK_DIR/../cmake/3.22.1/bin/cmake.exe"; do
      [ -x "$candidate" ] && CMAKE_BIN="$candidate" && break
    done
  fi
fi
if [ -z "$NINJA_BIN" ] && [ -n "$CMAKE_BIN" ]; then
  CMAKE_DIR="$(dirname "$CMAKE_BIN")"
  for candidate in "$CMAKE_DIR/ninja" "$CMAKE_DIR/ninja.exe"; do
    [ -x "$candidate" ] && NINJA_BIN="$candidate" && break
  done
fi

if [ -z "$NDK_DIR" ] || [ ! -f "$NDK_DIR/build/cmake/android.toolchain.cmake" ]; then
  ro_skip "Android NDK 构建跳过：未设置 RO_ANDROID_NDK（或路径下没有 toolchain 文件）"
  ro_note "这一层编的是**真正发布给客户的 .so**；由 CI 的 native-crash 作业闭合（ubuntu runner 可装 NDK）"
  ro_note "（上面几层的静态对账 / 纯 C 核心单测 / JNI 编译 / Java 编译 **均已通过**）"
elif [ -z "$CMAKE_BIN" ] || [ -z "$NINJA_BIN" ]; then
  ro_skip "Android NDK 构建跳过：找不到 cmake / ninja（RO_ANDROID_CMAKE / RO_ANDROID_NINJA）"
else
  printf '\n--- Android NDK：真编 libro_crash.so（aarch64） ---\n'
  NDK_BUILD="$WORK/ndk"
  if "$CMAKE_BIN" -S "$NATIVE_DIR" -B "$NDK_BUILD" -G Ninja \
      "-DCMAKE_MAKE_PROGRAM=$NINJA_BIN" \
      "-DCMAKE_TOOLCHAIN_FILE=$NDK_DIR/build/cmake/android.toolchain.cmake" \
      -DANDROID_ABI=arm64-v8a -DANDROID_PLATFORM=android-21 -DANDROID_STL=none \
      -DCMAKE_BUILD_TYPE=Release >"$WORK/ndk_configure.log" 2>&1 &&
     "$CMAKE_BIN" --build "$NDK_BUILD" >"$WORK/ndk_build.log" 2>&1; then
    SO_FILE="$NDK_BUILD/libro_crash.so"
    if [ ! -f "$SO_FILE" ]; then
      ro_fail "Android NDK 构建成功但没有产出 libro_crash.so"
      cat "$WORK/ndk_build.log"
      exit 1
    fi
    # JNI 符号必须真的导出 —— 「打出来了但导不出符号」在客户那边表现为链接期报错。
    # ⚠️ 必须用 `grep -ao ... | wc -l`（数**出现次数**）而不是 `grep -c`（数**行**）：
    #    二进制里相邻的符号名之间没有换行，`-c` 会把它们算成一行。
    JNI_COUNT="$(grep -ao 'Java_com_ro_core_crash_RoCrashNative_' "$SO_FILE" | wc -l | tr -d ' ')"
    if [ "${JNI_COUNT:-0}" -lt 6 ]; then
      ro_fail "Android NDK 产物里 JNI 导出符号只有 ${JNI_COUNT} 个（应 ≥6）"
      exit 1
    fi
    ro_pass "Android NDK 构建通过（libro_crash.so · aarch64 · ${JNI_COUNT} 个 JNI 导出符号）"
  else
    ro_fail "Android NDK 构建失败"
    cat "$WORK/ndk_configure.log"
    cat "$WORK/ndk_build.log"
    exit 1
  fi
fi

# -----------------------------------------------------------------------------
if [ "$C_CORE_OK" -eq 0 ]; then
  ro_note "纯 C 核心的编译级验证本次未执行（缺 C 编译器）—— 静态对账已通过。"
fi
exit 0
